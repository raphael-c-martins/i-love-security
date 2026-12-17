import asyncio
import io
from typing import List, Tuple

import fitz  # PyMuPDF
from fastapi import APIRouter, Form, HTTPException, UploadFile

from utils.logger import registrar_log
from utils.pdf_helpers import empacotar_resposta_pdfs, ler_e_validar_pdfs

router = APIRouter()

POSICOES_VALIDAS = {"diagonal", "top_center", "bottom_center", "center"}
CORES_MARCA_DAGUA = {
    "cinza": (0.45, 0.45, 0.45),
    "vermelho": (0.75, 0.0, 0.0),
    "azul": (0.0, 0.2, 0.6),
    "preto": (0.0, 0.0, 0.0),
}


def _aplicar_marca_dagua_sync(
    content: bytes,
    nome_exibicao: str,
    texto: str,
    posicao: str,
    opacidade: float,
    tamanho_fonte: int,
    rgb: Tuple[float, float, float],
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
                detail=f"O arquivo '{nome_exibicao}' está protegido por senha. Desbloqueie-o antes de aplicar marca d'água.",
            )
        if doc.page_count <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' não contém páginas válidas.",
            )

        margem = 36.0
        texto_w = fitz.get_text_length(texto, fontname="helv", fontsize=tamanho_fonte)

        for page in doc:
            if page.rotation != 0:
                page.wrap_contents()

            rect = page.rect
            w = rect.width
            h = rect.height
            centro = fitz.Point(w / 2.0, h / 2.0)
            morph = None

            if posicao == "diagonal":
                pt = fitz.Point(centro.x - texto_w / 2.0, centro.y + tamanho_fonte * 0.35)
                morph = (centro, fitz.Matrix(45))
            elif posicao == "center":
                pt = fitz.Point(centro.x - texto_w / 2.0, centro.y + tamanho_fonte * 0.35)
            elif posicao == "top_center":
                pt = fitz.Point(max(margem, (w - texto_w) / 2.0), margem + tamanho_fonte)
            else:  # bottom_center
                pt = fitz.Point(max(margem, (w - texto_w) / 2.0), h - margem)

            page.insert_text(
                pt,
                texto,
                fontsize=tamanho_fonte,
                fontname="helv",
                color=rgb,
                fill_opacity=opacidade,
                morph=morph,
                overlay=True,
            )

        out_buf = io.BytesIO()
        doc.save(out_buf, garbage=3, deflate=True)
        return out_buf.getvalue()
    finally:
        doc.close()


@router.post("/api/marca-dagua-pdf")
async def marca_dagua_pdf(
    files: List[UploadFile],
    texto: str = Form(...),
    posicao: str = Form(default="diagonal"),
    opacidade: float = Form(default=0.25),
    tamanho_fonte: int = Form(default=42),
    cor: str = Form(default="cinza"),
):
    """Aplica marca d'água textual semitransparente em todas as páginas dos PDFs."""
    texto_limpo = (texto or "").strip()
    if not texto_limpo:
        await registrar_log("[ERRO] Marca d'água recusada: texto vazio.")
        raise HTTPException(status_code=400, detail="Informe o texto da marca d'água.")

    posicao_norm = (posicao or "diagonal").strip().lower()
    if posicao_norm not in POSICOES_VALIDAS:
        await registrar_log(f"[ERRO] Marca d'água recusada: posição inválida '{posicao}'.")
        raise HTTPException(
            status_code=400,
            detail="Posição inválida. Use 'diagonal', 'top_center', 'bottom_center' ou 'center'.",
        )

    if not (0.05 <= opacidade <= 1.0):
        await registrar_log(f"[ERRO] Marca d'água recusada: opacidade fora da faixa ({opacidade}).")
        raise HTTPException(status_code=400, detail="A opacidade deve estar entre 0.05 e 1.0.")

    if not (8 <= tamanho_fonte <= 200):
        await registrar_log(f"[ERRO] Marca d'água recusada: tamanho_fonte fora da faixa ({tamanho_fonte}).")
        raise HTTPException(status_code=400, detail="O tamanho da fonte deve estar entre 8 e 200.")

    cor_norm = (cor or "cinza").strip().lower()
    if cor_norm not in CORES_MARCA_DAGUA:
        await registrar_log(f"[ERRO] Marca d'água recusada: cor inválida '{cor}'.")
        raise HTTPException(
            status_code=400,
            detail="Cor inválida. Utilize 'cinza', 'vermelho', 'azul' ou 'preto'.",
        )
    rgb = CORES_MARCA_DAGUA[cor_norm]

    try:
        arquivos = await ler_e_validar_pdfs(files)
        resultados: List[Tuple[str, bytes]] = []
        total_original = 0
        nomes_log: List[str] = []

        for nome_exibicao, base_name, content in arquivos:
            total_original += len(content)
            nomes_log.append(nome_exibicao)
            marcado = await asyncio.to_thread(
                _aplicar_marca_dagua_sync,
                content,
                nome_exibicao,
                texto_limpo,
                posicao_norm,
                opacidade,
                tamanho_fonte,
                rgb,
            )
            resultados.append((f"{base_name}_MARCA_DAGUA.pdf", marcado))

        resposta = empacotar_resposta_pdfs(
            itens=resultados,
            total_original=total_original,
            zip_filename="PDFs_MARCA_DAGUA.zip",
        )
        bytes_out = len(resposta.body)
        await registrar_log(
            f"[MARCA_DAGUA] Aplicou '{texto_limpo}' ({posicao_norm}, {cor_norm}, opacidade={opacidade}) "
            f"em {len(resultados)} PDF(s) ({', '.join(nomes_log)}) ({total_original} bytes -> {bytes_out} bytes)"
        )
        return resposta

    except HTTPException as exc:
        await registrar_log(f"[ERRO] Falha na marca d'água: {exc.detail}")
        raise
    except Exception as exc:
        await registrar_log(f"[ERRO] Falha inesperada na marca d'água: {str(exc)}")
        raise HTTPException(status_code=500, detail="Erro interno ao aplicar marca d'água.")
