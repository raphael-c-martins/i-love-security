import io
import os
import urllib.parse
import zipfile
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, Response, UploadFile


def nome_base_seguro(filename: Optional[str], fallback: str = "documento") -> str:
    """Extrai o nome base de um arquivo enviado removendo diretórios e caracteres de controle."""
    normalizado = (filename or "").replace("\\", "/").strip()
    raw = os.path.basename(normalizado)
    if "." in raw:
        raw = raw.rsplit(".", 1)[0]
    limpo = "".join(ch for ch in raw if ch not in '\\/:*?"<>|\r\n\t' and ord(ch) >= 32).strip(" .")
    return limpo or fallback


def construir_content_disposition(filename: str) -> str:
    """Formata Content-Disposition com fallback ASCII e parâmetro RFC 5987 UTF-8."""
    sanitizado = "".join(ch for ch in os.path.basename(filename.replace("\\", "/")) if ch not in '\\/:*?"<>|\r\n\t' and ord(ch) >= 32)
    sanitizado = sanitizado or "documento"
    safe_ascii = sanitizado.encode("ascii", errors="ignore").decode("ascii").strip(" .")
    if not safe_ascii or safe_ascii.startswith("."):
        ext = os.path.splitext(sanitizado)[1]
        safe_ascii = f"documento{ext}"
    encoded = urllib.parse.quote(sanitizado)
    return f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{encoded}"


async def ler_e_validar_pdfs(files: Optional[List[UploadFile]]) -> List[Tuple[str, str, bytes]]:
    """
    Lê os arquivos enviados e valida que não estão vazios e possuem assinatura %PDF.
    Retorna lista de (nome_original_seguro, nome_base_seguro, bytes).
    """
    if not files:
        raise HTTPException(status_code=400, detail="Nenhum arquivo enviado.")

    resultado: List[Tuple[str, str, bytes]] = []
    for file_obj in files:
        nome_raw = os.path.basename((file_obj.filename or "documento.pdf").replace("\\", "/"))
        nome_exibicao = "".join(ch for ch in nome_raw if ch not in '\r\n\t' and ord(ch) >= 32) or "documento.pdf"
        base_name = nome_base_seguro(file_obj.filename)
        content = await file_obj.read()
        if not content:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' está vazio (0 bytes).",
            )
        if not content.startswith(b"%PDF"):
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo '{nome_exibicao}' não é um PDF válido ou está corrompido.",
            )
        resultado.append((nome_exibicao, base_name, content))
    return resultado


def nome_unico_zip(nome: str, usados: set[str]) -> str:
    base_limpo = os.path.basename(nome.replace("\\", "/"))
    base_limpo = "".join(ch for ch in base_limpo if ch not in '\\/:*?"<>|\r\n\t' and ord(ch) >= 32) or "arquivo"
    if base_limpo not in usados:
        usados.add(base_limpo)
        return base_limpo
    stem, ext = os.path.splitext(base_limpo)
    idx = 2
    while True:
        cand = f"{stem}_{idx}{ext}"
        if cand not in usados:
            usados.add(cand)
            return cand
        idx += 1


_nome_unico_zip = nome_unico_zip


def empacotar_resposta_pdfs(
    itens: List[Tuple[str, bytes]],
    total_original: int,
    zip_filename: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Response:
    """
    Empacota 1 PDF diretamente ou múltiplos PDFs em ZIP com cabeçalhos padronizados
    de tamanho, economia e Content-Disposition RFC 5987.
    """
    if len(itens) == 1:
        filename, payload = itens[0]
        media_type = "application/pdf"
    else:
        buf = io.BytesIO()
        usados: set[str] = set()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for nome, dados in itens:
                zf.writestr(_nome_unico_zip(nome, usados), dados)
        filename = zip_filename
        payload = buf.getvalue()
        media_type = "application/zip"

    total_final = len(payload)
    economia_pct = 100.0 - ((total_final / total_original) * 100.0) if total_original > 0 else 0.0

    expose = ["X-Original-Size", "X-Final-Size", "X-Economy-Percent"]
    headers: Dict[str, str] = {
        "Content-Disposition": construir_content_disposition(filename),
        "X-Original-Size": str(total_original),
        "X-Final-Size": str(total_final),
        "X-Economy-Percent": f"{economia_pct:.1f}",
    }
    if extra_headers:
        for k, v in extra_headers.items():
            headers[k] = v
            if k not in expose:
                expose.append(k)
    headers["Access-Control-Expose-Headers"] = ", ".join(expose)

    return Response(content=payload, media_type=media_type, headers=headers)


def parse_page_ranges_1based(ranges: str, total_pages: int) -> List[int]:
    """
    Converte string de intervalos base-1 (ex: '1-3, 5, 8') em índices base-0 ordenados e únicos.
    Se ranges for vazio, retorna todas as páginas.
    Se ranges for informado e inválido/vazio após o parse, levanta ValueError.
    """
    if total_pages <= 0:
        raise ValueError("O documento não contém páginas válidas.")

    cleaned = (ranges or "").strip()
    if not cleaned:
        return list(range(total_pages))

    indices: set[int] = set()
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise ValueError(f"Intervalo inválido: '{part}'.")
            start = int(bounds[0].strip())
            end = int(bounds[1].strip())
            if start < 1 or end < 1:
                raise ValueError(f"Números de página devem ser >= 1: '{part}'.")
            lo, hi = min(start, end), max(start, end)
            if lo > total_pages:
                continue
            for p in range(lo - 1, min(hi, total_pages)):
                indices.add(p)
        else:
            p = int(part)
            if p < 1:
                raise ValueError(f"Número de página deve ser >= 1: '{part}'.")
            if p <= total_pages:
                indices.add(p - 1)

    if not indices:
        raise ValueError("Nenhuma página válida encontrada no intervalo informado.")
    return sorted(indices)
