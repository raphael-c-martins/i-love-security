import asyncio
import io
import zipfile
from typing import List, Tuple
from fastapi import APIRouter, UploadFile, Response, Form, HTTPException
import fitz  # PyMuPDF
from utils.logger import registrar_log
from utils.pdf_helpers import (
    construir_content_disposition,
    ler_e_validar_pdfs,
    nome_base_seguro,
    nome_unico_zip,
)

router = APIRouter()


def _pdf_para_imagens_sync(
    arquivos: List[Tuple[str, str, bytes]],
    fmt: str,
    jpg_quality: int | None,
) -> List[Tuple[str, bytes]]:
    imagens_geradas: List[Tuple[str, bytes]] = []
    usados: set[str] = set()
    total_arquivos = len(arquivos)

    for _nome_exibicao, base_name, content in arquivos:
        doc = fitz.open(stream=content, filetype="pdf")
        try:
            if getattr(doc, "needs_pass", False):
                raise HTTPException(
                    status_code=400,
                    detail="Um dos PDFs está protegido por senha. Desbloqueie-o antes de converter.",
                )
            for i, page in enumerate(doc):
                pix = page.get_pixmap(dpi=150, alpha=False)
                if fmt in ("jpg", "jpeg"):
                    img_data = pix.tobytes("jpg", jpg_quality=jpg_quality)
                elif fmt == "png":
                    img_data = pix.tobytes("png")
                else:
                    img_data = pix.tobytes(fmt)

                if total_arquivos == 1 and doc.page_count == 1:
                    nome_final = f"{base_name}.{fmt}"
                else:
                    sufixo_pag = f"_pag_{i+1}" if doc.page_count > 1 else ""
                    nome_final = f"{base_name}{sufixo_pag}.{fmt}"

                imagens_geradas.append((nome_unico_zip(nome_final, usados), img_data))
        finally:
            doc.close()

    return imagens_geradas


def _empacotar_zip_sync(itens: List[Tuple[str, bytes]]) -> bytes:
    out_buffer = io.BytesIO()
    usados: set[str] = set()
    with zipfile.ZipFile(out_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for nome, dados in itens:
            zip_file.writestr(nome_unico_zip(nome, usados), dados)
    return out_buffer.getvalue()


def _imagens_para_pdf_sync(itens: List[Tuple[str, bytes]]) -> bytes:
    out_buffer = io.BytesIO()
    doc_final = fitz.open()
    try:
        for nome, content in itens:
            if not content:
                raise HTTPException(status_code=400, detail=f"A imagem '{nome}' está vazia (0 bytes).")
            img_doc = fitz.open(stream=content, filetype="jpeg")
            try:
                pdf_bytes = img_doc.convert_to_pdf()
                img_pdf = fitz.open("pdf", pdf_bytes)
                try:
                    doc_final.insert_pdf(img_pdf)
                finally:
                    img_pdf.close()
            finally:
                img_doc.close()
        doc_final.save(out_buffer)
        return out_buffer.getvalue()
    finally:
        doc_final.close()


# --- ROTA 1: PDF PARA IMAGEM (JPG, PNG, WEBP) ---
@router.post("/api/pdf-para-jpg")
async def pdf_para_imagem(
    files: List[UploadFile],
    formato: str = Form(default="jpg"),
):
    fmt = formato.lower().strip()
    if fmt not in ("jpg", "jpeg", "png", "webp"):
        fmt = "jpg"

    mime_types = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
    }
    mime_type = mime_types.get(fmt, "image/jpeg")
    jpg_quality = 85 if fmt in ("jpg", "jpeg") else None

    arquivos = await ler_e_validar_pdfs(files)
    total_bytes_in = sum(len(c) for _, _, c in arquivos)
    nomes_pdfs_processados = [n for n, _, _ in arquivos]

    try:
        imagens_geradas = await asyncio.to_thread(_pdf_para_imagens_sync, arquivos, fmt, jpg_quality)
        if not imagens_geradas:
            raise HTTPException(status_code=400, detail="Nenhuma página pôde ser convertida em imagem.")

        if len(imagens_geradas) == 1:
            nome_arquivo, dados = imagens_geradas[0]
            bytes_out = len(dados)
            await registrar_log(
                f"Converteu {len(arquivos)} PDF(s) ({', '.join(nomes_pdfs_processados)}) para 1 imagem {fmt.upper()} ({total_bytes_in} bytes -> {bytes_out} bytes)"
            )
            return Response(
                content=dados,
                media_type=mime_type,
                headers={"Content-Disposition": construir_content_disposition(nome_arquivo)},
            )

        zip_bytes = await asyncio.to_thread(_empacotar_zip_sync, imagens_geradas)
        first_base = nome_base_seguro(arquivos[0][0])
        zip_name = f"Imagens_{first_base}.zip" if len(arquivos) == 1 else "Imagens_Convertidas.zip"
        bytes_out = len(zip_bytes)
        await registrar_log(
            f"Converteu {len(arquivos)} PDF(s) ({', '.join(nomes_pdfs_processados)}) para {len(imagens_geradas)} imagens {fmt.upper()} ({total_bytes_in} bytes -> {bytes_out} bytes)"
        )
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": construir_content_disposition(zip_name)},
        )
    except HTTPException:
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha em pdf-para-jpg: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao converter PDF para imagem.")


# --- ROTA 3: JPG/PNG PARA PDF ---
@router.post("/api/jpg-para-pdf")
async def jpg_para_pdf(files: List[UploadFile]):
    if not files:
        raise HTTPException(status_code=400, detail="Nenhuma imagem enviada.")

    itens: List[Tuple[str, bytes]] = []
    total_bytes_in = 0
    for f in files:
        content = await f.read()
        total_bytes_in += len(content)
        itens.append((nome_base_seguro(f.filename, "imagem"), content))

    try:
        pdf_bytes = await asyncio.to_thread(_imagens_para_pdf_sync, itens)
        bytes_out = len(pdf_bytes)
        await registrar_log(
            f"Converteu {len(files)} imagens para PDF unificado ({total_bytes_in} bytes -> {bytes_out} bytes)"
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": construir_content_disposition("Imagens_Unificadas.pdf")},
        )
    except HTTPException:
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha em jpg-para-pdf: {str(exc)}")
        raise HTTPException(status_code=400, detail="Não foi possível converter uma ou mais imagens para PDF.")