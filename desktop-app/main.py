"""ZolTools Desktop — Standalone Windows Bluetooth Classic SPP & Visual Macro Hub."""

from __future__ import annotations

import argparse
import copy
import ctypes
import datetime
import faulthandler
import json
import math
import os
import socket
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value if value is not None else default)
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        num = float(value if value is not None else default)
        return int(num) if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _format_timestamp_ms(ms: int, fmt: str = "%Y-%m-%d %H:%M") -> str:
    try:
        # Guard against Windows OSError on negative/tiny or far-future epoch values.
        secs = max(86_400.0, min(float(ms) / 1000.0, 4_102_444_800.0))
        return datetime.datetime.fromtimestamp(secs).strftime(fmt)
    except (OSError, OverflowError, ValueError, TypeError):
        return "-"


_CRASH_LOG_FH: Any = None
_CRASH_LOG_PATH: Optional[Path] = None
_CRASH_HOOK_INSTALLED = False


def _record_handled_exception(context: str, exc: BaseException) -> None:
    """Append a caught UI exception traceback to crash.log without terminating the app."""
    path = _CRASH_LOG_PATH
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        body = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"=== [{stamp}] v{APP_VERSION} caught:{context} ===\n{body}\n")
    except Exception:
        pass


def _install_crash_hook(data_dir: Path) -> None:
    """Append uncaught Python & native faulthandler tracebacks to %APPDATA%\\ZolTool\\crash.log."""
    global _CRASH_LOG_FH, _CRASH_LOG_PATH, _CRASH_HOOK_INSTALLED
    if _CRASH_HOOK_INSTALLED:
        return
    _CRASH_HOOK_INSTALLED = True
    log_path = data_dir / "crash.log"
    _CRASH_LOG_PATH = log_path
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > 256 * 1024:
            log_path.write_text("", encoding="utf-8")
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        _CRASH_LOG_FH = fh
        faulthandler.enable(file=fh, all_threads=True)
    except Exception:
        pass

    orig_sys_hook = sys.excepthook
    orig_thread_hook = getattr(threading, "excepthook", None)

    def _write_trace(header: str, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            if log_path.exists() and log_path.stat().st_size > 256 * 1024:
                log_path.write_text("", encoding="utf-8")
            stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            text = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
            with open(log_path, "a", encoding="utf-8") as out_fh:
                out_fh.write(f"=== [{stamp}] v{APP_VERSION} {header} ===\n{text}\n")
        except Exception:
            pass

    def _sys_hook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        _write_trace("main-thread", exc_type, exc_val, exc_tb)
        if orig_sys_hook is not None:
            orig_sys_hook(exc_type, exc_val, exc_tb)

    def _thread_hook(args: Any) -> None:
        name = getattr(getattr(args, "thread", None), "name", "worker")
        _write_trace(f"thread:{name}", args.exc_type, args.exc_value, args.exc_traceback)
        if orig_thread_hook is not None:
            orig_thread_hook(args)

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook

# Ensure sibling modules resolve cleanly regardless of working directory.
_APP_DIR = Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from backup_manager import (
    MAX_BACKUPS,
    BackupManager,
    BackupPreview,
    BackupValidationError,
    REASON_AUTO_CHANGE_3D,
    REASON_AUTO_MONTHLY_30D,
    REASON_EXPORT,
    REASON_MANUAL,
    REASON_PRE_IMPORT_SAFETY,
)
from bluetooth_server import (
    BluetoothServer,
    BluetoothSession,
    ServerStatus,
    list_bluetooth_com_ports,
    PinRotationState,
    list_bluetooth_com_ports_detailed,
    list_local_bluetooth_radios,
)
from qr_pairing import (
    build_pairing_payload,
    build_qt_qr_pixmap,
    format_pin_spaced,
    generate_qr_matrix,
)
from i18n import combine_delay_ms, format_duration, is_rtl, split_delay_ms, tr
from macro_recorder import (
    GlobalInputRecorder,
    LiveRecordingSession,
    dispatch_phone_scroll,
    MacroHudController,
    build_qt_recorder_classes,
)
from macro_shortcuts import GlobalMacroShortcuts, normalize_shortcut, shortcut_conflict, enable_saved_shortcuts_if_unconfigured
from remote_edit_focus import request_probe
from super_sequences import SuperStorage, SuperSequence
from super_controller import SuperController
from super_runtime import make_executor
from macro_storage import (
    ACTION_TYPES,
    MACRO_COLOR_PALETTE,
    CustomMacro,
    DesktopConfig,
    MacroStep,
    MacroStorage,
    default_data_dir,
    generate_pin,
    is_valid_pin,
)
from genesys_watcher import (
    STATE_AGENT_OWNED,
    STATE_ARMED,
    STATE_DISABLED,
    STATE_GRACE_WAIT,
    STATE_WRAPPING_UP,
    GenesysConfig,
    GenesysWatcherService,
    WrapUpResult,
)
from screen_automator import MacroRunStatus, ScreenAutomator, enable_dpi_awareness, normalize_phone_number
from screen_scanner import (
    get_last_scan_report,
    run_windows_self_test,
    scan_screen_for_phones,
    warmup_scanner_async,
)
from updater import (
    APP_VERSION,
    UpdateCancelledError,
    UpdateInfo,
    apply_update_and_restart,
    can_write_target_exe,
    check_for_updates,
    cleanup_stale_updates,
    consume_last_update_error,
    consume_last_update_success,
    download_update,
    is_frozen_exe,
    update_log_path,
)


COPY_SCAN_SHORTCUT_ID = "__zoltool_copy_scan__"


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", _APP_DIR))
    return base / relative


THEME_PALETTES = {'dark': {'bg': '#0B1024',
          'surface': '#121931',
          'surface_alt': '#151D37',
          'surface_hover': '#202B48',
          'border': '#303D59',
          'border_strong': '#526484',
          'text': '#F8FAFC',
          'text_sec': '#CBD5E1',
          'text_muted': '#ACBDD2',
          'primary': '#A589E7',
          'primary_hover': '#725AB7',
          'accent': '#53D3C9',
          'accent_hover': '#259B96',
          'danger': '#EF4444',
          'danger_hover': '#DC2626',
          'danger_bg': 'rgba(239, 68, 68, 0.14)',
          'badge_bg': 'rgba(6, 182, 212, 0.14)',
          'badge_text': '#67E8F9',
          'pill_bg': '#0F172A',
          'pin_bg': '#0D1526',
          'log_bg': '#0B1220',
          'disabled_bg': '#131C2E',
          'disabled_text': '#52647D',
          'scroll_handle': '#405675'},
 'light': {'bg': '#EEF2F7',
           'surface': '#FFFFFF',
           'surface_alt': '#F1F5FA',
           'surface_hover': '#E9EEF5',
           'border': '#C7D3E3',
           'border_strong': '#C5D0E0',
           'text': '#0F172A',
           'text_sec': '#405675',
           'text_muted': '#52647D',
           'primary': '#4F46E5',
           'primary_hover': '#4338CA',
           'accent': '#0891B2',
           'accent_hover': '#0E7490',
           'danger': '#DC2626',
           'danger_hover': '#B91C1C',
           'danger_bg': 'rgba(220, 38, 38, 0.10)',
           'badge_bg': 'rgba(8, 145, 178, 0.11)',
           'badge_text': '#0E7490',
           'pill_bg': '#EEF2F6',
           'pin_bg': '#EEF2FF',
           'log_bg': '#F8FAFC',
           'disabled_bg': '#E8EDF3',
           'disabled_text': '#ACBDD2',
           'scroll_handle': '#CBD5E1'}}


def build_stylesheet(theme: str) -> str:
    palette = THEME_PALETTES["light" if theme == "light" else "dark"]
    bg, surface, surface_alt, surface_hover, border, border_strong, text, text_sec, text_muted, primary, primary_hover, accent, accent_hover, danger, danger_hover, danger_bg, badge_bg, badge_text, pill_bg, pin_bg, log_bg, disabled_bg, disabled_text, scroll_handle = (palette[key] for key in ('bg', 'surface', 'surface_alt', 'surface_hover', 'border', 'border_strong', 'text', 'text_sec', 'text_muted', 'primary', 'primary_hover', 'accent', 'accent_hover', 'danger', 'danger_hover', 'danger_bg', 'badge_bg', 'badge_text', 'pill_bg', 'pin_bg', 'log_bg', 'disabled_bg', 'disabled_text', 'scroll_handle'))

    dark = theme != "light"
    sidebar = "#0D1328" if dark else "#E9EEF7"
    nav_active = "#50478D" if dark else "#E7DFF8"
    dash_border = "#465979" if dark else "#B9CADD"
    dash_teal_bg = "#142A36" if dark else "#E7F8F5"
    accent_foreground = "#071A21" if dark else "#FFFFFF"
    primary_foreground = "#101329" if dark else "#FFFFFF"

    return f"""
    QFrame#DashboardSidebar {{ background: {sidebar}; border: 1px solid {border}; border-radius: 12px; }}
    QFrame#DashboardOverview {{ background: transparent; border: none; }}
    QFrame#DashboardSurface {{ background: {surface}; border: 1px solid {dash_border}; border-radius: 12px; }}
    QFrame#DashboardStatus {{ background: {dash_teal_bg}; border: 1px solid {accent}; border-radius: 10px; }}
    QLabel#DashboardTitle {{ font-size: 25px; font-weight: 700; color: {text}; }}
    QLabel#DashboardSection {{ font-size: 17px; font-weight: 700; color: {text}; }}
    QPushButton#DashboardNav {{ background: transparent; border: 1px solid transparent; border-radius: 8px; font-size: 13px; font-weight: 700; padding: 8px 12px; }}
    QPushButton#DashboardNav:hover {{ background: {surface_hover}; border-color: {dash_border}; }}
    QPushButton#DashboardNavActive {{ background: {nav_active}; border: 1px solid {accent}; border-radius: 8px; font-size: 13px; font-weight: 700; padding: 8px 12px; }}
    QPushButton#DashboardAction {{ background: {surface}; border: 1px solid {primary}; border-radius: 9px; font-size: 13px; font-weight: 700; padding: 7px 10px; }}
    QPushButton#DashboardAction:hover {{ background: {surface_hover}; border-color: {accent}; }}
    QMainWindow, QDialog {{
        background-color: {bg};
        color: {text};
        font-family: "Cairo", "Segoe UI", "Tahoma", sans-serif;
        font-size: 13px;
    }}
    QWidget {{
        color: {text};
        font-family: "Cairo", "Segoe UI", "Tahoma", sans-serif;
    }}
    QFrame#HeaderBar {{
        background-color: {surface};
        border: 1px solid {border};
        border-radius: 14px;
    }}
    QFrame#Card {{
        background-color: {surface};
        border: 1px solid {border};
        border-radius: 14px;
    }}
    QFrame#StatusPill {{
        background-color: {pill_bg};
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QFrame#Divider {{
        background-color: {border};
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}
    QFrame#MacroCard {{
        background-color: {surface_alt};
        border: 1px solid {border};
        border-radius: 11px;
    }}
    QFrame#MacroCard:hover {{
        border-color: {border_strong};
        background-color: {surface_hover};
    }}
    QFrame#DangerBanner {{
        background-color: {danger_bg};
        border: 1px solid {danger};
        border-radius: 10px;
    }}
    QFrame#UpdateBanner {{
        background-color: {badge_bg};
        border: 1px solid {accent};
        border-radius: 10px;
    }}
    QProgressBar {{
        background-color: {surface_alt};
        border: 1px solid {border_strong};
        border-radius: 6px;
        height: 10px;
        text-align: center;
        color: {text};
        font-size: 11px;
    }}
    QProgressBar::chunk {{
        background-color: {primary};
        border-radius: 5px;
    }}
    QFrame#PinBox {{
        background-color: {pin_bg};
        border: 1.5px solid {primary};
        border-radius: 12px;
    }}
    QFrame#QrQuickCard {{
        background-color: {surface_alt};
        border: 1px solid {border_strong};
        border-radius: 12px;
    }}
    QPushButton#QrThumbBtn {{
        background-color: #FFFFFF;
        border: 1.5px solid {border_strong};
        border-radius: 12px;
        padding: 0px;
        color: #475569;
        font-size: 11px;
        font-weight: 700;
    }}
    QPushButton#QrThumbBtn:hover {{
        border-color: {accent};
    }}
    QFrame#QrPinPill {{
        background-color: {pin_bg};
        border: 1.5px solid {primary};
        border-radius: 12px;
    }}
    QLabel#QrPinDigits {{
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 26px;
        font-weight: 800;
        color: {text};
        letter-spacing: 2px;
    }}
    QFrame#QrStepBox {{
        background-color: {surface_alt};
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QLabel {{
        background: transparent;
        border: none;
    }}
    QLabel#Title {{
        font-size: 18px;
        font-weight: 700;
        color: {text};
    }}
    QLabel#Subtitle {{
        font-size: 11.5px;
        color: {text_muted};
    }}
    QLabel#SectionTitle {{
        font-size: 13.5px;
        font-weight: 700;
        color: {text};
    }}
    QLabel#Muted {{
        font-size: 11.5px;
        color: {text_muted};
    }}
    QLabel#Hint {{
        font-size: 11px;
        color: {text_muted};
        padding-left: 4px;
        padding-right: 4px;
    }}
    QLabel#Secondary {{
        font-size: 12.5px;
        color: {text_sec};
    }}
    QLabel#Badge {{
        background-color: {badge_bg};
        color: {badge_text};
        border: 1px solid {accent};
        border-radius: 10px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#CountBadge {{
        background-color: {pill_bg};
        color: {text_sec};
        border: 1px solid {border_strong};
        border-radius: 9px;
        padding: 1px 8px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#PillBadge {{
        background-color: {pill_bg};
        color: {text_muted};
        border: 1px solid {border};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 10.5px;
        font-weight: 600;
    }}
    QLabel#PinDigits {{
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 30px;
        font-weight: 800;
        letter-spacing: 8px;
        color: {primary};
        padding-top: 2px;
        padding-bottom: 2px;
    }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
        background-color: {surface_alt};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 5px 10px;
        font-size: 12.5px;
        selection-background-color: {primary};
    }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border-color: {primary};
    }}
    QPlainTextEdit#LogBox {{
        background-color: {log_bg};
        border: 1px solid {border};
        border-radius: 9px;
        padding: 6px 10px;
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 11.5px;
        color: {text_sec};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 5px solid transparent;
        border-right: 5px solid transparent;
        border-top: 5px solid {text_muted};
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {surface};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 4px;
        selection-background-color: {primary};
        selection-color: #FFFFFF;
        outline: 0;
    }}
    QCheckBox {{
        spacing: 8px;
        color: {text_sec};
        font-size: 12.5px;
    }}
    QCheckBox::indicator {{
        width: 17px;
        height: 17px;
        border-radius: 5px;
        border: 1.5px solid {border_strong};
        background-color: {surface_alt};
    }}
    QCheckBox::indicator:hover {{
        border-color: {primary};
    }}
    QCheckBox::indicator:checked {{
        border-color: {primary};
        background-color: qradialgradient(
            cx: 0.5, cy: 0.5, radius: 0.5,
            fx: 0.5, fy: 0.5,
            stop: 0.0 #FFFFFF,
            stop: 0.42 #FFFFFF,
            stop: 0.48 {primary},
            stop: 1.0 {primary}
        );
    }}
    QPushButton {{
        background-color: {surface_alt};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 9px;
        padding: 6px 13px;
        font-size: 12.5px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        border-color: {primary};
        background-color: {surface_hover};
    }}
    QPushButton:pressed {{
        background-color: {pill_bg};
    }}
    QPushButton:focus {{
        border: 2px solid {accent};
    }}
    QPushButton:disabled {{
        background-color: {disabled_bg};
        border-color: {border};
        color: {disabled_text};
    }}
    QPushButton#PrimaryBtn {{
        background-color: {primary};
        color: {primary_foreground};
        border: none;
    }}
    QPushButton#PrimaryBtn:hover {{
        background-color: {primary_hover};
    }}
    QPushButton#PrimaryBtn:disabled {{
        background-color: {disabled_bg};
        color: {disabled_text};
    }}
    QPushButton#AccentBtn {{
        background-color: {accent};
        color: {accent_foreground};
        border: none;
    }}
    QPushButton#AccentBtn:hover {{
        background-color: {accent_hover};
    }}
    QPushButton#DangerBtn {{
        background-color: {danger};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#DangerBtn:hover {{
        background-color: {danger_hover};
    }}
    QPushButton#DangerOutlineBtn {{
        background-color: transparent;
        color: {danger};
        border: 1px solid {danger};
        border-radius: 9px;
        padding: 6px 13px;
        font-size: 12.5px;
        font-weight: 600;
    }}
    QPushButton#DangerOutlineBtn:hover {{
        background-color: {danger_bg};
    }}
    QPushButton#SmallBtn {{
        padding: 4px 10px;
        font-size: 11.5px;
        border-radius: 7px;
    }}
    QPushButton#SmallDangerBtn {{
        padding: 4px 10px;
        font-size: 11.5px;
        border-radius: 7px;
        color: {danger};
        border-color: {border_strong};
    }}
    QPushButton#SmallDangerBtn:hover {{
        border-color: {danger};
        background-color: {danger_bg};
    }}
    QSplitter::handle {{
        background: transparent;
        width: 10px;
    }}
    QSplitter::handle:hover {{
        background: {border_strong};
        border-radius: 3px;
        margin: 48px 3px;
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QScrollBar:vertical {{
        width: 7px;
        background: transparent;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {scroll_handle};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0px;
        background: transparent;
    }}
    QScrollBar:horizontal {{
        height: 7px;
        background: transparent;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {scroll_handle};
        border-radius: 3px;
        min-width: 28px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        width: 0px;
        background: transparent;
    }}
    QMenu {{
        background-color: {surface};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 18px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {primary};
        color: #FFFFFF;
    }}
    QListWidget {{
        background-color: {surface_alt};
        color: {text};
        border: 1px solid {border};
        border-radius: 10px;
        padding: 4px;
        outline: 0;
    }}
    QListWidget::item {{
        padding: 8px 10px;
        border-radius: 6px;
        margin: 1px 0;
    }}
    QListWidget::item:selected {{
        background-color: {primary};
        color: #FFFFFF;
    }}
    QRadioButton {{
        color: {text};
        spacing: 8px;
        font-size: 12.5px;
    }}
    """


_SINGLE_INSTANCE_HANDLE: Any = None


def _focus_existing_window_win32() -> bool:
    """Restore and focus an already-running ZolTools Desktop window (including from tray)."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        found = False
        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        user32.EnumWindows.argtypes = [enum_proc_t, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_bool

        def _cb(hwnd: Any, _lparam: Any) -> bool:
            nonlocal found
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0 or length > 256:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.startswith(("ZolTools", "ZolTool")):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                user32.SetForegroundWindow(hwnd)
                found = True
                return False
            return True

        user32.EnumWindows(enum_proc_t(_cb), 0)
        return found
    except Exception:
        return False


def _acquire_single_instance_mutex(wait_ms: int = 3500) -> bool:
    """Ensure only one GUI instance holds the Windows Bluetooth RFCOMM/COM listener.

    Waits briefly if an earlier copy is exiting during an in-place OTA update.
    Returns True if this process owns the instance lock, False if another live copy holds it.
    """
    global _SINGLE_INSTANCE_HANDLE
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool

        handle = k32.CreateMutexW(None, True, "Local\\ZolToolDesktopSingleInstance")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            wait_res = k32.WaitForSingleObject(handle, max(0, int(wait_ms)))
            if wait_res not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
                k32.CloseHandle(handle)
                return False
        _SINGLE_INSTANCE_HANDLE = handle
        return True
    except Exception:
        return True


def _release_single_instance_mutex() -> None:
    global _SINGLE_INSTANCE_HANDLE
    handle = _SINGLE_INSTANCE_HANDLE
    _SINGLE_INSTANCE_HANDLE = None
    if not handle or sys.platform != "win32":
        return
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.ReleaseMutex(handle)
        k32.CloseHandle(handle)
    except Exception:
        pass


def run_gui(*, self_test: bool = False) -> int:
    if not self_test and not _acquire_single_instance_mutex(wait_ms=3500):
        _focus_existing_window_win32()
        return 0
    _install_crash_hook(default_data_dir())
    from PySide6.QtCore import QObject, QSize, QTimer, Qt, Signal  # type: ignore
    from PySide6.QtGui import QAction, QCloseEvent, QFontDatabase, QGuiApplication, QIcon, QPixmap, QImageReader  # type: ignore
    from PySide6.QtWidgets import (  # type: ignore
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDoubleSpinBox,
        QFileDialog,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QRadioButton,
        QScrollArea,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )

    ManualPointPickerOverlay, LiveRecordingToolbar, MacroRunHud = build_qt_recorder_classes()

    class _NoWheelDoubleSpinBox(QDoubleSpinBox):
        """Double spinbox that ignores mouse-wheel events so scrolling panels never alters values."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        def wheelEvent(self, event: Any) -> None:
            event.ignore()

    class _NoWheelSpinBox(QSpinBox):
        """Integer spinbox that ignores mouse-wheel events so scrolling panels never alters values."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        def wheelEvent(self, event: Any) -> None:
            event.ignore()

    class _NoWheelComboBox(QComboBox):
        """Combo box that ignores mouse-wheel events so scrolling panels never alters selection."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        def wheelEvent(self, event: Any) -> None:
            event.ignore()

    class MainBridge(QObject):
        bt_status = Signal(object)  # ServerStatus
        bt_auth_failed = Signal(str, str)
        bt_ui_message = Signal(dict)
        macro_status = Signal(object)  # MacroRunStatus
        record_count = Signal(int)
        record_stop_hotkey = Signal()
        macro_shortcut = Signal(str, object)
        voice_hide = Signal()
        update_checked = Signal(bool, object, str)  # silent, UpdateInfo|None, error
        update_progress = Signal(object, object)  # Python ints (bytes done, total)
        update_stage = Signal(str)  # downloading | verifying
        update_downloaded = Signal(object, str, bool)  # Path|None, error, cancelled
        backup_auto_done = Signal(str)  # filename
        highlight_bbox = Signal(int, int, int, int)  # physical (x, y, w, h)
        genesys_state = Signal(dict)
        genesys_set_enabled = Signal(bool)
        genesys_wrap_result = Signal(object)  # WrapUpResult
        log_line = Signal(str)
        copy_candidates = Signal(object)
        super_status = Signal(object, object)
        super_prompt = Signal(str, object)

    class SelectionHighlightOverlay(QWidget):
        """Brief, click-through, non-focus-stealing highlight around an auto-detected phone number."""

        def __init__(self) -> None:
            super().__init__(None)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

            box = QFrame(self)
            box.setStyleSheet(
                "QFrame { background-color: rgba(16, 185, 129, 44); "
                "border: 3px solid #10B981; border-radius: 8px; }"
            )
            lay = QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(box)

            self._hide_timer = QTimer(self)
            self._hide_timer.setSingleShot(True)
            self._hide_timer.setInterval(1000)
            self._hide_timer.timeout.connect(self.hide)

        def flash(self, px: int, py: int, pw: int, ph: int) -> None:
            if pw <= 0 or ph <= 0:
                return
            pad = 6
            target_screen = QGuiApplication.primaryScreen()
            cx = px + pw / 2.0
            cy = py + ph / 2.0
            for scr in QGuiApplication.screens():
                geo = scr.geometry()
                dpr = float(scr.devicePixelRatio() or 1.0)
                if geo.x() <= cx <= geo.x() + geo.width() * dpr and geo.y() <= cy <= geo.y() + geo.height() * dpr:
                    target_screen = scr
                    break
            if target_screen is not None:
                geo = target_screen.geometry()
                dpr = max(0.5, float(target_screen.devicePixelRatio() or 1.0))
                lx = int(round(geo.x() + (px - geo.x()) / dpr)) - pad
                ly = int(round(geo.y() + (py - geo.y()) / dpr)) - pad
                lw = max(24, int(round(pw / dpr))) + pad * 2
                lh = max(18, int(round(ph / dpr))) + pad * 2
            else:
                lx, ly, lw, lh = px - pad, py - pad, pw + pad * 2, ph + pad * 2
            self.setGeometry(lx, ly, lw, lh)
            self.show()
            self.raise_()
            self._hide_timer.start()

    class UpdateProgressDialog(QDialog):
        """Non-blocking, themed update progress dialog with working Cancel support."""

        def __init__(self, version: str, lang: str, on_cancel: Callable[[], None], parent=None) -> None:
            super().__init__(parent)
            self._version = version
            self._lang = lang
            self._on_cancel = on_cancel
            self._allow_close = False
            self._cancel_requested = False

            self.setWindowTitle(tr("section_updates", lang))
            self.setWindowModality(Qt.WindowModality.WindowModal)
            self.setMinimumWidth(420)
            self.setMaximumWidth(520)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(20, 18, 20, 16)
            lay.setSpacing(10)

            self.lbl_title = QLabel(tr("update_downloading", lang, version=version, percent=0))
            self.lbl_title.setObjectName("SectionTitle")
            self.lbl_title.setWordWrap(True)
            lay.addWidget(self.lbl_title)

            self.bar = QProgressBar()
            self.bar.setRange(0, 0)  # indeterminate until first byte/total
            self.bar.setTextVisible(False)
            lay.addWidget(self.bar)

            self.lbl_detail = QLabel(tr("update_connecting", lang))
            self.lbl_detail.setObjectName("Muted")
            self.lbl_detail.setWordWrap(True)
            lay.addWidget(self.lbl_detail)

            btn_row = QHBoxLayout()
            btn_row.addStretch(1)
            self.btn_cancel = QPushButton(tr("update_btn_cancel", lang))
            self.btn_cancel.clicked.connect(self._request_cancel)
            btn_row.addWidget(self.btn_cancel)
            lay.addLayout(btn_row)

        def set_progress(self, done: int, total: int) -> None:
            if self._cancel_requested:
                return
            done_mb = max(0, done) / (1024.0 * 1024.0)
            if total > 0:
                pct = max(0, min(100, int((done * 100) / total)))
                total_mb = total / (1024.0 * 1024.0)
                if self.bar.maximum() != 100:
                    self.bar.setRange(0, 100)
                self.bar.setValue(pct)
                self.lbl_title.setText(tr("update_downloading", self._lang, version=self._version, percent=pct))
                self.lbl_detail.setText(
                    tr("update_downloading_bytes", self._lang, done_mb=done_mb, total_mb=total_mb, percent=pct)
                )
            else:
                if self.bar.maximum() != 0:
                    self.bar.setRange(0, 0)
                self.lbl_detail.setText(tr("update_downloading_indeterminate", self._lang, done_mb=done_mb))

        def set_stage(self, stage: str) -> None:
            if stage == "verifying":
                self.bar.setRange(0, 0)
                self.lbl_title.setText(tr("update_verifying", self._lang))
                self.lbl_detail.setText("")
                self.btn_cancel.setEnabled(False)
            elif stage == "restarting":
                self.bar.setRange(0, 100)
                self.bar.setValue(100)
                self.lbl_title.setText(tr("update_restarting", self._lang))
                self.btn_cancel.setEnabled(False)

        def _request_cancel(self) -> None:
            if self._cancel_requested or not self.btn_cancel.isEnabled():
                return
            self._cancel_requested = True
            self.btn_cancel.setEnabled(False)
            self.lbl_detail.setText(tr("update_cancelling", self._lang))
            self._on_cancel()

        def finish_and_close(self) -> None:
            self._allow_close = True
            self.hide()
            self.deleteLater()

        def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
            if self._allow_close:
                super().closeEvent(event)
                return
            if self.btn_cancel.isEnabled():
                self._request_cancel()
            event.ignore()

    class StepRowWidget(QFrame):
        changed = Signal()
        move_up = Signal(object)
        move_down = Signal(object)
        duplicate_req = Signal(object)
        delete_req = Signal(object)
        pick_single_req = Signal(object)

        def __init__(self, step: MacroStep, index: int, lang: str, show_controls: bool, parent=None) -> None:
            super().__init__(parent)
            self.setObjectName("MacroCard")
            self.step = copy.deepcopy(step)
            self._lang = lang

            root = QVBoxLayout(self)
            root.setContentsMargins(12, 10, 12, 10)
            root.setSpacing(8)

            header = QHBoxLayout()
            self.lbl_title = QLabel(tr("step_title", lang, index=index + 1))
            self.lbl_title.setStyleSheet("font-weight: 700; color: #6366F1;")
            header.addWidget(self.lbl_title)
            header.addStretch(1)

            self.controls_widget = QWidget()
            ctrl_layout = QHBoxLayout(self.controls_widget)
            ctrl_layout.setContentsMargins(0, 0, 0, 0)
            ctrl_layout.setSpacing(4)
            self.btn_up = QPushButton("↑")
            self.btn_down = QPushButton("↓")
            self.btn_dup = QPushButton(tr("btn_duplicate", lang))
            self.btn_del = QPushButton(tr("btn_delete", lang))
            for b in (self.btn_up, self.btn_down, self.btn_dup):
                b.setObjectName("SmallBtn")
            self.btn_del.setObjectName("SmallDangerBtn")
            self.btn_up.clicked.connect(lambda: self.move_up.emit(self))
            self.btn_down.clicked.connect(lambda: self.move_down.emit(self))
            self.btn_dup.clicked.connect(lambda: self.duplicate_req.emit(self))
            self.btn_del.clicked.connect(lambda: self.delete_req.emit(self))
            ctrl_layout.addWidget(self.btn_up)
            ctrl_layout.addWidget(self.btn_down)
            ctrl_layout.addWidget(self.btn_dup)
            ctrl_layout.addWidget(self.btn_del)
            self.controls_widget.setVisible(show_controls)
            header.addWidget(self.controls_widget)
            root.addLayout(header)

            grid = QGridLayout()
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(6)

            grid.addWidget(QLabel(tr("label_action", lang)), 0, 0)
            self.cmb_action = _NoWheelComboBox()
            ui_actions = [
                "CLICK",
                "DOUBLE_CLICK",
                "RIGHT_CLICK",
                "DRAG",
                "WAIT",
                "COPY_SELECTION",
                "PASTE_CLIPBOARD",
                "PASTE_TEXT",
                "TYPE_TEXT",
                "HOTKEY",
                "SCROLL",
                "PAGE_TOP",
                "PAGE_BOTTOM",
            ]
            for act in ui_actions:
                self.cmb_action.addItem(tr(f"act_{act}", lang), act)
            initial_ui_act = (
                "PASTE_CLIPBOARD"
                if (self.step.type == "PASTE_TEXT" and not self.step.text)
                else self.step.type
            )
            if self.step.type == "HOTKEY" and not self.step.keys and self.step.x == 0 and self.step.y == 0:
                initial_ui_act = {"ctrl+home": "PAGE_TOP", "ctrl+end": "PAGE_BOTTOM"}.get(self.step.text.lower().replace(" ", ""), initial_ui_act)
            self._last_ui_action = initial_ui_act
            cur_idx = self.cmb_action.findData(initial_ui_act)
            self.cmb_action.setCurrentIndex(cur_idx if cur_idx >= 0 else 0)
            self.cmb_action.currentIndexChanged.connect(self._on_action_changed)
            grid.addWidget(self.cmb_action, 0, 1, 1, 4)

            # Coordinates row
            self.coords_row = QWidget()
            c_lay = QHBoxLayout(self.coords_row)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(6)
            c_lay.addWidget(QLabel(tr("label_x", lang)))
            self.spin_x = _NoWheelSpinBox()
            self.spin_x.setRange(-10000, 10000)
            self.spin_x.setValue(int(self.step.x))
            self.spin_x.valueChanged.connect(self._sync_model)
            c_lay.addWidget(self.spin_x)
            c_lay.addWidget(QLabel(tr("label_y", lang)))
            self.spin_y = _NoWheelSpinBox()
            self.spin_y.setRange(-10000, 10000)
            self.spin_y.setValue(int(self.step.y))
            self.spin_y.valueChanged.connect(self._sync_model)
            c_lay.addWidget(self.spin_y)
            self.btn_pick = QPushButton(tr("btn_pick_one", lang))
            self.btn_pick.setObjectName("AccentBtn")
            self.btn_pick.clicked.connect(lambda: self.pick_single_req.emit(self))
            c_lay.addWidget(self.btn_pick)
            c_lay.addStretch(1)
            grid.addWidget(self.coords_row, 1, 0, 1, 5)

            # Drag end-coordinates row
            self.drag_end_row = QWidget()
            de_lay = QHBoxLayout(self.drag_end_row)
            de_lay.setContentsMargins(0, 0, 0, 0)
            de_lay.setSpacing(6)
            de_lay.addWidget(QLabel(tr("label_end_x", lang)))
            self.spin_end_x = _NoWheelSpinBox()
            self.spin_end_x.setRange(-10000, 10000)
            self.spin_end_x.setValue(int(self.step.end_x))
            self.spin_end_x.valueChanged.connect(self._sync_model)
            de_lay.addWidget(self.spin_end_x)
            de_lay.addWidget(QLabel(tr("label_end_y", lang)))
            self.spin_end_y = _NoWheelSpinBox()
            self.spin_end_y.setRange(-10000, 10000)
            self.spin_end_y.setValue(int(self.step.end_y))
            self.spin_end_y.valueChanged.connect(self._sync_model)
            de_lay.addWidget(self.spin_end_y)
            de_lay.addStretch(1)
            grid.addWidget(self.drag_end_row, 2, 0, 1, 5)

            # Text / Hotkey row (QPlainTextEdit preserves exact multiline text; QLineEdit for hotkeys)
            self.text_row = QWidget()
            t_lay = QHBoxLayout(self.text_row)
            t_lay.setContentsMargins(0, 0, 0, 0)
            t_lay.setSpacing(6)
            self.lbl_text = QLabel(tr("label_text", lang))
            initial_text = self.step.text or ("+".join(self.step.keys) if self.step.keys else "")
            self.edit_hotkey = QLineEdit(initial_text if initial_ui_act == "HOTKEY" else "")
            self.edit_hotkey.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.edit_hotkey.textChanged.connect(self._sync_model)
            self.edit_plain = QPlainTextEdit()
            self.edit_plain.setPlainText(initial_text if initial_ui_act in ("TYPE_TEXT", "PASTE_TEXT") else "")
            self.edit_plain.setFixedHeight(64)
            self.edit_plain.setTabChangesFocus(False)
            self.edit_plain.textChanged.connect(self._sync_model)
            t_lay.addWidget(self.lbl_text, 0, Qt.AlignmentFlag.AlignTop)
            t_lay.addWidget(self.edit_hotkey, 1)
            t_lay.addWidget(self.edit_plain, 1)
            grid.addWidget(self.text_row, 3, 0, 1, 5)

            # Contextual action hint
            self.lbl_hint = QLabel("")
            self.lbl_hint.setObjectName("Muted")
            self.lbl_hint.setWordWrap(True)
            grid.addWidget(self.lbl_hint, 4, 0, 1, 5)

            # Scroll row
            self.scroll_row = QWidget()
            s_lay = QHBoxLayout(self.scroll_row)
            s_lay.setContentsMargins(0, 0, 0, 0)
            s_lay.setSpacing(6)
            s_lay.addWidget(QLabel(tr("label_scroll_dx", lang)))
            self.spin_dx = _NoWheelSpinBox()
            self.spin_dx.setRange(-5000, 5000)
            self.spin_dx.setValue(int(self.step.scroll_dx))
            self.spin_dx.valueChanged.connect(self._sync_model)
            s_lay.addWidget(self.spin_dx)
            s_lay.addWidget(QLabel(tr("label_scroll_dy", lang)))
            self.spin_dy = _NoWheelSpinBox()
            self.spin_dy.setRange(-5000, 5000)
            self.spin_dy.setValue(int(self.step.scroll_dy))
            self.spin_dy.valueChanged.connect(self._sync_model)
            s_lay.addWidget(self.spin_dy)
            s_lay.addStretch(1)
            grid.addWidget(self.scroll_row, 5, 0, 1, 5)

            # Delay (Minutes + Seconds)
            mins, secs = split_delay_ms(self.step.delay_ms)
            delay_row = QWidget()
            d_lay = QHBoxLayout(delay_row)
            d_lay.setContentsMargins(0, 0, 0, 0)
            d_lay.setSpacing(6)
            d_lbl = QLabel(tr("label_delay_before", lang))
            d_lbl.setObjectName("Secondary")
            d_lay.addWidget(d_lbl)
            self.spin_min = _NoWheelSpinBox()
            self.spin_min.setRange(0, 120)
            self.spin_min.setValue(mins)
            self.spin_min.setSuffix(f" {tr('label_delay_min', lang)}")
            self.spin_min.valueChanged.connect(self._sync_model)
            self.spin_sec = _NoWheelDoubleSpinBox()
            self.spin_sec.setRange(0.0, 59.9)
            self.spin_sec.setDecimals(1)
            self.spin_sec.setSingleStep(0.5)
            self.spin_sec.setValue(min(59.9, secs))
            self.spin_sec.setSuffix(f" {tr('label_delay_sec', lang)}")
            self.spin_sec.valueChanged.connect(self._sync_model)
            d_lay.addWidget(self.spin_min)
            d_lay.addWidget(self.spin_sec)
            d_lay.addStretch(1)
            grid.addWidget(delay_row, 6, 0, 1, 5)

            root.addLayout(grid)
            self._apply_field_visibility()

        def set_index_info(self, index: int, total: int, show_controls: bool) -> None:
            self.lbl_title.setText(tr("step_title", self._lang, index=index + 1))
            self.controls_widget.setVisible(show_controls)
            self.btn_up.setEnabled(index > 0)
            self.btn_down.setEnabled(index < total - 1)
            self.btn_del.setEnabled(total > 1)

        def set_coordinates(self, x: int, y: int) -> None:
            self.spin_x.setValue(int(x))
            self.spin_y.setValue(int(y))
            self._sync_model()

        def _on_action_changed(self) -> None:
            act = str(self.cmb_action.currentData() or "CLICK")
            if act != self._last_ui_action:
                # Clear stale text when moving between paste-clipboard, hotkey, and text modes
                # so a previously entered string can never override Paste Last Copied.
                if act in ("PASTE_CLIPBOARD", "COPY_SELECTION", "CLICK", "DOUBLE_CLICK", "RIGHT_CLICK", "DRAG", "WAIT", "SCROLL", "PAGE_TOP", "PAGE_BOTTOM"):
                    self.edit_plain.blockSignals(True)
                    self.edit_plain.setPlainText("")
                    self.edit_plain.blockSignals(False)
                    self.edit_hotkey.blockSignals(True)
                    self.edit_hotkey.setText("")
                    self.edit_hotkey.blockSignals(False)
                elif act == "HOTKEY" and self._last_ui_action in ("TYPE_TEXT", "PASTE_TEXT"):
                    self.edit_plain.blockSignals(True)
                    self.edit_plain.setPlainText("")
                    self.edit_plain.blockSignals(False)
                elif act in ("TYPE_TEXT", "PASTE_TEXT") and self._last_ui_action == "HOTKEY":
                    self.edit_hotkey.blockSignals(True)
                    self.edit_hotkey.setText("")
                    self.edit_hotkey.blockSignals(False)
                self._last_ui_action = act
            self._apply_field_visibility()
            self._sync_model()

        def _apply_field_visibility(self) -> None:
            act = str(self.cmb_action.currentData() or "CLICK")
            self.coords_row.setVisible(act not in ("WAIT", "PAGE_TOP", "PAGE_BOTTOM"))
            self.drag_end_row.setVisible(act == "DRAG")
            if act == "HOTKEY":
                self.lbl_text.setText(tr("label_hotkey", self._lang))
                self.edit_hotkey.setVisible(True)
                self.edit_plain.setVisible(False)
                self.text_row.setVisible(True)
            elif act == "TYPE_TEXT":
                self.lbl_text.setText(tr("label_text", self._lang))
                self.edit_plain.setPlaceholderText(tr("placeholder_type_text", self._lang))
                self.edit_hotkey.setVisible(False)
                self.edit_plain.setVisible(True)
                self.text_row.setVisible(True)
            elif act == "PASTE_TEXT":
                self.lbl_text.setText(tr("label_paste_text", self._lang))
                self.edit_plain.setPlaceholderText(tr("placeholder_paste_text", self._lang))
                self.edit_hotkey.setVisible(False)
                self.edit_plain.setVisible(True)
                self.text_row.setVisible(True)
            else:
                self.text_row.setVisible(False)
            hint_map = {
                "PASTE_CLIPBOARD": "hint_step_paste_clipboard",
                "PASTE_TEXT": "hint_step_paste_text",
                "TYPE_TEXT": "hint_step_type_text",
                "COPY_SELECTION": "hint_step_copy",
                "DRAG": "hint_step_drag",
            }
            hint_key = hint_map.get(act)
            if hint_key:
                self.lbl_hint.setText(tr(hint_key, self._lang))
                self.lbl_hint.setVisible(True)
            else:
                self.lbl_hint.setVisible(False)
            self.scroll_row.setVisible(act == "SCROLL")

        def _sync_model(self) -> None:
            act = str(self.cmb_action.currentData() or "CLICK")
            self.step.x = self.spin_x.value()
            self.step.y = self.spin_y.value()
            self.step.end_x = self.spin_end_x.value() if act == "DRAG" else 0
            self.step.end_y = self.spin_end_y.value() if act == "DRAG" else 0
            if act == "PASTE_CLIPBOARD":
                self.step.type = "PASTE_TEXT"
                self.step.text = ""
                self.step.keys = []
            elif act in ("PAGE_TOP", "PAGE_BOTTOM"):
                self.step.type = "HOTKEY"
                self.step.text = "ctrl+home" if act == "PAGE_TOP" else "ctrl+end"
                self.step.keys = []
                self.step.x = self.step.y = 0
            elif act == "HOTKEY":
                self.step.type = "HOTKEY"
                self.step.text = self.edit_hotkey.text()
                self.step.keys = []
            elif act in ("TYPE_TEXT", "PASTE_TEXT"):
                self.step.type = act
                self.step.text = self.edit_plain.toPlainText()
                self.step.keys = []
            else:
                self.step.type = act
                self.step.text = ""
                self.step.keys = []
            self.step.scroll_dx = self.spin_dx.value()
            self.step.scroll_dy = self.spin_dy.value()
            self.step.delay_ms = combine_delay_ms(self.spin_min.value(), self.spin_sec.value())
            self.changed.emit()

        def build_step(self) -> MacroStep:
            self._sync_model()
            return copy.deepcopy(self.step)

    class MacroEditorDialog(QDialog):
        def __init__(
            self,
            lang: str,
            macro: Optional[CustomMacro],
            on_pick_single: Callable[[Callable[[int, int], None]], None],
            on_pick_multi: Callable[[Callable[[List[MacroStep]], None]], None],
            on_record_live: Callable[[Callable[[List[MacroStep]], None]], None],
            on_test_run: Callable[[CustomMacro], None],
            parent=None,
            shortcut: str = "",
            shortcut_map: Optional[Dict[str, str]] = None,
        ) -> None:
            super().__init__(parent)
            self._lang = lang
            self._on_pick_single = on_pick_single
            self._on_pick_multi = on_pick_multi
            self._on_record_live = on_record_live
            self._on_test_run = on_test_run
            self._editing_id = macro.id if macro is not None else str(uuid.uuid4())
            self._shortcut_map = dict(shortcut_map or {})
            self._selected_color = macro.color_hex if macro is not None else MACRO_COLOR_PALETTE[0]
            self._mode = macro.mode if macro is not None else "macro"
            self._rows: List[StepRowWidget] = []
            self.result_macro: Optional[CustomMacro] = None
            self._closed = False
            self._picking_active = False

            self.setWindowTitle(tr("editor_title_edit" if macro is not None else "editor_title_new", lang))
            self.setWindowModality(Qt.WindowModality.NonModal)
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            self.resize(640, 680)
            self.setMinimumWidth(540)

            root = QVBoxLayout(self)
            root.setContentsMargins(18, 16, 18, 16)
            root.setSpacing(12)

            # Metadata card
            meta_card = QFrame()
            meta_card.setObjectName("Card")
            m_lay = QVBoxLayout(meta_card)
            m_lay.setContentsMargins(14, 12, 14, 12)
            m_lay.setSpacing(10)

            m_lay.addWidget(QLabel(tr("label_macro_name", lang)))
            self.edit_name = QLineEdit(macro.name if macro is not None else "")
            self.edit_name.setPlaceholderText(tr("placeholder_macro_name", lang))
            self.edit_name.setMaxLength(48)
            m_lay.addWidget(self.edit_name)

            m_lay.addWidget(QLabel(tr("shortcut_label", lang)))
            self.edit_macro_shortcut = QLineEdit(shortcut)
            self.edit_macro_shortcut.setMaxLength(24)
            self.edit_macro_shortcut.setPlaceholderText(tr("shortcut_placeholder", lang))
            m_lay.addWidget(self.edit_macro_shortcut)

            m_lay.addWidget(QLabel("قبل تشغيل الماكرو" if is_rtl(lang) else "Before running macro"))
            self.cmb_start_scroll = _NoWheelComboBox()
            for label, value in ((("بدون تمرير" if is_rtl(lang) else "Do not scroll"), "none"),
                                 (("أعلى الصفحة" if is_rtl(lang) else "Top of page"), "top"),
                                 (("أسفل الصفحة" if is_rtl(lang) else "Bottom of page"), "bottom")):
                self.cmb_start_scroll.addItem(label, value)
            self.cmb_start_scroll.setCurrentIndex(max(0, self.cmb_start_scroll.findData(macro.start_scroll if macro else "none")))
            self.cmb_start_scroll.setToolTip("Ctrl+Home / Ctrl+End; يعتمد على النافذة النشطة" if is_rtl(lang) else "Uses Ctrl+Home / Ctrl+End in the active window")
            m_lay.addWidget(self.cmb_start_scroll)

            self.chk_overlay = QCheckBox(tr("label_show_overlay", lang))
            self.chk_overlay.setChecked(macro.show_on_overlay if macro is not None else True)
            m_lay.addWidget(self.chk_overlay)

            color_row = QHBoxLayout()
            color_row.addWidget(QLabel(tr("label_color", lang)))
            self._swatch_buttons: List[tuple[str, QPushButton]] = []
            for hex_col in MACRO_COLOR_PALETTE:
                btn = QPushButton("")
                btn.setFixedSize(26, 26)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, c=hex_col: self._select_color(c))
                color_row.addWidget(btn)
                self._swatch_buttons.append((hex_col, btn))
            color_row.addStretch(1)
            m_lay.addLayout(color_row)
            self._refresh_swatches()

            mode_row = QHBoxLayout()
            mode_row.addWidget(QLabel(tr("label_mode", lang)))
            self.btn_mode_single = QPushButton(tr("mode_single", lang))
            self.btn_mode_multi = QPushButton(tr("mode_multi", lang))
            self.btn_mode_single.setCheckable(True)
            self.btn_mode_multi.setCheckable(True)
            self.btn_mode_single.clicked.connect(lambda: self._set_mode("single"))
            self.btn_mode_multi.clicked.connect(lambda: self._set_mode("macro"))
            mode_row.addWidget(self.btn_mode_single)
            mode_row.addWidget(self.btn_mode_multi)
            mode_row.addStretch(1)
            m_lay.addLayout(mode_row)
            root.addWidget(meta_card)

            # Steps header
            steps_hdr = QHBoxLayout()
            lbl_steps = QLabel(tr("label_steps", lang))
            lbl_steps.setObjectName("SectionTitle")
            steps_hdr.addWidget(lbl_steps)
            self.lbl_total_delay = QLabel("")
            self.lbl_total_delay.setObjectName("Muted")
            steps_hdr.addWidget(self.lbl_total_delay)
            steps_hdr.addStretch(1)

            self.btn_pick_add = QPushButton(tr("btn_pick_add", lang))
            self.btn_pick_add.setObjectName("AccentBtn")
            self.btn_pick_add.clicked.connect(self._pick_multi_points)
            steps_hdr.addWidget(self.btn_pick_add)

            self.btn_record_add = QPushButton(tr("btn_record_add", lang))
            self.btn_record_add.setObjectName("AccentBtn")
            self.btn_record_add.clicked.connect(self._record_live_steps)
            steps_hdr.addWidget(self.btn_record_add)

            self.btn_add_step = QPushButton(f"+ {tr('btn_add_step', lang)}")
            self.btn_add_step.setObjectName("PrimaryBtn")
            self.btn_add_step.clicked.connect(lambda: self._append_step(MacroStep(type="CLICK", delay_ms=1000)))
            steps_hdr.addWidget(self.btn_add_step)
            root.addLayout(steps_hdr)
            step_hint = QLabel("أضف خطوة واختر أعلى أو أسفل الصفحة، ثم استخدم ↑ و ↓ لترتيبها بين النقرات. يعتمد الانتقال على النافذة النشطة." if is_rtl(lang) else "Add a Top or Bottom of page step, then use ↑ and ↓ to place it between clicks. Navigation uses the active window.")
            step_hint.setObjectName("Muted")
            step_hint.setWordWrap(True)
            root.addWidget(step_hint)

            # Scrollable steps area
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            self._steps_container = QWidget()
            self._steps_layout = QVBoxLayout(self._steps_container)
            self._steps_layout.setContentsMargins(0, 0, 4, 0)
            self._steps_layout.setSpacing(8)
            self._steps_layout.addStretch(1)
            scroll.setWidget(self._steps_container)
            root.addWidget(scroll, 1)

            # Footer buttons
            footer = QHBoxLayout()
            btn_test = QPushButton(tr("btn_test", lang))
            btn_test.clicked.connect(self._test_macro)
            footer.addWidget(btn_test)
            footer.addStretch(1)
            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.clicked.connect(self.reject)
            btn_save = QPushButton(tr("btn_save", lang))
            btn_save.setObjectName("PrimaryBtn")
            btn_save.setMinimumWidth(120)
            btn_save.clicked.connect(self._save_macro)
            footer.addWidget(btn_cancel)
            footer.addWidget(btn_save)
            root.addLayout(footer)

            for child_btn in self.findChildren(QPushButton):
                child_btn.setAutoDefault(False)
                child_btn.setDefault(False)

            initial_steps = copy.deepcopy(macro.steps) if (macro and macro.steps) else [MacroStep()]
            for step in initial_steps:
                self._append_step(step)
            self._set_mode("macro" if (self._mode == "macro" or len(initial_steps) > 1) else "single")

        def _select_color(self, hex_col: str) -> None:
            self._selected_color = hex_col
            self._refresh_swatches()

        def _refresh_swatches(self) -> None:
            for hex_col, btn in self._swatch_buttons:
                selected = hex_col.upper() == self._selected_color.upper()
                ring = "3px solid #F8FAFC" if selected else "1px solid rgba(148,163,184,0.4)"
                btn.setStyleSheet(
                    f"background-color: {hex_col}; border-radius: 13px; border: {ring}; padding: 0;"
                )

        def _set_mode(self, mode: str) -> None:
            self._mode = "macro" if mode == "macro" else "single"
            self.btn_mode_single.setChecked(self._mode == "single")
            self.btn_mode_multi.setChecked(self._mode == "macro")
            self.btn_add_step.setVisible(self._mode == "macro")
            self.btn_pick_add.setVisible(self._mode == "macro")
            self.btn_record_add.setVisible(self._mode == "macro")
            if self._mode == "single" and len(self._rows) > 1:
                for row in self._rows[1:]:
                    self._steps_layout.removeWidget(row)
                    row.deleteLater()
                self._rows = self._rows[:1]
            self._reindex_rows()

        def _append_step(self, step: MacroStep) -> None:
            row = StepRowWidget(step, len(self._rows), self._lang, self._mode == "macro")
            row.changed.connect(self._update_total_delay)
            row.move_up.connect(self._move_row_up)
            row.move_down.connect(self._move_row_down)
            row.duplicate_req.connect(self._duplicate_row)
            row.delete_req.connect(self._delete_row)
            row.pick_single_req.connect(self._pick_for_row)
            for child_btn in row.findChildren(QPushButton):
                child_btn.setAutoDefault(False)
                child_btn.setDefault(False)
            self._steps_layout.insertWidget(len(self._rows), row)
            self._rows.append(row)
            self._reindex_rows()

        def _reindex_rows(self) -> None:
            total = len(self._rows)
            show_ctrl = self._mode == "macro"
            for idx, row in enumerate(self._rows):
                row.set_index_info(idx, total, show_ctrl)
            self._update_total_delay()

        def _update_total_delay(self) -> None:
            total_ms = sum(max(0, row.step.delay_ms) for row in self._rows)
            self.lbl_total_delay.setText(tr("total_delay", self._lang, delay=format_duration(total_ms, self._lang)))

        def _move_row_up(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            if idx <= 0:
                return
            self._rows.pop(idx)
            self._rows.insert(idx - 1, row)
            self._steps_layout.removeWidget(row)
            self._steps_layout.insertWidget(idx - 1, row)
            self._reindex_rows()

        def _move_row_down(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            if idx >= len(self._rows) - 1:
                return
            self._rows.pop(idx)
            self._rows.insert(idx + 1, row)
            self._steps_layout.removeWidget(row)
            self._steps_layout.insertWidget(idx + 1, row)
            self._reindex_rows()

        def _duplicate_row(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            cloned = row.build_step()
            cloned.id = str(uuid.uuid4())
            new_row = StepRowWidget(cloned, idx + 1, self._lang, self._mode == "macro")
            new_row.changed.connect(self._update_total_delay)
            new_row.move_up.connect(self._move_row_up)
            new_row.move_down.connect(self._move_row_down)
            new_row.duplicate_req.connect(self._duplicate_row)
            new_row.delete_req.connect(self._delete_row)
            new_row.pick_single_req.connect(self._pick_for_row)
            for child_btn in new_row.findChildren(QPushButton):
                child_btn.setAutoDefault(False)
                child_btn.setDefault(False)
            self._rows.insert(idx + 1, new_row)
            self._steps_layout.insertWidget(idx + 1, new_row)
            self._reindex_rows()

        def _delete_row(self, row: StepRowWidget) -> None:
            if len(self._rows) <= 1:
                return
            self._rows.remove(row)
            self._steps_layout.removeWidget(row)
            row.deleteLater()
            self._reindex_rows()

        def closeEvent(self, event: QCloseEvent) -> None:
            self._closed = True
            super().closeEvent(event)

        def reject(self) -> None:
            self._closed = True
            super().reject()

        def accept(self) -> None:
            self._closed = True
            super().accept()

        def _restore_after_capture(self) -> None:
            self._picking_active = False
            if self._closed:
                return
            try:
                self.showNormal()
                self.raise_()
                self.activateWindow()
            except RuntimeError:
                pass

        def _pick_for_row(self, row: StepRowWidget) -> None:
            if self._closed or self._picking_active:
                return
            self._picking_active = True
            self.hide()

            def _done(x: Optional[int], y: Optional[int]) -> None:
                if not self._closed and x is not None and y is not None:
                    try:
                        if row in self._rows:
                            row.set_coordinates(int(x), int(y))
                    except RuntimeError:
                        pass
                self._restore_after_capture()

            try:
                self._on_pick_single(_done)
            except Exception as exc:
                _record_handled_exception("editor_pick_single", exc)
                self._restore_after_capture()

        def _append_captured_steps(self, captured: List[MacroStep]) -> None:
            if not captured:
                return
            if (
                len(self._rows) == 1
                and self._rows[0].step.x == 0
                and self._rows[0].step.y == 0
                and self._rows[0].step.delay_ms == 0
                and self._rows[0].step.type == "CLICK"
                and not self._rows[0].step.text
            ):
                old = self._rows.pop()
                self._steps_layout.removeWidget(old)
                old.deleteLater()
            self._set_mode("macro")
            for st in captured:
                self._append_step(st)

        def _pick_multi_points(self) -> None:
            if self._closed or self._picking_active:
                return
            self._picking_active = True
            self.hide()

            def _done(picked: List[MacroStep]) -> None:
                if not self._closed:
                    try:
                        self._append_captured_steps(picked)
                    except RuntimeError:
                        pass
                self._restore_after_capture()

            try:
                self._on_pick_multi(_done)
            except Exception as exc:
                _record_handled_exception("editor_pick_multi", exc)
                self._restore_after_capture()

        def _record_live_steps(self) -> None:
            if self._closed or self._picking_active:
                return
            self._picking_active = True
            self.hide()

            def _done(recorded: List[MacroStep]) -> None:
                if not self._closed:
                    try:
                        self._append_captured_steps(recorded)
                    except RuntimeError:
                        pass
                self._restore_after_capture()

            try:
                self._on_record_live(_done)
            except Exception as exc:
                _record_handled_exception("editor_record_live", exc)
                self._restore_after_capture()

        def _build_draft(self, require_name: bool) -> Optional[CustomMacro]:
            name = self.edit_name.text().strip()
            if require_name and not name:
                QMessageBox.warning(self, tr("app_title", self._lang), tr("err_name_required", self._lang))
                self.edit_name.setFocus()
                return None
            built_steps = [r.build_step() for r in self._rows]
            if not built_steps:
                QMessageBox.warning(self, tr("app_title", self._lang), tr("err_steps_required", self._lang))
                return None
            return CustomMacro(
                id=self._editing_id,
                name=name or "Test Macro",
                color_hex=self._selected_color,
                show_on_overlay=self.chk_overlay.isChecked(),
                start_scroll=str(self.cmb_start_scroll.currentData() or "none"),
                mode="macro" if (self._mode == "macro" or len(built_steps) > 1) else "single",
                steps=built_steps,
            )

        def _test_macro(self) -> None:
            draft = self._build_draft(require_name=False)
            if draft is not None:
                self._on_test_run(draft)

        def _save_macro(self) -> None:
            shortcut = self.edit_macro_shortcut.text().strip()
            if shortcut and (not normalize_shortcut(shortcut) or shortcut_conflict(self._shortcut_map, self._editing_id, shortcut)):
                QMessageBox.warning(self, tr("app_title", self._lang), tr("shortcut_conflict", self._lang))
                return
            draft = self._build_draft(require_name=True)
            if draft is not None:
                self.result_macro = draft
                self.accept()

    def _open_windows_bt_settings() -> None:
        if sys.platform != "win32":
            return
        try:
            os.startfile("ms-settings:bluetooth")  # type: ignore[attr-defined]
        except Exception:
            pass

    class QrPairingDialog(QDialog):
        """Modern high-contrast QR pairing modal that updates live with PIN and BT status."""

        def __init__(
            self,
            lang_provider: Callable[[], str],
            pin_provider: Callable[[], str],
            on_copy_pin: Callable[[], None],
            on_regen_pin: Callable[[], None],
            on_adapter_changed: Callable[[str], None],
            initial_mac: str = "",
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._lang_provider = lang_provider
            self._pin_provider = pin_provider
            self._on_copy_pin = on_copy_pin
            self._on_regen_pin = on_regen_pin
            self._on_adapter_changed = on_adapter_changed
            self._selected_mac = initial_mac
            self._radios: List[Dict[str, str]] = []
            self._auto_close_timer: Optional[QTimer] = None
            self.setModal(False)
            self.setFixedWidth(416)
            hand = Qt.CursorShape.PointingHandCursor

            root = QVBoxLayout(self)
            root.setContentsMargins(22, 20, 22, 18)
            root.setSpacing(12)

            # Accent top strip + header
            accent_bar = QFrame()
            accent_bar.setFixedHeight(4)
            accent_bar.setStyleSheet(
                "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #06B6D4); "
                "border-radius: 2px; border: none;"
            )
            root.addWidget(accent_bar)

            self.lbl_title = QLabel()
            self.lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_title.setStyleSheet("font-size: 18px; font-weight: 800;")
            self.lbl_sub = QLabel()
            self.lbl_sub.setObjectName("Muted")
            self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_sub.setWordWrap(True)
            root.addWidget(self.lbl_title)
            root.addWidget(self.lbl_sub)

            # Centered elevated white QR frame (high contrast in both Dark & Light themes)
            qr_wrap = QHBoxLayout()
            qr_wrap.addStretch(1)
            self.lbl_qr = QLabel()
            self.lbl_qr.setFixedSize(244, 244)
            self.lbl_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_qr.setWordWrap(True)
            qr_wrap.addWidget(self.lbl_qr)
            qr_wrap.addStretch(1)
            root.addLayout(qr_wrap)

            # Adapter selector (shown only when >1 local Bluetooth adapter exists)
            self.adapter_row = QWidget()
            ar_lay = QHBoxLayout(self.adapter_row)
            ar_lay.setContentsMargins(0, 0, 0, 0)
            ar_lay.setSpacing(8)
            self.lbl_adapter = QLabel()
            self.lbl_adapter.setObjectName("Muted")
            self.cmb_adapter = _NoWheelComboBox()
            self.cmb_adapter.setFixedHeight(32)
            self.cmb_adapter.currentIndexChanged.connect(self._handle_adapter_pick)
            ar_lay.addWidget(self.lbl_adapter)
            ar_lay.addWidget(self.cmb_adapter, 1)
            self.adapter_row.setVisible(False)
            root.addWidget(self.adapter_row)

            # PC Name + Bluetooth MAC badge
            self.lbl_device_meta = QLabel()
            self.lbl_device_meta.setObjectName("PillBadge")
            self.lbl_device_meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_device_meta.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            meta_row = QHBoxLayout()
            meta_row.addStretch(1)
            meta_row.addWidget(self.lbl_device_meta)
            meta_row.addStretch(1)
            root.addLayout(meta_row)

            # Live PIN pill with Copy & New PIN
            pin_pill = QFrame()
            pin_pill.setObjectName("QrPinPill")
            pp_lay = QVBoxLayout(pin_pill)
            pp_lay.setContentsMargins(14, 10, 14, 10)
            pp_lay.setSpacing(4)
            self.lbl_pin_hdr = QLabel()
            self.lbl_pin_hdr.setObjectName("Muted")
            self.lbl_pin_hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_hdr.setStyleSheet("font-size: 10px; font-weight: 700; letter-spacing: 0.8px;")
            pin_val_row = QHBoxLayout()
            pin_val_row.setSpacing(8)
            self.lbl_pin_val = QLabel()
            self.lbl_pin_val.setObjectName("QrPinDigits")
            self.lbl_pin_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_val.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.btn_copy = QPushButton()
            self.btn_copy.setObjectName("SmallBtn")
            self.btn_copy.setFixedHeight(30)
            self.btn_copy.setCursor(hand)
            self.btn_copy.clicked.connect(self._on_copy_pin)
            self.btn_regen = QPushButton()
            self.btn_regen.setObjectName("SmallBtn")
            self.btn_regen.setFixedHeight(30)
            self.btn_regen.setCursor(hand)
            self.btn_regen.clicked.connect(self._on_regen_pin)
            pin_val_row.addWidget(self.lbl_pin_val, 1)
            pin_val_row.addWidget(self.btn_copy)
            pin_val_row.addWidget(self.btn_regen)
            pp_lay.addWidget(self.lbl_pin_hdr)
            pp_lay.addLayout(pin_val_row)
            self.lbl_pin_ttl = QLabel()
            self.lbl_pin_ttl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_ttl.setStyleSheet("font-size: 11px; font-weight: 700; color: #818CF8;")
            self.pb_pin_ttl = QProgressBar()
            self.pb_pin_ttl.setTextVisible(False)
            self.pb_pin_ttl.setFixedHeight(4)
            self.pb_pin_ttl.setRange(0, 60)
            self.pb_pin_ttl.setValue(60)
            pp_lay.addWidget(self.lbl_pin_ttl)
            pp_lay.addWidget(self.pb_pin_ttl)
            root.addWidget(pin_pill)

            # Compact 3-step guide
            step_box = QFrame()
            step_box.setObjectName("QrStepBox")
            sb_lay = QVBoxLayout(step_box)
            sb_lay.setContentsMargins(12, 8, 12, 8)
            sb_lay.setSpacing(3)
            self.lbl_step1 = QLabel()
            self.lbl_step2 = QLabel()
            self.lbl_step3 = QLabel()
            for lbl in (self.lbl_step1, self.lbl_step2, self.lbl_step3):
                lbl.setObjectName("Secondary")
                lbl.setStyleSheet("font-size: 11.5px;")
                lbl.setWordWrap(True)
                sb_lay.addWidget(lbl)
            root.addWidget(step_box)

            # Live connection status pill
            self.status_pill = QFrame()
            self.status_pill.setObjectName("StatusPill")
            sp_lay = QHBoxLayout(self.status_pill)
            sp_lay.setContentsMargins(12, 7, 12, 7)
            sp_lay.setSpacing(8)
            sp_lay.addStretch(1)
            self.lbl_sp_dot = QLabel("●")
            self.lbl_sp_dot.setStyleSheet("color: #38BDF8; font-size: 12px;")
            self.lbl_sp_text = QLabel()
            self.lbl_sp_text.setStyleSheet("font-size: 12px; font-weight: 700;")
            sp_lay.addWidget(self.lbl_sp_dot)
            sp_lay.addWidget(self.lbl_sp_text)
            sp_lay.addStretch(1)
            root.addWidget(self.status_pill)

            # Bottom actions
            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            self.btn_bt_settings = QPushButton()
            self.btn_bt_settings.setObjectName("SmallBtn")
            self.btn_bt_settings.setFixedHeight(32)
            self.btn_bt_settings.setCursor(hand)
            self.btn_bt_settings.clicked.connect(_open_windows_bt_settings)
            self.btn_bt_settings.setVisible(sys.platform == "win32")
            self.btn_refresh = QPushButton()
            self.btn_refresh.setObjectName("SmallBtn")
            self.btn_refresh.setFixedHeight(32)
            self.btn_refresh.setCursor(hand)
            self.btn_refresh.clicked.connect(lambda: self.refresh(scan_radios=True))
            self.btn_close = QPushButton()
            self.btn_close.setObjectName("PrimaryBtn")
            self.btn_close.setFixedHeight(32)
            self.btn_close.setCursor(hand)
            self.btn_close.clicked.connect(self.close)
            btn_row.addWidget(self.btn_bt_settings)
            btn_row.addWidget(self.btn_refresh)
            btn_row.addStretch(1)
            btn_row.addWidget(self.btn_close)
            root.addLayout(btn_row)

            self.refresh(scan_radios=True)

        def _handle_adapter_pick(self) -> None:
            mac = str(self.cmb_adapter.currentData() or "").strip()
            if mac:
                self._selected_mac = mac
                self._on_adapter_changed(mac)
                self.refresh(scan_radios=False)

        def set_rotation_status(self, seconds_left: int, total_s: int, enabled: bool, connected: bool) -> None:
            lang = self._lang_provider()
            total = max(1, int(total_s))
            rem = max(0, min(total, int(seconds_left)))
            self.pb_pin_ttl.setRange(0, total)
            if connected:
                self.lbl_pin_ttl.setText(tr("pin_refresh_paused_connected", lang))
                self.lbl_pin_ttl.setStyleSheet("font-size: 11px; font-weight: 700; color: #10B981;")
                self.pb_pin_ttl.setValue(total)
                self.pb_pin_ttl.setStyleSheet(
                    "QProgressBar { background: rgba(16,185,129,0.18); border: none; border-radius: 2px; }"
                    "QProgressBar::chunk { background: #10B981; border-radius: 2px; }"
                )
            elif not enabled:
                self.lbl_pin_ttl.setText(tr("pin_refresh_paused_manual", lang))
                self.lbl_pin_ttl.setStyleSheet("font-size: 11px; font-weight: 600; color: #94A3B8;")
                self.pb_pin_ttl.setValue(0)
                self.pb_pin_ttl.setStyleSheet(
                    "QProgressBar { background: rgba(148,163,184,0.18); border: none; border-radius: 2px; }"
                    "QProgressBar::chunk { background: #64748B; border-radius: 2px; }"
                )
            else:
                self.lbl_pin_ttl.setText(tr("qr_dlg_refresh_in", lang, sec=rem))
                accent = "#F59E0B" if rem <= 10 else "#6366F1"
                text_col = "#F59E0B" if rem <= 10 else "#818CF8"
                self.lbl_pin_ttl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {text_col};")
                self.pb_pin_ttl.setValue(rem)
                self.pb_pin_ttl.setStyleSheet(
                    "QProgressBar { background: rgba(129,140,248,0.18); border: none; border-radius: 2px; }"
                    f"QProgressBar::chunk {{ background: {accent}; border-radius: 2px; }}"
                )

        def set_connection_status(self, status: ServerStatus) -> None:
            lang = self._lang_provider()
            if self._auto_close_timer is not None:
                self._auto_close_timer.stop()
                self._auto_close_timer = None
            if status.state == "connected":
                self.lbl_sp_dot.setStyleSheet("color: #22C55E; font-size: 13px;")
                self.lbl_sp_text.setText(tr("qr_dlg_connected", lang, device=status.device_name or "Phone"))
                self.status_pill.setStyleSheet(
                    "QFrame#StatusPill { background-color: rgba(34, 197, 94, 0.16); "
                    "border: 1.5px solid #22C55E; border-radius: 10px; }"
                )
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(self.close)
                timer.start(1400)
                self._auto_close_timer = timer
            else:
                self.lbl_sp_dot.setStyleSheet("color: #38BDF8; font-size: 12px;")
                self.lbl_sp_text.setText(tr("qr_dlg_waiting", lang))
                self.status_pill.setStyleSheet("")

        def refresh(self, scan_radios: bool = False, status: Optional[ServerStatus] = None) -> None:
            lang = self._lang_provider()
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_rtl(lang) else Qt.LayoutDirection.LeftToRight)
            self.setWindowTitle(tr("qr_dlg_title", lang))
            self.lbl_title.setText(tr("qr_dlg_title", lang))
            self.lbl_sub.setText(tr("qr_dlg_sub", lang))
            self.lbl_adapter.setText(tr("qr_dlg_adapter", lang))
            self.lbl_pin_hdr.setText(tr("qr_dlg_pin_label", lang))
            self.btn_copy.setText(tr("btn_copy", lang))
            self.btn_regen.setText(tr("btn_regenerate", lang))
            self.lbl_step1.setText(tr("qr_dlg_step1", lang))
            self.lbl_step2.setText(tr("qr_dlg_step2", lang))
            self.lbl_step3.setText(tr("qr_dlg_step3", lang))
            self.btn_bt_settings.setText(tr("qr_dlg_bt_settings", lang))
            self.btn_refresh.setText(tr("btn_refresh", lang))
            self.btn_close.setText(tr("btn_close", lang))

            pin = self._pin_provider()
            self.lbl_pin_val.setText(format_pin_spaced(pin))

            if scan_radios or not self._radios:
                self._radios = list_local_bluetooth_radios()

            chosen: Optional[Dict[str, str]] = None
            if self._radios:
                chosen = next((r for r in self._radios if r["mac"] == self._selected_mac), self._radios[0])
                self._selected_mac = chosen["mac"]
                self.adapter_row.setVisible(len(self._radios) > 1)
                if len(self._radios) > 1:
                    self.cmb_adapter.blockSignals(True)
                    self.cmb_adapter.clear()
                    for r in self._radios:
                        self.cmb_adapter.addItem(f"{r['name']} ({r['mac']})", r["mac"])
                    idx = self.cmb_adapter.findData(chosen["mac"])
                    if idx >= 0:
                        self.cmb_adapter.setCurrentIndex(idx)
                    self.cmb_adapter.blockSignals(False)
            else:
                self.adapter_row.setVisible(False)

            if chosen is not None:
                try:
                    payload = build_pairing_payload(chosen["mac"], pin, chosen["name"])
                    matrix = generate_qr_matrix(payload, error="h")
                    pix = build_qt_qr_pixmap(matrix, size_px=244, quiet_modules=3, show_badge=True, corner_radius=18.0)
                    self.lbl_qr.setStyleSheet("background: transparent; border: none;")
                    self.lbl_qr.setPixmap(pix)
                    self.lbl_device_meta.setText(f"{chosen['name']}  ·  {chosen['mac']}")
                    self.lbl_device_meta.setVisible(True)
                except Exception as exc:
                    self.lbl_qr.setPixmap(QPixmap())
                    self.lbl_qr.setStyleSheet(
                        "background-color: #FFFFFF; color: #334155; border: 1.5px dashed #94A3B8; "
                        "border-radius: 16px; padding: 18px; font-size: 12px;"
                    )
                    self.lbl_qr.setText(str(exc))
                    self.lbl_device_meta.setVisible(False)
            else:
                self.lbl_qr.setPixmap(QPixmap())
                self.lbl_qr.setStyleSheet(
                    "background-color: #FFFFFF; color: #475569; border: 1.5px dashed #94A3B8; "
                    "border-radius: 16px; padding: 22px; font-size: 12.5px; font-weight: 600;"
                )
                self.lbl_qr.setText(tr("qr_dlg_unavailable", lang))
                self.lbl_device_meta.setVisible(False)

            if status is not None:
                self.set_connection_status(status)

    class MainWindow(QMainWindow):
        def __init__(self, app: QApplication) -> None:
            super().__init__()
            self._app = app
            self._storage = MacroStorage()
            self._voice_service = None
            self._voice_dialog = None
            self._voice_shortcut_map = {}
            self._last_voice_status = None
            self._backup_mgr = BackupManager(self._storage, app_version=APP_VERSION)
            self._config: DesktopConfig = self._storage.load_config()
            if enable_saved_shortcuts_if_unconfigured(self._config):
                self._storage.save_config(self._config)
            self._macros: List[CustomMacro] = self._storage.load_macros()
            self._super_storage = SuperStorage(self._storage.data_dir / "super_buttons.json")
            self._super_load_error = ""
            try:
                self._supers = self._super_storage.load()
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                self._supers = []
                self._super_load_error = str(exc)
            self._super_controller = None
            self._super_phone_origin = False
            self._bridge = MainBridge()
            self._force_quit = False
            self._is_quitting = False
            self._notified_tray = False
            self._last_bt_status = ServerStatus(state="stopped")
            self._qr_dialog: Optional[QrPairingDialog] = None
            self._selected_radio_mac: str = ""

            self._picker_overlay: Optional[ManualPointPickerOverlay] = None
            self._rec_toolbar: Optional[LiveRecordingToolbar] = None
            self._rec_runner: Optional[GlobalInputRecorder] = None
            self._remote_pick_req: Optional[tuple[Optional[str], int]] = None
            self._remote_rec_req: Optional[tuple[Optional[str], str]] = None
            self._local_rec_callback: Optional[Callable[[List[MacroStep]], None]] = None
            self._progress_dialog: Optional[UpdateProgressDialog] = None
            self._editor_dialog: Optional[MacroEditorDialog] = None
            self._tray_menu: Optional[QMenu] = None
            self._copy_lock = threading.Lock()
            self._copy_in_flight = False
            self._last_external_hwnd = 0
            self._last_external_pid = 0
            self._last_pin_style_key: Optional[tuple] = None
            self._last_genesys_toggle_key: Optional[bool] = None
            self._last_genesys_badge_key: Optional[str] = None
            self._is_checking_updates = False
            self._is_downloading_update = False
            self._backup_in_progress = threading.Event()
            self._available_update: Optional[UpdateInfo] = None
            self._pending_update_info: Optional[UpdateInfo] = None
            self._update_cancel_event: Optional[threading.Event] = None
            self._hud_ctrl = MacroHudController(factory=MacroRunHud, enabled=self._config.show_macro_hud)
            self._selection_highlight = SelectionHighlightOverlay()

            self._automator = ScreenAutomator(
                country_code=self._config.country_code,
                normalize_phone=self._config.normalize_phone,
                screen_scanner=scan_screen_for_phones,
            )

            self._pin_rotator = PinRotationState(
                initial_pin=self._config.pin,
                interval_s=60.0,
                grace_s=20.0,
                enabled=self._config.auto_rotate_pin,
                pin_generator=lambda: generate_pin(4),
            )
            if self._config.auto_rotate_pin:
                # Fresh PIN & QR on each launch (in memory only to avoid config/backup churn).
                self._config.pin = self._pin_rotator.rotate_now(keep_grace=False)

            self._bt_server = BluetoothServer(
                pin_provider=self._pin_rotator.current_pin,
                grace_pin_provider=self._pin_rotator.grace_pin,
                on_message=self._handle_bt_message_thread,
                on_status=lambda st: self._bridge.bt_status.emit(st),
                on_auth_failed=lambda code, reason: self._bridge.bt_auth_failed.emit(code, reason),
                desktop_info_provider=self._desktop_info,
                mode=self._config.bluetooth_mode,
                com_port=self._config.com_port,
            )

            icon_file = resource_path("assets/icon.png")
            if not icon_file.exists():
                icon_file = resource_path("assets/icon.ico")
            self._app_icon = QIcon(str(icon_file)) if icon_file.exists() else QIcon()
            self.setWindowIcon(self._app_icon)
            self._app.setWindowIcon(self._app_icon)

            self._text_expanding = threading.Event()
            self._text_cancel = threading.Event()
            self._shortcut_listener = GlobalMacroShortcuts(self._shortcut_snapshot, self._bridge.macro_shortcut.emit,
                                                           self._expand_text_shortcut)
            self._voice_shortcut_listener = GlobalMacroShortcuts(self._voice_shortcut_snapshot, self._run_voice_shortcut)
            self._connect_signals()
            self._build_ui()
            self._setup_tray()
            self._apply_theme_and_locale()
            self._refresh_com_ports()
            self._refresh_qr_preview(scan_radios=True)
            self._render_macros()
            self._append_log(tr("log_ready", self._lang))

            self._bt_server.start()
            self._voice_status_timer = QTimer(self)
            self._voice_status_timer.setInterval(500)
            self._voice_status_timer.timeout.connect(self._push_voice_state)
            self._voice_status_timer.start()
            self._configure_shortcut_listener()
            self._refresh_voice_shortcuts()

            self._genesys_cfg = GenesysConfig.from_dict(self._config.genesys)
            self._genesys_watcher = GenesysWatcherService(
                self._genesys_cfg,
                self._automator,
                on_state_changed=lambda snap: self._bridge.genesys_state.emit(snap),
                on_log=lambda msg: self._bridge.log_line.emit(msg),
                on_wrap_result=lambda res: self._bridge.genesys_wrap_result.emit(res),
            )
            self._sync_genesys_widgets_from_cfg()
            self._genesys_watcher.start()

            # Defer post-startup update & smart-backup hooks so the main window paints cleanly first.
            QTimer.singleShot(500, self._check_previous_update_result)
            if self._config.check_updates_on_start:
                QTimer.singleShot(1400, lambda: self._start_update_check(silent=True))
            QTimer.singleShot(2800, self._trigger_auto_backup_check)
            self._backup_timer = QTimer(self)
            self._backup_timer.setInterval(6 * 60 * 60 * 1000)  # Check every 6 hours
            self._backup_timer.timeout.connect(self._trigger_auto_backup_check)
            self._backup_timer.start()

            self._foreground_timer = QTimer(self)
            self._foreground_timer.setInterval(250)
            self._foreground_timer.timeout.connect(self._remember_external_window)
            self._foreground_timer.start()
            self._remember_external_window()

            self._pin_timer = QTimer(self)
            self._pin_timer.setInterval(1000)
            self._pin_timer.timeout.connect(self._on_pin_rotation_tick)
            self._pin_timer.start()
            self._render_pin_rotation_status()

            # Pre-warm WinRT OCR and UI Automation in background so first Copy is instant.
            QTimer.singleShot(900, warmup_scanner_async)

        @property
        def _lang(self) -> str:
            return self._config.language

        def _desktop_info(self) -> Dict[str, Any]:
            w, h = self._automator.get_screen_size()
            g_cfg = getattr(self, "_genesys_cfg", GenesysConfig.from_dict(self._config.genesys))
            g_state = self._genesys_watcher.state_name if hasattr(self, "_genesys_watcher") else STATE_DISABLED
            return {
                "deviceId": self._config.device_id,
                "desktopName": socket.gethostname(),
                "version": APP_VERSION,
                "screenWidth": w,
                "screenHeight": h,
                "autoWrapEnabled": bool(g_cfg.enabled),
                "autoWrapDryRun": bool(g_cfg.dry_run),
                "autoWrapState": g_state,
            }

        def _connect_signals(self) -> None:
            self._bridge.bt_status.connect(self._on_bt_status)
            self._bridge.bt_auth_failed.connect(self._on_bt_auth_failed)
            self._bridge.bt_ui_message.connect(self._on_bt_ui_message)
            self._bridge.macro_status.connect(self._on_macro_status)
            self._bridge.record_count.connect(self._on_record_count)
            self._bridge.record_stop_hotkey.connect(lambda: self._finish_live_recording(cancelled=False))
            self._bridge.macro_shortcut.connect(self._on_macro_shortcut)
            self._bridge.voice_hide.connect(self._hide_voice_for_playback)
            self._bridge.update_checked.connect(self._on_update_checked)
            self._bridge.update_progress.connect(self._on_update_progress)
            self._bridge.update_stage.connect(self._on_update_stage)
            self._bridge.update_downloaded.connect(self._on_update_downloaded)
            self._bridge.backup_auto_done.connect(self._on_backup_auto_done)
            self._bridge.highlight_bbox.connect(self._selection_highlight.flash)
            self._bridge.genesys_state.connect(self._on_genesys_state_changed)
            self._bridge.genesys_set_enabled.connect(lambda en: self._set_genesys_enabled(en, from_phone=True))
            self._bridge.genesys_wrap_result.connect(self._on_genesys_wrap_result)
            self._bridge.log_line.connect(self._append_log)
            self._bridge.copy_candidates.connect(self._show_copy_candidates)
            self._bridge.super_status.connect(self._on_super_status)
            self._bridge.super_prompt.connect(self._on_super_prompt)

        def _build_ui(self) -> None:
            screen = QGuiApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            init_w = min(1180, max(780, avail.width() - 36)) if avail is not None else 1160
            init_h = min(760, max(540, avail.height() - 48)) if avail is not None else 740
            self.setMinimumSize(780, 540)
            self.resize(init_w, init_h)
            hand = Qt.CursorShape.PointingHandCursor

            def _make_divider() -> QFrame:
                div = QFrame()
                div.setObjectName("Divider")
                return div

            central = QWidget()
            central.setObjectName("MainBackground")
            self.setCentralWidget(central)
            outer = QVBoxLayout(central)
            outer.setContentsMargins(16, 14, 16, 14)
            outer.setSpacing(12)

            # Top Header Bar
            header_frame = QFrame()
            header_frame.setObjectName("HeaderBar")
            header = QHBoxLayout(header_frame)
            header.setContentsMargins(16, 10, 14, 10)
            header.setSpacing(12)

            self.lbl_logo = QLabel()
            self.lbl_logo.setFixedSize(40, 40)
            png_path = resource_path("assets/icon.png")
            if png_path.exists():
                pix = QPixmap(str(png_path)).scaled(
                    40, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                self.lbl_logo.setPixmap(pix)
            header.addWidget(self.lbl_logo, 0, Qt.AlignmentFlag.AlignVCenter)

            title_col = QVBoxLayout()
            title_col.setSpacing(1)
            title_row = QHBoxLayout()
            title_row.setSpacing(8)
            self.lbl_title = QLabel()
            self.lbl_title.setObjectName("Title")
            self.lbl_enterprise = QLabel()
            self.lbl_enterprise.setObjectName("Badge")
            title_row.addWidget(self.lbl_title)
            title_row.addWidget(self.lbl_enterprise, 0, Qt.AlignmentFlag.AlignVCenter)
            title_row.addStretch(1)
            self.lbl_subtitle = QLabel()
            self.lbl_subtitle.setObjectName("Subtitle")
            self.lbl_subtitle.setWordWrap(True)
            title_col.addLayout(title_row)
            title_col.addWidget(self.lbl_subtitle)
            header.addLayout(title_col, 1)

            self.btn_lang = QPushButton()
            self.btn_lang.setFixedHeight(34)
            self.btn_lang.setCursor(hand)
            self.btn_lang.clicked.connect(self._toggle_language)
            self.btn_theme = QPushButton()
            self.btn_theme.setFixedHeight(34)
            self.btn_theme.setCursor(hand)
            self.btn_theme.clicked.connect(self._toggle_theme)
            self.btn_quit = QPushButton()
            self.btn_quit.setObjectName("DangerOutlineBtn")
            self.btn_quit.setFixedHeight(34)
            self.btn_quit.setCursor(hand)
            self.btn_quit.clicked.connect(lambda _checked=False: self._quit_app(fast_for_update=False))
            self.btn_copy_scan = QPushButton()
            self.btn_copy_scan.setObjectName("AccentBtn")
            self.btn_copy_scan.setFixedHeight(34)
            self.btn_copy_scan.setCursor(hand)
            self.btn_copy_scan.clicked.connect(self._copy_scan_from_button)
            header.addWidget(self.btn_copy_scan, 0, Qt.AlignmentFlag.AlignVCenter)
            header.addWidget(self.btn_lang, 0, Qt.AlignmentFlag.AlignVCenter)
            header.addWidget(self.btn_theme, 0, Qt.AlignmentFlag.AlignVCenter)
            header.addWidget(self.btn_quit, 0, Qt.AlignmentFlag.AlignVCenter)
            outer.addWidget(header_frame)

            # Active Macro Banner (hidden when idle)
            self.banner_macro = QFrame()
            self.banner_macro.setObjectName("DangerBanner")
            self.banner_macro.setVisible(False)
            b_lay = QHBoxLayout(self.banner_macro)
            b_lay.setContentsMargins(14, 8, 12, 8)
            self.lbl_banner_macro = QLabel()
            self.lbl_banner_macro.setStyleSheet("font-weight: 700;")
            self.btn_banner_stop = QPushButton()
            self.btn_banner_stop.setObjectName("DangerBtn")
            self.btn_banner_stop.setCursor(hand)
            self.btn_banner_stop.clicked.connect(self._stop_all_automation)
            b_lay.addWidget(self.lbl_banner_macro, 1)
            b_lay.addWidget(self.btn_banner_stop)
            outer.addWidget(self.banner_macro)

            # Update Available Banner (hidden when up to date)
            self.banner_update = QFrame()
            self.banner_update.setObjectName("UpdateBanner")
            self.banner_update.setVisible(False)
            ub_lay = QHBoxLayout(self.banner_update)
            ub_lay.setContentsMargins(14, 8, 12, 8)
            self.lbl_banner_update = QLabel()
            self.lbl_banner_update.setWordWrap(True)
            self.lbl_banner_update.setStyleSheet("font-weight: 600;")
            self.btn_banner_update = QPushButton()
            self.btn_banner_update.setObjectName("PrimaryBtn")
            self.btn_banner_update.setCursor(hand)
            self.btn_banner_update.clicked.connect(self._install_available_update)
            ub_lay.addWidget(self.lbl_banner_update, 1)
            ub_lay.addWidget(self.btn_banner_update)
            outer.addWidget(self.banner_update)

            # Main Two-Column Splitter
            splitter = QSplitter(Qt.Orientation.Horizontal)
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(10)

            # Sidebar: Bluetooth Pairing, Settings, Genesys, Backup, Updates
            left_scroll = QScrollArea()
            left_scroll.setWidgetResizable(True)
            left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            left_scroll.setMinimumWidth(290)
            left_scroll.setMaximumWidth(720)
            left_scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
            left_widget = QWidget()
            left_widget.setMinimumWidth(0)
            left_col = QVBoxLayout(left_widget)
            left_col.setContentsMargins(8, 2, 8, 4)
            left_col.setSpacing(12)

            # Bluetooth Card
            bt_card = QFrame()
            bt_card.setObjectName("Card")
            bt_lay = QVBoxLayout(bt_card)
            bt_lay.setContentsMargins(16, 14, 16, 14)
            bt_lay.setSpacing(10)

            self.lbl_sec_bt = QLabel()
            self.lbl_sec_bt.setObjectName("SectionTitle")
            self.lbl_sec_bt.setWordWrap(True)
            bt_lay.addWidget(self.lbl_sec_bt)

            status_pill = QFrame()
            status_pill.setObjectName("StatusPill")
            status_row = QHBoxLayout(status_pill)
            status_row.setContentsMargins(10, 7, 10, 7)
            status_row.setSpacing(8)
            self.lbl_status_dot = QLabel("●")
            self.lbl_status_dot.setStyleSheet("color: #94A3B8; font-size: 13px;")
            self.lbl_status_text = QLabel()
            self.lbl_status_text.setWordWrap(True)
            self.lbl_status_text.setStyleSheet("font-size: 12px; font-weight: 600;")
            status_row.addWidget(self.lbl_status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
            status_row.addWidget(self.lbl_status_text, 1)
            bt_lay.addWidget(status_pill)

            pin_box = QFrame()
            pin_box.setObjectName("PinBox")
            pb_lay = QVBoxLayout(pin_box)
            pb_lay.setContentsMargins(12, 10, 12, 10)
            pb_lay.setSpacing(6)
            self.lbl_pin_title = QLabel()
            self.lbl_pin_title.setObjectName("Muted")
            self.lbl_pin_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_digits = QLabel(self._config.pin)
            self.lbl_pin_digits.setObjectName("PinDigits")
            self.lbl_pin_digits.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_digits.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            pb_lay.addWidget(self.lbl_pin_title)
            pb_lay.addWidget(self.lbl_pin_digits)
            self.lbl_pin_ttl = QLabel()
            self.lbl_pin_ttl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_ttl.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #818CF8;")
            self.pb_pin_ttl = QProgressBar()
            self.pb_pin_ttl.setTextVisible(False)
            self.pb_pin_ttl.setFixedHeight(3)
            self.pb_pin_ttl.setRange(0, 60)
            self.pb_pin_ttl.setValue(60)
            pb_lay.addWidget(self.lbl_pin_ttl)
            pb_lay.addWidget(self.pb_pin_ttl)

            pin_btns = QHBoxLayout()
            pin_btns.setSpacing(8)
            self.btn_copy_pin = QPushButton()
            self.btn_copy_pin.setObjectName("SmallBtn")
            self.btn_copy_pin.setFixedHeight(30)
            self.btn_copy_pin.setCursor(hand)
            self.btn_copy_pin.clicked.connect(self._copy_pin)
            self.btn_regen_pin = QPushButton()
            self.btn_regen_pin.setObjectName("SmallBtn")
            self.btn_regen_pin.setFixedHeight(30)
            self.btn_regen_pin.setCursor(hand)
            self.btn_regen_pin.clicked.connect(self._regenerate_pin)
            pin_btns.addWidget(self.btn_copy_pin, 1)
            pin_btns.addWidget(self.btn_regen_pin, 1)
            pb_lay.addLayout(pin_btns)
            bt_lay.addWidget(pin_box)

            # Quick QR Pairing Card (clickable live thumbnail + modal launcher)
            qr_card = QFrame()
            qr_card.setObjectName("QrQuickCard")
            qc_lay = QHBoxLayout(qr_card)
            qc_lay.setContentsMargins(10, 10, 12, 10)
            qc_lay.setSpacing(12)
            self.btn_qr_thumb = QPushButton()
            self.btn_qr_thumb.setObjectName("QrThumbBtn")
            self.btn_qr_thumb.setFixedSize(84, 84)
            self.btn_qr_thumb.setIconSize(QSize(80, 80))
            self.btn_qr_thumb.setCursor(hand)
            self.btn_qr_thumb.clicked.connect(self._open_qr_dialog)
            qc_info = QVBoxLayout()
            qc_info.setContentsMargins(0, 0, 0, 0)
            qc_info.setSpacing(4)
            self.lbl_qr_title = QLabel()
            self.lbl_qr_title.setStyleSheet("font-size: 13px; font-weight: 700;")
            self.lbl_qr_title.setWordWrap(True)
            self.lbl_qr_sub = QLabel()
            self.lbl_qr_sub.setObjectName("Muted")
            self.lbl_qr_sub.setWordWrap(True)
            self.lbl_qr_sub.setStyleSheet("font-size: 11px;")
            self.btn_open_qr = QPushButton()
            self.btn_open_qr.setObjectName("PrimaryBtn")
            self.btn_open_qr.setFixedHeight(29)
            self.btn_open_qr.setCursor(hand)
            self.btn_open_qr.clicked.connect(self._open_qr_dialog)
            qc_info.addWidget(self.lbl_qr_title)
            qc_info.addWidget(self.lbl_qr_sub)
            qc_info.addStretch(1)
            qc_info.addWidget(self.btn_open_qr)
            qc_lay.addWidget(self.btn_qr_thumb, 0, Qt.AlignmentFlag.AlignVCenter)
            qc_lay.addLayout(qc_info, 1)
            bt_lay.addWidget(qr_card)

            custom_pin_row = QHBoxLayout()
            custom_pin_row.setSpacing(8)
            self.edit_pin = QLineEdit(self._config.pin)
            self.edit_pin.setFixedHeight(34)
            self.edit_pin.setMaxLength(6)
            self.edit_pin.setPlaceholderText("4–6 digits")
            self.edit_pin.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.btn_apply_pin = QPushButton()
            self.btn_apply_pin.setObjectName("SmallBtn")
            self.btn_apply_pin.setFixedHeight(34)
            self.btn_apply_pin.setCursor(hand)
            self.btn_apply_pin.clicked.connect(self._apply_custom_pin)
            custom_pin_row.addWidget(self.edit_pin, 1)
            custom_pin_row.addWidget(self.btn_apply_pin)
            bt_lay.addLayout(custom_pin_row)

            self.chk_auto_rotate_pin = QCheckBox()
            self.chk_auto_rotate_pin.setChecked(self._config.auto_rotate_pin)
            self.chk_auto_rotate_pin.setCursor(hand)
            self.chk_auto_rotate_pin.toggled.connect(self._on_auto_rotate_pin_toggled)
            bt_lay.addWidget(self.chk_auto_rotate_pin)

            bt_lay.addWidget(_make_divider())

            self.lbl_transport = QLabel()
            self.lbl_transport.setObjectName("Muted")
            self.lbl_transport.setWordWrap(True)
            self.cmb_transport = _NoWheelComboBox()
            self.cmb_transport.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.cmb_transport.setMinimumContentsLength(10)
            self.cmb_transport.setFixedHeight(34)
            self.cmb_transport.addItem("", "auto")
            self.cmb_transport.addItem("", "rfcomm")
            self.cmb_transport.addItem("", "com")
            self.cmb_transport.setCurrentIndex(max(0, self.cmb_transport.findData(self._config.bluetooth_mode)))
            self.cmb_transport.currentIndexChanged.connect(self._on_transport_changed)
            bt_lay.addWidget(self.lbl_transport)
            bt_lay.addWidget(self.cmb_transport)

            self.lbl_com_port = QLabel()
            self.lbl_com_port.setObjectName("Muted")
            self.lbl_com_port.setWordWrap(True)
            com_row = QHBoxLayout()
            com_row.setSpacing(8)
            self.cmb_com_port = _NoWheelComboBox()
            self.cmb_com_port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.cmb_com_port.setMinimumContentsLength(10)
            self.cmb_com_port.setFixedHeight(34)
            self.cmb_com_port.currentIndexChanged.connect(self._on_com_changed)
            self.btn_refresh_com = QPushButton()
            self.btn_refresh_com.setObjectName("SmallBtn")
            self.btn_refresh_com.setFixedHeight(34)
            self.btn_refresh_com.setCursor(hand)
            self.btn_refresh_com.clicked.connect(self._refresh_com_ports)
            com_row.addWidget(self.cmb_com_port, 1)
            com_row.addWidget(self.btn_refresh_com)
            bt_lay.addWidget(self.lbl_com_port)
            bt_lay.addLayout(com_row)

            self.btn_restart_bt = QPushButton()
            self.btn_restart_bt.setFixedHeight(36)
            self.btn_restart_bt.setCursor(hand)
            self.btn_restart_bt.clicked.connect(self._restart_bt)
            bt_lay.addWidget(self.btn_restart_bt)

            self.btn_bt_recover = QPushButton()
            self.btn_bt_recover.setObjectName("PrimaryBtn")
            self.btn_bt_recover.setFixedHeight(34)
            self.btn_bt_recover.setCursor(hand)
            self.btn_bt_recover.clicked.connect(self._recover_bt_auto)
            self.btn_bt_recover.setVisible(False)
            bt_lay.addWidget(self.btn_bt_recover)

            self.lbl_bt_detail = QLabel()
            self.lbl_bt_detail.setWordWrap(True)
            self.lbl_bt_detail.setStyleSheet("color: #F59E0B; font-size: 11.5px;")
            self.lbl_bt_detail.setVisible(False)
            bt_lay.addWidget(self.lbl_bt_detail)

            self.lbl_bt_tip = QLabel()
            self.lbl_bt_tip.setObjectName("Muted")
            self.lbl_bt_tip.setWordWrap(True)
            bt_lay.addWidget(self.lbl_bt_tip)
            left_col.addWidget(bt_card)

            # Settings Card
            set_card = QFrame()
            set_card.setObjectName("Card")
            set_lay = QVBoxLayout(set_card)
            set_lay.setContentsMargins(16, 14, 16, 14)
            set_lay.setSpacing(9)
            self.lbl_sec_settings = QLabel()
            self.lbl_sec_settings.setObjectName("SectionTitle")
            self.lbl_sec_settings.setWordWrap(True)
            set_lay.addWidget(self.lbl_sec_settings)

            cc_row = QHBoxLayout()
            cc_row.setSpacing(8)
            self.lbl_cc = QLabel()
            self.lbl_cc.setObjectName("Secondary")
            self.lbl_cc.setWordWrap(True)
            self.edit_cc = QLineEdit(self._config.country_code)
            self.edit_cc.setFixedSize(78, 32)
            self.edit_cc.setMaxLength(5)
            self.edit_cc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.edit_cc.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.edit_cc.editingFinished.connect(self._save_preferences)
            cc_row.addWidget(self.lbl_cc, 1)
            cc_row.addWidget(self.edit_cc)
            set_lay.addLayout(cc_row)

            self.chk_normalize = QCheckBox()
            self.chk_normalize.setChecked(self._config.normalize_phone)
            self.chk_normalize.setCursor(hand)
            self.chk_normalize.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_normalize)

            self.lbl_normalize_hint = QLabel()
            self.lbl_normalize_hint.setObjectName("Hint")
            self.lbl_normalize_hint.setWordWrap(True)
            set_lay.addWidget(self.lbl_normalize_hint)

            set_lay.addWidget(_make_divider())

            self.chk_tray = QCheckBox()
            self.chk_tray.setChecked(self._config.minimize_to_tray)
            self.chk_tray.setCursor(hand)
            self.chk_tray.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_tray)

            self.chk_show_hud = QCheckBox()
            self.chk_show_hud.setChecked(self._config.show_macro_hud)
            self.chk_show_hud.setCursor(hand)
            self.chk_show_hud.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_show_hud)

            self.chk_show_scan_highlight = QCheckBox()
            self.chk_show_scan_highlight.setChecked(self._config.show_scan_highlight)
            self.chk_show_scan_highlight.setCursor(hand)
            self.chk_show_scan_highlight.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_show_scan_highlight)
            self.chk_super_recovery = QCheckBox()
            self.chk_super_recovery.setChecked(self._config.super_recovery_beta)
            self.chk_super_recovery.setCursor(hand)
            self.chk_super_recovery.toggled.connect(self._set_super_recovery)
            set_lay.addWidget(self.chk_super_recovery)
            self.lbl_super_recovery_hint = QLabel()
            self.lbl_super_recovery_hint.setObjectName("Hint")
            self.lbl_super_recovery_hint.setWordWrap(True)
            set_lay.addWidget(self.lbl_super_recovery_hint)
            self.lbl_copy_scan_shortcut = QLabel()
            set_lay.addWidget(self.lbl_copy_scan_shortcut)
            self.edit_copy_scan_shortcut = QLineEdit(self._config.macro_shortcuts.get(COPY_SCAN_SHORTCUT_ID, ""))
            self.edit_copy_scan_shortcut.setMaxLength(24)
            self.edit_copy_scan_shortcut.editingFinished.connect(self._save_copy_scan_shortcut)
            set_lay.addWidget(self.edit_copy_scan_shortcut)
            self.lbl_shortcut_mode = QLabel()
            set_lay.addWidget(self.lbl_shortcut_mode)
            self.cmb_shortcut_mode = _NoWheelComboBox()
            for mode in ("off", "f8", "outside", "anywhere"):
                self.cmb_shortcut_mode.addItem("", mode)
            self.cmb_shortcut_mode.setCurrentIndex(max(0, self.cmb_shortcut_mode.findData(self._config.macro_shortcut_mode)))
            self.cmb_shortcut_mode.currentIndexChanged.connect(self._on_shortcut_mode_changed)
            set_lay.addWidget(self.cmb_shortcut_mode)
            self.lbl_shortcut_hint = QLabel()
            self.lbl_shortcut_hint.setObjectName("Hint")
            self.lbl_shortcut_hint.setWordWrap(True)
            set_lay.addWidget(self.lbl_shortcut_hint)
            left_col.addWidget(set_card)

            # Genesys Auto Wrap-Up Card
            gen_card = QFrame()
            gen_card.setObjectName("Card")
            gen_lay = QVBoxLayout(gen_card)
            gen_lay.setContentsMargins(16, 14, 16, 14)
            gen_lay.setSpacing(8)
            self.lbl_sec_genesys = QLabel()
            self.lbl_sec_genesys.setObjectName("SectionTitle")
            self.lbl_sec_genesys.setWordWrap(True)
            gen_lay.addWidget(self.lbl_sec_genesys)
            gen_badge_row = QHBoxLayout()
            gen_badge_row.setContentsMargins(0, 0, 0, 0)
            self.lbl_genesys_state = QLabel()
            self.lbl_genesys_state.setObjectName("CountBadge")
            self.lbl_genesys_state.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            gen_badge_row.addWidget(self.lbl_genesys_state, 0, Qt.AlignmentFlag.AlignVCenter)
            gen_badge_row.addStretch(1)
            gen_lay.addLayout(gen_badge_row)

            self.btn_genesys_toggle = QPushButton()
            self.btn_genesys_toggle.setFixedHeight(34)
            self.btn_genesys_toggle.setCursor(hand)
            self.btn_genesys_toggle.clicked.connect(lambda: self._set_genesys_enabled(not self._genesys_cfg.enabled))
            gen_lay.addWidget(self.btn_genesys_toggle)
            self.lbl_genesys_guide = QLabel()
            self.lbl_genesys_guide.setObjectName("Muted")
            self.lbl_genesys_guide.setWordWrap(True)
            gen_lay.addWidget(self.lbl_genesys_guide)
            self.lbl_genesys_monitor = QLabel()
            self.lbl_genesys_monitor.setObjectName("Muted")
            self.lbl_genesys_monitor.setWordWrap(True)
            gen_lay.addWidget(self.lbl_genesys_monitor)

            self.btn_genesys_silent = QPushButton()
            self.btn_genesys_silent.setObjectName("SmallBtn")
            self.btn_genesys_silent.setFixedHeight(32)
            self.btn_genesys_silent.setCursor(hand)
            self.btn_genesys_silent.clicked.connect(self._trigger_genesys_silent_local)
            gen_lay.addWidget(self.btn_genesys_silent)
            self.btn_genesys_disconnected = QPushButton()
            self.btn_genesys_disconnected.setObjectName("SmallBtn")
            self.btn_genesys_disconnected.setFixedHeight(32)
            self.btn_genesys_disconnected.setCursor(hand)
            self.btn_genesys_disconnected.clicked.connect(self._trigger_genesys_disconnected_local)
            gen_lay.addWidget(self.btn_genesys_disconnected)

            self.chk_genesys_manual = QCheckBox()
            self.chk_genesys_manual.setCursor(hand)
            self.chk_genesys_manual.toggled.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.chk_genesys_manual)

            self.chk_genesys_dry_run = QCheckBox()
            self.chk_genesys_dry_run.setCursor(hand)
            self.chk_genesys_dry_run.toggled.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.chk_genesys_dry_run)

            self.chk_genesys_done = QCheckBox()
            self.chk_genesys_done.setCursor(hand)
            self.chk_genesys_done.toggled.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.chk_genesys_done)

            self.lbl_genesys_filter = QLabel()
            self.lbl_genesys_filter.setObjectName("Muted")
            self.lbl_genesys_filter.setWordWrap(True)
            self.edit_genesys_filter = QLineEdit()
            self.edit_genesys_filter.setFixedHeight(30)
            self.edit_genesys_filter.editingFinished.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.lbl_genesys_filter)
            gen_lay.addWidget(self.edit_genesys_filter)

            self.lbl_genesys_range = QLabel()
            self.lbl_genesys_range.setObjectName("Muted")
            self.lbl_genesys_range.setWordWrap(True)
            gen_lay.addWidget(self.lbl_genesys_range)
            range_row = QHBoxLayout()
            range_row.setSpacing(6)
            self.spin_genesys_min = _NoWheelDoubleSpinBox()
            self.spin_genesys_min.setRange(0.2, 10.0)
            self.spin_genesys_min.setSingleStep(0.5)
            self.spin_genesys_min.setDecimals(1)
            self.spin_genesys_min.setSuffix("s")
            self.spin_genesys_min.setMinimumWidth(0)
            self.spin_genesys_min.setFixedHeight(30)
            self.spin_genesys_min.valueChanged.connect(self._save_genesys_settings)
            self.spin_genesys_max = _NoWheelDoubleSpinBox()
            self.spin_genesys_max.setRange(2.0, 60.0)
            self.spin_genesys_max.setSingleStep(1.0)
            self.spin_genesys_max.setDecimals(0)
            self.spin_genesys_max.setSuffix("s")
            self.spin_genesys_max.setMinimumWidth(0)
            self.spin_genesys_max.setFixedHeight(30)
            self.spin_genesys_max.valueChanged.connect(self._save_genesys_settings)
            self.spin_genesys_grace = _NoWheelDoubleSpinBox()
            self.spin_genesys_grace.setRange(0.2, 4.0)
            self.spin_genesys_grace.setSingleStep(0.2)
            self.spin_genesys_grace.setDecimals(1)
            self.spin_genesys_grace.setSuffix("s")
            self.spin_genesys_grace.setMinimumWidth(0)
            self.spin_genesys_grace.setFixedHeight(30)
            self.spin_genesys_grace.valueChanged.connect(self._save_genesys_settings)
            range_row.addWidget(self.spin_genesys_min, 1)
            range_row.addWidget(self.spin_genesys_max, 1)
            range_row.addWidget(self.spin_genesys_grace, 1)
            gen_lay.addLayout(range_row)

            self.lbl_genesys_disc_code = QLabel()
            self.lbl_genesys_disc_code.setObjectName("Muted")
            self.lbl_genesys_disc_code.setWordWrap(True)
            self.edit_genesys_disc_code = QLineEdit()
            self.edit_genesys_disc_code.setFixedHeight(30)
            self.edit_genesys_disc_code.editingFinished.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.lbl_genesys_disc_code)
            gen_lay.addWidget(self.edit_genesys_disc_code)

            self.lbl_genesys_silent_code = QLabel()
            self.lbl_genesys_silent_code.setObjectName("Muted")
            self.lbl_genesys_silent_code.setWordWrap(True)
            self.edit_genesys_silent_code = QLineEdit()
            self.edit_genesys_silent_code.setFixedHeight(30)
            self.edit_genesys_silent_code.editingFinished.connect(self._save_genesys_settings)
            gen_lay.addWidget(self.lbl_genesys_silent_code)
            gen_lay.addWidget(self.edit_genesys_silent_code)

            self.lbl_genesys_cal = QLabel()
            self.lbl_genesys_cal.setObjectName("Muted")
            self.lbl_genesys_cal.setWordWrap(True)
            gen_lay.addWidget(self.lbl_genesys_cal)

            cal_grid = QGridLayout()
            cal_grid.setSpacing(5)
            self.btn_cal_disc = QPushButton()
            self.btn_cal_wrap = QPushButton()
            self.btn_cal_search = QPushButton()
            self.btn_cal_item = QPushButton()
            self.btn_cal_done = QPushButton()
            self.btn_cal_clear = QPushButton()
            for b in (
                self.btn_cal_disc,
                self.btn_cal_wrap,
                self.btn_cal_search,
                self.btn_cal_item,
                self.btn_cal_done,
                self.btn_cal_clear,
            ):
                b.setObjectName("SmallBtn")
                b.setFixedHeight(28)
                b.setCursor(hand)
            self.btn_cal_disc.clicked.connect(lambda: self._pick_genesys_point("disconnect_pt", "genesys_cal_disc"))
            self.btn_cal_wrap.clicked.connect(lambda: self._pick_genesys_point("wrapup_btn_pt", "genesys_cal_wrap"))
            self.btn_cal_search.clicked.connect(lambda: self._pick_genesys_point("search_box_pt", "genesys_cal_search"))
            self.btn_cal_item.clicked.connect(lambda: self._pick_genesys_point("suggestion_pt", "genesys_cal_item"))
            self.btn_cal_done.clicked.connect(lambda: self._pick_genesys_point("done_btn_pt", "genesys_cal_done"))
            self.btn_cal_clear.clicked.connect(self._clear_genesys_points)
            cal_grid.addWidget(self.btn_cal_disc, 0, 0)
            cal_grid.addWidget(self.btn_cal_wrap, 0, 1)
            cal_grid.addWidget(self.btn_cal_search, 1, 0)
            cal_grid.addWidget(self.btn_cal_item, 1, 1)
            cal_grid.addWidget(self.btn_cal_done, 2, 0)
            cal_grid.addWidget(self.btn_cal_clear, 2, 1)
            gen_lay.addLayout(cal_grid)

            self.lbl_genesys_cal_status = QLabel()
            self.lbl_genesys_cal_status.setObjectName("Muted")
            self.lbl_genesys_cal_status.setWordWrap(True)
            gen_lay.addWidget(self.lbl_genesys_cal_status)
            left_col.addWidget(gen_card)

            # Backup & JSON Card
            bkp_card = QFrame()
            bkp_card.setObjectName("Card")
            bkp_lay = QVBoxLayout(bkp_card)
            bkp_lay.setContentsMargins(16, 14, 16, 14)
            bkp_lay.setSpacing(8)
            self.lbl_sec_backup = QLabel()
            self.lbl_sec_backup.setObjectName("SectionTitle")
            self.lbl_sec_backup.setWordWrap(True)
            self.lbl_backup_status = QLabel()
            self.lbl_backup_status.setObjectName("Muted")
            self.lbl_backup_status.setWordWrap(True)
            bkp_lay.addWidget(self.lbl_sec_backup)
            bkp_lay.addWidget(self.lbl_backup_status)

            bkp_row = QHBoxLayout()
            bkp_row.setSpacing(8)
            self.btn_backup_now = QPushButton()
            self.btn_backup_now.setObjectName("SmallBtn")
            self.btn_backup_now.setFixedHeight(34)
            self.btn_backup_now.setCursor(hand)
            self.btn_backup_now.clicked.connect(self._backup_now)
            self.btn_export_json = QPushButton()
            self.btn_export_json.setObjectName("SmallBtn")
            self.btn_export_json.setFixedHeight(34)
            self.btn_export_json.setCursor(hand)
            self.btn_export_json.clicked.connect(self._export_backup_json)
            bkp_row.addWidget(self.btn_backup_now, 1)
            bkp_row.addWidget(self.btn_export_json, 1)
            bkp_lay.addLayout(bkp_row)

            self.lbl_backup_guide = QLabel()
            self.lbl_backup_guide.setObjectName("Muted")
            self.lbl_backup_guide.setWordWrap(True)
            bkp_lay.addWidget(self.lbl_backup_guide)

            self.btn_restore_import = QPushButton()
            self.btn_restore_import.setFixedHeight(34)
            self.btn_restore_import.setCursor(hand)
            self.btn_restore_import.clicked.connect(self._open_backup_manager)
            bkp_lay.addWidget(self.btn_restore_import)
            left_col.addWidget(bkp_card)

            # Updates Card
            upd_card = QFrame()
            upd_card.setObjectName("Card")
            upd_lay = QVBoxLayout(upd_card)
            upd_lay.setContentsMargins(16, 14, 16, 14)
            upd_lay.setSpacing(8)
            upd_hdr = QHBoxLayout()
            upd_hdr.setSpacing(8)
            self.lbl_sec_updates = QLabel()
            self.lbl_sec_updates.setObjectName("SectionTitle")
            self.lbl_sec_updates.setWordWrap(True)
            self.lbl_version = QLabel()
            self.lbl_version.setObjectName("CountBadge")
            upd_hdr.addWidget(self.lbl_sec_updates, 1)
            upd_hdr.addWidget(self.lbl_version, 0, Qt.AlignmentFlag.AlignVCenter)
            upd_lay.addLayout(upd_hdr)

            self.lbl_update_status = QLabel("")
            self.lbl_update_status.setObjectName("Muted")
            self.lbl_update_status.setWordWrap(True)
            self.lbl_update_status.setVisible(False)
            self.btn_install_update = QPushButton()
            self.btn_install_update.setObjectName("PrimaryBtn")
            self.btn_install_update.setFixedHeight(36)
            self.btn_install_update.setCursor(hand)
            self.btn_install_update.setVisible(False)
            self.btn_install_update.clicked.connect(self._install_available_update)
            self.btn_check_updates = QPushButton()
            self.btn_check_updates.setFixedHeight(36)
            self.btn_check_updates.setCursor(hand)
            self.btn_check_updates.clicked.connect(lambda: self._start_update_check(silent=False))
            upd_lay.addWidget(self.lbl_update_status)
            upd_lay.addWidget(self.btn_install_update)
            upd_lay.addWidget(self.btn_check_updates)
            left_col.addWidget(upd_card)
            left_col.addStretch(1)

            left_scroll.setWidget(left_widget)
            splitter.addWidget(left_scroll)

            # Main Column: Visual Macros + Activity Log
            right_widget = QWidget()
            right_widget.setMinimumWidth(320)
            right_col = QVBoxLayout(right_widget)
            right_col.setContentsMargins(2, 2, 2, 4)
            right_col.setSpacing(12)

            # Overview is a dedicated, scrollable dashboard. Existing editor and
            # connection widgets remain in their own sections and retain their state.
            dashboard_scroll = QScrollArea()
            dashboard_scroll.setWidgetResizable(True)
            dashboard_scroll.setFrameShape(QFrame.Shape.NoFrame)
            dashboard_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            dashboard_card = QFrame()
            dashboard_card.setObjectName("DashboardOverview")
            dashboard_layout = QVBoxLayout(dashboard_card)
            dashboard_layout.setContentsMargins(6, 6, 6, 10)
            dashboard_layout.setSpacing(12)
            self.lbl_dashboard_title = QLabel()
            self.lbl_dashboard_title.setObjectName("DashboardTitle")
            self.lbl_dashboard_subtitle = QLabel()
            self.lbl_dashboard_subtitle.setObjectName("Muted")
            self.lbl_dashboard_subtitle.setWordWrap(True)
            dashboard_layout.addWidget(self.lbl_dashboard_title)
            dashboard_layout.addWidget(self.lbl_dashboard_subtitle)

            connection_card = QFrame()
            connection_card.setObjectName("DashboardStatus")
            connection_row = QHBoxLayout(connection_card)
            connection_row.setContentsMargins(16, 10, 16, 10)
            self.lbl_dashboard_status_dot = QLabel("●")
            self.lbl_dashboard_status_dot.setStyleSheet("color: #94A3B8; font-size: 16px;")
            self.lbl_dashboard_status = QLabel()
            self.lbl_dashboard_status.setObjectName("Secondary")
            self.lbl_dashboard_status.setWordWrap(True)
            self.btn_dashboard_connection = QPushButton()
            self.btn_dashboard_connection.setObjectName("DashboardAction")
            self.btn_dashboard_connection.clicked.connect(lambda: self._select_dashboard_page("control"))
            connection_row.addWidget(self.lbl_dashboard_status_dot)
            connection_row.addWidget(self.lbl_dashboard_status, 1)
            connection_row.addWidget(self.btn_dashboard_connection)
            dashboard_layout.addWidget(connection_card)

            columns = QHBoxLayout()
            columns.setSpacing(12)
            macro_summary = QFrame()
            macro_summary.setObjectName("DashboardSurface")
            macro_summary_layout = QVBoxLayout(macro_summary)
            macro_summary_layout.setContentsMargins(14, 12, 14, 12)
            self.lbl_overview_macros = QLabel()
            self.lbl_overview_macros.setObjectName("DashboardSection")
            macro_summary_layout.addWidget(self.lbl_overview_macros)
            self.overview_macros_layout = QVBoxLayout()
            self.overview_macros_layout.setSpacing(6)
            macro_summary_layout.addLayout(self.overview_macros_layout)
            macro_summary_layout.addStretch(1)
            self.btn_overview_macros = QPushButton()
            self.btn_overview_macros.setObjectName("DashboardAction")
            self.btn_overview_macros.clicked.connect(lambda: self._select_dashboard_page("macros"))
            macro_summary_layout.addWidget(self.btn_overview_macros)
            columns.addWidget(macro_summary, 2)

            action_column = QVBoxLayout()
            action_column.setSpacing(12)
            quick_card = QFrame()
            quick_card.setObjectName("DashboardSurface")
            quick_layout = QVBoxLayout(quick_card)
            quick_layout.setContentsMargins(14, 12, 14, 12)
            self.lbl_overview_quick = QLabel()
            self.lbl_overview_quick.setObjectName("DashboardSection")
            quick_layout.addWidget(self.lbl_overview_quick)
            dashboard_actions = QHBoxLayout()
            self.btn_dashboard_copy = QPushButton()
            self.btn_dashboard_copy.setObjectName("AccentBtn")
            self.btn_dashboard_copy.setMinimumHeight(42)
            self.btn_dashboard_copy.clicked.connect(self._copy_scan_from_button)
            self.btn_dashboard_paste = QPushButton()
            self.btn_dashboard_paste.setObjectName("DashboardAction")
            self.btn_dashboard_paste.setMinimumHeight(42)
            self.btn_dashboard_paste.clicked.connect(self._paste_from_dashboard)
            dashboard_actions.addWidget(self.btn_dashboard_copy, 1)
            dashboard_actions.addWidget(self.btn_dashboard_paste, 1)
            quick_layout.addLayout(dashboard_actions)
            action_column.addWidget(quick_card)

            super_card = QFrame()
            super_card.setObjectName("DashboardSurface")
            super_layout = QVBoxLayout(super_card)
            super_layout.setContentsMargins(14, 12, 14, 12)
            self.lbl_overview_super = QLabel()
            self.lbl_overview_super.setObjectName("DashboardSection")
            super_layout.addWidget(self.lbl_overview_super)
            self.overview_super_layout = QHBoxLayout()
            self.overview_super_layout.setSpacing(6)
            super_layout.addLayout(self.overview_super_layout)
            self.btn_dashboard_super = QPushButton("Super")
            self.btn_dashboard_super.setObjectName("DashboardAction")
            self.btn_dashboard_super.setMinimumHeight(38)
            self.btn_dashboard_super.clicked.connect(self._open_super_manager)
            super_layout.addWidget(self.btn_dashboard_super)
            action_column.addWidget(super_card)
            action_column.addStretch(1)
            columns.addLayout(action_column, 3)
            dashboard_layout.addLayout(columns)
            editor_card = QFrame()
            editor_card.setObjectName("DashboardSurface")
            editor_row = QHBoxLayout(editor_card)
            editor_row.setContentsMargins(14, 10, 14, 10)
            editor_text = QVBoxLayout()
            self.lbl_dashboard_editor = QLabel()
            self.lbl_dashboard_editor.setObjectName("DashboardSection")
            self.lbl_dashboard_editor_detail = QLabel()
            self.lbl_dashboard_editor_detail.setObjectName("Muted")
            self.lbl_dashboard_editor_detail.setWordWrap(True)
            editor_text.addWidget(self.lbl_dashboard_editor)
            editor_text.addWidget(self.lbl_dashboard_editor_detail)
            self.btn_dashboard_editor = QPushButton()
            self.btn_dashboard_editor.setObjectName("DashboardAction")
            self.btn_dashboard_editor.clicked.connect(lambda: self._select_dashboard_page("macros"))
            editor_row.addLayout(editor_text, 1)
            editor_row.addWidget(self.btn_dashboard_editor)
            dashboard_layout.addWidget(editor_card)
            dashboard_layout.addStretch(1)
            dashboard_scroll.setWidget(dashboard_card)
            right_col.addWidget(dashboard_scroll, 1)

            macro_card = QFrame()
            macro_card.setObjectName("Card")
            mc_lay = QVBoxLayout(macro_card)
            mc_lay.setContentsMargins(16, 14, 16, 14)
            mc_lay.setSpacing(10)

            mc_hdr = QHBoxLayout()
            mc_hdr.setSpacing(8)
            self.lbl_sec_macros = QLabel()
            self.lbl_sec_macros.setObjectName("SectionTitle")
            self.lbl_macro_count = QLabel("0")
            self.lbl_macro_count.setObjectName("CountBadge")
            self.btn_sync_phone = QPushButton()
            self.btn_sync_phone.setObjectName("SmallBtn")
            self.btn_sync_phone.setFixedHeight(32)
            self.btn_sync_phone.setCursor(hand)
            self.btn_sync_phone.clicked.connect(self._manual_sync_to_phone)
            mc_hdr.addWidget(self.lbl_sec_macros)
            mc_hdr.addWidget(self.lbl_macro_count, 0, Qt.AlignmentFlag.AlignVCenter)
            mc_hdr.addStretch(1)
            mc_hdr.addWidget(self.btn_sync_phone)
            mc_lay.addLayout(mc_hdr)

            self.lbl_macros_hint = QLabel()
            self.lbl_macros_hint.setObjectName("Muted")
            self.lbl_macros_hint.setWordWrap(True)
            mc_lay.addWidget(self.lbl_macros_hint)

            action_bar = QHBoxLayout()
            action_bar.setSpacing(8)
            self.btn_pick_points = QPushButton()
            self.btn_pick_points.setObjectName("PrimaryBtn")
            self.btn_pick_points.setFixedHeight(38)
            self.btn_pick_points.setCursor(hand)
            self.btn_pick_points.clicked.connect(self._start_local_point_picker)

            self.btn_record_live = QPushButton()
            self.btn_record_live.setObjectName("AccentBtn")
            self.btn_record_live.setFixedHeight(38)
            self.btn_record_live.setCursor(hand)
            self.btn_record_live.clicked.connect(self._start_local_live_recording)

            self.btn_new_macro = QPushButton()
            self.btn_new_macro.setFixedHeight(38)
            self.btn_new_macro.setCursor(hand)
            self.btn_new_macro.clicked.connect(lambda: self._open_editor(None))

            action_bar.addWidget(self.btn_pick_points, 2)
            action_bar.addWidget(self.btn_record_live, 3)
            action_bar.addWidget(self.btn_new_macro, 1)
            self.btn_super_manager = QPushButton("Super")
            self.btn_super_manager.setFixedHeight(38)
            self.btn_super_manager.clicked.connect(self._open_super_manager)
            action_bar.addWidget(self.btn_super_manager)
            mc_lay.addLayout(action_bar)

            # Empty state
            self.empty_box = QFrame()
            self.empty_box.setObjectName("MacroCard")
            eb_lay = QVBoxLayout(self.empty_box)
            eb_lay.setContentsMargins(24, 34, 24, 34)
            eb_lay.setSpacing(6)
            self.lbl_empty_title = QLabel()
            self.lbl_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_empty_title.setStyleSheet("font-size: 14.5px; font-weight: 700;")
            self.lbl_empty_desc = QLabel()
            self.lbl_empty_desc.setObjectName("Muted")
            self.lbl_empty_desc.setWordWrap(True)
            self.lbl_empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            eb_lay.addWidget(self.lbl_empty_title)
            eb_lay.addWidget(self.lbl_empty_desc)
            mc_lay.addWidget(self.empty_box)

            self.macros_scroll = QScrollArea()
            self.macros_scroll.setWidgetResizable(True)
            self.macros_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.macros_container = QWidget()
            self.macros_layout = QVBoxLayout(self.macros_container)
            self.macros_layout.setContentsMargins(4, 2, 6, 4)
            self.macros_layout.setSpacing(8)
            self.macros_layout.addStretch(1)
            self.macros_scroll.setWidget(self.macros_container)
            mc_lay.addWidget(self.macros_scroll, 1)
            right_col.addWidget(macro_card, 4)

            # Activity Log Card
            log_card = QFrame()
            log_card.setObjectName("Card")
            log_lay = QVBoxLayout(log_card)
            log_lay.setContentsMargins(16, 10, 16, 12)
            log_lay.setSpacing(6)
            log_hdr = QHBoxLayout()
            log_hdr.setSpacing(8)
            self.lbl_sec_log = QLabel()
            self.lbl_sec_log.setObjectName("SectionTitle")
            self.btn_clear_log = QPushButton()
            self.btn_clear_log.setObjectName("SmallBtn")
            self.btn_clear_log.setFixedHeight(26)
            self.btn_clear_log.setCursor(hand)
            log_hdr.addWidget(self.lbl_sec_log)
            log_hdr.addStretch(1)
            log_hdr.addWidget(self.btn_clear_log)
            log_lay.addLayout(log_hdr)

            self.txt_log = QPlainTextEdit()
            self.txt_log.setObjectName("LogBox")
            self.txt_log.setReadOnly(True)
            self.txt_log.setMaximumBlockCount(150)
            self.txt_log.setMaximumHeight(120)
            self.btn_clear_log.clicked.connect(self.txt_log.clear)
            log_lay.addWidget(self.txt_log)
            right_col.addWidget(log_card, 1)

            splitter.addWidget(right_widget)
            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            init_left = min(430, max(360, int(init_w * 0.37)))
            splitter.setSizes([init_left, max(340, init_w - init_left - 44)])
            shortcuts_scroll = QScrollArea()
            shortcuts_scroll.setWidgetResizable(True)
            shortcuts_scroll.setFrameShape(QFrame.Shape.NoFrame)
            right_col.addWidget(shortcuts_scroll, 1)
            self._shortcuts_scroll = shortcuts_scroll
            self._dashboard_cards = {"shortcuts": shortcuts_scroll, "bluetooth": bt_card, "settings": set_card, "genesys": gen_card,
                                     "backup": bkp_card, "updates": upd_card, "macros": macro_card,
                                     "log": log_card, "overview": dashboard_scroll}
            self._dashboard_left = left_scroll
            self._dashboard_right = right_widget
            self._dashboard_page = "overview"
            body = QHBoxLayout()
            body.setSpacing(10)
            navigation = QFrame()
            navigation.setObjectName("DashboardSidebar")
            navigation.setMinimumWidth(145)
            navigation.setMaximumWidth(190)
            nav_layout = QVBoxLayout(navigation)
            nav_layout.setContentsMargins(10, 14, 10, 14)
            nav_layout.setSpacing(6)
            self.lbl_dashboard_brand = QLabel("ZolTools")
            self.lbl_dashboard_brand.setObjectName("Title")
            self.lbl_dashboard_brand_sub = QLabel()
            self.lbl_dashboard_brand_sub.setObjectName("Muted")
            self.lbl_dashboard_brand_sub.setWordWrap(True)
            nav_layout.addWidget(self.lbl_dashboard_brand)
            nav_layout.addWidget(self.lbl_dashboard_brand_sub)
            nav_layout.addSpacing(8)
            self._nav_buttons = {}
            for page in ("overview", "control", "macros", "super", "voice", "shortcuts", "genesys", "settings"):
                button = QPushButton()
                button.setMinimumHeight(40)
                button.setCursor(hand)
                button.clicked.connect(lambda _checked=False, selected=page: self._select_dashboard_page(selected))
                nav_layout.addWidget(button)
                self._nav_buttons[page] = button
            nav_layout.addStretch(1)
            body.addWidget(navigation)
            body.addWidget(splitter, 1)
            outer.addLayout(body, 1)
            self._select_dashboard_page("overview")

        def _select_dashboard_page(self, page: str) -> None:
            if page == "super":
                self._open_super_manager()
                return
            if page == "voice":
                self._open_voice()
                return
            if page not in ("overview", "control", "macros", "shortcuts", "genesys", "settings"):
                return
            self._dashboard_page = page
            if page == "shortcuts":
                self._shortcuts_scroll.setWidget(self._build_text_snippets())
            enabled = {
                "overview": {"overview"},
                "control": {"bluetooth"},
                "macros": {"macros", "log"},
                "shortcuts": {"shortcuts"},
                "genesys": {"genesys"},
                "settings": {"settings", "backup", "updates"},
            }[page]
            for key, card in self._dashboard_cards.items():
                card.setVisible(key in enabled)
            self._dashboard_left.setVisible(page in ("control", "genesys", "settings"))
            self._dashboard_right.setVisible(page in ("overview", "macros", "shortcuts"))
            for key, button in self._nav_buttons.items():
                button.setObjectName("DashboardNavActive" if key == page else "DashboardNav")
                button.style().unpolish(button)
                button.style().polish(button)

        def _setup_tray(self) -> None:
            self._tray: Optional[QSystemTrayIcon] = None
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(self._app_icon, self)
            menu = QMenu(self)
            self._tray_menu = menu
            self.act_tray_show = QAction(self)
            self.act_tray_show.triggered.connect(self._show_from_tray)
            self.act_tray_pick = QAction(self)
            self.act_tray_pick.triggered.connect(self._start_local_point_picker)
            self.act_tray_record = QAction(self)
            self.act_tray_record.triggered.connect(self._start_local_live_recording)
            self.act_tray_stop = QAction(self)
            self.act_tray_stop.triggered.connect(self._stop_all_automation)
            self.act_tray_settings = QAction(self)
            self.act_tray_settings.triggered.connect(self._show_settings)
            self.act_tray_updates = QAction(self)
            self.act_tray_updates.triggered.connect(lambda: self._start_update_check(silent=False))
            self.act_tray_quit = QAction(self)
            self.act_tray_quit.triggered.connect(lambda _checked=False: self._quit_app(fast_for_update=False))

            menu.addAction(self.act_tray_show)
            menu.addSeparator()
            menu.addAction(self.act_tray_pick)
            menu.addAction(self.act_tray_record)
            menu.addAction(self.act_tray_stop)
            menu.addSeparator()
            menu.addAction(self.act_tray_settings)
            menu.addAction(self.act_tray_updates)
            menu.addSeparator()
            menu.addAction(self.act_tray_quit)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self._tray = tray

        def _apply_background_image(self) -> None:
            path = self._storage.data_dir / "appearance-background.png"
            central = self.centralWidget()
            if central is not None:
                # Only our own fixed filename is interpolated; the image is outside config/backup.
                image_path = str(path.resolve()).replace("\\", "/").replace('"', '')
                central.setStyleSheet(f'QWidget#MainBackground {{ border-image: url("{image_path}") 0 0 0 0 stretch stretch; }}' if path.is_file() else "")

        def _choose_background(self) -> None:
            ar = is_rtl(self._lang)
            source, _ = QFileDialog.getOpenFileName(self, "اختيار صورة خلفية" if ar else "Choose background image", str(Path.home()), "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
            if not source:
                return
            try:
                path = Path(source)
                if path.stat().st_size > 15 * 1024 * 1024:
                    raise ValueError("Image exceeds 15 MB")
                reader = QImageReader(str(path))
                size = reader.size()
                if not size.isValid() or size.width() > 16000 or size.height() > 16000:
                    raise ValueError("Invalid image size")
                reader.setAutoTransform(True)
                if max(size.width(), size.height()) > 2048:
                    size.scale(2048, 2048, Qt.AspectRatioMode.KeepAspectRatio)
                    reader.setScaledSize(size)
                image = reader.read()
                if image.isNull():
                    raise ValueError("Invalid image")
                self._storage.data_dir.mkdir(parents=True, exist_ok=True)
                target = self._storage.data_dir / "appearance-background.png"
                temp = self._storage.data_dir / "appearance-background.tmp.png"
                if not image.save(str(temp), "PNG"):
                    raise OSError("Could not save image")
                os.replace(temp, target)
                self._apply_background_image()
            except Exception as exc:
                QMessageBox.warning(self, "الإعدادات" if ar else "Settings", str(exc))

        def _show_release_history(self) -> None:
            ar = is_rtl(self._lang)
            path = resource_path("updates/changelog_history.json")
            if not path.exists():
                path = _APP_DIR.parent / "updates" / "changelog_history.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                text = "\n\n".join(f"{item.get('version', '')}\n{item.get('ar' if ar else 'en') or item.get('en', '')}" for item in data if isinstance(item, dict))
            except (OSError, ValueError, TypeError):
                text = "سجل الإصدارات غير متاح" if ar else "Release history unavailable"
            dlg = QDialog(self)
            dlg.setWindowTitle("جديد كل إصدار" if ar else "Release history")
            dlg.resize(620, 500)
            layout = QVBoxLayout(dlg)
            editor = QPlainTextEdit()
            editor.setReadOnly(True)
            editor.setPlainText(text)
            layout.addWidget(editor)
            close = QPushButton("إغلاق" if ar else "Close")
            close.clicked.connect(dlg.accept)
            layout.addWidget(close)
            dlg.exec()

        def _show_settings(self) -> None:
            self._show_from_tray()
            ar = is_rtl(self._lang)
            dialog = QDialog(self)
            dialog.setWindowTitle("الإعدادات" if ar else "Settings")
            dialog.setMinimumWidth(320)
            layout = QVBoxLayout(dialog)
            items = [
                ("نسخ احتياطي الآن" if ar else "Back up now", self._backup_now),
                ("التحقق من التحديثات" if ar else "Check for updates", lambda: self._start_update_check(silent=False)),
                ("جديد كل إصدار" if ar else "Release history", self._show_release_history),
                ("عن التطبيق" if ar else "About", lambda: QMessageBox.information(self, "ZolTools", f"ZolTools {APP_VERSION}")),
                ("اختيار صورة خلفية" if ar else "Choose background image", self._choose_background),
            ]
            for label, action in items:
                button = QPushButton(label)
                button.clicked.connect(lambda _checked=False, fn=action: fn())
                layout.addWidget(button)
            close = QPushButton("إغلاق" if ar else "Close")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            dialog.exec()

        def _on_tray_activated(self, reason) -> None:
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
                if self.isVisible():
                    self.hide()
                else:
                    self._show_from_tray()

        def _show_from_tray(self) -> None:
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def _quit_app(self, fast_for_update: bool = False) -> None:
            if self._is_quitting:
                return
            self._is_quitting = True
            self._force_quit = True
            if self._update_cancel_event is not None:
                self._update_cancel_event.set()
            if hasattr(self, "_backup_timer") and self._backup_timer is not None:
                self._backup_timer.stop()
            if hasattr(self, "_pin_timer") and self._pin_timer is not None:
                self._pin_timer.stop()
            if hasattr(self, "_genesys_watcher") and self._genesys_watcher is not None:
                try:
                    self._genesys_watcher.stop()
                except Exception:
                    pass
            self._shortcut_listener.stop()
            self._voice_shortcut_listener.stop()
            if self._voice_service is not None:
                self._voice_service.shutdown()
            if self._super_controller is not None:
                self._super_controller.stop()
            self._automator.stop_macro()
            self._cleanup_recorders()
            ed = getattr(self, "_editor_dialog", None)
            if ed is not None:
                self._editor_dialog = None
                try:
                    ed.close()
                except Exception:
                    pass
            self._hud_ctrl.hide()
            try:
                self._selection_highlight.close()
            except Exception:
                pass
            if self._qr_dialog is not None:
                try:
                    self._qr_dialog.close()
                except Exception:
                    pass
            if self._tray is not None:
                self._tray.hide()
            if fast_for_update:
                # Hide immediately so the user never sees a frozen white/black frame while stopping.
                self.hide()
                self._app.processEvents()
                # Bound Bluetooth teardown and arm a daemon safety net so the child Python process
                # always exits promptly and the PyInstaller bootloader releases the EXE file lock.
                self._bt_server.stop(timeout=0.8)
                _release_single_instance_mutex()
                watchdog = threading.Timer(2.5, os._exit, args=(0,))
                watchdog.daemon = True
                watchdog.start()
            else:
                self._bt_server.stop(timeout=2.0)
                _release_single_instance_mutex()
            self.close()
            self._app.quit()

        def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
            if not self._force_quit and self._config.minimize_to_tray and self._tray is not None:
                event.ignore()
                self.hide()
                if not self._notified_tray:
                    self._notified_tray = True
                    self._tray.showMessage(
                        tr("tray_minimized_title", self._lang),
                        tr("tray_minimized_msg", self._lang),
                        self._app_icon,
                        3000,
                    )
                return
            if not self._is_quitting:
                self._is_quitting = True
                if hasattr(self, "_backup_timer") and self._backup_timer is not None:
                    self._backup_timer.stop()
                self._shortcut_listener.stop()
                self._voice_shortcut_listener.stop()
                if self._voice_service is not None:
                    self._voice_service.shutdown()
                self._automator.stop_macro()
                self._cleanup_recorders()
                self._bt_server.stop(timeout=2.0)
            super().closeEvent(event)

        def _apply_theme_and_locale(self) -> None:
            direction = Qt.LayoutDirection.RightToLeft if is_rtl(self._lang) else Qt.LayoutDirection.LeftToRight
            self._app.setLayoutDirection(direction)
            self.setLayoutDirection(direction)
            self._app.setStyleSheet(build_stylesheet(self._config.theme))
            self._apply_background_image()
            self._retranslate()

        def _retranslate(self) -> None:
            lang = self._lang
            self.setWindowTitle(f"{tr('app_title', lang)} v{APP_VERSION}")
            nav_labels = {
                "overview": ("Overview", "نظرة عامة"), "control": ("Phone control", "التحكم بالهاتف"),
                "macros": ("Macros", "الماكرو"), "super": ("Super", "سوبر"),
                "voice": ("Voice Beta", "الصوت — تجريبي"),
                "shortcuts": ("Text shortcuts", "الاختصارات"),
                "genesys": ("Genesys", "جينيسيس"), "settings": ("Settings", "الإعدادات"),
            }
            for key, (en, ar) in nav_labels.items():
                self._nav_buttons[key].setText(ar if is_rtl(lang) else en)
            self.chk_super_recovery.setText("مراقبة ماكرو Super (تجريبي)" if is_rtl(lang) else "Monitor Super macros (Beta)")
            self.lbl_super_recovery_hint.setText("قد تعيد الضغطات. تعمل على خطوات الماكرو داخل Super فقط؛ أوقفها قبل الأوامر الحساسة." if is_rtl(lang) else "May repeat clicks. Applies only to macro steps within Super; disable for sensitive actions.")
            self.lbl_dashboard_brand_sub.setText("رفيق البلوتوث والماكرو" if is_rtl(lang) else "Bluetooth & macro companion")
            self.lbl_dashboard_title.setText("نظرة عامة" if is_rtl(lang) else "Overview")
            self.lbl_dashboard_subtitle.setText("لوحة التحكم — الاتصال والإجراءات السريعة والماكرو" if is_rtl(lang) else "Your connection, quick actions and automations")
            self.lbl_overview_quick.setText("الإجراءات السريعة" if is_rtl(lang) else "Quick actions")
            self.lbl_overview_macros.setText("الماكرو المنشأة" if is_rtl(lang) else "Your macros")
            self.lbl_overview_super.setText("سوبر — أزرار مركّبة" if is_rtl(lang) else "Super — compound buttons")
            self.btn_overview_macros.setText("إدارة الماكرو" if is_rtl(lang) else "Manage macros")
            self.btn_dashboard_connection.setText("إدارة الاتصال" if is_rtl(lang) else "Connection")
            self.btn_dashboard_copy.setText(tr("copy_scan_button", lang))
            self.btn_dashboard_paste.setText("لصق" if is_rtl(lang) else "Paste")
            self.btn_dashboard_super.setText("إدارة سوبر" if is_rtl(lang) else "Manage Super")
            self.lbl_dashboard_editor.setText("محرر الأتمتة" if is_rtl(lang) else "Automation editor")
            self.lbl_dashboard_editor_detail.setText("أنشئ أو عدّل الماكرو بسهولة" if is_rtl(lang) else "Create or edit your macros")
            self.btn_dashboard_editor.setText("فتح محرر الأتمتة" if is_rtl(lang) else "Open automation editor")
            self.lbl_title.setText(tr("app_title", lang))
            self.lbl_subtitle.setText(tr("app_subtitle", lang))
            self.lbl_enterprise.setText(tr("enterprise_badge", lang))
            self.btn_lang.setText(tr("lang_switch", lang))
            self.btn_lang.setToolTip(tr("lang_tooltip", lang))
            self.btn_theme.setText(tr("theme_light" if self._config.theme == "dark" else "theme_dark", lang))
            self.btn_theme.setToolTip(tr("theme_tooltip", lang))
            self.btn_copy_scan.setText(tr("copy_scan_button", lang))
            self.btn_copy_scan.setToolTip(tr("copy_scan_tooltip", lang))
            self.lbl_copy_scan_shortcut.setText(tr("copy_scan_shortcut", lang))
            self.edit_copy_scan_shortcut.setPlaceholderText(tr("shortcut_placeholder", lang))
            self.btn_quit.setText(tr("btn_exit_app", lang))
            self.btn_quit.setToolTip(tr("btn_exit_tooltip", lang))

            self.btn_banner_stop.setText(tr("btn_stop_esc", lang))
            self.lbl_sec_bt.setText(tr("section_bluetooth", lang))
            self.lbl_pin_title.setText(tr("label_pin", lang))
            self.btn_copy_pin.setText(tr("btn_copy", lang))
            self.btn_regen_pin.setText(tr("btn_regenerate", lang))
            self.btn_apply_pin.setText(tr("btn_save_pin", lang))
            if hasattr(self, "chk_auto_rotate_pin"):
                self.chk_auto_rotate_pin.setText(tr("pin_auto_rotate_chk", lang))
            if hasattr(self, "_pin_rotator"):
                self._render_pin_rotation_status()
            if hasattr(self, "lbl_qr_title"):
                self.lbl_qr_title.setText(tr("qr_card_title", lang))
                self.lbl_qr_sub.setText(tr("qr_card_sub", lang))
                self.btn_open_qr.setText(tr("qr_btn_open", lang))
                self.btn_qr_thumb.setToolTip(tr("qr_thumb_tip", lang))
                self._refresh_qr_preview(scan_radios=False)
            self.lbl_transport.setText(tr("label_transport", lang))
            self.cmb_transport.setItemText(0, tr("mode_auto", lang))
            self.cmb_transport.setItemText(1, tr("mode_rfcomm", lang))
            self.cmb_transport.setItemText(2, tr("mode_com", lang))
            self.lbl_com_port.setText(tr("label_com_port", lang))
            if self.cmb_com_port.count() > 0:
                self.cmb_com_port.setItemText(0, tr("com_auto", lang))
            self.btn_refresh_com.setText(tr("btn_refresh", lang))
            self.btn_restart_bt.setText(tr("btn_restart_bt", lang))
            self.btn_bt_recover.setText(tr("btn_bt_recover_auto", lang))
            self.lbl_bt_tip.setText(tr("bt_pair_tip", lang))

            self.lbl_sec_settings.setText(tr("section_settings", lang))
            self.lbl_cc.setText(tr("label_country_code", lang))
            self.chk_normalize.setText(tr("chk_normalize_phone", lang))
            self.lbl_normalize_hint.setText(tr("chk_normalize_hint", lang, cc=self._config.country_code or "249"))
            self.chk_tray.setText(tr("chk_minimize_tray", lang))
            self.chk_show_hud.setText(tr("chk_show_macro_hud", lang))
            self.chk_show_scan_highlight.setText(tr("chk_show_scan_highlight", lang))
            self.lbl_shortcut_mode.setText(tr("shortcut_mode_label", lang))
            self.lbl_shortcut_hint.setText(tr("shortcut_hint", lang))
            for idx, mode in enumerate(("off", "f8", "outside", "anywhere")):
                self.cmb_shortcut_mode.setItemText(idx, tr("shortcut_" + mode, lang))
            self.lbl_sec_genesys.setText(tr("sec_genesys", lang))
            self.lbl_genesys_guide.setText(tr("genesys_guide", lang))
            self.btn_genesys_silent.setText(tr("genesys_btn_silent", lang))
            self.btn_genesys_disconnected.setText(tr("genesys_btn_disconnected", lang))
            self.chk_genesys_manual.setText(tr("genesys_chk_manual", lang))
            self.chk_genesys_dry_run.setText(tr("genesys_chk_dry_run", lang))
            self.chk_genesys_done.setText(tr("genesys_chk_done", lang))
            self.lbl_genesys_filter.setText(tr("genesys_lbl_filter", lang))
            self.lbl_genesys_range.setText(tr("genesys_lbl_range", lang))
            self.lbl_genesys_disc_code.setText(tr("genesys_lbl_disc_code", lang))
            self.lbl_genesys_silent_code.setText(tr("genesys_lbl_silent_code", lang))
            self.lbl_genesys_cal.setText(tr("genesys_lbl_cal", lang))
            self.btn_cal_disc.setText(tr("genesys_cal_disc", lang))
            self.btn_cal_wrap.setText(tr("genesys_cal_wrap", lang))
            self.btn_cal_search.setText(tr("genesys_cal_search", lang))
            self.btn_cal_item.setText(tr("genesys_cal_item", lang))
            self.btn_cal_done.setText(tr("genesys_cal_done", lang))
            self.btn_cal_clear.setText(tr("genesys_cal_clear", lang))
            self._render_genesys_state()

            self.lbl_sec_backup.setText(tr("section_backup", lang))
            self.btn_backup_now.setText(tr("btn_backup_now", lang))
            self.btn_export_json.setText(tr("btn_export_json", lang))
            self.lbl_backup_guide.setText(tr("backup_share_guide", lang))
            self.btn_restore_import.setText(tr("btn_restore_import", lang))
            self.lbl_backup_status.setToolTip(tr("backup_folder_tip", lang, path=str(self._backup_mgr.backup_dir)))
            self._refresh_backup_status()

            self.lbl_sec_updates.setText(tr("section_updates", lang))
            self.lbl_version.setText(tr("version_label", lang, version=APP_VERSION))
            self.btn_check_updates.setText(tr("btn_check_updates", lang))
            self._render_update_banner()

            self.lbl_sec_macros.setText(tr("section_macros", lang))
            self.lbl_macros_hint.setText(tr("macros_hint", lang))
            self.btn_pick_points.setText(tr("btn_pick_points", lang))
            self.btn_record_live.setText(tr("btn_record_live", lang))
            self.btn_new_macro.setText(tr("btn_new_macro", lang))
            self.btn_sync_phone.setText(tr("btn_sync_phone", lang))
            self.lbl_empty_title.setText(tr("macros_empty_title", lang))
            self.lbl_empty_desc.setText(tr("macros_empty_desc", lang))
            self.lbl_sec_log.setText(tr("section_log", lang))
            self.btn_clear_log.setText(tr("btn_clear_log", lang))

            if self._tray is not None:
                self.act_tray_show.setText(tr("tray_show", lang))
                self.act_tray_pick.setText(tr("tray_pick", lang))
                self.act_tray_record.setText(tr("tray_record", lang))
                self.act_tray_stop.setText(tr("tray_stop_macro", lang))
                self.act_tray_settings.setText("الإعدادات" if is_rtl(lang) else "Settings")
                self.act_tray_updates.setText(tr("tray_updates", lang))
                self.act_tray_quit.setText(tr("tray_quit", lang))

            self._render_bt_status(self._last_bt_status)
            self._render_macros()

        def _toggle_language(self) -> None:
            self._config.language = "en" if self._config.language == "ar" else "ar"
            self._storage.save_config(self._config)
            self._apply_theme_and_locale()

        def _toggle_theme(self) -> None:
            self._config.theme = "light" if self._config.theme == "dark" else "dark"
            self._storage.save_config(self._config)
            self._apply_theme_and_locale()

        def _append_log(self, message: str) -> None:
            stamp = datetime.datetime.now().strftime("%H:%M:%S")
            self.txt_log.appendPlainText(f"[{stamp}] {message}")

        def _copy_pin(self) -> None:
            self._app.clipboard().setText(self._config.pin)
            self._append_log(tr("toast_pin_copied", self._lang))

        def _sync_pin_widgets(self) -> None:
            self.lbl_pin_digits.setText(self._config.pin)
            if not self.edit_pin.hasFocus():
                self.edit_pin.setText(self._config.pin)
            self._refresh_qr_preview(scan_radios=False)
            self._render_pin_rotation_status()

        def _render_pin_rotation_status(self) -> None:
            if not hasattr(self, "lbl_pin_ttl") or not hasattr(self, "_pin_rotator"):
                return
            total = int(round(self._pin_rotator.interval_s))
            rem = self._pin_rotator.seconds_remaining()
            enabled = self._pin_rotator.enabled
            connected = self._pin_rotator.connected
            self.pb_pin_ttl.setRange(0, max(1, total))
            if connected:
                self.lbl_pin_ttl.setText(tr("pin_refresh_paused_connected", self._lang))
                self.pb_pin_ttl.setValue(total)
                style_key: tuple = ("connected",)
                if self._last_pin_style_key != style_key:
                    self._last_pin_style_key = style_key
                    self.lbl_pin_ttl.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #10B981;")
                    self.pb_pin_ttl.setStyleSheet(
                        "QProgressBar { background: rgba(16,185,129,0.18); border: none; border-radius: 1.5px; }"
                        "QProgressBar::chunk { background: #10B981; border-radius: 1.5px; }"
                    )
            elif not enabled:
                self.lbl_pin_ttl.setText(tr("pin_refresh_paused_manual", self._lang))
                self.pb_pin_ttl.setValue(0)
                style_key = ("manual",)
                if self._last_pin_style_key != style_key:
                    self._last_pin_style_key = style_key
                    self.lbl_pin_ttl.setStyleSheet("font-size: 10.5px; font-weight: 600; color: #94A3B8;")
                    self.pb_pin_ttl.setStyleSheet(
                        "QProgressBar { background: rgba(148,163,184,0.18); border: none; border-radius: 1.5px; }"
                        "QProgressBar::chunk { background: #64748B; border-radius: 1.5px; }"
                    )
            else:
                self.lbl_pin_ttl.setText(tr("pin_refresh_in", self._lang, sec=rem))
                warn = rem <= 10
                self.pb_pin_ttl.setValue(rem)
                style_key = ("active", warn)
                if self._last_pin_style_key != style_key:
                    self._last_pin_style_key = style_key
                    accent = "#F59E0B" if warn else "#6366F1"
                    text_col = "#F59E0B" if warn else "#818CF8"
                    self.lbl_pin_ttl.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {text_col};")
                    self.pb_pin_ttl.setStyleSheet(
                        "QProgressBar { background: rgba(129,140,248,0.18); border: none; border-radius: 1.5px; }"
                        f"QProgressBar::chunk {{ background: {accent}; border-radius: 1.5px; }}"
                    )
            if self._qr_dialog is not None and self._qr_dialog.isVisible():
                self._qr_dialog.set_rotation_status(rem, total, enabled, connected)

        def _on_pin_rotation_tick(self) -> None:
            if self._is_quitting or not hasattr(self, "_pin_rotator"):
                return
            if self._pin_rotator.tick():
                self._config.pin = self._pin_rotator.current_pin()
                self._sync_pin_widgets()
            else:
                self._render_pin_rotation_status()

        def _on_auto_rotate_pin_toggled(self, checked: bool) -> None:
            self._config.auto_rotate_pin = bool(checked)
            self._pin_rotator.set_enabled(self._config.auto_rotate_pin)
            self._storage.save_config(self._config)
            self._render_pin_rotation_status()

        def _regenerate_pin(self) -> None:
            new_pin = self._pin_rotator.rotate_now(keep_grace=False)
            self._config.pin = new_pin
            self._storage.save_config(self._config)
            self.edit_pin.setText(new_pin)
            self._sync_pin_widgets()
            self._append_log(tr("toast_pin_updated", self._lang))

        def _apply_custom_pin(self) -> None:
            candidate = self.edit_pin.text().strip()
            if not is_valid_pin(candidate):
                QMessageBox.warning(self, tr("app_title", self._lang), tr("toast_pin_invalid", self._lang))
                return
            self._config.pin = candidate
            self._pin_rotator.set_manual_pin(candidate)
            self._storage.save_config(self._config)
            self.lbl_pin_digits.setText(self._config.pin)
            self._refresh_qr_preview(scan_radios=False)
            self._render_pin_rotation_status()
            self._append_log(tr("toast_pin_updated", self._lang))

        def _refresh_qr_preview(self, scan_radios: bool = False) -> None:
            if not hasattr(self, "btn_qr_thumb"):
                return
            radios = getattr(self, "_cached_radios", None)
            if scan_radios or radios is None:
                radios = list_local_bluetooth_radios()
                self._cached_radios = radios
            chosen = next((r for r in radios if r["mac"] == self._selected_radio_mac), radios[0]) if radios else None
            if chosen is not None:
                self._selected_radio_mac = chosen["mac"]
                try:
                    payload = build_pairing_payload(chosen["mac"], self._config.pin, chosen["name"])
                    matrix = generate_qr_matrix(payload, error="h")
                    pix = build_qt_qr_pixmap(matrix, size_px=80, quiet_modules=2, show_badge=False, corner_radius=10.0)
                    self.btn_qr_thumb.setText("")
                    self.btn_qr_thumb.setIcon(QIcon(pix))
                except Exception:
                    self.btn_qr_thumb.setIcon(QIcon())
                    self.btn_qr_thumb.setText("QR")
            else:
                self.btn_qr_thumb.setIcon(QIcon())
                self.btn_qr_thumb.setText(tr("qr_off_short", self._lang))

            if self._qr_dialog is not None and self._qr_dialog.isVisible():
                self._qr_dialog.refresh(scan_radios=scan_radios, status=self._last_bt_status)

        def _on_qr_adapter_changed(self, mac: str) -> None:
            self._selected_radio_mac = mac
            self._refresh_qr_preview(scan_radios=False)

        def _open_qr_dialog(self) -> None:
            self._refresh_qr_preview(scan_radios=True)
            if self._qr_dialog is None:
                self._qr_dialog = QrPairingDialog(
                    lang_provider=lambda: self._lang,
                    pin_provider=lambda: self._config.pin,
                    on_copy_pin=self._copy_pin,
                    on_regen_pin=self._regenerate_pin,
                    on_adapter_changed=self._on_qr_adapter_changed,
                    initial_mac=self._selected_radio_mac,
                    parent=self,
                )
            else:
                self._qr_dialog.refresh(scan_radios=True, status=self._last_bt_status)
            self._qr_dialog.set_connection_status(self._last_bt_status)
            self._qr_dialog.show()
            self._render_pin_rotation_status()
            self._qr_dialog.raise_()
            self._qr_dialog.activateWindow()

        def _refresh_com_ports(self) -> None:
            lang = self._lang
            self.cmb_com_port.blockSignals(True)
            self.cmb_com_port.clear()
            self.cmb_com_port.addItem(tr("com_auto", lang), "")
            for item in list_bluetooth_com_ports_detailed():
                dev = item["device"]
                desc = item.get("description") or ""
                direction = item.get("direction") or "unknown"
                base = f"{dev} — {desc}" if desc and desc != dev else dev
                if direction == "incoming":
                    label = f"{base} [{tr('com_dir_incoming', lang)}]"
                elif direction == "outgoing":
                    label = f"{base} [{tr('com_dir_outgoing', lang)}]"
                else:
                    label = base
                self.cmb_com_port.addItem(label, dev)
            idx = self.cmb_com_port.findData(self._config.com_port)
            if idx >= 0:
                self.cmb_com_port.setCurrentIndex(idx)
            elif self._config.com_port:
                self.cmb_com_port.addItem(self._config.com_port, self._config.com_port)
                self.cmb_com_port.setCurrentIndex(self.cmb_com_port.count() - 1)
            self.cmb_com_port.blockSignals(False)

        def _on_transport_changed(self) -> None:
            self._config.bluetooth_mode = str(self.cmb_transport.currentData() or "auto")
            self._storage.save_config(self._config)
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)
            self._restart_bt()

        def _on_com_changed(self) -> None:
            self._config.com_port = str(self.cmb_com_port.currentData() or "")
            self._storage.save_config(self._config)
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)
            if self._config.bluetooth_mode == "com" or self._last_bt_status.state in ("listening_com", "unavailable", "error"):
                self._restart_bt()

        def _recover_bt_auto(self) -> None:
            """Reset connection mode to Auto (RFCOMM) and clear any pinned/stale COM port."""
            self._config.bluetooth_mode = "auto"
            self._config.com_port = ""
            self._storage.save_config(self._config)
            self.cmb_transport.blockSignals(True)
            idx = self.cmb_transport.findData("auto")
            if idx >= 0:
                self.cmb_transport.setCurrentIndex(idx)
            self.cmb_transport.blockSignals(False)
            self._refresh_com_ports()
            self._append_log(tr("log_bt_recovered_auto", self._lang))
            self._restart_bt()

        def _restart_bt(self) -> None:
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)
            threading.Thread(target=self._bt_server.restart, daemon=True).start()

        def _save_preferences(self) -> None:
            cc = "".join(ch for ch in self.edit_cc.text() if ch.isdigit()) or "249"
            self.edit_cc.setText(cc)
            self._config.country_code = cc
            self._config.normalize_phone = self.chk_normalize.isChecked()
            self._config.minimize_to_tray = self.chk_tray.isChecked()
            self._config.show_macro_hud = self.chk_show_hud.isChecked()
            self._config.show_scan_highlight = self.chk_show_scan_highlight.isChecked()
            self._hud_ctrl.set_enabled(self._config.show_macro_hud)
            if not self._config.show_macro_hud:
                self.banner_macro.setVisible(False)
            self._automator.country_code = cc
            self._automator.normalize_phone = self._config.normalize_phone
            self.lbl_normalize_hint.setText(tr("chk_normalize_hint", self._lang, cc=cc))
            self._storage.save_config(self._config)

        def _build_text_snippets(self) -> QWidget:
            from text_expansion import normalize_clicks, validate_snippet
            ar = is_rtl(self._lang)
            dialog = QWidget()
            dialog.setWindowTitle("الاختصارات النصية" if ar else "Text shortcuts")
            layout = QVBoxLayout(dialog)
            heading = QLabel("الاختصارات النصية" if ar else "Text shortcuts")
            heading.setObjectName("DashboardTitle")
            layout.addWidget(heading)
            info = QLabel("اختر F8 أو جميع الحقول غير المحمية. النقرات واللصق داخل النافذة النشطة فقط، وفي حقل غير محمي يدعم التحقق. بدون نقرات تُكتب الأسطر مع Enter وقد تُرسل الرسالة." if ar else "Use F8 or unprotected fields mode. Click-and-paste requires the same active window and a verifiable unprotected field. Without clicks, line breaks send Enter and may submit messages.")
            info.setWordWrap(True)
            layout.addWidget(info)
            items = QListWidget()
            layout.addWidget(items)
            def refresh():
                items.clear()
                for key in self._config.text_snippets:
                    item = QListWidgetItem(self._config.macro_shortcuts.get(key, ""))
                    item.setData(Qt.ItemDataRole.UserRole, key)
                    items.addItem(item)
            def selected():
                item = items.currentItem()
                return item.data(Qt.ItemDataRole.UserRole) if item else None
            def edit(existing=None):
                current = getattr(dialog, "_snippet_form", None)
                if current is not None:
                    current.showNormal(); current.raise_(); current.activateWindow()
                    return
                form = QDialog(dialog)
                dialog._snippet_form = form
                form.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
                form.finished.connect(lambda _result: setattr(dialog, "_snippet_form", None))
                form.setWindowTitle("تعديل الاختصار" if ar else "Edit shortcut")
                form.resize(480, 300)
                form_layout = QVBoxLayout(form)
                form_layout.addWidget(QLabel("الاختصار (حروف وأرقام إنجليزية)" if ar else "Shortcut (ASCII letters and numbers)"))
                trigger = QLineEdit(self._config.macro_shortcuts.get(existing, ""))
                trigger.setObjectName("snippetTrigger")
                trigger.setMaxLength(16)
                form_layout.addWidget(trigger)
                form_layout.addWidget(QLabel("النص" if ar else "Text"))
                text = QPlainTextEdit()
                text.setObjectName("snippetBody")
                text.setPlainText(self._config.text_snippets.get(existing, ""))
                form_layout.addWidget(text)
                recorded = copy.deepcopy(self._config.text_snippet_clicks.get(existing, []))
                click_description = QLabel()
                click_description.setWordWrap(True)
                def show_clicks():
                    value = ", ".join(f"({p.get('x')}, {p.get('y')})" for p in recorded)
                    click_description.setText(value or ("بدون نقرات: استبدال في الحقل الحالي" if ar else "No clicks: replace in the current field"))
                show_clicks()
                form_layout.addWidget(click_description)
                capture_row = QHBoxLayout()
                def add_point():
                    if len(recorded) >= 2:
                        QMessageBox.warning(form, form.windowTitle(), "نقرتان كحد أقصى" if ar else "At most two clicks")
                        return
                    form.hide()
                    def done(x, y):
                        if x is not None and y is not None:
                            recorded.append({"type": "CLICK", "x": int(x), "y": int(y), "delayMs": 0})
                            show_clicks()
                        form.showNormal(); form.raise_(); form.activateWindow()
                    self._run_single_picker_callback(done)
                def record_live():
                    form.hide()
                    def done(steps):
                        try:
                            picked = [step.to_dict() for step in steps if step.type in ("CLICK", "LEFT_CLICK", "DOUBLE_CLICK")]
                            if not picked:
                                raise ValueError("No left click recorded")
                            validated = normalize_clicks(picked)
                            recorded[:] = validated
                            show_clicks()
                        except ValueError as exc:
                            QMessageBox.warning(form, form.windowTitle(), str(exc))
                        form.showNormal(); form.raise_(); form.activateWindow()
                    self._run_live_record_callback(done)
                def clear_clicks():
                    recorded.clear()
                    show_clicks()
                for label, action in (("تحديد نقرة" if ar else "Pick click", add_point),
                                      ("تسجيل حي" if ar else "Live record", record_live),
                                      ("مسح النقرات" if ar else "Clear clicks", clear_clicks)):
                    btn = QPushButton(label)
                    btn.setObjectName({add_point: "snippetPick", record_live: "snippetRecord", clear_clicks: "snippetClear"}[action])
                    btn.clicked.connect(action); capture_row.addWidget(btn)
                form_layout.addLayout(capture_row)
                save = QPushButton("حفظ" if ar else "Save")
                save.setObjectName("snippetSave")
                form_layout.addWidget(save)
                def submit():
                    key = existing or ("__text__:" + str(uuid.uuid4()))
                    try:
                        word = trigger.text().strip()
                        if not word or not word.isascii() or not all(c.isalnum() or c == '_' for c in word):
                            raise ValueError("Use ASCII letters, digits or underscore")
                        snippet = validate_snippet(word, text.toPlainText(), self._config.macro_shortcuts,
                                                   editing_key=key if existing else "", snippet_count=len(self._config.text_snippets))
                        safe_clicks = normalize_clicks(recorded)
                    except (ValueError, UnicodeError) as exc:
                        QMessageBox.warning(form, form.windowTitle(), str(exc))
                        return
                    self._config.text_snippets[key] = snippet.text
                    self._config.macro_shortcuts[key] = snippet.shortcut
                    if safe_clicks:
                        self._config.text_snippet_clicks[key] = safe_clicks
                    else:
                        self._config.text_snippet_clicks.pop(key, None)
                    self._storage.save_config(self._config)
                    form.accept()
                    refresh()
                save.clicked.connect(submit)
                # Non-blocking so hiding the form for the picker/recorder does
                # not close its event loop and discard the draft.
                form.open()
            def remove():
                key = selected()
                if not key:
                    return
                if QMessageBox.question(dialog, dialog.windowTitle(), self._config.macro_shortcuts.get(key, "") + "?") != QMessageBox.StandardButton.Yes:
                    return
                self._config.text_snippets.pop(key, None)
                self._config.text_snippet_clicks.pop(key, None)
                self._config.macro_shortcuts.pop(key, None)
                self._storage.save_config(self._config)
                refresh()
            buttons = QHBoxLayout()
            for label, action in (("إضافة" if ar else "Add", lambda: edit()),
                                  ("تعديل" if ar else "Edit", lambda: edit(selected()) if selected() else None),
                                  ("حذف" if ar else "Delete", remove)):
                button = QPushButton(label)
                button.setObjectName({0: "snippetAdd", 1: "snippetEdit", 2: "snippetDelete"}[buttons.count()])
                button.clicked.connect(action)
                buttons.addWidget(button)
            layout.addLayout(buttons)
            refresh()
            return dialog

        def _set_super_recovery(self, enabled: bool) -> None:
            enabled = bool(enabled)
            if self._config.super_recovery_beta != enabled:
                self._config.super_recovery_beta = enabled
                self._storage.save_config(self._config)
                # A running sequence uses a fixed snapshot of the option. Stop it
                # on either change so disabling takes effect immediately.
                if self._super_controller is not None and self._super_controller.is_running:
                    self._super_controller.stop()
            if self.chk_super_recovery.isChecked() != enabled:
                self.chk_super_recovery.blockSignals(True)
                self.chk_super_recovery.setChecked(enabled)
                self.chk_super_recovery.blockSignals(False)
            if self._bt_server.is_connected:
                self._bt_server.send({"type": "SUPER_RECOVERY_STATE", "enabled": enabled})

        def _shortcut_snapshot(self):
            blocked = (self._is_quitting or self._rec_runner is not None or self._picker_overlay is not None
                       or self._editor_dialog is not None or self._automator.is_running
                       or (self._super_controller is not None and self._super_controller.is_running)
                       or (hasattr(self, "_text_expanding") and self._text_expanding.is_set()))
            active = {m.id for m in self._macros} | {m.id for m in self._supers} | set(self._config.text_snippets)
            return self._config.macro_shortcut_mode, {k: v for k, v in self._config.macro_shortcuts.items() if k in active or k == COPY_SCAN_SHORTCUT_ID}, blocked

        def _configure_shortcut_listener(self) -> None:
            self._shortcut_listener.stop()
            if self._config.macro_shortcut_mode != "off":
                try:
                    self._shortcut_listener.start()
                except Exception:
                    self._config.macro_shortcut_mode = "off"
                    self._storage.save_config(self._config)
                    self.cmb_shortcut_mode.blockSignals(True)
                    self.cmb_shortcut_mode.setCurrentIndex(0)
                    self.cmb_shortcut_mode.blockSignals(False)
                    self._append_log(tr("shortcut_failed", self._lang))

        def _on_shortcut_mode_changed(self) -> None:
            self._config.macro_shortcut_mode = str(self.cmb_shortcut_mode.currentData() or "off")
            self._config.macro_shortcut_mode_configured = True
            self._storage.save_config(self._config)
            self._configure_shortcut_listener()

        def _expand_text_shortcut(self, key: str, hwnd: int, focus_id: Any) -> None:
            # Runs on the listener worker, not Qt's UI thread. Refuse to edit if
            # the target cannot prove the typed shortcut immediately before its caret.
            import screen_scanner as scanner
            import macro_shortcuts as shortcuts
            from text_expansion import (click_then_paste, focus_matches, focused_editable_identity,
                                        normalize_clicks, verify_text_before_caret)
            if sys.platform != "win32" or self._text_expanding.is_set():
                return
            mode, mapping, blocked = self._shortcut_snapshot()
            trigger = mapping.get(key, "")
            text = self._config.text_snippets.get(key)
            try:
                click_actions = normalize_clicks(copy.deepcopy(self._config.text_snippet_clicks.get(key, [])))
            except ValueError:
                self._bridge.log_line.emit("Text shortcut skipped: invalid saved clicks")
                return
            if (blocked or mode not in ("f8", "anywhere") or not trigger or not text or
                    not trigger.isascii() or not all(c.isalnum() or c == '_' for c in trigger)):
                return
            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            def verified():
                uia, automation, _ = scanner._get_uia_client()
                return bool(uia and automation and verify_text_before_caret(automation, uia, focus_id, trigger))
            worker = shortcuts._focus_worker()
            if not worker.run(verified, timeout_s=.25, skip_if_busy=True, recycle_on_timeout=False):
                self._bridge.log_line.emit("Text shortcut skipped: unable to verify the target field")
                return
            if (int(user32.GetForegroundWindow() or 0) != hwnd or not self._shortcut_listener._queue.empty()
                    or self._shortcut_snapshot()[2] or self._config.text_snippets.get(key) != text
                    or self._config.macro_shortcuts.get(key) != trigger):
                return
            def same_focus():
                _, automation, _ = scanner._get_uia_client()
                return bool(automation and focus_matches(automation, focus_id))
            self._text_cancel.clear()
            self._text_expanding.set()
            try:
                # Never replace a selection or an unverified suffix. If focus or
                # physical keyboard input changes while typing, stop immediately.
                self._automator.backend.delete_backwards(len(trigger))
                if click_actions:
                    from ctypes import wintypes
                    user32.WindowFromPoint.argtypes = [wintypes.POINT]
                    user32.WindowFromPoint.restype = wintypes.HWND
                    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
                    user32.GetAncestor.restype = wintypes.HWND
                    def safe_now():
                        return (not self._is_quitting and not self._text_cancel.is_set()
                                and not self._automator.backend.is_escape_pressed()
                                and int(user32.GetForegroundWindow() or 0) == hwnd
                                and self._shortcut_listener._queue.empty())
                    def point_safe(x, y):
                        child = user32.WindowFromPoint(wintypes.POINT(x, y))
                        return bool(child and int(user32.GetAncestor(child, 2) or 0) == hwnd)
                    def pause(seconds):
                        return self._text_cancel.wait(seconds)
                    def target_safe():
                        def probe():
                            _, automation, _ = scanner._get_uia_client()
                            return focused_editable_identity(automation) if automation else None
                        return bool(worker.run(probe, timeout_s=.25, skip_if_busy=True, recycle_on_timeout=False))
                    ok = click_then_paste(click_actions, is_safe=safe_now, point_is_safe=point_safe,
                        click=lambda x, y: self._automator.click("left", x=x, y=y), wait=pause,
                        target_is_safe=target_safe, paste=lambda: self._automator.paste_text(text))
                    if not ok:
                        self._bridge.log_line.emit("Text shortcut stopped: click or destination could not be verified")
                    return
                for char in text:
                    if (self._is_quitting or self._text_cancel.is_set() or self._automator.backend.is_escape_pressed()
                            or int(user32.GetForegroundWindow() or 0) != hwnd
                            or not self._shortcut_listener._queue.empty()
                            or not worker.run(same_focus, timeout_s=.25, skip_if_busy=True, recycle_on_timeout=False)):
                        self._bridge.log_line.emit("Text shortcut stopped: focus or input changed")
                        break
                    self._automator.backend.type_text(char)
            finally:
                self._text_expanding.clear()

        def _on_macro_shortcut(self, macro_id: str, hwnd: int) -> None:
            if self._shortcut_snapshot()[2] or self._config.macro_shortcut_mode == "off":
                return
            if sys.platform != "win32":
                return
            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            if int(user32.GetForegroundWindow() or 0) != hwnd:
                return
            super_button = next((item for item in self._supers if item.id == macro_id), None)
            if super_button is not None:
                self._start_super(super_button, from_phone=False)
                return
            if macro_id == COPY_SCAN_SHORTCUT_ID:
                self._start_copy_selection(auto_detect=True)
                return
            macro = next((m for m in self._macros if m.id == macro_id), None)
            if macro is not None:
                self._run_macro(macro)

        def _render_bt_status(self, status: ServerStatus) -> None:
            lang = self._lang
            color_map = {
                "connected": "#22C55E",
                "listening_rfcomm": "#38BDF8",
                "listening_com": "#38BDF8",
                "unavailable": "#F59E0B",
                "error": "#EF4444",
                "stopped": "#94A3B8",
            }
            dot_color = color_map.get(status.state, "#94A3B8")
            self.lbl_status_dot.setStyleSheet(f"color: {dot_color}; font-size: 16px;")

            if status.state == "connected":
                text = tr("status_connected", lang, device=status.device_name or "Phone")
            elif status.state == "listening_rfcomm":
                text = tr("status_listening_rfcomm", lang, channel=status.channel)
            elif status.state == "listening_com":
                text = tr("status_listening_com", lang, port=status.port)
            elif status.state == "unavailable":
                text = tr("status_unavailable", lang)
            elif status.state == "error":
                text = tr("status_error", lang, detail=status.detail)
            else:
                text = tr("status_stopped", lang)
            self.lbl_status_text.setText(text)
            self.lbl_dashboard_status.setText(text)
            self.lbl_dashboard_status_dot.setStyleSheet(f"color: {dot_color}; font-size: 16px;")
            if self._tray is not None:
                self._tray.setToolTip(f"ZolTools Desktop — {text}")
            is_bad = status.state in ("unavailable", "error")
            detail_lower = (status.detail or "").lower()
            is_com_121 = "121" in detail_lower or "outgoing" in detail_lower or "semaphore timeout" in detail_lower
            show_recover = (is_bad and (self._config.bluetooth_mode != "auto" or bool(self._config.com_port) or is_com_121)) or (
                status.state in ("listening_rfcomm", "listening_com") and "auto-recovered" in detail_lower
            )
            if hasattr(self, "btn_bt_recover"):
                self.btn_bt_recover.setVisible(show_recover)
            if hasattr(self, "lbl_bt_detail"):
                if is_bad and is_com_121:
                    self.lbl_bt_detail.setText(tr("bt_hint_com_121", lang))
                    self.lbl_bt_detail.setToolTip(status.detail)
                    self.lbl_bt_detail.setVisible(True)
                elif is_bad and status.detail:
                    self.lbl_bt_detail.setText(status.detail)
                    self.lbl_bt_detail.setToolTip(status.detail)
                    self.lbl_bt_detail.setVisible(True)
                else:
                    self.lbl_bt_detail.setVisible(False)

        def _on_bt_status(self, status: ServerStatus) -> None:
            prev_state = self._last_bt_status.state
            prev_detail = self._last_bt_status.detail
            self._last_bt_status = status
            if prev_state == "connected" and status.state != "connected" and self._super_phone_origin and self._super_controller is not None:
                self._super_controller.stop()
            self._render_bt_status(status)
            if status.state in ("listening_rfcomm", "listening_com") and prev_state in ("stopped", "unavailable", "error"):
                self._refresh_qr_preview(scan_radios=True)
            if self._qr_dialog is not None and self._qr_dialog.isVisible() and status.state != prev_state:
                self._qr_dialog.set_connection_status(status)
            if status.state == prev_state and status.detail == prev_detail:
                return
            if status.state == "connected":
                self._pin_rotator.set_connected(True)
                self._render_pin_rotation_status()
                if prev_state != "connected":
                    self._append_log(tr("log_bt_connected", self._lang, device=status.device_name or "Phone"))
                    self._push_macros_to_phone(mode="replace")
                    self._push_super_buttons()
                    self._push_voice_clips()
                    self._push_voice_state(force=True)
                    self._bt_server.send({"type": "SUPER_RECOVERY_STATE", "enabled": self._config.super_recovery_beta})
                    self._push_genesys_state_to_phone()
            elif status.state in ("listening_rfcomm", "listening_com"):
                rotated_on_disc = self._pin_rotator.set_connected(False)
                if rotated_on_disc:
                    self._config.pin = self._pin_rotator.current_pin()
                    self._sync_pin_widgets()
                else:
                    self._render_pin_rotation_status()
                if prev_state == "connected":
                    self._append_log(tr("log_bt_disconnected", self._lang))
                    if rotated_on_disc:
                        self._append_log(tr("log_pin_auto_rotated", self._lang))
                else:
                    self._append_log(tr("log_bt_listening", self._lang, detail=status.detail))
            else:
                if self._pin_rotator.set_connected(False):
                    self._config.pin = self._pin_rotator.current_pin()
                    self._sync_pin_widgets()
                else:
                    self._render_pin_rotation_status()
                if status.state == "unavailable":
                    self._append_log(tr("log_bt_unavailable", self._lang, detail=status.detail))

        def _on_bt_auth_failed(self, code: str, _reason: str) -> None:
            self._append_log(tr("log_bt_auth_fail", self._lang, code=code))

        def _remember_external_window(self) -> None:
            if sys.platform != "win32":
                return
            try:
                user32 = ctypes.windll.user32
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                hwnd = int(user32.GetForegroundWindow() or 0)
                pid = ctypes.c_uint32()
                if hwnd:
                    user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
                if hwnd and pid.value and pid.value != os.getpid():
                    self._last_external_hwnd = hwnd
                    self._last_external_pid = int(pid.value)
            except Exception:
                pass

        def _copy_scan_target_error(self) -> None:
            message = tr("copy_scan_no_target", self._lang)
            self._append_log(message)
            QMessageBox.information(self, tr("copy_scan_button", self._lang), message)

        def _paste_from_dashboard(self) -> None:
            if self._automator.is_running or self._copy_in_flight or (self._super_controller is not None and self._super_controller.is_running):
                self._append_log("Automation busy")
                return
            target = self._last_external_hwnd
            if sys.platform != "win32" or not target:
                self._copy_scan_target_error()
                return
            try:
                user32 = ctypes.windll.user32
                pid = ctypes.c_uint32()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(target), ctypes.byref(pid))
                if not user32.IsWindow(ctypes.c_void_p(target)) or pid.value != self._last_external_pid:
                    raise ValueError("window closed or replaced")
                user32.SetForegroundWindow(ctypes.c_void_p(target))
            except Exception:
                self._copy_scan_target_error()
                return
            def paste_if_focused():
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                if not self._is_quitting and int(user32.GetForegroundWindow() or 0) == target:
                    if not self._automator.is_running and not self._copy_in_flight and not (self._super_controller and self._super_controller.is_running):
                        self._automator.paste_text(None, normalize_phone_clipboard=True)
                elif not self._is_quitting:
                    self._copy_scan_target_error()
            QTimer.singleShot(100, paste_if_focused)

        def _run_macro_from_dashboard(self, macro: CustomMacro) -> None:
            target = self._last_external_hwnd
            if sys.platform != "win32" or not target:
                self._copy_scan_target_error()
                return
            try:
                user32 = ctypes.windll.user32
                pid = ctypes.c_uint32()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(target), ctypes.byref(pid))
                if not user32.IsWindow(ctypes.c_void_p(target)) or pid.value != self._last_external_pid:
                    raise ValueError("window closed or replaced")
                user32.SetForegroundWindow(ctypes.c_void_p(target))
            except Exception:
                self._copy_scan_target_error()
                return
            def run_if_focused():
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                if not self._is_quitting and int(user32.GetForegroundWindow() or 0) == target:
                    self._run_macro(macro)
                elif not self._is_quitting:
                    self._copy_scan_target_error()
            QTimer.singleShot(100, run_if_focused)

        def _copy_scan_from_button(self) -> None:
            target = self._last_external_hwnd
            if sys.platform != "win32" or not target:
                self._copy_scan_target_error()
                return
            try:
                user32 = ctypes.windll.user32
                pid = ctypes.c_uint32()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(target), ctypes.byref(pid))
                if not user32.IsWindow(ctypes.c_void_p(target)) or pid.value != self._last_external_pid:
                    raise ValueError("window closed or replaced")
                user32.SetForegroundWindow(ctypes.c_void_p(target))
            except Exception:
                self._copy_scan_target_error()
                return
            def run_if_focused() -> None:
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                if not self._is_quitting and int(user32.GetForegroundWindow() or 0) == target:
                    self._start_copy_selection(auto_detect=True)
                elif not self._is_quitting:
                    self._copy_scan_target_error()
            QTimer.singleShot(100, run_if_focused)

        def _save_copy_scan_shortcut(self) -> None:
            value = self.edit_copy_scan_shortcut.text().strip()
            mapping = self._config.macro_shortcuts
            if value and (not normalize_shortcut(value) or shortcut_conflict(mapping, COPY_SCAN_SHORTCUT_ID, value)):
                self.edit_copy_scan_shortcut.setText(mapping.get(COPY_SCAN_SHORTCUT_ID, ""))
                QMessageBox.warning(self, tr("app_title", self._lang), tr("shortcut_conflict", self._lang))
                return
            if value:
                mapping[COPY_SCAN_SHORTCUT_ID] = value
            else:
                mapping.pop(COPY_SCAN_SHORTCUT_ID, None)
            enabled = enable_saved_shortcuts_if_unconfigured(self._config)
            self._storage.save_config(self._config)
            if enabled:
                self.cmb_shortcut_mode.blockSignals(True)
                self.cmb_shortcut_mode.setCurrentIndex(self.cmb_shortcut_mode.findData(self._config.macro_shortcut_mode))
                self.cmb_shortcut_mode.blockSignals(False)
                self._configure_shortcut_listener()

        def _show_copy_candidates(self, candidates: Any) -> None:
            valid = [item for item in candidates if isinstance(item, dict) and str(item.get("phone") or "").strip()][:4]
            if len(valid) < 2:
                return
            dlg = QDialog(self)
            dlg.setWindowTitle(tr("copy_scan_candidates", self._lang))
            layout = QVBoxLayout(dlg)
            for item in valid:
                number = str(item.get("phone") or "").strip()
                button = QPushButton(number)
                def choose(_checked: bool = False, candidate: Dict[str, Any] = item, phone: str = number) -> None:
                    normalized = normalize_phone_number(phone, country_code=self._config.country_code or "249") or phone
                    self._automator.backend.set_clipboard(normalized)
                    bbox = candidate.get("bbox")
                    if self._config.show_scan_highlight and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                        self._bridge.highlight_bbox.emit(*(int(v) for v in bbox))
                    if self._bt_server.is_connected:
                        self._bt_server.send({"type": "COPY_SUCCESS", "text": normalized, "phone": normalized,
                                              "raw": str(candidate.get("raw") or phone), "normalized": True, "source": "picker"})
                    self._append_log(tr("log_copied_screen", self._lang, text=normalized))
                    dlg.accept()
                button.clicked.connect(choose)
                layout.addWidget(button)
            cancel = QPushButton(tr("btn_cancel", self._lang))
            cancel.clicked.connect(dlg.reject)
            layout.addWidget(cancel)
            dlg.exec()

        def _start_copy_selection(self, session: Optional[BluetoothSession] = None,
                                  request_id: Any = None, auto_detect: bool = True) -> None:
            """Shared asynchronous path for the phone, desktop button and shortcut."""
            if self._text_expanding.is_set():
                self._bridge.log_line.emit("Text shortcut is running")
                return
            if self._super_controller is not None and self._super_controller.is_running:
                self._bridge.log_line.emit("Super is running")
                return
            def send_copy_result(payload: Dict[str, Any]) -> None:
                if session is not None:
                    if not getattr(session, "_closed", False):
                        session.send_json(payload)
                elif self._bt_server.is_connected:
                    self._bt_server.send(payload)

            with self._copy_lock:
                if self._copy_in_flight:
                    return
                self._copy_in_flight = True

            def _run_copy_worker() -> None:
                try:
                    result = self._automator.copy_selection(auto_detect=auto_detect)
                    if result["ok"]:
                        bbox = result.get("bbox")
                        if self._config.show_scan_highlight and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                            self._bridge.highlight_bbox.emit(int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))
                        source = str(result.get("source") or "selection")
                        candidates = result.get("candidates")
                        payload: Dict[str, Any] = {
                            "type": "COPY_SUCCESS",
                            "requestId": request_id,
                            "text": result["text"],
                            "phone": result["phone"] or result["text"],
                            "raw": result["raw"],
                            "normalized": result["normalized"],
                            "source": source,
                        }
                        if isinstance(candidates, list) and candidates:
                            payload["candidates"] = candidates
                            if session is None and len(candidates) > 1:
                                self._bridge.copy_candidates.emit(candidates)
                        send_copy_result(payload)
                        log_key = "log_copied_screen" if source == "screen" else "log_copied"
                        self._bridge.log_line.emit(tr(log_key, self._lang, text=result["text"]))
                    else:
                        err_code = str(result.get("error_code") or "")
                        if err_code == "NO_PHONE_ON_SCREEN":
                            cc = self._config.country_code or "249"
                            report = get_last_scan_report()
                            self._bridge.log_line.emit(tr("log_copied_diag", self._lang, summary=report.summary()))
                            if not report.ocr_languages and report.uia_nodes == 0:
                                err_code = "NO_OCR_LANGUAGE"
                                err_text = tr("log_copied_no_ocr", self._lang, cc=cc)
                            else:
                                err_text = tr("log_copied_no_phone", self._lang, cc=cc)
                        else:
                            err_text = tr("log_copied_empty", self._lang)
                        fail_payload: Dict[str, Any] = {
                            "type": "COMMAND_RESULT",
                            "command": "COPY_SELECTION",
                            "requestId": request_id,
                            "ok": False,
                            "unchanged": bool(result.get("unchanged", False)),
                            "error": err_text,
                        }
                        if err_code:
                            fail_payload["code"] = err_code
                        send_copy_result(fail_payload)
                        self._bridge.log_line.emit(err_text)
                except Exception as exc:
                    _record_handled_exception("copy_selection_worker", exc)
                    try:
                        send_copy_result({
                            "type": "COMMAND_RESULT", "command": "COPY_SELECTION",
                            "requestId": request_id, "ok": False,
                            "error": tr("log_copied_empty", self._lang),
                        })
                    except Exception:
                        pass
                finally:
                    with self._copy_lock:
                        self._copy_in_flight = False

            threading.Thread(target=_run_copy_worker, name="zoltool-copy-worker", daemon=True).start()

        # --- Bluetooth incoming commands ---
        def _handle_bt_message_thread(self, msg: Dict[str, Any], session: BluetoothSession) -> None:
            """Called from the Bluetooth worker thread. Low-latency input runs immediately."""
            mtype = str(msg.get("type") or "").strip().upper()
            req_id = msg.get("requestId")

            if self._text_expanding.is_set() and mtype == "STOP_MACRO":
                self._text_cancel.set()
                return

            if self._text_expanding.is_set() and mtype in {
                    "MOUSE_MOVE", "MOUSE_CLICK", "LEFT_CLICK", "RIGHT_CLICK", "DOUBLE_CLICK", "SCROLL",
                    "COPY_SELECTION", "COPY_PHONE", "PASTE_CLIPBOARD", "PASTE_LAST_COPIED", "PASTE_TEXT",
                    "LIVE_TEXT_EDIT", "TYPE_TEXT", "HOTKEY", "RUN_MACRO", "RUN_SUPER"}:
                session.send_json({"type": "COMMAND_RESULT", "command": mtype, "requestId": req_id,
                                   "ok": False, "error": "Text shortcut is running"})
                return

            if mtype == "SUPER_CHOICE":
                controller = self._super_controller
                if controller is not None:
                    controller.choose(str(msg.get("promptId") or ""), _safe_int(msg.get("index"), -1))
                return
            if mtype == "STOP_MACRO" and self._super_controller is not None and self._super_controller.is_running:
                self._super_controller.stop()
                return
            if self._super_controller is not None and self._super_controller.is_running and mtype in {
                    "MOUSE_MOVE", "MOUSE_CLICK", "LEFT_CLICK", "RIGHT_CLICK", "DOUBLE_CLICK", "SCROLL",
                    "COPY_SELECTION", "COPY_PHONE", "SELECT_COPIED_PHONE", "PASTE_CLIPBOARD", "PASTE_LAST_COPIED",
                    "PASTE_TEXT", "LIVE_TEXT_EDIT", "TYPE_TEXT", "HOTKEY", "RUN_MACRO", "RUN_SUPER"}:
                session.send_json({"type": "COMMAND_RESULT", "command": mtype, "ok": False, "error": "Super is running"})
                return
            if mtype == "MOUSE_MOVE":
                self._automator.move_mouse(
                    _safe_float(msg.get("dx")),
                    _safe_float(msg.get("dy")),
                    sensitivity=self._config.mouse_sensitivity,
                )
                return

            if mtype in ("MOUSE_CLICK", "LEFT_CLICK", "RIGHT_CLICK", "DOUBLE_CLICK"):
                if mtype == "RIGHT_CLICK":
                    btn, dbl = "right", False
                elif mtype == "DOUBLE_CLICK":
                    btn, dbl = "left", True
                elif mtype == "LEFT_CLICK":
                    btn, dbl = "left", False
                else:
                    btn = str(msg.get("button") or "left").lower()
                    dbl = bool(msg.get("doubleClick", False))
                self._automator.click(button=btn, double=dbl)
                if btn == "left" and not dbl and msg.get("probeEditable") is True:
                    request_probe(session, req_id)
                return

            if mtype == "SCROLL":
                dispatch_phone_scroll(self._automator, self._rec_runner,
                                      _safe_int(msg.get("dx")), _safe_int(msg.get("dy")))
                return

            if mtype == "STOP_MACRO":
                self._automator.stop_macro()
                return

            if mtype in ("COPY_SELECTION", "COPY_PHONE"):
                self._start_copy_selection(session=session, request_id=req_id, auto_detect=bool(msg.get("autoDetect", True)))
                return

            if mtype == "SELECT_COPIED_PHONE":
                raw_phone = str(msg.get("phone") or msg.get("text") or "").strip()
                cc = self._config.country_code or "249"
                norm = normalize_phone_number(raw_phone, country_code=cc) or raw_phone
                if norm:
                    self._automator.backend.set_clipboard(norm)
                    bbox = msg.get("bbox")
                    if self._config.show_scan_highlight and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                        self._bridge.highlight_bbox.emit(int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))
                    session.send_json({
                        "type": "COPY_SUCCESS",
                        "requestId": req_id,
                        "text": norm,
                        "phone": norm,
                        "raw": str(msg.get("raw") or raw_phone),
                        "normalized": True,
                        "source": "picker",
                    })
                    self._bridge.log_line.emit(tr("log_copied_screen", self._lang, text=norm))
                else:
                    session.send_json({
                        "type": "COMMAND_RESULT",
                        "command": "SELECT_COPIED_PHONE",
                        "requestId": req_id,
                        "ok": False,
                        "error": tr("log_copied_empty", self._lang),
                    })
                return

            if mtype == "SET_AUTO_WRAP":
                enabled = bool(msg.get("enabled", False))
                self._bridge.genesys_set_enabled.emit(enabled)
                session.send_json({
                    "type": "COMMAND_RESULT",
                    "command": "SET_AUTO_WRAP",
                    "requestId": req_id,
                    "ok": True,
                    "enabled": enabled,
                })
                return

            if mtype == "RUN_WRAP_UP":
                mode = "silent" if str(msg.get("mode") or "silent").lower() == "silent" else "disconnected"
                if hasattr(self, "_genesys_watcher"):
                    def _reply(res: WrapUpResult) -> None:
                        session.send_json({
                            "type": "COMMAND_RESULT",
                            "command": "RUN_WRAP_UP",
                            "requestId": req_id,
                            "ok": bool(res.ok),
                            "mode": res.mode,
                            "code": res.code,
                            "message": res.message,
                            "error": "" if res.ok else res.message,
                        })

                    self._genesys_watcher.trigger_manual_wrap_up(mode=mode, on_done=_reply)
                else:
                    session.send_json({
                        "type": "COMMAND_RESULT",
                        "command": "RUN_WRAP_UP",
                        "requestId": req_id,
                        "ok": False,
                        "error": "Genesys helper unavailable.",
                    })
                return

            if mtype in ("PASTE_CLIPBOARD", "PASTE_LAST_COPIED"):
                self._automator.paste_text(None, normalize_phone_clipboard=True)
                session.send_json({"type": "COMMAND_RESULT", "command": "PASTE_TEXT", "requestId": req_id, "ok": True})
                return

            if mtype == "PASTE_TEXT":
                text = msg.get("text")
                has_explicit_text = text is not None and str(text) != ""
                norm_clip = bool(msg.get("normalizePhone", self._automator.normalize_phone))
                self._automator.paste_text(
                    str(text) if has_explicit_text else None,
                    normalize_phone_clipboard=(norm_clip and not has_explicit_text),
                )
                session.send_json({"type": "COMMAND_RESULT", "command": "PASTE_TEXT", "requestId": req_id, "ok": True})
                return

            if mtype == "LIVE_TEXT_EDIT":
                self._automator.live_text_edit(_safe_int(msg.get("backspaces")), str(msg.get("text") or ""))
                return

            if mtype == "TYPE_TEXT":
                self._automator.type_text(str(msg.get("text") or ""))
                session.send_json({"type": "COMMAND_RESULT", "command": "TYPE_TEXT", "requestId": req_id, "ok": True})
                return

            if mtype == "HOTKEY":
                keys = msg.get("keys") if isinstance(msg.get("keys"), list) else str(msg.get("text") or "")
                self._automator.hotkey(keys)
                session.send_json({"type": "COMMAND_RESULT", "command": "HOTKEY", "requestId": req_id, "ok": True})
                return

            # Route UI-affecting commands safely to the Qt main thread.
            self._bridge.bt_ui_message.emit(msg)

        def _on_bt_ui_message(self, msg: Dict[str, Any]) -> None:
            try:
                self._dispatch_bt_ui_message(msg)
            except Exception as exc:
                self._append_log(f"Command error: {exc}")

        def _dispatch_bt_ui_message(self, msg: Dict[str, Any]) -> None:
            mtype = str(msg.get("type") or "").strip().upper()
            req_id = msg.get("requestId")

            if mtype == "VOICE_LIST":
                self._push_voice_clips()
                self._push_voice_state(force=True)
                return
            if mtype == "VOICE_COMMAND":
                action = str(msg.get("action") or "").lower()
                try:
                    voice = self._voice()
                    if action == "play": voice.play(str(msg.get("id") or ""))
                    elif action == "pause": voice.pause()
                    elif action == "resume": voice.resume()
                    elif action == "stop": voice.stop()
                    else: raise ValueError("Unknown voice action")
                    self._hide_voice_for_playback()
                    self._bt_server.send({"type": "VOICE_RESULT", "action": action, "ok": True})
                    self._push_voice_state(force=True)
                except Exception as exc:
                    self._bt_server.send({"type": "VOICE_RESULT", "action": action, "ok": False, "error": str(exc)})
                    self._push_voice_state(force=True)
                return
            if mtype == "RUN_SUPER":
                item = next((x for x in self._supers if x.id == str(msg.get("id") or "")), None)
                if item is not None:
                    self._start_super(item, from_phone=True)
                else:
                    self._bt_server.send({"type": "COMMAND_RESULT", "command": "RUN_SUPER", "ok": False, "error": "Super button not found"})
                return
            if mtype == "RUN_MACRO":
                raw_macro = msg.get("macro")
                macro = None
                if isinstance(raw_macro, dict):
                    macro = CustomMacro.from_dict(raw_macro)
                else:
                    macro_id = str(msg.get("macroId") or "")
                    macro = self._storage.get_macro(macro_id)
                if macro is not None:
                    self._run_macro(macro)
                else:
                    self._bt_server.send({
                        "type": "COMMAND_RESULT",
                        "command": "RUN_MACRO",
                        "requestId": req_id,
                        "ok": False,
                        "error": "Macro not found",
                    })
                return

            if mtype == "SYNC_MACROS":
                mode = str(msg.get("mode") or "").lower()
                incoming_device_id = str(msg.get("deviceId") or msg.get("device_id") or "").strip()
                raw_list = msg.get("macros")
                updated, accepted, should_push = self._storage.resolve_phone_sync(
                    raw_list,
                    mode=mode,
                    expected_device_id=self._config.device_id,
                    incoming_device_id=incoming_device_id,
                )
                if accepted:
                    self._macros = updated
                    self._render_macros()
                    self._append_log(tr("log_synced_from_phone", self._lang, count=len(updated)))
                else:
                    self._append_log(tr("log_sync_rejected_stale", self._lang))
                    if should_push:
                        self._push_macros_to_phone(mode="replace")
                return

            if mtype == "SET_SUPER_RECOVERY":
                if isinstance(msg.get("enabled"), bool):
                    self._set_super_recovery(msg["enabled"])
                return

            if mtype == "GET_MACROS":
                self._bt_server.send(
                    MacroStorage.build_sync_payload(
                        self._macros,
                        mode="replace",
                        device_id=self._config.device_id,
                    )
                )
                return

            if mtype == "PICK_COORDINATE":
                step_index = int(msg.get("stepIndex") or 0)
                self._append_log(tr("log_remote_pick", self._lang, step=step_index + 1))
                self._start_remote_single_pick(str(req_id) if req_id is not None else None, step_index)
                return

            if mtype == "CANCEL_PICK_COORDINATE":
                if self._picker_overlay is not None:
                    self._picker_overlay.hide()
                    self._picker_overlay = None
                self._remote_pick_req = None
                return

            if mtype == "START_RECORDING":
                rec_mode = str(msg.get("mode") or "live").lower()
                if rec_mode not in ("live", "pick"):
                    rec_mode = "live"
                self._append_log(tr("log_remote_record", self._lang, mode=rec_mode))
                self._start_remote_recording(str(req_id) if req_id is not None else None, rec_mode)
                return

            if mtype == "STOP_RECORDING":
                cancel = bool(msg.get("cancel", False))
                if self._rec_runner is not None:
                    self._finish_live_recording(cancelled=cancel)
                elif self._picker_overlay is not None and self._remote_rec_req is not None:
                    if cancel:
                        self._picker_overlay._cancel()
                    else:
                        self._picker_overlay._finish()
                return

        # --- Macros CRUD & Rendering ---
        def _push_genesys_state_to_phone(self, snap: Optional[Dict[str, Any]] = None) -> None:
            if not hasattr(self, "_bt_server") or not self._bt_server.is_connected:
                return
            data = snap if isinstance(snap, dict) else (
                self._genesys_watcher.snapshot() if hasattr(self, "_genesys_watcher") else {
                    "enabled": False,
                    "dryRun": False,
                    "state": STATE_DISABLED,
                }
            )
            self._bt_server.send({
                "type": "AUTO_WRAP_STATE",
                "enabled": bool(data.get("enabled", False)),
                "dryRun": bool(data.get("dryRun", False)),
                "state": str(data.get("state", STATE_DISABLED)),
            })

        def _sync_genesys_widgets_from_cfg(self) -> None:
            if not hasattr(self, "chk_genesys_dry_run"):
                return
            cfg = getattr(self, "_genesys_cfg", GenesysConfig.from_dict(self._config.genesys))
            self._genesys_loading = True
            try:
                self.chk_genesys_manual.setChecked(cfg.manual_points)
                self.chk_genesys_dry_run.setChecked(cfg.dry_run)
                self.chk_genesys_done.setChecked(cfg.auto_click_done)
                self.edit_genesys_filter.setText(cfg.window_filter)
                self.spin_genesys_min.setValue(cfg.min_drop_seconds)
                self.spin_genesys_max.setValue(cfg.max_drop_seconds)
                self.spin_genesys_grace.setValue(cfg.grace_delay_seconds)
                self.edit_genesys_disc_code.setText(cfg.disconnected_code)
                self.edit_genesys_silent_code.setText(cfg.silent_code)
            finally:
                self._genesys_loading = False
            self._render_genesys_state()

        def _render_genesys_state(self, snap: Optional[Dict[str, Any]] = None) -> None:
            if not hasattr(self, "btn_genesys_toggle"):
                return
            lang = self._lang
            cfg = getattr(self, "_genesys_cfg", GenesysConfig.from_dict(self._config.genesys))
            data = snap if isinstance(snap, dict) else (
                self._genesys_watcher.snapshot() if hasattr(self, "_genesys_watcher") else {
                    "enabled": cfg.enabled,
                    "state": STATE_DISABLED,
                    "elapsed": 0,
                    "maxDrop": cfg.max_drop_seconds,
                }
            )
            enabled = bool(data.get("enabled", cfg.enabled))
            state = str(data.get("state", STATE_DISABLED))
            elapsed = int(round(float(data.get("elapsed", 0))))
            max_drop = int(round(float(data.get("maxDrop", cfg.max_drop_seconds))))

            self.btn_genesys_toggle.setText(tr("genesys_toggle_on" if enabled else "genesys_toggle_off", lang))
            if self._last_genesys_toggle_key != enabled:
                self._last_genesys_toggle_key = enabled
                if enabled:
                    self.btn_genesys_toggle.setStyleSheet(
                        "QPushButton { background-color: #059669; color: #FFFFFF; border: 1px solid #10B981; "
                        "border-radius: 8px; font-weight: 700; font-size: 11.5px; padding: 0 8px; }"
                        "QPushButton:hover { background-color: #10B981; }"
                    )
                else:
                    self.btn_genesys_toggle.setStyleSheet(
                        "QPushButton { background-color: #DC2626; color: #FFFFFF; border: 1px solid #EF4444; "
                        "border-radius: 8px; font-weight: 700; font-size: 11.5px; padding: 0 8px; }"
                        "QPushButton:hover { background-color: #EF4444; }"
                    )

            key = f"genesys_state_{state}"
            try:
                badge_text = tr(key, lang, elapsed=elapsed, max=max_drop)
            except Exception:
                badge_text = state
            self.lbl_genesys_state.setText(badge_text)
            monitor = str(data.get("monitorStatus", "waiting")) if enabled else "off"
            self.lbl_genesys_monitor.setText(tr("genesys_monitor_" + monitor, lang))
            if state in (STATE_ARMED, STATE_GRACE_WAIT, STATE_WRAPPING_UP):
                badge_key = "amber"
            elif state == STATE_AGENT_OWNED:
                badge_key = "blue"
            elif enabled:
                badge_key = "green"
            else:
                badge_key = "red"
            if self._last_genesys_badge_key != badge_key:
                self._last_genesys_badge_key = badge_key
                badge_styles = {
                    "amber": "background: rgba(245,158,11,0.20); color: #F59E0B; border-radius: 8px; padding: 2px 8px; font-size: 10.5px; font-weight: 700;",
                    "blue": "background: rgba(56,189,248,0.20); color: #38BDF8; border-radius: 8px; padding: 2px 8px; font-size: 10.5px; font-weight: 700;",
                    "green": "background: rgba(16,185,129,0.20); color: #10B981; border-radius: 8px; padding: 2px 8px; font-size: 10.5px; font-weight: 700;",
                    "red": "background: rgba(239,68,68,0.18); color: #EF4444; border-radius: 8px; padding: 2px 8px; font-size: 10.5px; font-weight: 700;",
                }
                self.lbl_genesys_state.setStyleSheet(badge_styles[badge_key])

            def point_text(pt: Optional[Tuple[int, int]]) -> str:
                return f"{pt[0]}, {pt[1]}" if pt is not None else "—"
            points = tr("genesys_points_status", lang, search=point_text(cfg.search_box_pt),
                        item=point_text(cfg.suggestion_pt), done=point_text(cfg.done_btn_pt))
            missing = cfg.manual_points and (not cfg.search_box_pt or not cfg.suggestion_pt or
                                              (cfg.auto_click_done and not cfg.done_btn_pt))
            self.lbl_genesys_cal_status.setText(points + ("\n" + tr("genesys_points_missing", lang) if missing else ""))

        def _commit_genesys_cfg(self, *, save: bool = True) -> None:
            self._config.genesys = self._genesys_cfg.to_dict()
            if save:
                self._storage.save_config(self._config)
            if hasattr(self, "_genesys_watcher"):
                self._genesys_watcher.update_config(self._genesys_cfg)
            self._render_genesys_state()

        def _set_genesys_enabled(self, enabled: bool, *, from_phone: bool = False) -> None:
            _ = from_phone
            enabled = bool(enabled)
            if not hasattr(self, "_genesys_cfg"):
                self._genesys_cfg = GenesysConfig.from_dict(self._config.genesys)
            if self._genesys_cfg.enabled == enabled:
                self._render_genesys_state()
                self._push_genesys_state_to_phone()
                return
            self._genesys_cfg.enabled = enabled
            self._commit_genesys_cfg(save=True)
            self._push_genesys_state_to_phone()
            self._append_log(tr("genesys_toggled_on_log" if enabled else "genesys_toggled_off_log", self._lang))

        def _save_genesys_settings(self, *_args: Any) -> None:
            if getattr(self, "_genesys_loading", False) or not hasattr(self, "_genesys_cfg"):
                return
            min_s = float(self.spin_genesys_min.value())
            max_s = max(min_s + 0.5, float(self.spin_genesys_max.value()))
            if abs(max_s - float(self.spin_genesys_max.value())) > 0.05:
                self._genesys_loading = True
                try:
                    self.spin_genesys_max.setValue(max_s)
                finally:
                    self._genesys_loading = False
            self._genesys_cfg.manual_points = self.chk_genesys_manual.isChecked()
            self._genesys_cfg.dry_run = self.chk_genesys_dry_run.isChecked()
            self._genesys_cfg.auto_click_done = self.chk_genesys_done.isChecked()
            self._genesys_cfg.window_filter = self.edit_genesys_filter.text().strip() or self._genesys_cfg.window_filter
            self._genesys_cfg.min_drop_seconds = min_s
            self._genesys_cfg.max_drop_seconds = max_s
            self._genesys_cfg.grace_delay_seconds = float(self.spin_genesys_grace.value())
            self._genesys_cfg.disconnected_code = (
                self.edit_genesys_disc_code.text().strip() or self._genesys_cfg.disconnected_code
            )
            self._genesys_cfg.silent_code = self.edit_genesys_silent_code.text().strip() or self._genesys_cfg.silent_code
            self._commit_genesys_cfg(save=True)

        def _pick_genesys_point(self, field_name: str, label_key: str) -> None:
            def _picked(x: Optional[int], y: Optional[int]) -> None:
                if x is None or y is None or not hasattr(self, "_genesys_cfg"):
                    return
                setattr(self._genesys_cfg, field_name, (int(x), int(y)))
                self._commit_genesys_cfg(save=True)
                self._append_log(tr("genesys_cal_saved", self._lang, name=tr(label_key, self._lang), x=x, y=y))

            self._run_single_picker_callback(_picked)

        def _clear_genesys_points(self) -> None:
            if not hasattr(self, "_genesys_cfg"):
                return
            for attr in ("disconnect_pt", "wrapup_btn_pt", "search_box_pt", "suggestion_pt", "done_btn_pt"):
                setattr(self._genesys_cfg, attr, None)
            self._commit_genesys_cfg(save=True)
            self._append_log(tr("genesys_cal_cleared", self._lang))

        def _trigger_genesys_silent_local(self) -> None:
            if hasattr(self, "_genesys_watcher"):
                self._genesys_watcher.trigger_manual_wrap_up(mode="silent")

        def _trigger_genesys_disconnected_local(self) -> None:
            if hasattr(self, "_genesys_watcher"):
                self._genesys_watcher.trigger_manual_wrap_up(mode="disconnected")

        def _on_genesys_state_changed(self, snap: Dict[str, Any]) -> None:
            self._render_genesys_state(snap)
            self._push_genesys_state_to_phone(snap)

        def _on_genesys_wrap_result(self, res: WrapUpResult) -> None:
            prefix = "[Genesys OK]" if res.ok else "[Genesys]"
            self._append_log(f"{prefix} {res.message}")
            if res.automatic and hasattr(self, "_bt_server") and self._bt_server.is_connected:
                self._bt_server.send({"type": "AUTO_WRAP_RESULT", "ok": res.ok,
                                      "dryRun": res.dry_run, "message": res.message})

        def _push_super_buttons(self) -> None:
            if self._bt_server.is_connected:
                self._bt_server.send({"type": "SUPER_BUTTONS", "buttons": [{"id": x.id, "name": x.name} for x in self._supers]})

        def _voice_shortcut_snapshot(self):
            from voice_shortcuts import available_voice_shortcuts
            _, existing, blocked = self._shortcut_snapshot()
            clips = [{"id": key, "shortcut": value} for key, value in self._voice_shortcut_map.items()]
            mapping = available_voice_shortcuts(clips, existing.values())
            # Voice does not block or depend on a running macro or Super.
            return "f8", mapping, self._is_quitting or self._rec_runner is not None or self._picker_overlay is not None

        def _refresh_voice_shortcuts(self):
            try:
                self._voice_shortcut_map = {c['id']: c['shortcut'] for c in self._voice().list_clips() if c.get('shortcut')}
                self._voice_shortcut_map.update({'__voice_' + action + '__': key for action, key in self._voice().control_shortcuts().items()})
                if self._voice_shortcut_map:
                    self._voice_shortcut_listener.start()
                else:
                    self._voice_shortcut_listener.stop()
            except Exception as exc:
                self._voice_shortcut_map = {}
                self._voice_shortcut_listener.stop()
                self._append_log(f"Voice shortcuts unavailable: {exc}")

        def _run_voice_shortcut(self, clip_id, hwnd):
            # Runs on the shortcut worker; playback never opens a desktop UI.
            try:
                if clip_id in self._voice_shortcut_snapshot()[1]:
                    if clip_id in ('__voice_pause__', '__voice_resume__', '__voice_stop__'):
                        action = clip_id[len('__voice_'):-2]
                        getattr(self._voice(), action)()
                    else:
                        self._voice().play(clip_id)
                    self._bridge.voice_hide.emit()
            except Exception as exc:
                self._voice()._log.warning('Voice shortcut failed: %s', exc)

        def _hide_voice_for_playback(self):
            if self._voice_dialog is not None and not self._voice().audio.recording_pending():
                self._voice_dialog.hide()

        def _voice(self):
            from voice_service import VoiceService
            if self._voice_service is None:
                self._voice_service = VoiceService(self._storage.data_dir / "voice")
            return self._voice_service

        def _push_voice_state(self, force=False) -> None:
            if not self._bt_server.is_connected:
                self._last_voice_status = None
                return
            voice = self._voice()
            route, detail = voice.routing_state()
            state = voice.audio.mixer.state
            snap = (route, state, voice.audio.status()[0], detail[:500], voice.auto_status()[1][:100])
            if force or snap != self._last_voice_status:
                if route == 'error' and snap != self._last_voice_status:
                    voice._log.warning('Route error: %s', detail)
                self._last_voice_status = snap
                self._bt_server.send({'type': 'VOICE_STATE', 'route': route, 'playback': state,
                                      'recording': snap[2], 'error': snap[3], 'microphone': snap[4]})

        def _push_voice_clips(self) -> None:
            if self._bt_server.is_connected:
                self._bt_server.send({"type": "VOICE_CLIPS", "clips": self._voice().list_clips()[:200]})

        def _open_voice(self) -> None:
            from voice_ui import VoiceDialog
            if self._voice_dialog is None:
                self._voice_dialog = VoiceDialog(self._voice(), self, on_clips_changed=self._push_voice_clips,
                    other_shortcuts=lambda: self._shortcut_snapshot()[1].values(),
                    on_shortcuts_changed=self._refresh_voice_shortcuts)
            self._voice_dialog.show()
            self._voice_dialog.raise_()
            self._voice_dialog.activateWindow()

        def _open_super_manager(self) -> None:
            if self._super_load_error:
                QMessageBox.warning(self, "Super", self._super_load_error)
                return
            from super_ui import SuperEditor
            dlg = QDialog(self)
            dlg.setWindowTitle("Super")
            dlg.resize(540, 360)
            layout = QVBoxLayout(dlg)
            items = QListWidget(); layout.addWidget(items)
            def refresh():
                items.clear()
                for item in self._supers:
                    shortcut = self._config.macro_shortcuts.get(item.id, "")
                    items.addItem(item.name + (" — " + shortcut if shortcut else ""))
            def edit(existing):
                editor = SuperEditor(sequence=existing, macros=self._macros,
                    shortcut=self._config.macro_shortcuts.get(existing.id, "") if existing else "",
                    shortcut_map=self._config.macro_shortcuts, language=self._lang, parent=dlg)
                if editor.exec() != int(QDialog.DialogCode.Accepted): return
                result = editor.result_sequence
                updated = [x for x in self._supers if x.id != result.id] + [result]
                try: self._super_storage.save(updated)
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(dlg, "Super", str(exc)); return
                self._supers = updated
                if editor.result_shortcut: self._config.macro_shortcuts[result.id] = editor.result_shortcut
                else: self._config.macro_shortcuts.pop(result.id, None)
                enabled = enable_saved_shortcuts_if_unconfigured(self._config)
                self._storage.save_config(self._config)
                if enabled:
                    self.cmb_shortcut_mode.blockSignals(True)
                    self.cmb_shortcut_mode.setCurrentIndex(self.cmb_shortcut_mode.findData(self._config.macro_shortcut_mode))
                    self.cmb_shortcut_mode.blockSignals(False)
                    self._configure_shortcut_listener()
                refresh(); self._refresh_overview(); self._push_super_buttons()
            def chosen():
                n = items.currentRow()
                return self._supers[n] if 0 <= n < len(self._supers) else None
            def remove():
                item = chosen()
                if item is None or QMessageBox.question(dlg, "Super", item.name + "?") != QMessageBox.StandardButton.Yes: return
                updated = [x for x in self._supers if x.id != item.id]
                try: self._super_storage.save(updated)
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(dlg, "Super", str(exc)); return
                self._supers = updated
                self._config.macro_shortcuts.pop(item.id, None)
                self._storage.save_config(self._config)
                refresh(); self._refresh_overview(); self._push_super_buttons()
            def run_selected():
                item = chosen()
                if item is not None:
                    dlg.accept()
                    self._run_super_from_button(item)
            row = QHBoxLayout()
            ar = self._lang == "ar"
            for label, action in [("إضافة زر مركّب" if ar else "Add", lambda: edit(None)),
                                  ("تعديل" if ar else "Edit", lambda: edit(chosen()) if chosen() else None),
                                  ("حذف" if ar else "Delete", remove),
                                  ("اختبار" if ar else "Test", run_selected),
                                  ("إيقاف" if ar else "Stop", lambda: self._super_controller.stop() if self._super_controller else None)]:
                button = QPushButton(label); button.clicked.connect(action); row.addWidget(button)
            layout.addLayout(row); refresh(); dlg.exec()

        def _run_super_from_button(self, sequence: SuperSequence) -> None:
            target = self._last_external_hwnd
            if sys.platform != "win32" or not target:
                self._copy_scan_target_error(); return
            try:
                user32 = ctypes.windll.user32
                pid = ctypes.c_uint32()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(target), ctypes.byref(pid))
                if not user32.IsWindow(ctypes.c_void_p(target)) or pid.value != self._last_external_pid:
                    raise ValueError("window closed")
                user32.SetForegroundWindow(ctypes.c_void_p(target))
            except Exception:
                self._copy_scan_target_error(); return
            def go():
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                if not self._is_quitting and int(user32.GetForegroundWindow() or 0) == target:
                    self._start_super(sequence, from_phone=False)
                elif not self._is_quitting: self._copy_scan_target_error()
            QTimer.singleShot(100, go)

        def _start_super(self, sequence: SuperSequence, from_phone: bool) -> None:
            if (self._super_controller is not None and self._super_controller.is_running) or self._automator.is_running or self._copy_in_flight or self._rec_runner is not None or self._text_expanding.is_set():
                self._append_log("Super: automation busy")
                self._bt_server.send({"type": "COMMAND_RESULT", "command": "RUN_SUPER", "ok": False, "error": "Automation busy"})
                return
            macros = copy.deepcopy(self._macros)
            self._super_phone_origin = from_phone
            def copied(text):
                if self._bt_server.is_connected:
                    self._bt_server.send({"type": "COPY_SUCCESS", "text": text, "phone": text, "normalized": False, "source": "super"})
            beta_enabled = self._config.super_recovery_beta
            def factory(**kwargs):
                probe = None
                if beta_enabled:
                    from super_screen_probe import ForegroundScreenProbe
                    probe = ForegroundScreenProbe()
                return make_executor(self._automator, macros, sequence, on_copied=copied, recovery_probe=probe, **kwargs)
            def candidates(prompt, values):
                if from_phone:
                    if not self._bt_server.send({"type": "SUPER_CANDIDATES", "promptId": prompt, "candidates": list(values)}):
                        self._super_controller.stop()
                else: self._bridge.super_prompt.emit(prompt, values)
            controller = SuperController(factory, self._bridge.super_status.emit, candidates)
            self._super_controller = controller
            controller.start(sequence)

        def _on_super_prompt(self, prompt: str, values: Any) -> None:
            controller = self._super_controller
            if controller is None or not controller.is_running: return
            target, pid = self._last_external_hwnd, self._last_external_pid
            dlg = QDialog(self); dlg.setWindowTitle("Super — " + tr("copy_scan_candidates", self._lang))
            layout = QVBoxLayout(dlg)
            for index, candidate in enumerate(values):
                btn = QPushButton(str(candidate.get("phone") or ""))
                def choose(_checked=False, idx=index):
                    dlg.done(idx + 1)
                btn.clicked.connect(choose); layout.addWidget(btn)
            cancel = QPushButton(tr("btn_cancel", self._lang)); cancel.clicked.connect(dlg.reject); layout.addWidget(cancel)
            guard = QTimer(dlg)
            guard.setInterval(200)
            guard.timeout.connect(lambda: dlg.reject() if not controller.is_running else None)
            guard.start()
            choice = dlg.exec() - 1
            if choice < 0:
                controller.stop(); return
            if sys.platform == "win32":
                try:
                    user32 = ctypes.windll.user32
                    p = ctypes.c_uint32()
                    user32.GetWindowThreadProcessId(ctypes.c_void_p(target), ctypes.byref(p))
                    if not target or p.value != pid or not user32.IsWindow(ctypes.c_void_p(target)):
                        controller.stop(); return
                    user32.SetForegroundWindow(ctypes.c_void_p(target))
                    user32.GetForegroundWindow.restype = ctypes.c_void_p
                    if int(user32.GetForegroundWindow() or 0) != target:
                        controller.stop(); return
                except Exception:
                    controller.stop(); return
            controller.choose(prompt, choice)

        def _on_super_status(self, sequence: SuperSequence, status: Any) -> None:
            converted = MacroRunStatus(sequence.id, sequence.name, status.state, status.step_index, status.total_steps, 0, status.message)
            self._on_macro_status(converted)

        def _push_macros_to_phone(self, mode: str = "replace") -> bool:
            if not self._bt_server.is_connected:
                return False
            # Desktop is the sole source of truth: always push authoritative replace snapshots.
            sent = self._bt_server.send(
                MacroStorage.build_sync_payload(
                    self._macros,
                    mode="replace",
                    device_id=self._config.device_id,
                )
            )
            if sent:
                self._append_log(tr("log_synced_to_phone", self._lang, count=len(self._macros)))
            return sent

        def _manual_sync_to_phone(self) -> None:
            if not self._push_macros_to_phone(mode="replace"):
                QMessageBox.information(self, tr("app_title", self._lang), tr("err_not_connected", self._lang))

        def _refresh_overview(self) -> None:
            def clear(layout):
                while layout.count():
                    item = layout.takeAt(0)
                    if item.widget() is not None:
                        item.widget().deleteLater()
            def add_empty(layout, text):
                label = QLabel(text)
                label.setObjectName("Muted")
                label.setWordWrap(True)
                layout.addWidget(label)
            if not hasattr(self, "overview_macros_layout"):
                return
            clear(self.overview_macros_layout)
            clear(self.overview_super_layout)
            ar = is_rtl(self._lang)
            for macro in self._macros[:4]:
                button = QPushButton(macro.name)
                button.setObjectName("DashboardAction")
                button.setMinimumHeight(38)
                button.setToolTip(macro.name)
                button.clicked.connect(lambda _checked=False, item=macro: self._run_macro_from_dashboard(item))
                self.overview_macros_layout.addWidget(button)
            if not self._macros:
                add_empty(self.overview_macros_layout, "لا توجد ماكروهات بعد" if ar else "No macros yet")
            for sequence in self._supers[:3]:
                button = QPushButton(sequence.name)
                button.setObjectName("DashboardAction")
                button.setMinimumHeight(38)
                button.setToolTip(sequence.name)
                button.clicked.connect(lambda _checked=False, item=sequence: self._run_super_from_button(item))
                self.overview_super_layout.addWidget(button)
            if not self._supers:
                add_empty(self.overview_super_layout, "لا توجد أزرار مركّبة بعد" if ar else "No compound buttons yet")

        def _render_macros(self) -> None:
            self._refresh_overview()
            while self.macros_layout.count() > 1:
                item = self.macros_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

            self.lbl_macro_count.setText(str(len(self._macros)))
            empty = len(self._macros) == 0
            self.empty_box.setVisible(empty)
            self.macros_scroll.setVisible(not empty)
            if empty:
                return

            lang = self._lang
            for idx, macro in enumerate(self._macros):
                card = QFrame()
                card.setObjectName("MacroCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(10, 10, 10, 10)
                row.setSpacing(10)

                bar = QFrame()
                bar.setFixedSize(6, 40)
                bar.setStyleSheet(f"background-color: {macro.color_hex}; border-radius: 3px; border: none;")
                row.addWidget(bar)

                info = QVBoxLayout()
                info.setSpacing(2)
                lbl_name = QLabel(macro.name)
                lbl_name.setStyleSheet("font-size: 13.5px; font-weight: 700;")
                lbl_name.setWordWrap(True)
                if len(macro.steps) <= 1 and macro.steps:
                    first_step = macro.steps[0]
                    act_key = (
                        "act_PASTE_CLIPBOARD"
                        if (first_step.type == "PASTE_TEXT" and not first_step.text)
                        else f"act_{first_step.type}"
                    )
                    act_label = tr(act_key, lang)
                    meta = tr("macro_meta_single", lang, action=act_label)
                else:
                    meta = tr(
                        "macro_meta_steps",
                        lang,
                        count=len(macro.steps),
                        delay=format_duration(macro.total_delay_ms(), lang),
                    )
                lbl_meta = QLabel(meta)
                lbl_meta.setObjectName("Muted")
                lbl_meta.setWordWrap(True)
                info.addWidget(lbl_name)
                info.addWidget(lbl_meta)
                row.addLayout(info, 1)

                badge = QLabel(tr("badge_overlay" if macro.show_on_overlay else "badge_hidden", lang))
                badge.setObjectName("PillBadge")
                row.addWidget(badge)

                btn_run = QPushButton(tr("btn_run", lang))
                btn_run.setObjectName("SmallBtn")
                btn_run.clicked.connect(lambda _=False, m=macro: self._run_macro(m))

                btn_up = QPushButton("↑")
                btn_up.setObjectName("SmallBtn")
                btn_up.setFixedWidth(28)
                btn_up.setEnabled(idx > 0)
                btn_up.clicked.connect(lambda _=False, i=idx: self._move_macro(i, i - 1))

                btn_down = QPushButton("↓")
                btn_down.setObjectName("SmallBtn")
                btn_down.setFixedWidth(28)
                btn_down.setEnabled(idx < len(self._macros) - 1)
                btn_down.clicked.connect(lambda _=False, i=idx: self._move_macro(i, i + 1))

                btn_edit = QPushButton(tr("btn_edit", lang))
                btn_edit.setObjectName("SmallBtn")
                btn_edit.clicked.connect(lambda _=False, m=macro: self._open_editor(m))

                btn_dup = QPushButton(tr("btn_duplicate", lang))
                btn_dup.setObjectName("SmallBtn")
                btn_dup.clicked.connect(lambda _=False, mid=macro.id: self._duplicate_macro(mid))

                btn_del = QPushButton(tr("btn_delete", lang))
                btn_del.setObjectName("SmallDangerBtn")
                btn_del.clicked.connect(lambda _=False, m=macro: self._delete_macro(m))

                for b in (btn_run, btn_up, btn_down, btn_edit, btn_dup, btn_del):
                    b.setFixedHeight(28)
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    row.addWidget(b)

                self.macros_layout.insertWidget(idx, card)

        def _open_editor(self, macro: Optional[CustomMacro], prefilled: Optional[CustomMacro] = None) -> None:
            existing = self._editor_dialog
            if existing is not None:
                try:
                    if not getattr(existing, "_closed", True):
                        existing.showNormal()
                        existing.raise_()
                        existing.activateWindow()
                        return
                except RuntimeError:
                    self._editor_dialog = None

            initial = copy.deepcopy(prefilled if prefilled is not None else macro)
            try:
                dlg = MacroEditorDialog(
                    lang=self._lang,
                    macro=initial,
                    on_pick_single=self._run_single_picker_callback,
                    on_pick_multi=self._run_multi_picker_callback,
                    on_record_live=self._run_live_record_callback,
                    on_test_run=self._run_macro,
                    shortcut=self._config.macro_shortcuts.get(initial.id, "") if initial is not None else "",
                    shortcut_map={k: v for k, v in self._config.macro_shortcuts.items() if k == COPY_SCAN_SHORTCUT_ID or k in self._config.text_snippets or any(m.id == k for m in self._macros) or any(m.id == k for m in self._supers)},
                    parent=self,
                )
            except Exception as exc:
                _record_handled_exception("open_editor", exc)
                QMessageBox.warning(self, tr("app_title", self._lang), f"{type(exc).__name__}: {exc}")
                return

            self._editor_dialog = dlg

            def _on_finished(result_code: int) -> None:
                if self._editor_dialog is dlg:
                    self._editor_dialog = None
                try:
                    if result_code == int(QDialog.DialogCode.Accepted) and dlg.result_macro is not None:
                        self._macros = self._storage.upsert_macro(dlg.result_macro)
                        shortcut = dlg.edit_macro_shortcut.text().strip()
                        if shortcut:
                            self._config.macro_shortcuts[dlg.result_macro.id] = shortcut
                        else:
                            self._config.macro_shortcuts.pop(dlg.result_macro.id, None)
                        enabled = enable_saved_shortcuts_if_unconfigured(self._config)
                        self._storage.save_config(self._config)
                        if enabled:
                            self.cmb_shortcut_mode.blockSignals(True)
                            self.cmb_shortcut_mode.setCurrentIndex(self.cmb_shortcut_mode.findData(self._config.macro_shortcut_mode))
                            self.cmb_shortcut_mode.blockSignals(False)
                            self._configure_shortcut_listener()
                        self._render_macros()
                        self._push_macros_to_phone(mode="replace")
                except Exception as exc:
                    _record_handled_exception("save_macro", exc)
                    QMessageBox.warning(self, tr("app_title", self._lang), f"{type(exc).__name__}: {exc}")
                finally:
                    try:
                        dlg.deleteLater()
                    except RuntimeError:
                        pass

            dlg.finished.connect(_on_finished)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()

        def _move_macro(self, src: int, dst: int) -> None:
            try:
                self._macros = self._storage.move_macro(src, dst)
                self._render_macros()
                self._push_macros_to_phone(mode="replace")
            except Exception as exc:
                _record_handled_exception("move_macro", exc)

        def _duplicate_macro(self, macro_id: str) -> None:
            try:
                self._macros = self._storage.duplicate_macro(macro_id)
                self._render_macros()
                self._push_macros_to_phone(mode="replace")
            except Exception as exc:
                _record_handled_exception("duplicate_macro", exc)

        def _delete_macro(self, macro: CustomMacro) -> None:
            reply = QMessageBox.question(
                self,
                tr("delete_confirm_title", self._lang),
                tr("delete_confirm_msg", self._lang, name=macro.name),
            )
            if reply == QMessageBox.StandardButton.Yes:
                try:
                    self._macros = self._storage.delete_macro(macro.id)
                    self._config.macro_shortcuts.pop(macro.id, None)
                    self._storage.save_config(self._config)
                    self._render_macros()
                    self._push_macros_to_phone(mode="replace")
                except Exception as exc:
                    _record_handled_exception("delete_macro", exc)

        # --- Macro Execution & HUD ---
        def _stop_all_automation(self) -> None:
            if self._super_controller is not None:
                self._super_controller.stop()
            self._automator.stop_macro()

        def _run_macro(self, macro: CustomMacro) -> None:
            if self._text_expanding.is_set():
                self._append_log("Text shortcut is running")
                return
            if self._super_controller is not None and self._super_controller.is_running:
                self._append_log("Super is running")
                return
            self._append_log(tr("log_macro_started", self._lang, name=macro.name, total=len(macro.steps)))
            self._automator.run_macro(macro, on_status=lambda st: self._bridge.macro_status.emit(st), blocking=False)

        def _on_macro_status(self, status: MacroRunStatus) -> None:
            self._bt_server.send(status.to_wire_dict())
            if status.status == "running":
                if self._config.show_macro_hud:
                    if status.next_delay_ms >= 500:
                        msg = tr(
                            "hud_waiting",
                            self._lang,
                            name=status.name,
                            step=status.step_index,
                            total=status.total_steps,
                            remaining=format_duration(status.next_delay_ms, self._lang),
                        )
                    else:
                        msg = tr(
                            "hud_running",
                            self._lang,
                            name=status.name,
                            step=status.step_index,
                            total=status.total_steps,
                        )
                    self.lbl_banner_macro.setText(msg)
                    self.banner_macro.setVisible(True)
                    self._hud_ctrl.show_status(msg, tr("hud_esc_hint", self._lang))
                else:
                    self.banner_macro.setVisible(False)
                    self._hud_ctrl.hide()
            else:
                self.banner_macro.setVisible(False)
                self._hud_ctrl.hide()
                if status.status == "completed":
                    self._bt_server.send({
                        "type": "MACRO_DONE",
                        "macroId": status.macro_id,
                        "name": status.name,
                        "totalSteps": status.total_steps,
                    })
                    self._append_log(tr("log_macro_done", self._lang, name=status.name))
                elif status.status == "stopped":
                    self._append_log(tr("log_macro_stopped", self._lang, name=status.name))
                elif status.status == "error":
                    self._append_log(tr("log_macro_error", self._lang, name=status.name, error=status.message))

        # --- Visual Picker & Live Recorder ---
        def _cleanup_recorders(self) -> None:
            if self._picker_overlay is not None:
                ov = self._picker_overlay
                self._picker_overlay = None
                try:
                    ov.hide()
                    ov.deleteLater()
                except RuntimeError:
                    pass
            if self._rec_runner is not None:
                try:
                    self._rec_runner.stop()
                except Exception:
                    pass
                self._rec_runner = None
            if self._rec_toolbar is not None:
                tb = self._rec_toolbar
                self._rec_toolbar = None
                try:
                    tb.stop_timer()
                    tb.deleteLater()
                except RuntimeError:
                    pass
            self._remote_pick_req = None
            self._remote_rec_req = None
            self._local_rec_callback = None

        def _run_single_picker_callback(self, callback: Callable[[Optional[int], Optional[int]], None]) -> None:
            self._cleanup_recorders()
            was_visible = self.isVisible() and not self.isMinimized()
            if was_visible:
                self.showMinimized()
            try:
                overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=True)
            except Exception as exc:
                _record_handled_exception("picker_single_create", exc)
                if was_visible:
                    self._show_from_tray()
                callback(None, None)
                return

            def _finish(steps: Optional[List[MacroStep]]) -> None:
                if self._picker_overlay is overlay:
                    self._picker_overlay = None
                try:
                    overlay.deleteLater()
                except RuntimeError:
                    pass
                if was_visible:
                    self._show_from_tray()
                if steps:
                    callback(steps[0].x, steps[0].y)
                else:
                    callback(None, None)

            overlay.completed.connect(lambda steps: _finish(steps))
            overlay.cancelled.connect(lambda: _finish(None))
            self._picker_overlay = overlay
            try:
                overlay.start()
            except Exception as exc:
                _record_handled_exception("picker_single_start", exc)
                _finish(None)

        def _run_multi_picker_callback(self, callback: Callable[[List[MacroStep]], None]) -> None:
            self._cleanup_recorders()
            was_visible = self.isVisible() and not self.isMinimized()
            if was_visible:
                self.showMinimized()
            try:
                overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=False)
            except Exception as exc:
                _record_handled_exception("picker_multi_create", exc)
                if was_visible:
                    self._show_from_tray()
                callback([])
                return

            def _finish(steps: List[MacroStep]) -> None:
                if self._picker_overlay is overlay:
                    self._picker_overlay = None
                try:
                    overlay.deleteLater()
                except RuntimeError:
                    pass
                if was_visible:
                    self._show_from_tray()
                callback(steps)

            overlay.completed.connect(lambda steps: _finish(steps))
            overlay.cancelled.connect(lambda: _finish([]))
            self._picker_overlay = overlay
            try:
                overlay.start()
            except Exception as exc:
                _record_handled_exception("picker_multi_start", exc)
                _finish([])

        def _start_local_point_picker(self) -> None:
            def _on_done(steps: List[MacroStep]) -> None:
                if not steps:
                    return
                draft = CustomMacro(
                    name=tr("default_picked_name", self._lang),
                    mode="macro" if len(steps) > 1 else "single",
                    steps=steps,
                )
                self._open_editor(None, prefilled=draft)

            self._run_multi_picker_callback(_on_done)

        def _run_live_record_callback(self, callback: Callable[[List[MacroStep]], None]) -> None:
            def _wrapped(steps: List[MacroStep]) -> None:
                self._show_from_tray()
                callback(steps)

            self._start_live_recording(remote_req=None, local_callback=_wrapped)

        def _start_local_live_recording(self) -> None:
            def _on_done(steps: List[MacroStep]) -> None:
                self._show_from_tray()
                if not steps:
                    return
                draft = CustomMacro(
                    name=tr("default_recorded_name", self._lang),
                    mode="macro" if len(steps) > 1 else "single",
                    steps=steps,
                )
                self._open_editor(None, prefilled=draft)

            self._start_live_recording(remote_req=None, local_callback=_on_done)

        def _start_remote_single_pick(self, req_id: Optional[str], step_index: int) -> None:
            self._cleanup_recorders()
            self._remote_pick_req = (req_id, step_index)
            overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=True)

            def _ok(steps: List[MacroStep]) -> None:
                self._picker_overlay = None
                self._remote_pick_req = None
                if steps:
                    self._bt_server.send({
                        "type": "COORDINATE_PICKED",
                        "requestId": req_id,
                        "stepIndex": step_index,
                        "x": steps[0].x,
                        "y": steps[0].y,
                    })
                else:
                    self._bt_server.send({"type": "PICKER_CANCELLED", "requestId": req_id, "reason": "EMPTY"})

            def _cancel() -> None:
                self._picker_overlay = None
                self._remote_pick_req = None
                self._bt_server.send({"type": "PICKER_CANCELLED", "requestId": req_id, "reason": "CANCELLED"})

            overlay.completed.connect(_ok)
            overlay.cancelled.connect(_cancel)
            self._picker_overlay = overlay
            overlay.start()

        def _start_remote_recording(self, req_id: Optional[str], mode: str) -> None:
            if mode == "pick":
                self._cleanup_recorders()
                self._remote_rec_req = (req_id, "pick")
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": req_id,
                    "state": "picking",
                    "stepCount": 0,
                    "mode": "pick",
                })
                overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=False)

                def _count(n: int) -> None:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": req_id,
                        "state": "picking",
                        "stepCount": n,
                        "mode": "pick",
                    })

                def _ok(steps: List[MacroStep]) -> None:
                    self._picker_overlay = None
                    self._remote_rec_req = None
                    self._bt_server.send({
                        "type": "RECORDING_COMPLETED",
                        "requestId": req_id,
                        "mode": "pick",
                        "steps": [s.to_dict() for s in steps],
                    })

                def _cancel() -> None:
                    self._picker_overlay = None
                    self._remote_rec_req = None
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": req_id,
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "pick",
                    })

                overlay.count_changed.connect(_count)
                overlay.completed.connect(_ok)
                overlay.cancelled.connect(_cancel)
                self._picker_overlay = overlay
                overlay.start()
                return

            self._start_live_recording(remote_req=(req_id, "live"), local_callback=None)

        def _start_live_recording(
            self,
            remote_req: Optional[tuple[Optional[str], str]],
            local_callback: Optional[Callable[[List[MacroStep]], None]],
        ) -> None:
            self._cleanup_recorders()
            toolbar = LiveRecordingToolbar(lang=self._lang)
            session = LiveRecordingSession(ignore_point_fn=toolbar.contains_physical_point)
            runner = GlobalInputRecorder(
                session=session,
                on_step_recorded=lambda count: self._bridge.record_count.emit(count),
                on_stop_hotkey=lambda: self._bridge.record_stop_hotkey.emit(),
            )
            try:
                runner.start()
            except Exception as exc:
                msg = f"{tr('err_pynput_missing', self._lang)} ({exc})"
                self._append_log(msg)
                if remote_req is not None:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": remote_req[0],
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "live",
                        "message": msg,
                    })
                else:
                    QMessageBox.warning(self, tr("app_title", self._lang), msg)
                    if local_callback is not None:
                        local_callback([])
                return

            self._rec_toolbar = toolbar
            self._rec_runner = runner
            self._remote_rec_req = remote_req
            self._local_rec_callback = local_callback
            toolbar.stop_requested.connect(lambda: self._finish_live_recording(cancelled=False))
            toolbar.cancel_requested.connect(lambda: self._finish_live_recording(cancelled=True))
            if remote_req is None:
                self.showMinimized()
            else:
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": remote_req[0],
                    "state": "recording",
                    "stepCount": 0,
                    "mode": "live",
                })
            toolbar.start()

        def _on_record_count(self, count: int) -> None:
            if self._rec_toolbar is not None:
                self._rec_toolbar.set_count(count)
            if self._remote_rec_req is not None:
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": self._remote_rec_req[0],
                    "state": "recording",
                    "stepCount": count,
                    "mode": self._remote_rec_req[1],
                })

        def _finish_live_recording(self, cancelled: bool) -> None:
            runner = self._rec_runner
            toolbar = self._rec_toolbar
            remote_req = self._remote_rec_req
            local_cb = self._local_rec_callback
            if runner is None:
                return
            self._rec_runner = None
            self._rec_toolbar = None
            self._remote_rec_req = None
            self._local_rec_callback = None

            steps = runner.stop()
            if toolbar is not None:
                toolbar.stop_timer()
                try:
                    toolbar.deleteLater()
                except RuntimeError:
                    pass

            if remote_req is not None:
                if cancelled:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": remote_req[0],
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "live",
                    })
                else:
                    self._bt_server.send({
                        "type": "RECORDING_COMPLETED",
                        "requestId": remote_req[0],
                        "mode": "live",
                        "steps": [s.to_dict() for s in steps],
                    })
                return

            if local_cb is not None:
                local_cb([] if cancelled else steps)

        # --- Updates ---
        def _render_update_banner(self) -> None:
            info = self._available_update
            has_update = info is not None and info.is_update_available
            self.banner_update.setVisible(has_update)
            self.btn_install_update.setVisible(has_update)
            if has_update and info is not None:
                self.lbl_banner_update.setText(tr("update_banner_text", self._lang, version=info.version))
                btn_label = tr("update_btn_now", self._lang, version=info.version)
                self.btn_banner_update.setText(btn_label)
                self.btn_install_update.setText(btn_label)

        def _check_previous_update_result(self) -> None:
            prev_err = consume_last_update_error()
            prev_ok = consume_last_update_success()
            cleanup_stale_updates()
            if prev_err:
                self.lbl_update_status.setText(prev_err)
                self.lbl_update_status.setVisible(True)
                self._append_log(f"Update rollback: {prev_err}")
                QMessageBox.warning(
                    self,
                    tr("update_rollback_title", self._lang),
                    tr("update_rollback_body", self._lang, error=prev_err, log_path=str(update_log_path())),
                )
            elif prev_ok:
                msg = tr("update_success_banner", self._lang, version=prev_ok)
                self.lbl_update_status.setText(msg)
                self.lbl_update_status.setVisible(True)
                self._append_log(msg)

        def _install_available_update(self) -> None:
            info = self._available_update
            if info is not None and info.is_update_available:
                self._show_update_dialog(info)

        def _show_update_dialog(self, info: UpdateInfo) -> None:
            if self._is_downloading_update:
                return
            box = QMessageBox(self)
            box.setWindowTitle(tr("update_dialog_title", self._lang, version=info.version))
            box.setText(
                tr(
                    "update_dialog_body",
                    self._lang,
                    current=APP_VERSION,
                    version=info.version,
                    notes=info.changelog_for(self._lang),
                )
            )
            btn_install = box.addButton(tr("update_btn_install", self._lang), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("update_btn_later", self._lang), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == btn_install:
                self._start_update_download(info)

        def _start_update_check(self, silent: bool) -> None:
            if self._is_checking_updates or self._is_downloading_update:
                return
            self._is_checking_updates = True
            self.btn_check_updates.setEnabled(False)
            if not silent:
                self.lbl_update_status.setText(tr("update_checking", self._lang))
                self.lbl_update_status.setVisible(True)

            def _worker() -> None:
                try:
                    info = check_for_updates(current_version=APP_VERSION)
                    self._bridge.update_checked.emit(silent, info, "")
                except Exception as exc:
                    self._bridge.update_checked.emit(silent, None, str(exc))

            threading.Thread(target=_worker, name="zoltool-updater", daemon=True).start()

        # --- Smart Backup & JSON Export/Import ---
        def _backup_reason_label(self, reason: str) -> str:
            key_map = {
                REASON_MANUAL: "backup_reason_manual",
                REASON_AUTO_CHANGE_3D: "backup_reason_auto_change_3d",
                REASON_AUTO_MONTHLY_30D: "backup_reason_auto_monthly_30d",
                REASON_PRE_IMPORT_SAFETY: "backup_reason_pre_import_safety",
                REASON_EXPORT: "backup_reason_export",
            }
            return tr(key_map.get(reason, "backup_reason_manual"), self._lang)

        def _refresh_backup_status(self) -> None:
            try:
                entries = self._backup_mgr.list_backups()
                meta = self._backup_mgr.load_meta()
                if meta.last_backup_at_ms > 0:
                    dt = _format_timestamp_ms(meta.last_backup_at_ms)
                    reason = self._backup_reason_label(meta.last_backup_reason)
                    self.lbl_backup_status.setText(
                        tr("backup_status_last", self._lang, date=dt, reason=reason, count=len(entries), max=MAX_BACKUPS)
                    )
                elif entries:
                    newest = entries[0]
                    dt = _format_timestamp_ms(newest.created_at_ms)
                    reason = self._backup_reason_label(newest.reason)
                    self.lbl_backup_status.setText(
                        tr("backup_status_last", self._lang, date=dt, reason=reason, count=len(entries), max=MAX_BACKUPS)
                    )
                else:
                    self.lbl_backup_status.setText(tr("backup_status_none", self._lang))
            except Exception:
                self.lbl_backup_status.setText(tr("backup_status_none", self._lang))

        def _trigger_auto_backup_check(self) -> None:
            if self._is_quitting or self._backup_in_progress.is_set():
                return
            self._backup_in_progress.set()

            def _worker() -> None:
                try:
                    created = self._backup_mgr.run_auto_backup_if_due()
                    if created is not None and not self._is_quitting:
                        self._bridge.backup_auto_done.emit(created.name)
                except Exception:
                    pass
                finally:
                    self._backup_in_progress.clear()

            threading.Thread(target=_worker, daemon=True, name="zoltool-auto-backup").start()

        def _on_backup_auto_done(self, filename: str) -> None:
            self._refresh_backup_status()
            self._append_log(tr("toast_backup_auto", self._lang, name=filename))

        def _backup_now(self) -> None:
            if self._is_quitting:
                return
            try:
                created = self._backup_mgr.create_backup(reason=REASON_MANUAL)
                self._refresh_backup_status()
                msg = tr("toast_backup_created", self._lang, name=created.name)
                self._append_log(msg)
                QMessageBox.information(self, tr("section_backup", self._lang), f"{msg}\n{created.parent}")
            except Exception as exc:
                QMessageBox.warning(self, tr("section_backup", self._lang), tr("err_backup_failed", self._lang, error=str(exc)))

        def _export_backup_json(self) -> None:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            suggested = str(self._backup_mgr.backup_dir / f"zoltool-export-{stamp}.json")
            try:
                self._backup_mgr.backup_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                suggested = str(Path.home() / f"zoltool-export-{stamp}.json")
            dest, _ = QFileDialog.getSaveFileName(
                self,
                tr("btn_export_json", self._lang),
                suggested,
                tr("file_filter_json", self._lang),
            )
            if not dest:
                return
            try:
                out = self._backup_mgr.export_to_file(dest)
                msg = tr("toast_backup_exported", self._lang, path=str(out))
                self._append_log(msg)
                QMessageBox.information(self, tr("section_backup", self._lang), msg)
            except Exception as exc:
                QMessageBox.warning(self, tr("section_backup", self._lang), tr("err_backup_failed", self._lang, error=str(exc)))

        def _open_backup_folder(self) -> None:
            import subprocess

            folder = self._backup_mgr.backup_dir
            try:
                folder.mkdir(parents=True, exist_ok=True)
                if sys.platform == "win32":
                    os.startfile(str(folder))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(folder)])
                else:
                    subprocess.Popen(["xdg-open", str(folder)])
            except Exception as exc:
                QMessageBox.warning(self, tr("section_backup", self._lang), tr("err_backup_failed", self._lang, error=str(exc)))

        def _open_backup_manager(self) -> None:
            lang = self._lang
            dlg = QDialog(self)
            dlg.setWindowTitle(tr("dlg_backup_title", lang))
            dlg.setLayoutDirection(self.layoutDirection())
            dlg.setMinimumSize(520, 380)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(16, 16, 16, 16)
            lay.setSpacing(10)

            lbl_sub = QLabel(tr("dlg_backup_subtitle", lang, path=str(self._backup_mgr.backup_dir), max=MAX_BACKUPS))
            lbl_sub.setObjectName("Muted")
            lbl_sub.setWordWrap(True)
            lay.addWidget(lbl_sub)

            lst = QListWidget()
            entries = self._backup_mgr.list_backups()
            for entry in entries:
                dt = _format_timestamp_ms(entry.created_at_ms, "%Y-%m-%d %H:%M:%S")
                kb = max(1, (entry.size_bytes + 512) // 1024)
                label = f"{entry.name}  —  {dt}  •  {self._backup_reason_label(entry.reason)}  •  {kb} KB"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, str(entry.path))
                lst.addItem(item)
            if not entries:
                lbl_empty = QLabel(tr("dlg_backup_empty", lang))
                lbl_empty.setObjectName("Muted")
                lbl_empty.setWordWrap(True)
                lay.addWidget(lbl_empty)
            lay.addWidget(lst, 1)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(8)
            btn_folder = QPushButton(tr("btn_open_folder", lang))
            btn_folder.setObjectName("SmallBtn")
            btn_folder.setFixedHeight(34)
            btn_folder.clicked.connect(self._open_backup_folder)

            btn_import = QPushButton(tr("btn_import_file", lang))
            btn_import.setObjectName("SmallBtn")
            btn_import.setFixedHeight(34)

            btn_share = QPushButton(tr("btn_share_backup", lang))
            btn_share.setObjectName("SmallBtn")
            btn_share.setFixedHeight(34)
            btn_share.setEnabled(False)

            btn_restore = QPushButton(tr("btn_restore_selected", lang))
            btn_restore.setObjectName("PrimaryBtn")
            btn_restore.setFixedHeight(34)
            btn_restore.setEnabled(False)

            btn_close = QPushButton(tr("btn_close", lang))
            btn_close.setFixedHeight(34)
            btn_close.clicked.connect(dlg.reject)

            lst.currentRowChanged.connect(lambda row: btn_restore.setEnabled(row >= 0))
            lst.currentRowChanged.connect(lambda row: btn_share.setEnabled(row >= 0))

            def _share_selected() -> None:
                cur = lst.currentItem()
                if cur is None:
                    return
                src = Path(str(cur.data(Qt.ItemDataRole.UserRole)))
                if QMessageBox.question(dlg, tr("btn_share_backup", lang), tr("backup_share_warning", lang),
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
                chosen, _ = QFileDialog.getSaveFileName(dlg, tr("btn_share_backup", lang),
                                                       str(Path.home() / src.name), tr("file_filter_json", lang))
                if not chosen:
                    return
                try:
                    dest = self._backup_mgr.copy_saved_backup(src, chosen)
                    self._append_log(tr("backup_share_saved", lang, path=str(dest)))
                    QMessageBox.information(dlg, tr("btn_share_backup", lang), tr("backup_share_saved", lang, path=str(dest)))
                except Exception as exc:
                    QMessageBox.warning(dlg, tr("section_backup", lang), tr("err_backup_failed", lang, error=str(exc)))

            def _do_restore_selected() -> None:
                cur = lst.currentItem()
                if cur is None:
                    return
                src = Path(str(cur.data(Qt.ItemDataRole.UserRole)))
                if self._confirm_and_import_backup(src, parent=dlg):
                    dlg.accept()

            def _do_pick_file() -> None:
                chosen, _ = QFileDialog.getOpenFileName(
                    dlg,
                    tr("btn_import_file", lang),
                    str(self._backup_mgr.backup_dir if self._backup_mgr.backup_dir.exists() else Path.home()),
                    tr("file_filter_json", lang),
                )
                if chosen and self._confirm_and_import_backup(Path(chosen), parent=dlg):
                    dlg.accept()

            btn_restore.clicked.connect(_do_restore_selected)
            lst.itemDoubleClicked.connect(lambda _item: _do_restore_selected())
            btn_import.clicked.connect(_do_pick_file)
            btn_share.clicked.connect(_share_selected)

            btn_row.addWidget(btn_folder)
            btn_row.addWidget(btn_import)
            btn_row.addStretch(1)
            btn_row.addWidget(btn_restore)
            btn_row.addWidget(btn_close)
            lay.addWidget(btn_share)
            lay.addLayout(btn_row)
            dlg.exec()

        def _confirm_and_import_backup(self, source: Path, parent: Optional[QWidget] = None) -> bool:
            lang = self._lang
            host = parent or self
            try:
                _payload, preview = self._backup_mgr.inspect_file(source)
            except BackupValidationError as exc:
                QMessageBox.warning(host, tr("dlg_import_title", lang), tr("err_backup_invalid", lang, error=str(exc)))
                return False

            dlg = QDialog(host)
            dlg.setWindowTitle(tr("dlg_import_title", lang))
            dlg.setLayoutDirection(self.layoutDirection())
            dlg.setMinimumWidth(450)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(16, 16, 16, 16)
            lay.setSpacing(10)

            summary_text = tr(
                "dlg_import_summary",
                lang,
                schema=preview.schema_version,
                platform=preview.platform,
                app_ver=preview.app_version or "?",
                created=preview.created_at or source.name,
                desktop=preview.desktop_macro_count,
                phone=preview.phone_macro_count,
                voice=preview.voice_command_count,
                tasks=preview.scheduled_task_count,
                d_set=tr("dlg_import_yes" if preview.has_desktop_settings else "dlg_import_no", lang),
                a_set=tr("dlg_import_yes" if preview.has_android_settings else "dlg_import_no", lang),
            )
            lbl_sum = QLabel(summary_text)
            lbl_sum.setWordWrap(True)
            lay.addWidget(lbl_sum)

            if preview.checksum_valid is True:
                lbl_chk = QLabel(tr("dlg_import_checksum_ok", lang))
                lbl_chk.setStyleSheet("color: #10B981; font-size: 11.5px; font-weight: 600;")
                lay.addWidget(lbl_chk)
            elif preview.checksum_valid is False:
                lbl_chk = QLabel(tr("dlg_import_checksum_warn", lang))
                lbl_chk.setStyleSheet("color: #F59E0B; font-size: 11.5px; font-weight: 600;")
                lbl_chk.setWordWrap(True)
                lay.addWidget(lbl_chk)

            lbl_safe = QLabel(tr("dlg_import_safety_note", lang))
            lbl_safe.setObjectName("Hint")
            lbl_safe.setWordWrap(True)
            lay.addWidget(lbl_safe)

            lbl_mode = QLabel(tr("dlg_import_mode_label", lang))
            lbl_mode.setStyleSheet("font-weight: 600;")
            rb_merge = QRadioButton(tr("dlg_import_mode_merge", lang))
            rb_replace = QRadioButton(tr("dlg_import_mode_replace", lang))
            rb_merge.setChecked(True)
            lay.addWidget(lbl_mode)
            lay.addWidget(rb_merge)
            lay.addWidget(rb_replace)

            chk_settings = QCheckBox(tr("dlg_import_apply_settings", lang))
            chk_settings.setChecked(preview.has_desktop_settings)
            chk_settings.setVisible(preview.has_desktop_settings)
            lay.addWidget(chk_settings)

            row = QHBoxLayout()
            row.setSpacing(8)
            row.addStretch(1)
            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.setFixedHeight(34)
            btn_cancel.clicked.connect(dlg.reject)
            btn_ok = QPushButton(tr("dlg_import_confirm", lang))
            btn_ok.setObjectName("PrimaryBtn")
            btn_ok.setFixedHeight(34)
            btn_ok.clicked.connect(dlg.accept)
            row.addWidget(btn_cancel)
            row.addWidget(btn_ok)
            lay.addLayout(row)

            if dlg.exec() != QDialog.DialogCode.Accepted:
                return False

            mode = "replace" if rb_replace.isChecked() else "merge"
            try:
                res = self._backup_mgr.import_from_file(
                    source,
                    mode=mode,
                    apply_settings=chk_settings.isChecked(),
                )
            except Exception as exc:
                QMessageBox.warning(host, tr("dlg_import_title", lang), tr("err_backup_failed", lang, error=str(exc)))
                return False

            self._macros = res.desktop_macros
            self._supers = self._super_storage.load()
            self._super_load_error = ""
            self._push_super_buttons()
            if res.settings_applied:
                self._config = res.config
                self.edit_copy_scan_shortcut.setText(self._config.macro_shortcuts.get(COPY_SCAN_SHORTCUT_ID, ""))
                self.cmb_shortcut_mode.blockSignals(True)
                self.cmb_shortcut_mode.setCurrentIndex(max(0, self.cmb_shortcut_mode.findData(self._config.macro_shortcut_mode)))
                self.cmb_shortcut_mode.blockSignals(False)
                self._configure_shortcut_listener()
                self.lbl_pin_digits.setText(self._config.pin)
                self.edit_pin.setText(self._config.pin)
                self.edit_cc.setText(self._config.country_code)
                for chk, val in (
                    (self.chk_normalize, self._config.normalize_phone),
                    (self.chk_tray, self._config.minimize_to_tray),
                    (self.chk_show_hud, self._config.show_macro_hud),
                    (self.chk_show_scan_highlight, self._config.show_scan_highlight),
                    (self.chk_auto_rotate_pin, self._config.auto_rotate_pin),
                ):
                    chk.blockSignals(True)
                    chk.setChecked(val)
                    chk.blockSignals(False)
                self._genesys_cfg = GenesysConfig.from_dict(self._config.genesys)
                self._sync_genesys_widgets_from_cfg()
                if hasattr(self, "_genesys_watcher"):
                    self._genesys_watcher.update_config(self._genesys_cfg)
                self._push_genesys_state_to_phone()
                self._pin_rotator.set_enabled(self._config.auto_rotate_pin)
                self._pin_rotator.set_manual_pin(self._config.pin)
                self._sync_pin_widgets()
                self._hud_ctrl.set_enabled(self._config.show_macro_hud)
                self._automator.country_code = self._config.country_code
                self._automator.normalize_phone = self._config.normalize_phone
                self._apply_theme_and_locale()
            self._render_macros()
            self._refresh_backup_status()
            self._push_macros_to_phone(mode="replace")
            mode_label = tr("dlg_import_mode_replace" if mode == "replace" else "dlg_import_mode_merge", self._lang).split("(")[0].strip()
            msg = tr("toast_backup_imported", self._lang, mode=mode_label, safety=res.safety_backup_path.name)
            self._append_log(msg)
            QMessageBox.information(self, tr("section_backup", self._lang), msg)
            return True

        def _on_update_checked(self, silent: bool, info: Optional[UpdateInfo], error: str) -> None:
            self._is_checking_updates = False
            self.btn_check_updates.setEnabled(not self._is_downloading_update)
            if error:
                if not silent:
                    self.lbl_update_status.setText(tr("update_failed", self._lang, error=error))
                    self.lbl_update_status.setVisible(True)
                return
            if info is None:
                return
            if info.is_update_available:
                self._available_update = info
                self._render_update_banner()
                self.lbl_update_status.setText(tr("update_available", self._lang, version=info.version))
                self.lbl_update_status.setVisible(True)
                if not silent:
                    self._show_update_dialog(info)
                elif self.isVisible() and not self._is_downloading_update:
                    QTimer.singleShot(150, lambda i=info: self._show_update_dialog(i))
            else:
                self._available_update = None
                self._render_update_banner()
                if not silent:
                    self.lbl_update_status.setText(tr("update_up_to_date", self._lang, version=APP_VERSION))
                    self.lbl_update_status.setVisible(True)

        def _start_update_download(self, info: UpdateInfo) -> None:
            if self._is_downloading_update:
                return
            if is_frozen_exe():
                writable, reason = can_write_target_exe(sys.executable)
                if not writable:
                    QMessageBox.warning(
                        self,
                        tr("section_updates", self._lang),
                        tr("update_readonly_error", self._lang, error=reason),
                    )
                    return

            self._is_downloading_update = True
            self._pending_update_info = info
            self.btn_check_updates.setEnabled(False)
            self.btn_install_update.setEnabled(False)
            self.btn_banner_update.setEnabled(False)
            cancel_event = threading.Event()
            self._update_cancel_event = cancel_event

            dlg = UpdateProgressDialog(
                version=info.version,
                lang=self._lang,
                on_cancel=cancel_event.set,
                parent=self,
            )
            self._progress_dialog = dlg
            dlg.show()

            def _worker() -> None:
                last_emit_ts = 0.0
                last_pct = -1

                def _throttled_progress(done: int, total: int) -> None:
                    nonlocal last_emit_ts, last_pct
                    now = time.monotonic()
                    pct = int((done * 100) / total) if total > 0 else -1
                    should_emit = (
                        done == 0
                        or (total > 0 and done >= total)
                        or (now - last_emit_ts >= 0.10)
                        or (pct != last_pct and now - last_emit_ts >= 0.04)
                    )
                    if should_emit:
                        last_emit_ts = now
                        last_pct = pct
                        self._bridge.update_progress.emit(done, total)

                try:
                    path = download_update(
                        info,
                        on_progress=_throttled_progress,
                        cancel_event=cancel_event,
                        on_stage=lambda st: self._bridge.update_stage.emit(st),
                    )
                    self._bridge.update_downloaded.emit(path, "", False)
                except UpdateCancelledError:
                    self._bridge.update_downloaded.emit(None, "", True)
                except Exception as exc:
                    self._bridge.update_downloaded.emit(None, str(exc), False)

            threading.Thread(target=_worker, name="zoltool-update-dl", daemon=True).start()

        def _on_update_progress(self, done: int, total: int) -> None:
            dlg = self._progress_dialog
            if dlg is None:
                return
            dlg.set_progress(int(done), int(total))

        def _on_update_stage(self, stage: str) -> None:
            dlg = self._progress_dialog
            if dlg is None:
                return
            dlg.set_stage(stage)

        def _on_update_downloaded(self, path: Optional[Path], error: str, cancelled: bool) -> None:
            self._is_downloading_update = False
            self._update_cancel_event = None
            info = self._pending_update_info
            self._pending_update_info = None
            self.btn_check_updates.setEnabled(True)
            self.btn_install_update.setEnabled(True)
            self.btn_banner_update.setEnabled(True)

            dlg = self._progress_dialog
            self._progress_dialog = None
            if dlg is not None:
                dlg.finish_and_close()

            if cancelled:
                msg = tr("update_cancelled", self._lang)
                self.lbl_update_status.setText(msg)
                self.lbl_update_status.setVisible(True)
                self._append_log(msg)
                return

            if error or path is None:
                err_text = error or "download failed"
                self.lbl_update_status.setText(tr("update_download_failed", self._lang, error=err_text))
                self.lbl_update_status.setVisible(True)
                self._append_log(f"Update download failed: {err_text}")
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_download_failed", self._lang, error=err_text),
                )
                return

            try:
                launched = apply_update_and_restart(path, version=info.version if info else "")
            except PermissionError as exc:
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_readonly_error", self._lang, error=str(exc)),
                )
                return
            except Exception as exc:
                self._append_log(f"Update launch failed: {exc}")
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_apply_failed", self._lang, error=str(exc)),
                )
                return

            if launched:
                self.lbl_update_status.setText(tr("update_restarting", self._lang))
                self.lbl_update_status.setVisible(True)
                self._append_log(tr("update_restarting", self._lang))
                # Flush config before exiting so zero user settings are lost.
                try:
                    self._storage.save_config(self._config)
                except OSError:
                    pass
                self._quit_app(fast_for_update=True)
            else:
                QMessageBox.information(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_source_mode", self._lang, path=str(path)),
                )

    enable_dpi_awareness()
    app = QApplication(sys.argv)
    for font_name in ("cairo_regular.ttf", "cairo_bold.ttf"):
        font_path = resource_path("assets/" + font_name)
        if font_path.exists():
            QFontDatabase.addApplicationFont(str(font_path))
    app.setStyle("Fusion")
    app.setApplicationName("ZolTools Desktop")
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)

    try:
        window = MainWindow(app)
        window.show()
        if self_test:
            history_path = resource_path("updates/changelog_history.json")
            if not history_path.exists():
                history_path = _APP_DIR.parent / "updates" / "changelog_history.json"
            history = json.loads(history_path.read_text(encoding="utf-8"))
            assert history and history[0].get("version"), "Bundled release history missing"
            for page in ("control", "macros", "shortcuts", "genesys", "settings", "overview"):
                window._select_dashboard_page(page)
                app.processEvents()
                assert window._dashboard_page == page
                if page == "control": assert not window._dashboard_cards["bluetooth"].isHidden()
                if page == "settings": assert not window._dashboard_cards["backup"].isHidden()
                if page == "shortcuts": assert not window._dashboard_cards["shortcuts"].isHidden()
                if page == "overview": assert not window._dashboard_cards["overview"].isHidden()

            # Smoke-test the new manager and persisted beta setting in both directions.
            window.chk_super_recovery.setChecked(True)
            assert window._storage.load_config().super_recovery_beta
            window.chk_super_recovery.setChecked(False)
            assert not window._storage.load_config().super_recovery_beta
            window._config.text_snippets["__text__:ci"] = "hello"
            window._config.macro_shortcuts["__text__:ci"] = "s3"
            assert window._shortcut_snapshot()[1]["__text__:ci"] == "s3"
            window._select_dashboard_page("shortcuts")
            app.processEvents()
            assert not window._dashboard_cards["shortcuts"].isHidden()
            shortcuts_page = window._shortcuts_scroll.widget()
            add_button = shortcuts_page.findChild(QPushButton, "snippetAdd")
            assert add_button is not None
            add_button.click()
            app.processEvents()
            snippet_form = shortcuts_page._snippet_form
            assert snippet_form is not None and snippet_form.isVisible()
            snippet_form.findChild(QLineEdit, "snippetTrigger").setText("smoke3")
            snippet_form.findChild(QPlainTextEdit, "snippetBody").setPlainText("Smoke text")
            old_pick = window._run_single_picker_callback
            old_record = window._run_live_record_callback
            window._run_single_picker_callback = lambda done: done(15, 25)
            window._run_live_record_callback = lambda done: done([
                MacroStep(type="CLICK", x=21, y=31), MacroStep(type="CLICK", x=41, y=51)])
            snippet_form.findChild(QPushButton, "snippetPick").click()
            snippet_form.findChild(QPushButton, "snippetRecord").click()
            snippet_form.findChild(QPushButton, "snippetSave").click()
            app.processEvents()
            window._run_single_picker_callback, window._run_live_record_callback = old_pick, old_record
            smoke_key = next(key for key, value in window._config.macro_shortcuts.items() if value == "smoke3")
            assert [(p["x"], p["y"]) for p in window._config.text_snippet_clicks[smoke_key]] == [(21, 31), (41, 51)]
            window._config.text_snippets.pop(smoke_key, None)
            window._config.macro_shortcuts.pop(smoke_key, None)
            window._config.text_snippet_clicks.pop(smoke_key, None)
            window._config.text_snippets.pop("__text__:ci", None)
            window._config.macro_shortcuts.pop("__text__:ci", None)

            # Exercise the optional frozen Voice UI and bundled PortAudio import
            # without opening or routing any physical recording device.
            import sounddevice as _voice_sd
            from pycaw.pycaw import AudioUtilities as _VoiceAudioUtilities
            assert _VoiceAudioUtilities.GetMicrophone is not None
            assert _voice_sd.query_hostapis() is not None
            window._open_voice()
            app.processEvents()
            assert window._voice_dialog is not None and window._voice_dialog.isVisible()
            assert not window._voice_service._route_active
            from array import array as _voice_array
            from voice_audio import VoiceAudio as _VoiceAudio
            class _VoiceFakeStream:
                def __init__(self, **kwargs): pass
                def start(self): pass
                def stop(self): pass
                def close(self): pass
            _voice = window._voice_service
            _voice.audio = _VoiceAudio(_VoiceFakeStream)
            _voice.start_route(1, 2)
            _cid = _voice.store.save('CI voice', _voice_array('h', [1000] * 5000))
            _bt_send = window._bt_server.send
            _responses = []
            window._bt_server.send = lambda data: _responses.append(data) or True
            window._dispatch_bt_ui_message({'type': 'VOICE_COMMAND', 'action': 'play', 'id': _cid})
            assert _responses[-1]['ok'] and not window._voice_dialog.isVisible()
            _voice.audio.mixer.mix([0] * 400)
            window._dispatch_bt_ui_message({'type': 'VOICE_COMMAND', 'action': 'pause'})
            _voice.audio.mixer.mix([0] * 400)
            assert _voice.audio.mixer.state == 'paused'
            _pos = _voice.audio.mixer.position
            window._dispatch_bt_ui_message({'type': 'VOICE_COMMAND', 'action': 'resume'})
            assert _voice.audio.mixer.position == _pos and _voice.audio.mixer.state == 'playing'
            window._dispatch_bt_ui_message({'type': 'VOICE_COMMAND', 'action': 'stop'})
            _voice.audio.mixer.mix([0] * 400)
            assert _voice.audio.mixer.state == 'stopped'
            window._voice_shortcut_map = {_cid: 'voiceci'}
            window._run_voice_shortcut(_cid, 1)
            assert _voice.audio.mixer.state == 'playing'
            _voice.close_route(); _voice.delete(_cid)
            window._voice_shortcut_map = {}
            window._bt_server.send = _bt_send
            window._voice_dialog.close()
            app.processEvents()

            sample_steps = [
                MacroStep(type=t, x=120, y=240, text="hello", keys=["ctrl", "c"], delay_ms=500, scroll_dy=3)
                for t in ("CLICK", "DOUBLE_CLICK", "RIGHT_CLICK", "DRAG", "WAIT", "COPY_SELECTION", "PASTE_TEXT", "TYPE_TEXT", "HOTKEY", "SCROLL")
            ]
            sample = CustomMacro(id="ci-smoke-1", name="CI Smoke Macro", mode="macro", steps=sample_steps)
            window._macros = window._storage.upsert_macro(sample)
            window._render_macros()
            app.processEvents()
            assert window.overview_macros_layout.count() > 0
            assert window.overview_macros_layout.itemAt(0).widget().text() == sample.name
            assert "Cairo" in QFontDatabase.families(), "Bundled Cairo font not registered"
            assert window._dashboard_cards["overview"].widget().objectName() == "DashboardOverview"
            for lang_code in ("en", "ar"):
                window._config.language = lang_code
                window._apply_theme_and_locale()
                window._open_editor(window._macros[0])
                app.processEvents()
                dlg = window._editor_dialog
                assert dlg is not None, f"Editor failed to open for {lang_code}"
                window._open_editor(window._macros[0])
                assert window._editor_dialog is dlg, "Duplicate editor dialog opened"
                assert len(dlg._rows) == len(sample_steps)
                expected_previous = "" if lang_code == "en" else "ci-en"
                assert dlg.edit_macro_shortcut.text() == expected_previous, "Saved shortcut was not loaded"
                dlg.edit_macro_shortcut.setText("ci-" + lang_code)
                row = dlg._rows[1]
                row.cmb_action.setCurrentIndex(row.cmb_action.findData("PAGE_TOP"))
                page_step = row.build_step()
                assert (page_step.type, page_step.text, page_step.x, page_step.y) == ("HOTKEY", "ctrl+home", 0, 0)
                row.cmb_action.setCurrentIndex(row.cmb_action.findData("PAGE_BOTTOM"))
                assert row.build_step().text == "ctrl+end"
                dlg.cmb_start_scroll.setCurrentIndex(dlg.cmb_start_scroll.findData("top"))
                dlg._duplicate_row(dlg._rows[0])
                dlg._delete_row(dlg._rows[-1])
                # Verify hide/restore during simulated point picking keeps dialog intact.
                dlg._picking_active = True
                dlg.hide()
                dlg._restore_after_capture()
                assert not dlg._closed, "Editor closed unexpectedly after hide/restore"
                dlg.edit_name.setText(f"CI Smoke Edited {lang_code}")
                dlg._save_macro()
                app.processEvents()
                assert window._editor_dialog is None, "Editor failed to close cleanly after save"
                assert window._macros[0].name == f"CI Smoke Edited {lang_code}"
                assert window._macros[0].start_scroll == "top"
                assert window._config.macro_shortcuts.get(sample.id) == "ci-" + lang_code
                assert window._config.macro_shortcut_mode == "anywhere", "Shortcut listener was not automatically enabled"
                assert window._shortcut_listener._listener is not None, "Global shortcut hook failed to start"
                assert window._storage.load_config().macro_shortcuts.get(sample.id) == "ci-" + lang_code
            window.edit_copy_scan_shortcut.setText("copy1")
            window._save_copy_scan_shortcut()
            assert window._config.macro_shortcuts.get(COPY_SCAN_SHORTCUT_ID) == "copy1"
            assert COPY_SCAN_SHORTCUT_ID in window._shortcut_snapshot()[1]
            from super_ui import SuperEditor
            from super_sequences import SuperStep
            editor = SuperEditor(sequence=None, macros=window._macros, shortcut="", shortcut_map=window._config.macro_shortcuts, language="ar", parent=window)
            editor.name.setText("CI Super")
            editor.kind.setCurrentIndex(editor.kind.findData("copy")); editor.add_step()
            editor.kind.setCurrentIndex(editor.kind.findData("tab_next")); editor.count.setValue(2); editor.add_step()
            editor.kind.setCurrentIndex(editor.kind.findData("macro")); editor.add_step()
            editor.kind.setCurrentIndex(editor.kind.findData("paste")); editor.add_step()
            editor.shortcut.setText("su1"); editor.save()
            assert editor.result_sequence is not None and len(editor.result_sequence.steps) == 4
            assert editor.result_sequence.steps[1].count == 2 and editor.result_shortcut == "su1"
            calls = []
            class _CopySession:
                _closed = False
                def send_json(self, payload: Dict[str, Any]) -> None:
                    calls.append(("response", payload))
            def _fake_copy(auto_detect: bool = False) -> Dict[str, Any]:
                calls.append(("scan", auto_detect))
                return {"ok": True, "text": "123456789", "phone": "123456789", "raw": "123456789", "normalized": True, "source": "screen"}
            window._automator.copy_selection = _fake_copy
            window._handle_bt_message_thread({"type": "COPY_SELECTION", "requestId": "ci"}, _CopySession())
            limit = time.monotonic() + 2
            while window._copy_in_flight and time.monotonic() < limit:
                app.processEvents()
                time.sleep(.01)
            assert ("scan", True) in calls and any(kind == "response" and value.get("type") == "COPY_SUCCESS" for kind, value in calls)
            calls.clear()
            window._start_copy_selection(auto_detect=True)
            limit = time.monotonic() + 2
            while window._copy_in_flight and time.monotonic() < limit:
                app.processEvents()
                time.sleep(.01)
            assert ("scan", True) in calls, "Desktop scan did not use the same copy path"
            calls.clear()
            from super_sequences import SuperSequence
            smoke_super = SuperSequence.create("CI super", [SuperStep("copy"), SuperStep("tab_next", count=2), SuperStep("paste")])
            window._supers = [smoke_super]
            window._automator.hotkey = lambda keys: calls.append(("hotkey", keys))
            window._automator.paste_text = lambda *args, **kwargs: calls.append(("paste",))
            window._automator.backend.set_clipboard = lambda text: calls.append(("clipboard", text))
            window._dispatch_bt_ui_message({"type": "RUN_SUPER", "id": smoke_super.id})
            limit = time.monotonic() + 3
            while window._super_controller and window._super_controller.is_running and time.monotonic() < limit:
                app.processEvents(); time.sleep(.01)
            assert ("scan", True) in calls and ("clipboard", "123456789") in calls and ("paste",) in calls
            assert calls.count(("hotkey", ["ctrl", "tab"])) == 2
            window._quit_app(fast_for_update=True)
            app.processEvents()
            return 0
        return app.exec()
    finally:
        if not self_test:
            _release_single_instance_mutex()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ZolTools Desktop — Bluetooth Macro & Control Hub")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--version-out", type=str, default="", help="Write version string to a file and exit")
    parser.add_argument("--check-imports", action="store_true", help="Verify bundled runtime imports and exit")
    parser.add_argument("--self-test-scanner", action="store_true", help="Verify live UIA/WinRT OCR scanner and exit")
    parser.add_argument("--self-test-gui", action="store_true", help="Verify MainWindow & MacroEditorDialog offscreen and exit")
    args, _unknown = parser.parse_known_args(argv)

    if args.self_test_gui:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            rc = run_gui(self_test=True)
            msg = f"GUI OK (rc={rc})\n"
            if args.version_out:
                Path(args.version_out).write_text(msg, encoding="utf-8")
            if sys.stdout is not None:
                sys.stdout.write(msg)
                sys.stdout.flush()
            os._exit(rc)
        except Exception as exc:
            err_msg = f"GUI ERROR: {type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            if args.version_out:
                Path(args.version_out).write_text(err_msg, encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.write(err_msg)
                sys.stderr.flush()
            os._exit(1)

    if args.self_test_scanner:
        try:
            summary = run_windows_self_test()
            msg = f"SCANNER OK: {summary}\n"
            if args.version_out:
                Path(args.version_out).write_text(msg, encoding="utf-8")
            if sys.stdout is not None:
                sys.stdout.write(msg)
                sys.stdout.flush()
            os._exit(0)
        except Exception as exc:
            err_msg = f"SCANNER ERROR: {type(exc).__name__}: {exc}\n"
            if args.version_out:
                Path(args.version_out).write_text(err_msg, encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.write(err_msg)
                sys.stderr.flush()
            os._exit(1)

    if args.check_imports:
        try:
            import PySide6.QtCore  # type: ignore  # noqa: F401
            import PySide6.QtGui  # type: ignore  # noqa: F401
            import PySide6.QtWidgets  # type: ignore  # noqa: F401
            import pynput  # type: ignore  # noqa: F401
            import pynput.keyboard  # type: ignore  # noqa: F401
            import pynput.mouse  # type: ignore  # noqa: F401
            import pyperclip  # type: ignore  # noqa: F401
            import segno  # type: ignore  # noqa: F401
            import serial  # type: ignore  # noqa: F401
            import serial.tools.list_ports  # type: ignore  # noqa: F401
            from backup_manager import BackupManager  # noqa: F401
            from macro_recorder import build_qt_recorder_classes  # noqa: F401
            from qr_pairing import build_pairing_payload, generate_qr_matrix  # noqa: F401
            from screen_scanner import extract_screen_phone_candidates  # noqa: F401
            from genesys_watcher import GenesysConfig, GenesysStateMachine  # noqa: F401
            if sys.platform == "win32":
                if not hasattr(sys, "coinit_flags"):
                    setattr(sys, "coinit_flags", 0)
                import comtypes  # type: ignore  # noqa: F401
                import comtypes.client  # type: ignore  # noqa: F401
                import winrt.windows.globalization  # type: ignore  # noqa: F401
                import winrt.windows.graphics.imaging  # type: ignore  # noqa: F401
                import winrt.windows.media.ocr  # type: ignore  # noqa: F401
                import winrt.windows.storage.streams  # type: ignore  # noqa: F401
            if [c.phone for c in extract_screen_phone_candidates("Call +249 91 301 4126 02:15")] != ["913014126"]:
                raise RuntimeError("Screen phone extractor smoke test failed")
            build_qt_recorder_classes()
            if not generate_qr_matrix(build_pairing_payload("AA:BB:CC:DD:EE:FF", "1234", "ZolTools")):
                raise RuntimeError("QR matrix generation returned empty output")
            if not resource_path("assets/icon.ico").exists():
                raise FileNotFoundError("Bundled assets/icon.ico is missing")
        except Exception as exc:
            err_msg = f"ERROR: {type(exc).__name__}: {exc}\n"
            if args.version_out:
                Path(args.version_out).write_text(err_msg, encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.write(err_msg)
            return 1

    if args.version_out:
        Path(args.version_out).write_text(f"ZolTools Desktop {APP_VERSION}\n", encoding="utf-8")

    if args.version or args.version_out or args.check_imports:
        if sys.stdout is not None:
            sys.stdout.write(f"ZolTools Desktop {APP_VERSION}\n")
        return 0

    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
