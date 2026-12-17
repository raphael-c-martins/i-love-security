import asyncio
import os
import shutil
from typing import List, Optional, Tuple

import fitz  # PyMuPDF
from fastapi import APIRouter, Form, HTTPException, UploadFile

from utils.ghostscript import find_pdfa_assets, get_ghostscript_cmd, run_ghostscript_async
from utils.limpeza import criar_dir_temp
from utils.logger import registrar_log
from utils.pdf_helpers import empacotar_resposta_pdfs, ler_e_validar_pdfs

router = APIRouter()


def _preparar_pdfa_def(
    temp_dir: str,
    pdfa_def_src: Optional[str],
    icc_src: Optional[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Copia srgb.icc e gera PDFA_def.ps local apontando para o perfil ICC isolado."""
    if not pdfa_def_src or not icc_src:
        return None, None
    if not os.path.isfile(pdfa_def_src) or not os.path.isfile(icc_src):
        return None, None

    local_icc = os.path.join(temp_dir, "srgb.icc")
    shutil.copy2(icc_src, local_icc)

    with open(pdfa_def_src, "r", encoding="utf-8", errors="replace") as f:
        ps_content = f.read()

    ps_icc_path = local_icc.replace("\\", "/")
    ps_content = ps_content.replace("(srgb.icc)", f"({ps_icc_path})")

    local_def = os.path.join(temp_dir, "PDFA_def.ps")
    with open(local_def, "w", encoding="utf-8") as f:
        f.write(ps_content)

    return local_def, local_icc


def _inspecionar_pdf_entrada(pdf_bytes: bytes, nome_exibicao: str) -> Tuple[int, int]:
    """Valida abertura do PDF e retorna (page_count, total_text_len) antes do Ghostscript."""
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' não é um PDF válido ou está corrompido.",
        )

    try:
        if doc.needs_pass:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' está protegido por senha. Desbloqueie-o antes de converter para PDF/A.",
            )
        page_count = doc.page_count
        if page_count <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' não contém páginas válidas.",
            )
        text_len = sum(len(page.get_text("text").strip()) for page in doc)
        return page_count, text_len
    finally:
        doc.close()


def _survived(output_path: str, orig_pages: int, orig_text_len: int) -> bool:
    """
    Salvaguarda inspirada no FontEmbeddingService.survived() do Stirling-PDF:
    confirma preservação de páginas e que texto extraível não colapsou completamente.
    """
    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        return False

    try:
        out_doc = fitz.open(output_path)
    except Exception:
        return False

    try:
        if out_doc.page_count != orig_pages or out_doc.page_count <= 0:
            return False
        if orig_text_len > 0:
            out_text_len = sum(len(page.get_text("text").strip()) for page in out_doc)
            if out_text_len == 0:
                return False
        return True
    finally:
        out_doc.close()


def _montar_comando_pdfa(
    gs_cmd: str,
    nivel: str,
    temp_dir: str,
    input_path: str,
    output_path: str,
    local_def: Optional[str],
    local_icc: Optional[str],
) -> list[str]:
    pdfa_num = "1" if nivel == "1b" else "2"
    compat_level = "1.4" if nivel == "1b" else "1.7"
    dir_perm = temp_dir if temp_dir.endswith(os.sep) else f"{temp_dir}{os.sep}"

    cmd = [
        gs_cmd,
        f"-dPDFA={pdfa_num}",
        "-dBATCH",
        "-dNOPAUSE",
        "-dSAFER",
        "-dNOOUTERSAVE",
        "-dQUIET",
        "-sDEVICE=pdfwrite",
        f"-dCompatibilityLevel={compat_level}",
        "-dPDFACompatibilityPolicy=1",
        "-dAutoRotatePages=/None",
        "-sColorConversionStrategy=RGB",
        "-dEmbedAllFonts=true",
        "-dSubsetFonts=true",
        "-dCompressFonts=true",
        "-dNOSUBSTFONTS=false",
        f"--permit-file-read={dir_perm}",
        f"--permit-file-write={dir_perm}",
    ]
    if local_icc:
        cmd.append(f"--permit-file-read={local_icc}")
    cmd.append(f"-sOutputFile={output_path}")
    if local_def:
        cmd.append(local_def)
    cmd.append(input_path)
    return cmd


@router.post("/api/pdf-para-pdfa")
async def converter_pdf_para_pdfa(
    files: List[UploadFile],
    nivel: str = Form(default="2b"),
):
    """Converte um ou mais PDFs para padrão arquivístico PDF/A-1b ou PDF/A-2b via Ghostscript."""
    nivel_norm = (nivel or "2b").strip().lower()
    if nivel_norm not in ("1b", "2b"):
        await registrar_log(f"[ERRO] PDF/A recusado: nível inválido '{nivel}'.")
        raise HTTPException(status_code=400, detail="Nível PDF/A inválido. Utilize '1b' ou '2b'.")

    temp_dir = os.path.realpath(criar_dir_temp("pdf_pdfa"))
    try:
        arquivos = await ler_e_validar_pdfs(files)
        gs_cmd = get_ghostscript_cmd()
        pdfa_def_src, icc_src = await asyncio.to_thread(find_pdfa_assets, gs_cmd)
        local_def, local_icc = await asyncio.to_thread(_preparar_pdfa_def, temp_dir, pdfa_def_src, icc_src)

        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for idx, (nome_exibicao, base_name, content) in enumerate(arquivos):
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            orig_pages, orig_text_len = await asyncio.to_thread(
                _inspecionar_pdf_entrada, content, nome_exibicao
            )

            input_path = os.path.join(temp_dir, f"input_{idx}.pdf")
            output_path = os.path.join(temp_dir, f"output_{idx}.pdf")

            with open(input_path, "wb") as f:
                f.write(content)

            cmd = _montar_comando_pdfa(
                gs_cmd=gs_cmd,
                nivel=nivel_norm,
                temp_dir=temp_dir,
                input_path=input_path,
                output_path=output_path,
                local_def=local_def,
                local_icc=local_icc,
            )

            try:
                proc = await run_ghostscript_async(cmd, cwd=temp_dir)
            except FileNotFoundError:
                raise HTTPException(
                    status_code=500,
                    detail="Ghostscript não encontrado no servidor para conversão PDF/A.",
                )

            if proc.returncode != 0:
                stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
                await registrar_log(
                    f"[ERRO] Ghostscript falhou em PDF/A-{nivel_norm} para '{nome_exibicao}': {stderr_msg or 'erro desconhecido'}"
                )
                raise HTTPException(
                    status_code=500,
                    detail=f"Não foi possível converter '{nome_exibicao}' para PDF/A-{nivel_norm}.",
                )

            ok = await asyncio.to_thread(_survived, output_path, orig_pages, orig_text_len)
            if not ok:
                raise HTTPException(
                    status_code=500,
                    detail=f"A conversão PDF/A de '{nome_exibicao}' não preservou páginas ou texto íntegros.",
                )

            with open(output_path, "rb") as f:
                out_bytes = f.read()

            resultados.append((f"{base_name}_PDFA_{nivel_norm.upper()}.pdf", out_bytes))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename=f"PDFs_PDFA_{nivel_norm.upper()}.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[PDFA] Converteu {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"para PDF/A-{nivel_norm} ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha em PDF/A-{nivel_norm}: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada em PDF/A-{nivel_norm}: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao converter para PDF/A.")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
