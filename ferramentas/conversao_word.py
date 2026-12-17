import asyncio
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

import docx
import fitz
from docx.shared import Inches
from fastapi import APIRouter, HTTPException, Response, UploadFile
from pdf2docx import Converter

from utils.logger import registrar_log
from utils.pdf_helpers import construir_content_disposition, nome_base_seguro

try:
    import pythoncom  # Necessário apenas para fallback COM opcional no Windows
    from docx2pdf import convert as _docx2pdf_convert

    _WINDOWS_COM_AVAILABLE = os.name == "nt"
except ImportError:
    pythoncom = None
    _docx2pdf_convert = None
    _WINDOWS_COM_AVAILABLE = False

router = APIRouter()


def _find_soffice_cmd() -> Optional[str]:
    """Localiza o executavel do LibreOffice (soffice) em PATH ou pastas padrao do Windows."""
    cmd = shutil.which("soffice") or shutil.which("libreoffice")
    if cmd:
        return cmd

    if os.name == "nt":
        for candidate in (
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ):
            if os.path.isfile(candidate):
                return candidate
    return None


def _is_pdf_corrupted(pdf_path: str) -> bool:
    try:
        with fitz.open(pdf_path) as doc:
            texto_total = ""
            for i in range(min(3, len(doc))):
                texto_total += doc[i].get_text()

        if not texto_total:
            return False

        unprintable = sum(
            1 for c in texto_total if not c.isprintable() and c not in "\n\r\t"
        )
        return (unprintable / len(texto_total)) > 0.05
    except UnicodeEncodeError:
        return True
    except Exception:
        return False


def _rasterize_pdf_to_docx(pdf_path: str, docx_path: str) -> None:
    doc = docx.Document()
    for section in doc.sections:
        section.top_margin = Inches(0.5)
        section.bottom_margin = Inches(0.5)
        section.left_margin = Inches(0.5)
        section.right_margin = Inches(0.5)

    temp_imgs: List[str] = []
    try:
        with fitz.open(pdf_path) as pdf:
            for page in pdf:
                pix = page.get_pixmap(dpi=150)
                img_path = f"{pdf_path}_page_{page.number}.jpg"
                temp_imgs.append(img_path)
                pix.save(img_path)
                doc.add_picture(img_path, width=Inches(7.2))
        doc.save(docx_path)
    finally:
        for img_path in temp_imgs:
            if os.path.exists(img_path):
                try:
                    os.remove(img_path)
                except OSError:
                    pass


def _run_pdf2docx_sync(pdf_path: str, docx_path: str) -> None:
    cv = Converter(pdf_path)
    try:
        cv.convert(docx_path, start=0, end=None)
    finally:
        cv.close()


@router.post("/api/pdf-para-word")
async def pdf_para_word(files: List[UploadFile]):
    if not files:
        raise HTTPException(status_code=400, detail="Nenhum PDF enviado.")

    file_obj = files[0]
    base_name = nome_base_seguro(file_obj.filename, "documento")
    file_content = await file_obj.read()
    if not file_content:
        raise HTTPException(status_code=400, detail="Arquivo PDF vazio.")

    bytes_in = len(file_content)

    with tempfile.TemporaryDirectory(prefix="ils_word_") as tmp_dir:
        tmp_pdf_path = os.path.join(tmp_dir, "entrada.pdf")
        tmp_docx_path = os.path.join(tmp_dir, "saida.docx")
        with open(tmp_pdf_path, "wb") as f_in:
            f_in.write(file_content)

        try:
            corrupted = await asyncio.to_thread(_is_pdf_corrupted, tmp_pdf_path)
            if corrupted:
                await registrar_log(
                    f"[AVISO] PDF com camada de texto corrompida detectado; aplicando rasterizacao segura ({base_name}.pdf)."
                )
                await asyncio.to_thread(_rasterize_pdf_to_docx, tmp_pdf_path, tmp_docx_path)
            else:
                await asyncio.to_thread(_run_pdf2docx_sync, tmp_pdf_path, tmp_docx_path)

            if not os.path.isfile(tmp_docx_path):
                raise RuntimeError("Arquivo DOCX de saida nao foi gerado.")

            with open(tmp_docx_path, "rb") as f_out:
                docx_content = f_out.read()
        except HTTPException:
            raise
        except Exception as e:
            await registrar_log(f"[ERRO] Falha na conversao PDF->Word: {e}")
            raise HTTPException(
                status_code=500,
                detail="Erro ao converter o PDF para Word.",
            )

    bytes_out = len(docx_content)
    await registrar_log(
        f"Converteu PDF '{base_name}.pdf' para Word (.docx) ({bytes_in} bytes -> {bytes_out} bytes)"
    )

    return Response(
        content=docx_content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": construir_content_disposition(f"{base_name}.docx")
        },
    )


