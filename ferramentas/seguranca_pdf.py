import asyncio
import io
import secrets
from typing import List, Tuple

import fitz  # PyMuPDF
from fastapi import APIRouter, Form, HTTPException, UploadFile

from utils.logger import registrar_log
from utils.pdf_helpers import empacotar_resposta_pdfs, ler_e_validar_pdfs

router = APIRouter()


def _proteger_pdf_sync(
    content: bytes,
    nome_exibicao: str,
    senha_usuario: str,
    senha_proprietario: str,
    permitir_impressao: bool,
    permitir_copia: bool,
) -> bytes:
    try:
        doc = fitz.open(stream=content, filetype="pdf")
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' não é um PDF válido ou está corrompido.",
        )

    try:
        if doc.needs_pass:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' já está protegido por senha. Desbloqueie-o antes de aplicar nova proteção.",
            )
        if doc.page_count <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' não contém páginas válidas.",
            )

        permissions = fitz.PDF_PERM_ACCESSIBILITY
        if permitir_impressao:
            permissions |= fitz.PDF_PERM_PRINT
        if permitir_copia:
            permissions |= fitz.PDF_PERM_COPY

        owner_pw = senha_proprietario if senha_proprietario else secrets.token_urlsafe(24)

        out_buf = io.BytesIO()
        doc.save(
            out_buf,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            user_pw=senha_usuario,
            owner_pw=owner_pw,
            permissions=permissions,
            garbage=3,
            deflate=True,
        )
        return out_buf.getvalue()
    finally:
        doc.close()


def _desbloquear_pdf_sync(
    content: bytes,
    nome_exibicao: str,
    senha: str,
) -> bytes:
    try:
        doc = fitz.open(stream=content, filetype="pdf")
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo '{nome_exibicao}' não é um PDF válido ou está corrompido.",
        )

    try:
        if doc.needs_pass:
            if not senha or doc.authenticate(senha) == 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Senha incorreta para desbloquear '{nome_exibicao}'.",
                )
        elif doc.is_encrypted and senha:
            if doc.authenticate(senha) == 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Senha incorreta para remover as restrições de '{nome_exibicao}'.",
                )

        if doc.page_count <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' não contém páginas válidas.",
            )

        out_buf = io.BytesIO()
        doc.save(
            out_buf,
            encryption=fitz.PDF_ENCRYPT_NONE,
            garbage=3,
            deflate=True,
        )
        return out_buf.getvalue()
    finally:
        doc.close()


@router.post("/api/proteger-pdf")
async def proteger_pdf(
    files: List[UploadFile],
    senha_usuario: str = Form(...),
    senha_proprietario: str = Form(default=""),
    permitir_impressao: str = Form(default="true"),
    permitir_copia: str = Form(default="true"),
):
    """Protege um ou mais PDFs com criptografia AES-256 e controle de permissões."""
    if not senha_usuario or not senha_usuario.strip():
        await registrar_log("[ERRO] Proteção de PDF recusada: senha de abertura vazia.")
        raise HTTPException(status_code=400, detail="Informe a senha de abertura do PDF.")

    perm_print = (permitir_impressao or "true").strip().lower() == "true"
    perm_copy = (permitir_copia or "true").strip().lower() == "true"

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            protegido = await asyncio.to_thread(
                _proteger_pdf_sync,
                content,
                nome_exibicao,
                senha_usuario,
                senha_proprietario,
                perm_print,
                perm_copy,
            )
            resultados.append((f"{base_name}_PROTEGIDO.pdf", protegido))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_PROTEGIDOS.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[SEGURANCA_PDF] Protegeu {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"com AES-256 (Impressão: {perm_print}, Cópia: {perm_copy}) "
            f"({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao proteger PDF: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao proteger PDF: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao proteger PDF.")


@router.post("/api/desbloquear-pdf")
async def desbloquear_pdf(
    files: List[UploadFile],
    senha: str = Form(default=""),
):
    """Remove senha e restrições de PDFs protegidos mediante senha válida."""
    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            desbloqueado = await asyncio.to_thread(
                _desbloquear_pdf_sync,
                content,
                nome_exibicao,
                senha,
            )
            resultados.append((f"{base_name}_DESBLOQUEADO.pdf", desbloqueado))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_DESBLOQUEADOS.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[SEGURANCA_PDF] Desbloqueou {len(resultados)} PDF(s) ({', '.join(nomes_log)}) "
            f"({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha ao desbloquear PDF: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada ao desbloquear PDF: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao desbloquear PDF.")
