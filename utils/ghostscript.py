import asyncio
import glob
import os
import shutil
import subprocess
from typing import Optional, Sequence, Tuple


def get_ghostscript_cmd() -> str:
    """Busca dinamicamente o executável do Ghostscript no sistema."""
    if os.name == "nt":
        system_gs = shutil.which("gswin64c") or shutil.which("gswin32c")
        if system_gs:
            return system_gs

        for base_dir in (r"C:\Program Files\gs", r"C:\Program Files (x86)\gs"):
            if os.path.exists(base_dir):
                for root, _, files in os.walk(base_dir):
                    if "gswin64c.exe" in files:
                        return os.path.join(root, "gswin64c.exe")
                for root, _, files in os.walk(base_dir):
                    if "gswin32c.exe" in files:
                        return os.path.join(root, "gswin32c.exe")
        return "gswin64c"

    system_gs = shutil.which("gs")
    return system_gs if system_gs else "gs"


def _candidate_gs_roots(gs_cmd: str) -> list[str]:
    """Retorna diretórios prováveis de instalação/dados do Ghostscript."""
    roots: list[str] = []
    resolved = shutil.which(gs_cmd) or gs_cmd
    if resolved and os.path.exists(resolved):
        bin_dir = os.path.dirname(os.path.realpath(resolved))
        parent_dir = os.path.dirname(bin_dir)
        roots.extend([parent_dir, bin_dir])

    if os.name == "nt":
        for base in (r"C:\Program Files\gs", r"C:\Program Files (x86)\gs"):
            if os.path.isdir(base):
                roots.extend(sorted(glob.glob(os.path.join(base, "gs*")), reverse=True))
    else:
        for base in ("/usr/share/ghostscript", "/usr/local/share/ghostscript"):
            if os.path.isdir(base):
                roots.extend(sorted(glob.glob(os.path.join(base, "*")), reverse=True))
                roots.append(base)
        roots.extend(["/usr/share/color/icc/ghostscript", "/usr/share/color/icc"])

    seen = set()
    unique: list[str] = []
    for r in roots:
        norm = os.path.normpath(r)
        if norm not in seen and os.path.isdir(norm):
            seen.add(norm)
            unique.append(norm)
    return unique


def find_pdfa_assets(gs_cmd: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """Localiza PDFA_def.ps e srgb.icc na instalação do Ghostscript."""
    cmd = gs_cmd or get_ghostscript_cmd()
    roots = _candidate_gs_roots(cmd)

    pdfa_def_path: Optional[str] = None
    icc_path: Optional[str] = None

    for root in roots:
        if not pdfa_def_path:
            for rel in (os.path.join("lib", "PDFA_def.ps"), "PDFA_def.ps"):
                cand = os.path.join(root, rel)
                if os.path.isfile(cand):
                    pdfa_def_path = cand
                    break
        if not icc_path:
            for rel in (
                os.path.join("iccprofiles", "srgb.icc"),
                os.path.join("iccprofiles", "default_rgb.icc"),
                "srgb.icc",
            ):
                cand = os.path.join(root, rel)
                if os.path.isfile(cand):
                    icc_path = cand
                    break
        if pdfa_def_path and icc_path:
            break

    return pdfa_def_path, icc_path


def run_ghostscript(
    args: Sequence[str],
    cwd: Optional[str] = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess:
    """Executa o Ghostscript de forma segura sem shell=True."""
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    return subprocess.run(
        list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        startupinfo=startupinfo,
        cwd=cwd,
        timeout=timeout,
        shell=False,
    )


async def run_ghostscript_async(
    args: Sequence[str],
    cwd: Optional[str] = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess:
    """Executa o Ghostscript em thread separada para não bloquear o event loop."""
    return await asyncio.to_thread(run_ghostscript, args, cwd, timeout)