def _run_libreoffice_word_to_pdf(
    soffice_cmd: str, doc_path: str, out_dir: str, profile_dir: str
) -> subprocess.CompletedProcess:
    profile_uri = Path(profile_dir).resolve().as_uri()
    cmd = [
        soffice_cmd,
        "--headless",
        "--norestore",
        "--nofirststartwizard",
        f"-env:UserInstallation={profile_uri}",
        "--convert-to",
        "pdf",
        "--outdir",
        out_dir,
        doc_path,
    ]
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90
    )


@router.post("/api/word-para-pdf")
async def word_para_pdf(files: List[UploadFile]):
    if not files:
        raise HTTPException(status_code=400, detail="Nenhum documento Word enviado.")

    file_obj = files[0]
    raw_name = file_obj.filename or "documento.docx"
    _, raw_ext = os.path.splitext(raw_name)
    ext = raw_ext.lower() if raw_ext.lower() in (".docx", ".doc") else ".docx"
    base_name = nome_base_seguro(raw_name, "documento")

    file_content = await file_obj.read()
    if not file_content:
        raise HTTPException(status_code=400, detail="Arquivo Word vazio.")

    bytes_in = len(file_content)
    soffice_cmd = _find_soffice_cmd()

    with tempfile.TemporaryDirectory(prefix="ils_w2p_") as tmp_dir:
        tmp_doc_path = os.path.join(tmp_dir, f"entrada{ext}")
        tmp_pdf_path = os.path.join(tmp_dir, "entrada.pdf")
        profile_dir = os.path.join(tmp_dir, "lo_profile")
        os.makedirs(profile_dir, exist_ok=True)

        with open(tmp_doc_path, "wb") as f_in:
            f_in.write(file_content)

        try:
            if soffice_cmd:
                process = await asyncio.to_thread(
                    _run_libreoffice_word_to_pdf,
                    soffice_cmd,
                    tmp_doc_path,
                    tmp_dir,
                    profile_dir,
                )
                if process.returncode != 0:
                    stderr_txt = process.stderr.decode("utf-8", errors="ignore").strip()
                    raise RuntimeError(
                        f"LibreOffice retornou codigo {process.returncode}: {stderr_txt}"
                    )
            elif _WINDOWS_COM_AVAILABLE and pythoncom and _docx2pdf_convert:
                def _run_convert_sync(d_in: str, p_out: str) -> None:
                    pythoncom.CoInitialize()
                    try:
                        _docx2pdf_convert(d_in, p_out)
                    finally:
                        pythoncom.CoUninitialize()

                await asyncio.to_thread(_run_convert_sync, tmp_doc_path, tmp_pdf_path)
            else:
                raise HTTPException(
                    status_code=503,
                    detail="Conversor Word para PDF (LibreOffice) nao esta disponivel no servidor.",
                )

            if not os.path.isfile(tmp_pdf_path):
                raise RuntimeError("Arquivo PDF de saida nao foi gerado.")

            with open(tmp_pdf_path, "rb") as f_out:
                pdf_content = f_out.read()
        except HTTPException:
            raise
        except Exception as e:
            await registrar_log(f"[ERRO] Falha na conversao Word->PDF: {e}")
            raise HTTPException(
                status_code=500,
                detail="Erro ao converter o documento Word para PDF.",
            )

    bytes_out = len(pdf_content)
    await registrar_log(
        f"Converteu Word '{base_name}{ext}' para PDF ({bytes_in} bytes -> {bytes_out} bytes)"
    )

    return Response(
        content=pdf_content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": construir_content_disposition(f"{base_name}.pdf")
        },
    )
