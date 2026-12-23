"""Outbound HTTPS GitHub Releases update checker and safe Windows EXE self-updater."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

APP_VERSION = "2.8.13"
DEFAULT_MANIFEST_URL = "https://raw.githubusercontent.com/azmifatahi/Figma/main/updates/version.json"
USER_AGENT = "ZolTools-Desktop-Updater"
STAGED_EXE_NAME = "ZolTools-Desktop-new.exe"
SWAP_SCRIPT_NAME = "apply_update.bat"
UPDATE_LOG_NAME = "update.log"
LAST_ERROR_NAME = "last_update_error.txt"
LAST_SUCCESS_NAME = "last_update_success.txt"

_PYI_ENV_VARS = (
    "_MEIPASS2",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_ARCHIVE_FILE",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
)


class UpdateCancelledError(RuntimeError):
    """Raised when the user cancels an active update download."""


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


def update_log_path(updates_dir: Optional[Path | str] = None) -> Path:
    base = Path(updates_dir) if updates_dir is not None else default_updates_dir()
    return base / UPDATE_LOG_NAME


def _consume_marker(filename: str, updates_dir: Optional[Path | str] = None) -> str:
    base = Path(updates_dir) if updates_dir is not None else default_updates_dir()
    marker = base / filename
    try:
        if not marker.is_file():
            return ""
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        marker.unlink(missing_ok=True)
        return text
    except OSError:
        return ""


def consume_last_update_error(updates_dir: Optional[Path | str] = None) -> str:
    """Read and remove any rollback/failure message left by apply_update.bat."""
    return _consume_marker(LAST_ERROR_NAME, updates_dir)


def consume_last_update_success(updates_dir: Optional[Path | str] = None) -> str:
    """Read and remove any success version marker left by apply_update.bat."""
    return _consume_marker(LAST_SUCCESS_NAME, updates_dir)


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
        return self.changelog_en.strip() or f"ZolTools Desktop v{self.version}"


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
    return digest.hexdigest()


def verify_sha256(path: Path | str, expected_hex: str) -> bool:
    expected = str(expected_hex or "").strip().lower()
    if not expected:
        return True
    actual = compute_file_sha256(path).lower()
    return actual == expected


def _format_network_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}: {exc.reason}"
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", exc)
        return str(reason)
    if isinstance(exc, TimeoutError):
        return "Connection timed out"
    return str(exc) or type(exc).__name__


def check_for_updates(
    manifest_url: str = DEFAULT_MANIFEST_URL,
    current_version: str = APP_VERSION,
    timeout: float = 12.0,
) -> UpdateInfo:
    """Fetch updates/version.json over HTTPS with cache busting."""
    if not str(manifest_url).lower().startswith("https://"):
        raise ValueError("Manifest URL must use HTTPS")
    sep = "&" if "?" in manifest_url else "?"
    url = f"{manifest_url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"{USER_AGENT}/{current_version}",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(_format_network_error(exc)) from exc
    payload = json.loads(raw)
    return parse_update_manifest(payload, current_version=current_version)


def cleanup_stale_updates(updates_dir: Optional[Path | str] = None) -> int:
    """Remove leftover staged update EXEs, partial downloads, and swap scripts."""
    target_dir = Path(updates_dir) if updates_dir is not None else default_updates_dir()
    if not target_dir.is_dir():
        return 0
    removed = 0
    for pattern in ("ZolTools-Desktop*.exe", "ZolTools-Desktop*.exe.part", "ZolTool-Desktop*.exe", "ZolTool-Desktop*.exe.part", "*.part", SWAP_SCRIPT_NAME):
        for candidate in target_dir.glob(pattern):
            try:
                if candidate.is_file():
                    candidate.unlink()
                    removed += 1
            except OSError:
                pass
    return removed


def download_update(
    info: UpdateInfo,
    dest_dir: Optional[Path | str] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = 30.0,
    cancel_event: Optional[threading.Event] = None,
    on_stage: Optional[Callable[[str], None]] = None,
) -> Path:
    """Download the new desktop EXE to %LOCALAPPDATA%\\ZolTool\\updates, verify integrity, and return path."""
    if not info.exe_url.lower().startswith("https://"):
        raise ValueError("Refusing to download update over non-HTTPS URL")
    target_dir = Path(dest_dir) if dest_dir is not None else default_updates_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    cleanup_stale_updates(target_dir)
    dest_path = target_dir / STAGED_EXE_NAME
    tmp_path = target_dir / f"{STAGED_EXE_NAME}.part"

    req = urllib.request.Request(
        info.exe_url,
        headers={
            "User-Agent": f"{USER_AGENT}/{APP_VERSION}",
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    if on_stage is not None:
        on_stage("downloading")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            downloaded = 0
            if on_progress is not None:
                on_progress(0, total)
            with tmp_path.open("wb") as out:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCancelledError("Download cancelled")
                    chunk = resp.read(1024 * 64)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("Download cancelled")
        if downloaded <= 0:
            raise ValueError("Downloaded update file is empty")
        if total > 0 and downloaded != total:
            raise ValueError(f"Incomplete download ({downloaded} of {total} bytes)")

        if on_stage is not None:
            on_stage("verifying")
        if info.exe_url.lower().split("?", 1)[0].endswith(".exe"):
            with tmp_path.open("rb") as fh:
                magic = fh.read(2)
            if magic != b"MZ":
                raise ValueError("Downloaded file is not a valid Windows executable (possible proxy/error page)")
        if info.sha256 and not verify_sha256(tmp_path, info.sha256):
            raise ValueError("SHA-256 checksum mismatch for downloaded update")
        os.replace(tmp_path, dest_path)
        return dest_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def can_write_target_exe(target_exe: Path | str) -> Tuple[bool, str]:
    """Verify the directory containing the running EXE is writable before restarting."""
    dst = Path(target_exe).resolve()
    parent = dst.parent
    if not parent.is_dir():
        return False, f"Target folder does not exist: {parent}"
    probe = parent / f".zoltool-write-test-{os.getpid()}.tmp"
    try:
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(exc) or f"Cannot write to {parent}"


def _windows_process_image_path(pid: int) -> Optional[Path]:
    """Return the full executable path for a Windows PID, or None if inaccessible."""
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_uint32(len(buf))
            ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            if ok and size.value > 0:
                return Path(buf.value[: size.value]).resolve()
            return None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def get_pids_to_wait(target_exe: Optional[Path | str] = None) -> List[int]:
    """Return PIDs that must exit before swapping the EXE.

    PyInstaller onefile EXEs spawn two processes with the same executable path:
    the outer bootloader (parent) and the Python interpreter (child). Waiting for
    both prevents the swap script from racing against the parent bootloader's file lock.
    """
    current_pid = int(os.getpid())
    pids: List[int] = [current_pid]
    if sys.platform == "win32" and is_frozen_exe():
        ppid = int(os.getppid())
        if ppid > 0 and ppid != current_pid:
            expected = Path(target_exe).resolve() if target_exe is not None else Path(sys.executable).resolve()
            parent_img = _windows_process_image_path(ppid)
            if parent_img is not None and str(parent_img).lower() == str(expected).lower():
                pids.append(ppid)
    return pids


def create_swap_batch_script(
    downloaded_exe: Path | str,
    target_exe: Path | str,
    pid: int,
    script_path: Optional[Path | str] = None,
    extra_pids: Optional[Sequence[int]] = None,
    version: str = "",
    relaunch: bool = True,
) -> Path:
    """Create apply_update.bat that waits for all app PIDs, swaps the EXE atomically, restarts, and self-deletes.

    User data (config.json and macros.json in %APPDATA%\\ZolTool or portable data/) is never touched.
    Uses a non-interactive sleep fallback because `timeout.exe` exits immediately with errorlevel 1
    when stdin is redirected or detached from a console.
    """
    src_path = Path(downloaded_exe).resolve()
    dst_path = Path(target_exe).resolve()
    out = Path(script_path) if script_path is not None else default_updates_dir() / SWAP_SCRIPT_NAME
    out.parent.mkdir(parents=True, exist_ok=True)

    src = str(src_path)
    dst = str(dst_path)
    dst_dir = str(dst_path.parent)
    bak = dst + ".bak"
    log_file = str(out.parent / UPDATE_LOG_NAME)
    err_file = str(out.parent / LAST_ERROR_NAME)
    ok_file = str(out.parent / LAST_SUCCESS_NAME)

    # Escape percent signs for cmd.exe safety.
    def _esc(val: str) -> str:
        return val.replace("%", "%%")

    unique_pids: List[int] = []
    for candidate in (pid, *(extra_pids or ())):
        c_int = int(candidate)
        if c_int > 0 and c_int not in unique_pids:
            unique_pids.append(c_int)
    if not unique_pids:
        unique_pids = [int(pid)]

    safe_ver = re.sub(r"[^0-9A-Za-z._-]", "", str(version or ""))
    relaunch_flag = "1" if relaunch else "0"

    pid_checks: List[str] = []
    for p in unique_pids:
        pid_checks.append(f'tasklist /FI "PID eq {p}" /FO CSV /NH 2>nul | findstr /C:",\\"{p}\\"," >nul')
        pid_checks.append('if not errorlevel 1 set "STILL_RUNNING=1"')

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f'set "SRC={_esc(src)}"',
        f'set "DST={_esc(dst)}"',
        f'set "DSTDIR={_esc(dst_dir)}"',
        f'set "BAK={_esc(bak)}"',
        f'set "LOGFILE={_esc(log_file)}"',
        f'set "ERRFILE={_esc(err_file)}"',
        f'set "OKFILE={_esc(ok_file)}"',
        f'set "NEWVER={safe_ver}"',
        f'set "RELAUNCH={relaunch_flag}"',
        'if exist "%ERRFILE%" del /f /q "%ERRFILE%" >nul 2>&1',
        'if exist "%OKFILE%" del /f /q "%OKFILE%" >nul 2>&1',
        f'echo [%DATE% %TIME%] Starting update swap (version=%NEWVER%, pids={",".join(str(p) for p in unique_pids)})>>"%LOGFILE%"',
        "set /a TRIES=0",
        ":wait_loop",
        'set "STILL_RUNNING=0"',
        *pid_checks,
        'if "%STILL_RUNNING%"=="0" goto wait_done',
        "set /a TRIES+=1",
        "if %TRIES% GEQ 45 (",
        '  echo [%DATE% %TIME%] Timed out waiting for ZolTools processes to exit.>>"%LOGFILE%"',
        '  echo The previous ZolTools Desktop process did not close in time. Please exit ZolTools completely and try updating again.>"%ERRFILE%"',
        "  goto end",
        ")",
        "call :sleep_1s",
        "goto wait_loop",
        ":wait_done",
        'echo [%DATE% %TIME%] App processes exited after %TRIES% checks.>>"%LOGFILE%"',
        "set /a MOVE_TRIES=0",
        ":swap_loop",
        'if not exist "%SRC%" (',
        '  echo [%DATE% %TIME%] Staged update file missing: "%SRC%">>"%LOGFILE%"',
        "  goto swap_fail",
        ")",
        'if exist "%DST%" if exist "%BAK%" del /f /q "%BAK%" >nul 2>&1',
        'if exist "%DST%" move /Y "%DST%" "%BAK%" >nul 2>&1',
        'if exist "%DST%" goto swap_retry',
        'move /Y "%SRC%" "%DST%" >nul 2>&1',
        "if not errorlevel 1 goto swap_verify",
        'copy /Y "%SRC%" "%DST%" >nul 2>&1 && (del /f /q "%SRC%" >nul 2>&1 & goto swap_verify)',
        ":swap_retry",
        "set /a MOVE_TRIES+=1",
        "if %MOVE_TRIES% LSS 25 (",
        "  call :sleep_1s",
        "  goto swap_loop",
        ")",
        "goto swap_fail",
        ":swap_verify",
        'set "DSTSIZE=0"',
        'for %%I in ("%DST%") do set "DSTSIZE=%%~zI"',
        'if exist "%DST%" if %DSTSIZE% GTR 0 goto swap_ok',
        'echo [%DATE% %TIME%] Replaced file is missing or empty.>>"%LOGFILE%"',
        'if exist "%DST%" del /f /q "%DST%" >nul 2>&1',
        ":swap_fail",
        'echo [%DATE% %TIME%] Update swap failed after %MOVE_TRIES% retries. Restoring backup.>>"%LOGFILE%"',
        'if not exist "%DST%" if exist "%BAK%" move /Y "%BAK%" "%DST%" >nul 2>&1',
        'echo Could not replace ZolTools-Desktop.exe (the file may be locked by another process, blocked by antivirus, or inside a read-only folder). Your previous version and saved data remain safely intact.>"%ERRFILE%"',
        'if "%RELAUNCH%"=="1" if exist "%DST%" (',
        *[f'  set "{var}="' for var in _PYI_ENV_VARS],
        '  cd /d "%DSTDIR%"',
        '  start "" "%DST%"',
        ")",
        "goto end",
        ":swap_ok",
        'if exist "%BAK%" del /f /q "%BAK%" >nul 2>&1',
        'echo [%DATE% %TIME%] Update swap succeeded (size=%DSTSIZE%).>>"%LOGFILE%"',
        'if not "%NEWVER%"=="" echo %NEWVER%>"%OKFILE%"',
        *[f'set "{var}="' for var in _PYI_ENV_VARS],
        'if "%RELAUNCH%"=="1" (',
        "  call :sleep_1s",
        '  cd /d "%DSTDIR%"',
        '  start "" "%DST%"',
        ")",
        ":end",
        '(goto) 2>nul & del /f /q "%~f0"',
        ":sleep_1s",
        "timeout /t 1 /nobreak >nul 2>&1",
        'if errorlevel 1 powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -Command "Start-Sleep -Milliseconds 850" >nul 2>&1',
        "exit /b 0",
    ]
    out.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return out


def is_frozen_exe() -> bool:
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


def apply_update_and_restart(
    downloaded_exe: Path | str,
    target_exe: Optional[Path | str] = None,
    version: str = "",
) -> bool:
    """Launch the hidden apply_update.bat helper if running as a packaged Windows EXE.

    Returns True when the updater helper was spawned (caller should exit immediately),
    or False when running from source (so python.exe is never overwritten).
    Raises PermissionError if the target directory is not writable.
    """
    if target_exe is None and not is_frozen_exe():
        return False
    src = Path(downloaded_exe).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Downloaded update file not found: {src}")
    dst = Path(target_exe).resolve() if target_exe is not None else Path(sys.executable).resolve()
    writable, reason = can_write_target_exe(dst)
    if not writable:
        raise PermissionError(reason or f"Target directory is not writable: {dst.parent}")

    pids = get_pids_to_wait(dst)
    primary_pid = pids[0]
    extra_pids = pids[1:]
    script = create_swap_batch_script(
        src,
        dst,
        primary_pid,
        script_path=src.parent / SWAP_SCRIPT_NAME,
        extra_pids=extra_pids,
        version=version,
        relaunch=True,
    )
    if sys.platform == "win32":
        env = {k: v for k, v in os.environ.items() if k not in _PYI_ENV_VARS}
        # Note: DETACHED_PROCESS and CREATE_NO_WINDOW are mutually exclusive on Windows.
        # CREATE_NO_WINDOW creates a hidden console without flashing any window.
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(script)],
            cwd=str(src.parent),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        return True
    return False
