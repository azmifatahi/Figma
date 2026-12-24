# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec bundling ZolTool Desktop into a single-file Windows EXE."""

from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
APP_ROOT = Path(SPECPATH).resolve()
ASSETS_DIR = APP_ROOT / "assets"
ICON_PATH = ASSETS_DIR / "icon.ico"

datas = [(str(APP_ROOT.parent / "updates" / "changelog_history.json"), "updates")]
if ASSETS_DIR.exists():
    datas.append((str(ASSETS_DIR), "assets"))

extra_hiddenimports = []
if sys.platform == "win32":
    for mod in (
        "winrt",
        "winrt.windows.foundation",
        "winrt.windows.foundation.collections",
        "winrt.windows.globalization",
        "winrt.windows.graphics.imaging",
        "winrt.windows.media.ocr",
        "winrt.windows.storage.streams",
    ):
        try:
            datas += collect_data_files(mod, includes=["**/*.pywinrt", "*.pywinrt"])
            extra_hiddenimports += collect_submodules(mod)
        except Exception:
            pass
    for cmod in ("comtypes", "comtypes.gen"):
        try:
            extra_hiddenimports += collect_submodules(cmod)
        except Exception:
            pass

a = Analysis(
    [str(APP_ROOT / "main.py")],
    pathex=[str(APP_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "serial.tools.list_ports",
        "serial.tools.list_ports_windows",
        "serial.win32",
        "segno",
        "segno.encoder",
        "screen_scanner",
        "genesys_watcher",
    ] + sorted(set(extra_hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "_tkinter",
        "unittest",
        "pytest",
        "numpy",
        "matplotlib",
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtPdf",
        "PySide6.QtSql",
        "PySide6.QtNetwork",
        "PySide6.QtTest",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtPrintSupport",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="ZolTools-Desktop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)
