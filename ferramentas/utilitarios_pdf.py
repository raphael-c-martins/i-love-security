import asyncio
import io
from typing import List, Tuple

import fitz  # PyMuPDF
import numpy as np
from fastapi import APIRouter, Form, HTTPException, UploadFile

from utils.logger import registrar_log
from utils.pdf_helpers import empacotar_resposta_pdfs, ler_e_validar_pdfs, parse_page_ranges_1based

router = APIRouter()


def _abrir_pdf_desprotegido(content: bytes, nome_exibicao: str) -> fitz.Document:
    try:
        doc = fitz.open(stream=content, filetype="pdf")
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' não é um PDF válido ou está corrompido.",
        )
    if doc.needs_pass:
        doc.close()
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' está protegido por senha. Desbloqueie-o primeiro.",
        )
    if doc.page_count <= 0:
        doc.close()
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' não contém páginas válidas.",
        )
    return doc


def _achatar_pdf_sync(content: bytes, nome_exibicao: str, modo: str) -> bytes:
    doc = _abrir_pdf_desprotegido(content, nome_exibicao)
    try:
        if modo == "formularios":
            doc.bake(annots=True, widgets=True)
            out_buf = io.BytesIO()
            doc.save(out_buf, garbage=3, deflate=True)
            return out_buf.getvalue()

        out_doc = fitz.open()
        try:
            for page in doc:
                rect = page.rect
                pix = page.get_pixmap(dpi=200, alpha=False)
                new_page = out_doc.new_page(width=rect.width, height=rect.height)
                new_page.insert_image(new_page.rect, stream=pix.tobytes("png"))
            out_buf = io.BytesIO()
            out_doc.save(out_buf, garbage=3, deflate=True)
            return out_buf.getvalue()
        finally:
            out_doc.close()
    finally:
        doc.close()


def _limpar_metadados_sync(content: bytes, nome_exibicao: str, remover_anotacoes: bool) -> bytes:
    doc = _abrir_pdf_desprotegido(content, nome_exibicao)
    try:
        doc.set_metadata({})
        doc.del_xml_metadata()
        if remover_anotacoes:
            for page in doc:
                for annot in list(page.annots() or []):
                    page.delete_annot(annot)
                for link in list(page.get_links() or []):
                    page.delete_link(link)
        out_buf = io.BytesIO()
        doc.save(out_buf, garbage=4, deflate=True, clean=True)
        return out_buf.getvalue()
    finally:
        doc.close()


def _rotacionar_pdf_sync(
    content: bytes,
    nome_exibicao: str,
    angulo: int,
    ranges: str,
) -> bytes:
    doc = _abrir_pdf_desprotegido(content, nome_exibicao)
    try:
        try:
            indices = parse_page_ranges_1based(ranges, doc.page_count)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        for idx in indices:
            page = doc[idx]
            page.set_rotation((page.rotation + angulo) % 360)

        out_buf = io.BytesIO()
        doc.save(out_buf, garbage=3, deflate=True)
        return out_buf.getvalue()
    finally:
        doc.close()


def _remover_paginas_brancas_sync(
    content: bytes,
    nome_exibicao: str,
    limiar_branco: int,
) -> Tuple[bytes, int]:
    doc = _abrir_pdf_desprotegido(content, nome_exibicao)
    try:
        paginas_mantidas: List[int] = []
        removidas = 0

        for idx in range(doc.page_count):
            page = doc[idx]
            if page.get_text("text").strip():
                paginas_mantidas.append(idx)
                continue

            pix = page.get_pixmap(dpi=150, colorspace=fitz.csGRAY, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8)
            pct_branco = (np.count_nonzero(arr >= 245) / arr.size) * 100.0 if arr.size > 0 else 100.0
            if pct_branco >= limiar_branco:
                removidas += 1
            else:
                paginas_mantidas.append(idx)

        if not paginas_mantidas:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Todas as páginas de '{nome_exibicao}' foram detectadas como em branco. "
                    "Nenhuma página restaria após a remoção."
                ),
            )

        if removidas > 0:
            doc.select(paginas_mantidas)

        out_buf = io.BytesIO()
        doc.save(out_buf, garbage=3, deflate=True)
        return out_buf.getvalue(), removidas
    finally:
        doc.close()


