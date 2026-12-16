"""Stability tests for atomic storage retries, corrupt-config quarantine, and Bluetooth isolation."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

DESKTOP_DIR = Path(__file__).resolve().parent.parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

import macro_storage
from bluetooth_server import BluetoothSession, PinAuthenticator
from macro_storage import DesktopConfig, MacroStorage, _atomic_write_json
from main import _format_timestamp_ms, _safe_float, _safe_int


def test_atomic_write_retries_transient_permission_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "config.json"
    real_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError("simulated AV lock")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    _atomic_write_json(target, {"pin": "4321"}, retries=5)
    assert attempts["count"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"pin": "4321"}
    # No leftover temporary files.
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]


def test_load_config_does_not_overwrite_on_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    storage = MacroStorage(tmp_path)
    storage.save_config(DesktopConfig(pin="9876", language="ar"))
    original = storage.config_path.read_text(encoding="utf-8")

    monkeypatch.setattr(macro_storage, "_read_text_with_retry", lambda _p, retries=3: (_ for _ in ()).throw(PermissionError("locked")))
    fallback = storage.load_config()
    assert isinstance(fallback, DesktopConfig)
    # Original config.json remains untouched on disk.
    assert storage.config_path.read_text(encoding="utf-8") == original


def test_load_config_quarantines_corrupt_json(tmp_path: Path) -> None:
    storage = MacroStorage(tmp_path)
    storage.data_dir.mkdir(parents=True, exist_ok=True)
    storage.config_path.write_text("{corrupt", encoding="utf-8")

    recovered = storage.load_config()
    assert isinstance(recovered, DesktopConfig)
    backups = list(tmp_path.glob("config.json.corrupt-*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{corrupt"


def test_bluetooth_session_survives_handler_exception() -> None:
    sent: list[dict] = []
    closed = {"flag": False}

    def on_message(msg: dict, _sess: BluetoothSession) -> None:
        if msg.get("type") == "BOOM":
            raise RuntimeError("boom!")

    sess = BluetoothSession(
        send_bytes=lambda b: sent.append(json.loads(b.decode("utf-8"))),
        close_fn=lambda: closed.__setitem__("flag", True),
        authenticator=PinAuthenticator(lambda: "1234"),
        desktop_info_provider=lambda: {"desktopName": "PC", "version": "2.4.1"},
        on_authenticated=lambda _s, _n: None,
        on_auth_failed=lambda _c, _r: None,
        on_message=on_message,
    )
    assert sess.feed_bytes('{"type":"AUTH","pin":"1234"}\n')
    assert sess.authenticated
    # Handler exception returns ERROR frame without dropping the session.
    assert sess.feed_bytes('{"type":"BOOM","requestId":"r1"}\n')
    assert not closed["flag"]
    assert any(m.get("type") == "ERROR" and m.get("code") == "HANDLER_ERROR" for m in sent)
    # Subsequent PING still succeeds.
    assert sess.feed_bytes('{"type":"PING","ts":1}\n')
    assert any(m.get("type") == "PONG" for m in sent)


def test_safe_numeric_and_timestamp_helpers() -> None:
    assert _safe_float("3.5") == 3.5
    assert _safe_float(float("nan"), 1.0) == 1.0
    assert _safe_float("bad", 2.0) == 2.0
    assert _safe_int(float("inf"), 0) == 0
    assert _safe_int("12.9") == 12
    assert _format_timestamp_ms(0) != ""
    assert _format_timestamp_ms(10**18) != ""
