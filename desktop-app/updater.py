"""Outbound HTTPS GitHub Releases update checker and safe Windows EXE self-updater."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

APP_VERSION = "2.1.0"
DEFAULT_MANIFEST_URL = "https://raw.githubusercontent.com/azmifatahi/Figma/main/updates/version.json"
USER_AGENT = "ZolTool-Desktop-Updater"
STAGED_EXE_NAME = "ZolTool-Desktop-new.exe"
SWAP_SCRIPT_NAME = "apply_update.bat"

_PYI_ENV_VARS = (
    "_MEIPASS2",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_ARCHIVE_FILE",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
)


def default_updates_dir() -> Path:
    """Return a persistent, writable per-user staging directory for update binaries.

    Uses %LOCALAPPDATA%\\ZolTool\\updates on Windows (avoiding read-only install folders
    and AV-sensitive %TEMP% directories).
    """
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_appdata) / "ZolTool" / "updates"
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(xdg_cache) / "zoltool" / "updates"


@dataclass
class UpdateInfo:
    version: str
    exe_url: str
    sha256: str = ""
    changelog_en: str = ""
    changelog_ar: str = ""
    release_url: str = ""
    is_update_available: bool = False

    def changelog_for(self, lang: str = "en") -> str:
        if str(lang).lower().startswith("ar") and self.changelog_ar.strip():
            return self.changelog_ar.strip()
        return self.changelog_en.strip() or f"ZolTool Desktop v{self.version}"


def _parse_semver(version: str) -> List[int]:
    cleaned = str(version or "").strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    parts = [int(p) for p in re.findall(r"\d+", cleaned)]
    while len(parts) < 3:
        parts.append(0)
    return parts


def compare_semver(remote: str, local: str) -> int:
    """Compare two semantic version strings. Returns 1 if remote > local, -1 if <, 0 if equal."""
    a = _parse_semver(remote)
    b = _parse_semver(local)
    max_len = max(len(a), len(b))
    a.extend([0] * (max_len - len(a)))
    b.extend([0] * (max_len - len(b)))
    for av, bv in zip(a, b):
        if av != bv:
            return 1 if av > bv else -1
    return 0


def parse_update_manifest(payload: Dict[str, Any], current_version: str = APP_VERSION) -> UpdateInfo:
    """Parse updates/version.json payload and evaluate whether a newer Desktop release exists."""
    if not isinstance(payload, dict):
        raise ValueError("Update manifest must be a JSON object")

    desktop = payload.get("desktop")
    if not isinstance(desktop, dict):
        raise ValueError("Update manifest is missing 'desktop' section")

    version = str(desktop.get("version") or payload.get("version") or "").strip().lstrip("vV")
    exe_url = str(desktop.get("exe_url") or "").strip()
    sha256 = str(desktop.get("sha256") or "").strip().lower()
    changelog_en = str(desktop.get("changelog_en") or "").strip()
    changelog_ar = str(desktop.get("changelog_ar") or "").strip()
    release_url = str(payload.get("release_url") or desktop.get("release_url") or "").strip()

    if not version:
        raise ValueError("Desktop version is missing from update manifest")
    if not exe_url.lower().startswith("https://"):
        raise ValueError("Desktop download URL must use HTTPS")
    if sha256 and not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("Invalid SHA-256 digest format in update manifest")

    available = compare_semver(version, current_version) > 0
    return UpdateInfo(
        version=version,
        exe_url=exe_url,
        sha256=sha256,
        changelog_en=changelog_en,
        changelog_ar=changelog_ar,
        release_url=release_url,
        is_update_available=available,
    )


def compute_file_sha256(path: Path | str, chunk_size: int = 1024 * 128) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_sha256(path: Path | str, expected_hex: str) -> bool:
    expected = str(expected_hex or "").strip().lower()
    if not expected:
        return True
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        return False
    return compute_file_sha256(path) == expected


def check_for_updates(
    manifest_url: str = DEFAULT_MANIFEST_URL,
    current_version: str = APP_VERSION,
    timeout: float = 15.0,
) -> UpdateInfo:
    """Fetch updates/version.json over outbound HTTPS and compare against current_version."""
    if not str(manifest_url).lower().startswith("https://"):
        raise ValueError("Update manifest URL must use HTTPS")

    sep = "&" if "?" in manifest_url else "?"
    url = f"{manifest_url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"{USER_AGENT}/{current_version}",
            "Cache-Control": "no-cache",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise OSError(f"HTTP {status}")
        raw_bytes = resp.read(512 * 1024)
    payload = json.loads(raw_bytes.decode("utf-8"))
    return parse_update_manifest(payload, current_version=current_version)


def cleanup_stale_updates(updates_dir: Path | str) -> None:
    """Remove stale staged update executables and partial downloads in updates_dir."""
    directory = Path(updates_dir)
    if not directory.is_dir():
        return
    for entry in directory.iterdir():
        name_lower = entry.name.lower()
        if name_lower.startswith("zoltool-desktop") and (
            name_lower.endswith(".exe") or name_lower.endswith(".part")
        ):
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                pass


def download_update(
    info: UpdateInfo,
    dest_dir: Optional[Path | str] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = 120.0,
) -> Path:
    """Download the new Windows EXE over HTTPS to %LOCALAPPDATA%\\ZolTool\\updates and verify SHA-256."""
    if not info.exe_url.lower().startswith("https://"):
        raise ValueError("Download URL must use HTTPS")

    target_dir = Path(dest_dir) if dest_dir is not None else default_updates_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    cleanup_stale_updates(target_dir)

    dest_path = target_dir / STAGED_EXE_NAME
    tmp_path = target_dir / f"{STAGED_EXE_NAME}.part"

    req = urllib.request.Request(
        info.exe_url,
        headers={"User-Agent": f"{USER_AGENT}/{APP_VERSION}"},
    )
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total_header = resp.headers.get("Content-Length")
            total = int(total_header) if total_header and total_header.isdigit() else 0
            with tmp_path.open("wb") as out:
                while True:
                    chunk = resp.read(1024 * 64)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
        if info.sha256 and not verify_sha256(tmp_path, info.sha256):
            tmp_path.unlink(missing_ok=True)
            raise ValueError("SHA-256 checksum mismatch for downloaded update")
        os.replace(tmp_path, dest_path)
        return dest_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def create_swap_batch_script(
    downloaded_exe: Path | str,
    target_exe: Path | str,
    pid: int,
    script_path: Optional[Path | str] = None,
) -> Path:
    """Create apply_update.bat that waits for PID exit, swaps the EXE atomically, restarts, and self-deletes.

    User data (config.json and macros.json in %APPDATA%\\ZolTool or portable data/) is never touched.
    """
    src_path = Path(downloaded_exe).resolve()
    dst_path = Path(target_exe).resolve()
    src = str(src_path)
    dst = str(dst_path)
    bak = dst + ".bak"
    out = Path(script_path) if script_path is not None else default_updates_dir() / SWAP_SCRIPT_NAME
    out.parent.mkdir(parents=True, exist_ok=True)

    # Escape percent signs for cmd.exe safety.
    src_esc = src.replace("%", "%%")
    dst_esc = dst.replace("%", "%%")
    bak_esc = bak.replace("%", "%%")
    safe_pid = int(pid)

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f'set "SRC={src_esc}"',
        f'set "DST={dst_esc}"',
        f'set "BAK={bak_esc}"',
        "set /a TRIES=0",
        ":wait_loop",
        f'tasklist /FI "PID eq {safe_pid}" /FO CSV /NH 2>nul | findstr /C:",\\"{safe_pid}\\"," >nul',
        "if errorlevel 1 goto wait_done",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 60 goto end",
        "timeout /t 1 /nobreak >nul",
        "goto wait_loop",
        ":wait_done",
        "set /a MOVE_TRIES=0",
        ":swap_loop",
        'if not exist "%SRC%" goto swap_fail',
        'if exist "%DST%" if exist "%BAK%" del /f /q "%BAK%" >nul 2>&1',
        'if exist "%DST%" move /Y "%DST%" "%BAK%" >nul 2>&1',
        'if exist "%DST%" goto swap_retry',
        'move /Y "%SRC%" "%DST%" >nul 2>&1',
        "if not errorlevel 1 goto swap_ok",
        'copy /Y "%SRC%" "%DST%" >nul 2>&1 && (del /f /q "%SRC%" >nul 2>&1 & goto swap_ok)',
        ":swap_retry",
        "set /a MOVE_TRIES+=1",
        "if %MOVE_TRIES% LSS 20 (",
        "  timeout /t 1 /nobreak >nul",
        "  goto swap_loop",
        ")",
        ":swap_fail",
        'if not exist "%DST%" if exist "%BAK%" move /Y "%BAK%" "%DST%" >nul 2>&1',
        "goto end",
        ":swap_ok",
        'if exist "%BAK%" del /f /q "%BAK%" >nul 2>&1',
        *[f'set "{var}="' for var in _PYI_ENV_VARS],
        'start "" "%DST%"',
        ":end",
        '(goto) 2>nul & del /f /q "%~f0"',
    ]
    out.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return out


def is_frozen_exe() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


def apply_update_and_restart(downloaded_exe: Path | str, target_exe: Optional[Path | str] = None) -> bool:
    """Launch the detached apply_update.bat helper if running as a packaged Windows EXE.

    Returns True when the updater helper was spawned (caller should exit immediately),
    or False when running from source (so python.exe is never overwritten).
    """
    if target_exe is None and not is_frozen_exe():
        return False
    src = Path(downloaded_exe).resolve()
    dst = Path(target_exe).resolve() if target_exe is not None else Path(sys.executable).resolve()
    script = create_swap_batch_script(src, dst, os.getpid(), script_path=src.parent / SWAP_SCRIPT_NAME)
    if sys.platform == "win32":
        env = {k: v for k, v in os.environ.items() if k not in _PYI_ENV_VARS}
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(script)],
            cwd=str(dst.parent if dst.parent.exists() else src.parent),
            env=env,
            creationflags=flags,
            close_fds=True,
        )
        return True
    return False