@router.post("/api/achatar-pdf")
async def achatar_pdf(
    files: List[UploadFile],
    modo: str = Form(default="formularios"),
):
    """Achata formulários/anotações ou rasteriza páginas inteiras em 200 DPI."""
    modo_norm = (modo or "formularios").strip().lower()
    if modo_norm not in ("formularios", "rasterizar"):
        await registrar_log(f"[ERRO] Achatar PDF recusado: modo inválido '{modo}'.")
        raise HTTPException(status_code=400, detail="Modo inválido. Utilize 'formularios' ou 'rasterizar'.")

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            achatado = await asyncio.to_thread(_achatar_pdf_sync, content, nome_exibicao, modo_norm)
            resultados.append((f"{base_name}_ACHATADO.pdf", achatado))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_ACHATADOS.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[UTILITARIO] Achatou {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"(Modo: {modo_norm}) ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao achatar PDF: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao achatar PDF: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao achatar PDF.")


@router.post("/api/limpar-metadados-pdf")
async def limpar_metadados_pdf(
    files: List[UploadFile],
    remover_anotacoes: str = Form(default="false"),
):
    """Remove metadados Info/XMP (LGPD) e opcionalmente anotações e links dos PDFs."""
    rm_annots = (remover_anotacoes or "false").strip().lower() == "true"

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            limpo = await asyncio.to_thread(_limpar_metadados_sync, content, nome_exibicao, rm_annots)
            resultados.append((f"{base_name}_SEM_METADADOS.pdf", limpo))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_SEM_METADADOS.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[LGPD] Limpou metadados de {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"(Remover anotações: {rm_annots}) ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao limpar metadados: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao limpar metadados: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao limpar metadados do PDF.")


@router.post("/api/rotacionar-pdf")
async def rotacionar_pdf(
    files: List[UploadFile],
    angulo: str = Form(default="90"),
    ranges: str = Form(default=""),
):
    """Rotaciona páginas selecionadas (ou todas) em 90, 180 ou 270 graus."""
    angulo_str = (angulo or "90").strip()
    if angulo_str not in ("90", "180", "270"):
        await registrar_log(f"[ERRO] Rotação recusada: ângulo inválido '{angulo}'.")
        raise HTTPException(status_code=400, detail="Ângulo inválido. Utilize '90', '180' ou '270'.")
    angulo_int = int(angulo_str)

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            rotacionado = await asyncio.to_thread(
                _rotacionar_pdf_sync, content, nome_exibicao, angulo_int, ranges
            )
            resultados.append((f"{base_name}_ROTACIONADO.pdf", rotacionado))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_ROTACIONADOS.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[UTILITARIO] Rotacionou {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"em {angulo_int}° (Intervalo: '{ranges or 'todas'}') ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao rotacionar PDF: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao rotacionar PDF: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao rotacionar PDF.")


@router.post("/api/remover-paginas-brancas")
async def remover_paginas_brancas(
    files: List[UploadFile],
    limiar_branco: int = Form(default=99),
):
    """Detecta e remove páginas em branco analisando texto extraível e densidade de pixels claros."""
    if not (1 <= limiar_branco <= 100):
        await registrar_log(f"[ERRO] Remoção de páginas em branco recusada: limiar inválido ({limiar_branco}).")
        raise HTTPException(status_code=400, detail="O limiar de branco deve estar entre 1 e 100.")

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        total_removidas = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            limpo, removidas = await asyncio.to_thread(
                _remover_paginas_brancas_sync, content, nome_exibicao, limiar_branco
            )
            total_removidas += removidas
            resultados.append((f"{base_name}_SEM_BRANCAS.pdf", limpo))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_SEM_BRANCAS.zip",
            extra_headers={"X-Removed-Pages": str(total_removidas)},
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[UTILITARIO] Removeu {total_removidas} página(s) em branco de {len(resultados)} PDF(s) "
            f"({', '.join(nomes_log)}) (Limiar: {limiar_branco}%) ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao remover páginas em branco: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao remover páginas em branco: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao remover páginas em branco.")
