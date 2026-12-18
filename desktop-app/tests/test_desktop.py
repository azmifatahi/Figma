"""Comprehensive unit tests for ZolTool Desktop core modules (headless, cross-platform)."""

from __future__ import annotations

import ast
import ctypes
import hashlib
import json
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

DESKTOP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = DESKTOP_DIR.parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

from bluetooth_server import (  # noqa: E402
    SPP_UUID,
    BluetoothSession,
    LineFramer,
    PinAuthenticator,
    _SOCKADDR_BTH,
    is_likely_bluetooth_com_port,
)
from i18n import (  # noqa: E402
    TRANSLATIONS,
    combine_delay_ms,
    format_duration,
    is_rtl,
    split_delay_ms,
    tr,
)
from macro_recorder import LiveRecordingSession, MacroHudController, ManualPickSession  # noqa: E402
from macro_storage import (  # noqa: E402
    CustomMacro,
    DesktopConfig,
    MacroStep,
    MacroStorage,
    generate_pin,
    is_valid_pin,
    merge_macro_lists,
)
from screen_automator import (  # noqa: E402
    MacroRunStatus,
    NullInputBackend,
    ScreenAutomator,
    compute_absolute_coords,
    extract_first_phone,
    normalize_clipboard_text,
    normalize_phone_number,
    parse_hotkey,
    sleep_interruptible,
    to_ascii_digits,
)
import updater as updater_mod  # noqa: E402
from updater import (  # noqa: E402
    LAST_ERROR_NAME,
    LAST_SUCCESS_NAME,
    STAGED_EXE_NAME,
    SWAP_SCRIPT_NAME,
    UpdateCancelledError,
    UpdateInfo,
    apply_update_and_restart,
    can_write_target_exe,
    cleanup_stale_updates,
    compare_semver,
    compute_file_sha256,
    consume_last_update_error,
    consume_last_update_success,
    create_swap_batch_script,
    default_updates_dir,
    download_update,
    parse_update_manifest,
    verify_sha256,
)


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.slept: List[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


# ---------------------------------------------------------------------------
# 1. JSON Line Framing & Bluetooth Protocol
# ---------------------------------------------------------------------------


def test_line_framer_handles_partial_and_multi_chunks() -> None:
    framer = LineFramer()
    assert framer.feed(b'{"type":"PI') == []
    assert framer.feed(b'NG"}\r\n\n{"type":"STOP"}\n{"a":') == [
        '{"type":"PING"}',
        '{"type":"STOP"}',
    ]
    assert framer.feed(b"1}\n") == ['{"a":1}']


def test_line_framer_splits_multibyte_arabic_utf8() -> None:
    framer = LineFramer()
    payload = '{"type":"TYPE_TEXT","text":"مرحبا زول تول"}\n'.encode("utf-8")
    out: List[str] = []
    # Feed one byte at a time to ensure multi-byte UTF-8 isn't corrupted across chunks.
    for i in range(len(payload)):
        out.extend(framer.feed(payload[i:i + 1]))
    assert len(out) == 1
    assert json.loads(out[0])["text"] == "مرحبا زول تول"


def test_line_framer_overflow_discards_until_newline() -> None:
    overflows: List[int] = []
    framer = LineFramer(max_line_bytes=64, on_overflow=overflows.append)
    assert framer.feed(b"x" * 100) == []
    assert overflows == [64]
    assert framer.feed(b"still-too-long") == []
    assert framer.feed(b"end\n" + b'{"ok":true}\n') == ['{"ok":true}']


def test_sockaddr_bth_packed_size_and_spp_uuid() -> None:
    assert SPP_UUID == "00001101-0000-1000-8000-00805F9B34FB"
    # ws2bth.h pshpack1: USHORT(2) + BTH_ADDR(8) + GUID(16) + ULONG(4) = 30 bytes
    assert ctypes.sizeof(_SOCKADDR_BTH) == 30


def test_bluetooth_server_opens_no_tcp_udp_sockets() -> None:
    source = (DESKTOP_DIR / "bluetooth_server.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_attrs = {"AF_INET", "AF_INET6", "SOCK_DGRAM", "create_server"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in forbidden_attrs, f"Forbidden socket attribute: {node.attr}"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Ignore docstrings by checking actual bind literals (e.g. "127.0.0.1" standalone)
            assert node.value not in ("127.0.0.1", "0.0.0.0"), f"Forbidden bind host literal: {node.value}"


def test_pin_authenticator_and_rate_limiting() -> None:
    clock = FakeClock()
    auth = PinAuthenticator(lambda: "4829", max_failures=3, lockout_seconds=30.0, monotonic_fn=clock.monotonic)

    assert auth.verify("123")[0] is False  # too short
    assert auth.verify("0000")[1] == "INVALID_PIN"
    assert auth.verify("9999")[1] == "INVALID_PIN"

    # 4th attempt is locked out even with correct PIN.
    ok, code, _ = auth.verify("4829")
    assert not ok and code == "RATE_LIMITED"

    # After cooldown expires, correct PIN succeeds.
    clock.now += 31.0
    ok, code, _ = auth.verify("4829")
    assert ok and code == ""


def test_bluetooth_session_handshake_and_dispatch() -> None:
    sent: List[Dict[str, Any]] = []
    received: List[Dict[str, Any]] = []
    auth_events: List[str] = []
    closed = {"flag": False}

    auth = PinAuthenticator(lambda: "123456")
    session = BluetoothSession(
        send_bytes=lambda data: sent.append(json.loads(data.decode("utf-8"))),
        close_fn=lambda: closed.__setitem__("flag", True),
        authenticator=auth,
        desktop_info_provider=lambda: {
        "deviceId": "laptop-lab-01",
        "desktopName": "LAB-PC",
        "version": "2.0.0",
        "screenWidth": 1920,
        "screenHeight": 1080,
    },
        on_authenticated=lambda _s, name: auth_events.append(f"ok:{name}"),
        on_auth_failed=lambda code, _r: auth_events.append(f"fail:{code}"),
        on_message=lambda msg, _s: received.append(msg),
        peer_address="AA:BB:CC:DD:EE:FF",
    )

    # PING is allowed before AUTH.
    assert session.feed_bytes(b'{"type":"PING","ts":42}\n') is True
    assert sent[-1] == {"type": "PONG", "ts": 42}

    # Command before AUTH is rejected.
    assert session.feed_bytes(b'{"type":"MOUSE_MOVE","dx":5,"dy":5}\n') is False
    assert sent[-1]["type"] == "AUTH_ERROR"
    assert sent[-1]["code"] == "UNAUTHORIZED"
    assert received == []

    # Wrong PIN rejected.
    assert session.feed_bytes(b'{"type":"AUTH","pin":"0000"}\n') is False
    assert sent[-1]["type"] == "AUTH_ERROR"

    # Valid PIN succeeds and unlocks message dispatch.
    assert session.feed_bytes(b'{"type":"AUTH","pin":"123456","deviceName":"Pixel 8"}\n') is True
    assert sent[-1]["type"] == "AUTH_OK"
    assert sent[-1]["deviceId"] == "laptop-lab-01"
    assert sent[-1]["desktopName"] == "LAB-PC"
    assert session.authenticated is True
    assert auth_events[-1] == "ok:Pixel 8"

    # Invalid JSON sends ERROR without killing authenticated session.
    assert session.feed_bytes(b"{broken\n") is True
    assert sent[-1]["type"] == "ERROR"
    assert sent[-1]["code"] == "INVALID_JSON"

    # Authenticated command reaches callback.
    assert session.feed_bytes(b'{"type":"LEFT_CLICK"}\n') is True
    assert received == [{"type": "LEFT_CLICK"}]


def test_bluetooth_com_port_detection() -> None:
    assert is_likely_bluetooth_com_port("COM5", "Standard Serial over Bluetooth link (COM5)", "BTHENUM\\{00001101}")
    assert is_likely_bluetooth_com_port("/dev/rfcomm0")
    assert is_likely_bluetooth_com_port("/dev/cu.Bluetooth-Incoming-Port")
    assert not is_likely_bluetooth_com_port("COM1", "Communications Port (COM1)", "ACPI\\PNP0501")
    assert not is_likely_bluetooth_com_port("/dev/ttyUSB0", "USB-Serial Controller")


# ---------------------------------------------------------------------------
# 2. Phone Number Normalization & Screen Automator
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("249913014126", "913014126"),
        ("+249 91 301 4126", "913014126"),
        ("0913014126", "913014126"),
        ("913014126", "913014126"),
        ("+249 91 234 5678", "912345678"),
        ("00249-912-345-678", "912345678"),
        ("249912345678", "912345678"),
        ("+2490912345678", "912345678"),
        ("\u200e+٢٤٩ ٩١ ٢٣٤ ٥٦٧٨\u200f", "912345678"),
        ("۰۹۱۲۳۴۵۶۷۸", "912345678"),
        ("+20 100 123 4567", "+201001234567"),
        ("00201001234567", "00201001234567"),
        ("12345", ""),
        ("", ""),
    ],
)
def test_normalize_phone_number(raw: str, expected: str) -> None:
    assert normalize_phone_number(raw, country_code="249") == expected


def test_to_ascii_digits_and_clipboard_normalization() -> None:
    assert to_ascii_digits("٠١٢٣٤٥٦٧٨٩") == "0123456789"
    assert normalize_clipboard_text("tel:+249 912 345 678") == ("912345678", True)
    assert normalize_clipboard_text("249913014126") == ("913014126", True)
    assert normalize_clipboard_text("Ticket #44120 - VIP Account") == ("Ticket #44120 - VIP Account", False)
    assert extract_first_phone("Caller: +249 99 887 7665 (Active)") == "998877665"


def test_copy_selection_updates_clipboard_with_normalized_phone() -> None:
    class CopyBackend(NullInputBackend):
        def hotkey(self, keys: List[str]) -> None:
            super().hotkey(keys)
            if list(keys) == ["ctrl", "c"]:
                self.clipboard = "+249 91 555 4433"

    clock = FakeClock()
    backend = CopyBackend()
    backend.clipboard = "old"
    automator = ScreenAutomator(backend=backend, country_code="249", sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)

    result = automator.copy_selection()
    assert result["ok"] is True
    assert result["phone"] == "915554433"
    assert result["normalized"] is True
    assert backend.clipboard == "915554433"


def test_move_mouse_preserves_subpixel_remainder() -> None:
    backend = NullInputBackend()
    automator = ScreenAutomator(backend=backend)
    for _ in range(4):
        automator.move_mouse(1, -1, sensitivity=0.3)
    # 4 * 0.3 = 1.2 -> emits exactly 1px in each direction instead of dropping all 4.
    assert backend.cursor_x == 1
    assert backend.cursor_y == -1


def test_compute_absolute_coords_and_hotkeys() -> None:
    assert compute_absolute_coords(0, 0, 0, 0, 1920, 1080) == (0, 0)
    assert compute_absolute_coords(1919, 1079, 0, 0, 1920, 1080) == (65535, 65535)
    # Dual monitor: left monitor spans -1920..0, total width 3840
    assert compute_absolute_coords(-1920, 0, -1920, 0, 3840, 1080) == (0, 0)
    assert compute_absolute_coords(1919, 1079, -1920, 0, 3840, 1080) == (65535, 65535)
    assert parse_hotkey("Ctrl + Shift + Tab") == ["ctrl", "shift", "tab"]
    assert parse_hotkey(["ALT", "tab", "unknown_key"]) == ["alt", "tab"]


# ---------------------------------------------------------------------------
# 3. Macro Delay Scheduling (Seconds & Minutes) & Abort
# ---------------------------------------------------------------------------


def test_delay_helpers_and_formatting() -> None:
    assert combine_delay_ms(1, 30) == 90_000
    assert combine_delay_ms(0, 0.5) == 500
    assert combine_delay_ms(-2, -1) == 0
    assert split_delay_ms(90_000) == (1, 30.0)
    assert split_delay_ms(125_500) == (2, 5.5)
    assert split_delay_ms(500) == (0, 0.5)

    assert format_duration(0, "en") == "0s"
    assert format_duration(500, "en") == "0.5s"
    assert format_duration(15_000, "en") == "15s"
    assert format_duration(90_000, "en") == "1m 30s"
    assert format_duration(120_000, "en") == "2m"
    assert format_duration(90_000, "ar") == "1 د 30 ث"
    assert is_rtl("ar") is True
    assert is_rtl("en") is False


def test_sleep_interruptible_completes_and_emits_ticks() -> None:
    clock = FakeClock()
    stop = threading.Event()
    ticks: List[int] = []
    ok = sleep_interruptible(
        delay_ms=2500,
        stop_event=stop,
        on_tick=ticks.append,
        poll_interval_ms=250,
        tick_interval_ms=1000,
        sleep_fn=clock.sleep,
        monotonic_fn=clock.monotonic,
    )
    assert ok is True
    assert pytest.approx(sum(clock.slept), abs=0.01) == 2.5
    assert len(ticks) >= 2
    assert ticks[0] == 2500


def test_sleep_interruptible_aborts_immediately() -> None:
    clock = FakeClock()
    stop = threading.Event()

    def _sleep(sec: float) -> None:
        clock.sleep(sec)
        if clock.now >= 100.5:
            stop.set()

    ok = sleep_interruptible(
        delay_ms=90_000,  # 1m 30s
        stop_event=stop,
        poll_interval_ms=100,
        sleep_fn=_sleep,
        monotonic_fn=clock.monotonic,
    )
    assert ok is False
    assert sum(clock.slept) < 1.0


def test_run_macro_executes_minutes_and_seconds_and_aborts_on_esc() -> None:
    clock = FakeClock()
    backend = NullInputBackend()
    automator = ScreenAutomator(
        backend=backend,
        sleep_fn=clock.sleep,
        monotonic_fn=clock.monotonic,
        poll_interval_ms=500,
        tick_interval_ms=30_000,
    )
    macro = CustomMacro(
        name="Follow-Up",
        mode="macro",
        steps=[
            MacroStep(type="CLICK", x=100, y=200, delay_ms=0),
            MacroStep(type="PASTE_TEXT", x=300, y=400, text="0912345678", delay_ms=combine_delay_ms(1, 30)),
            MacroStep(type="DOUBLE_CLICK", x=500, y=600, delay_ms=500),
        ],
    )
    statuses: List[MacroRunStatus] = []
    final = automator.run_macro(macro, on_status=statuses.append, blocking=True)
    assert final is not None and final.status == "completed"
    assert pytest.approx(sum(clock.slept), abs=0.2) == 90.5 + 0.05  # includes tiny paste/click settle
    assert ("move_abs", 100, 200) in backend.events
    assert ("move_abs", 300, 400) in backend.events
    assert ("set_clipboard", "0912345678") in backend.events
    assert ("click", "left", True) in backend.events

    # Verify Esc aborts during a long wait.
    backend2 = NullInputBackend()
    backend2.escape_pressed = True
    automator2 = ScreenAutomator(backend=backend2, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    aborted = automator2.run_macro(macro, blocking=True)
    assert aborted is not None and aborted.status == "stopped"
    assert backend2.events == []


# ---------------------------------------------------------------------------
# 4. Macro Recorder (Manual Picker & Live Click Recorder)
# ---------------------------------------------------------------------------


def test_manual_pick_session_workflow() -> None:
    session = ManualPickSession(default_next_delay_ms=1000)
    session.add_point(120, 240)
    session.add_point(480, 360)
    session.add_point(800, 500, click_type="RIGHT_CLICK")
    session.set_delay(1, minutes=1, seconds=15.5)
    assert len(session.points) == 3
    session.undo()
    steps = session.to_macro_steps()
    assert len(steps) == 2
    assert steps[0].delay_ms == 0
    assert (steps[0].x, steps[0].y) == (120, 240)
    assert steps[1].delay_ms == 75_500
    assert (steps[1].x, steps[1].y) == (480, 360)


def test_live_recording_session_timing_double_click_and_ignore() -> None:
    clock = FakeClock(start=10.0)
    # Ignore toolbar area at top (y < 60)
    session = LiveRecordingSession(
        double_click_ms=400,
        double_click_px=6,
        monotonic_fn=clock.monotonic,
        ignore_point_fn=lambda _x, y: y < 60,
    )
    session.start()

    assert session.record_click(500, 20, "left") is None  # ignored toolbar click
    session.record_click(200, 300, "left")  # first click -> delay 0
    clock.now += 0.20  # 200ms later, same spot -> collapses into DOUBLE_CLICK
    session.record_click(202, 301, "left")
    clock.now += 2.50  # 2.5s later
    session.record_click(600, 400, "right")
    clock.now += 65.0  # 1m 5s later
    session.record_click(600, 400, "left")

    steps = session.stop()
    assert len(steps) == 3
    assert steps[0].type == "DOUBLE_CLICK" and steps[0].delay_ms == 0
    assert steps[1].type == "RIGHT_CLICK" and steps[1].delay_ms == 2500
    assert steps[2].type == "CLICK" and steps[2].delay_ms == 65_000


# ---------------------------------------------------------------------------
# 5. Macro Serialization, Storage & Bidirectional Sync
# ---------------------------------------------------------------------------


def test_macro_storage_persistence_and_legacy_migration(tmp_path: Path) -> None:
    storage = MacroStorage(tmp_path)
    cfg = storage.load_config()
    assert is_valid_pin(cfg.pin)
    cfg.pin = generate_pin(6)
    cfg.language = "ar"
    storage.save_config(cfg)
    assert storage.load_config().pin == cfg.pin
    assert storage.load_config().language == "ar"

    macro = CustomMacro.from_dict({
        "id": "m1",
        "name": "Legacy Flow",
        "colorHex": "#0891b2",
        "showOnOverlay": True,
        "mode": "macro",
        "steps": [
            {"type": "COPY_PHONE", "delaySeconds": 0.5},
            {"type": "OPEN_DETAILS", "delayMs": 1000},
            {"type": "PASTE_CLIPBOARD", "x": 400, "y": 250, "delayMs": 500},
            {"type": "BACK_TO_CALL", "delayMs": 200},
            {"type": "LEFT_CLICK", "x": 10, "y": 20},
        ],
    })
    assert [s.type for s in macro.steps] == [
        "COPY_SELECTION",
        "HOTKEY",
        "PASTE_TEXT",
        "HOTKEY",
        "CLICK",
    ]
    assert macro.steps[0].delay_ms == 500
    assert macro.steps[1].text == "ctrl+tab"
    assert macro.steps[3].text == "ctrl+shift+tab"

    storage.upsert_macro(macro)
    reloaded = storage.load_macros()
    assert len(reloaded) == 1
    assert reloaded[0].id == "m1"
    assert reloaded[0].color_hex == "#0891B2"

    storage.duplicate_macro("m1")
    assert len(storage.load_macros()) == 2
    storage.move_macro(1, 0)
    assert storage.load_macros()[1].id == "m1"
    storage.delete_macro("m1")
    assert len(storage.load_macros()) == 1


def test_bidirectional_sync_merge_vs_replace(tmp_path: Path) -> None:
    storage = MacroStorage(tmp_path)
    local_a = CustomMacro(id="a", name="Local A Old", updated_at=100)
    local_b = CustomMacro(id="b", name="Local B Only", updated_at=200)
    storage.save_macros([local_a, local_b])

    remote = [
        CustomMacro(id="a", name="Remote A Newer", updated_at=300).to_dict(),
        CustomMacro(id="c", name="Remote C Only", updated_at=150).to_dict(),
    ]
    merged, should_reply = storage.apply_remote_sync(remote, mode="merge")
    assert should_reply is True
    assert [(m.id, m.name) for m in merged] == [
        ("a", "Remote A Newer"),
        ("b", "Local B Only"),
        ("c", "Remote C Only"),
    ]

    # Empty merge from a brand-new phone must NOT wipe desktop macros.
    still_there, reply = storage.apply_remote_sync([], mode="merge")
    assert reply is True
    assert len(still_there) == 3

    # Authoritative replace updates list and does NOT echo back.
    replaced, reply2 = storage.apply_remote_sync([local_b.to_dict()], mode="replace")
    assert reply2 is False
    assert [m.id for m in replaced] == ["b"]

    payload = MacroStorage.build_sync_payload(replaced, mode="replace")
    assert payload["type"] == "SYNC_MACROS"
    assert payload["mode"] == "replace"
    assert len(payload["macros"]) == 1
    assert "deviceId" not in payload


def test_device_id_persistence_and_authoritative_phone_sync(tmp_path: Path) -> None:
    # Legacy config.json without deviceId gets a stable, persisted unique ID.
    dir_a = tmp_path / "laptop_a"
    dir_a.mkdir()
    (dir_a / "config.json").write_text(json.dumps({"pin": "1234", "language": "ar"}), encoding="utf-8")
    storage_a = MacroStorage(dir_a)
    cfg_a1 = storage_a.load_config()
    assert cfg_a1.device_id
    assert json.loads((dir_a / "config.json").read_text(encoding="utf-8"))["deviceId"] == cfg_a1.device_id
    assert storage_a.load_config().device_id == cfg_a1.device_id

    # A second laptop has a completely independent device_id.
    storage_b = MacroStorage(tmp_path / "laptop_b")
    cfg_b = storage_b.load_config()
    assert cfg_b.device_id != cfg_a1.device_id

    keep = CustomMacro(id="keep", name="Keep Me", updated_at=100)
    deleted = CustomMacro(id="deleted", name="Deleted On Laptop", updated_at=9999)
    other = CustomMacro(id="other", name="From Laptop B", updated_at=5000)
    storage_a.save_macros([keep])

    # Legacy merge from phone (even with matching deviceId and newer timestamp) must NOT resurrect deleted macro.
    res, accepted, should_push = storage_a.resolve_phone_sync(
        [keep.to_dict(), deleted.to_dict()],
        mode="merge",
        expected_device_id=cfg_a1.device_id,
        incoming_device_id=cfg_a1.device_id,
    )
    assert accepted is False
    assert should_push is True
    assert [m.id for m in res] == ["keep"]
    assert [m.id for m in storage_a.load_macros()] == ["keep"]

    # Replace payload with mismatched deviceId (another laptop) must be rejected.
    res, accepted, should_push = storage_a.resolve_phone_sync(
        [other.to_dict()],
        mode="replace",
        expected_device_id=cfg_a1.device_id,
        incoming_device_id=cfg_b.device_id,
    )
    assert accepted is False
    assert should_push is True
    assert [m.id for m in storage_a.load_macros()] == ["keep"]

    # Replace payload missing deviceId (unscoped/legacy client) must also be rejected.
    res, accepted, should_push = storage_a.resolve_phone_sync(
        [other.to_dict()],
        mode="replace",
        expected_device_id=cfg_a1.device_id,
        incoming_device_id="",
    )
    assert accepted is False
    assert should_push is True
    assert [m.id for m in storage_a.load_macros()] == ["keep"]

    # Non-list payload is rejected without mutating disk.
    res, accepted, should_push = storage_a.resolve_phone_sync(
        "not-a-list",
        mode="replace",
        expected_device_id=cfg_a1.device_id,
        incoming_device_id=cfg_a1.device_id,
    )
    assert accepted is False
    assert should_push is True
    assert [m.id for m in storage_a.load_macros()] == ["keep"]

    # Explicit replace from an active-session edit stamped with this laptop's exact deviceId is accepted.
    edited = CustomMacro(id="phone-new", name="Added While Connected", updated_at=200)
    res, accepted, should_push = storage_a.resolve_phone_sync(
        [keep.to_dict(), edited.to_dict()],
        mode="replace",
        expected_device_id=cfg_a1.device_id,
        incoming_device_id=cfg_a1.device_id,
    )
    assert accepted is True
    assert should_push is False
    assert [m.id for m in storage_a.load_macros()] == ["keep", "phone-new"]

    scoped_payload = MacroStorage.build_sync_payload(res, mode="replace", device_id=cfg_a1.device_id)
    assert scoped_payload["deviceId"] == cfg_a1.device_id
    assert scoped_payload["mode"] == "replace"


# ---------------------------------------------------------------------------
# 6. Updater & version.json Comparison + i18n Parity
# ---------------------------------------------------------------------------


def test_semver_and_manifest_parsing(tmp_path: Path) -> None:
    assert compare_semver("2.0.1", "2.0.0") == 1
    assert compare_semver("2.0.0", "2.0.0") == 0
    assert compare_semver("1.9.9", "2.0.0") == -1
    assert compare_semver("v2.1", "2.0.9") == 1

    sample_file = tmp_path / "ZolTool-Desktop.exe"
    sample_file.write_bytes(b"MZ-test-binary-content")
    digest = hashlib.sha256(b"MZ-test-binary-content").hexdigest()
    assert compute_file_sha256(sample_file) == digest
    assert verify_sha256(sample_file, digest) is True
    assert verify_sha256(sample_file, "0" * 64) is False

    manifest = {
        "version": "2.1.0",
        "release_url": "https://github.com/azmifatahi/Figma/releases/tag/v2.1.0",
        "desktop": {
            "version": "2.1.0",
            "exe_url": "https://github.com/azmifatahi/Figma/releases/download/v2.1.0/ZolTool-Desktop.exe",
            "sha256": digest,
            "changelog_en": "New features",
            "changelog_ar": "مزايا جديدة",
        },
        "android": {
            "version": "2.1.0",
            "version_code": 4,
            "apk_url": "https://github.com/azmifatahi/Figma/releases/download/v2.1.0/zoltool.apk",
            "sha256": digest,
            "changelog_en": "New features",
            "changelog_ar": "مزايا جديدة",
        },
    }
    info = parse_update_manifest(manifest, current_version="2.0.0")
    assert info.is_update_available is True
    assert info.changelog_for("ar") == "مزايا جديدة"
    assert parse_update_manifest(manifest, current_version="2.1.0").is_update_available is False

    # Reject non-HTTPS download URL.
    bad = json.loads(json.dumps(manifest))
    bad["desktop"]["exe_url"] = "http://example.com/ZolTool.exe"
    with pytest.raises(ValueError, match="HTTPS"):
        parse_update_manifest(bad)

    # Swap batch helper script contains wait, move, copy fallback, rollback, PyInstaller cleanup, start, and self-delete.
    bat = create_swap_batch_script(sample_file, tmp_path / "target" / "ZolTool-Desktop.exe", pid=4321, script_path=tmp_path / "swap.bat")
    bat_text = bat.read_text(encoding="utf-8")
    assert "chcp 65001" in bat_text
    assert "PID eq 4321" in bat_text
    assert 'move /Y "%DST%" "%BAK%"' in bat_text
    assert 'if exist "%DST%" goto swap_retry' in bat_text
    assert 'move /Y "%SRC%" "%DST%"' in bat_text
    assert 'copy /Y "%SRC%" "%DST%"' in bat_text
    assert 'set "_MEIPASS2="' in bat_text
    assert 'start "" "%DST%"' in bat_text
    assert "macros.json" not in bat_text
    assert "config.json" not in bat_text


def test_silent_macro_execution_and_hud_controller(tmp_path: Path) -> None:
    # Default config disables the on-screen HUD (silent macro execution).
    storage = MacroStorage(tmp_path / "data")
    cfg = storage.load_config()
    assert cfg.show_macro_hud is False
    assert cfg.to_dict()["showMacroHud"] is False

    # Existing v2.0.0 config.json without showMacroHud also defaults to False.
    storage.config_path.write_text(json.dumps({"pin": "1234", "language": "en"}), encoding="utf-8")
    migrated = storage.load_config()
    assert migrated.show_macro_hud is False

    # Persists True round-trip and accepts snake_case fallback.
    migrated.show_macro_hud = True
    storage.save_config(migrated)
    assert storage.load_config().show_macro_hud is True
    assert DesktopConfig.from_dict({"pin": "1234", "show_macro_hud": True}).show_macro_hud is True

    # MacroHudController never instantiates or displays a widget when disabled.
    created = 0
    shown_messages: List[str] = []
    hidden_count = 0

    class FakeHud:
        def show_status(self, message: str, hint: str) -> None:
            shown_messages.append(f"{message}|{hint}")

        def hide(self) -> None:
            nonlocal hidden_count
            hidden_count += 1

    def factory() -> FakeHud:
        nonlocal created
        created += 1
        return FakeHud()

    ctrl = MacroHudController(factory=factory, enabled=False)
    clock = FakeClock()
    backend = NullInputBackend()
    automator = ScreenAutomator(backend=backend, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    macro = CustomMacro(
        name="SilentWrapUp",
        steps=[
            MacroStep(type="CLICK", x=100, y=200, delay_ms=0),
            MacroStep(type="CLICK", x=300, y=400, delay_ms=1000),
        ],
    )
    reported_statuses: List[MacroRunStatus] = []

    def on_status(st: MacroRunStatus) -> None:
        reported_statuses.append(st)
        if st.status == "running":
            ctrl.show_status(f"{st.name} {st.step_index}/{st.total_steps}", "Esc")
        else:
            ctrl.hide()

    final = automator.run_macro(macro, on_status=on_status, blocking=True)
    assert final.status == "completed"
    assert created == 0
    assert shown_messages == []
    assert any(st.status == "running" for st in reported_statuses)
    assert reported_statuses[-1].status == "completed"

    # Enabling lazily creates and shows the HUD; disabling hides it immediately.
    ctrl.set_enabled(True)
    assert ctrl.show_status("Step 1/2", "Esc") is True
    assert created == 1
    assert len(shown_messages) == 1
    ctrl.set_enabled(False)
    assert hidden_count == 1
    assert ctrl.show_status("Step 2/2", "Esc") is False
    assert len(shown_messages) == 1


def test_updater_staging_in_localappdata_and_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updater_mod.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    updates_dir = default_updates_dir()
    assert updates_dir == tmp_path / "LocalAppData" / "ZolTool" / "updates"

    monkeypatch.setattr(updater_mod.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert default_updates_dir() == tmp_path / "xdg" / "zoltool" / "updates"

    # Default swap script path resolves to apply_update.bat inside updates dir.
    src_exe = updates_dir / STAGED_EXE_NAME
    src_exe.parent.mkdir(parents=True, exist_ok=True)
    src_exe.write_bytes(b"MZ-fake-exe")
    monkeypatch.setattr(updater_mod.sys, "platform", "win32")
    bat = create_swap_batch_script(src_exe, tmp_path / "ZolTool-Desktop.exe", pid=9876)
    assert bat == updates_dir / SWAP_SCRIPT_NAME
    assert bat.exists()

    # download_update stages ZolTool-Desktop-new.exe, cleans stale EXEs, and verifies SHA-256.
    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    stale_old = stage_dir / "ZolTool-Desktop-2.0.0.exe"
    stale_part = stage_dir / f"{STAGED_EXE_NAME}.part"
    stale_old.write_bytes(b"stale")
    stale_part.write_bytes(b"partial")

    payload = b"MZ-zoltool-v2.1.0-binary"
    good_sha = hashlib.sha256(payload).hexdigest()

    class FakeResponse:
        def __init__(self, data: bytes) -> None:
            self._data = data
            self._pos = 0
            self.headers = {"Content-Length": str(len(data))}

        def read(self, size: int = -1) -> bytes:
            if self._pos >= len(self._data):
                return b""
            chunk = self._data[self._pos:] if size < 0 else self._data[self._pos:self._pos + size]
            self._pos += len(chunk)
            return chunk

        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", lambda req, timeout=120.0: FakeResponse(payload))
    progress: List[tuple[int, int]] = []
    info = UpdateInfo(
        version="2.1.0",
        exe_url="https://github.com/azmifatahi/Figma/releases/download/v2.1.0/ZolTool-Desktop.exe",
        sha256=good_sha,
    )
    out_path = download_update(info, dest_dir=stage_dir, on_progress=lambda d, t: progress.append((d, t)))
    assert out_path == stage_dir / STAGED_EXE_NAME
    assert out_path.read_bytes() == payload
    assert not stale_old.exists()
    assert not stale_part.exists()
    assert progress[-1] == (len(payload), len(payload))

    # Mismatched SHA-256 raises ValueError and removes .part file.
    bad_info = UpdateInfo(version="2.1.0", exe_url=info.exe_url, sha256="0" * 64)
    with pytest.raises(ValueError, match="SHA-256"):
        download_update(bad_info, dest_dir=stage_dir)
    assert not (stage_dir / f"{STAGED_EXE_NAME}.part").exists()
    cleanup_stale_updates(stage_dir)
    assert not out_path.exists()


def test_repo_version_json_schema_is_valid() -> None:
    manifest_path = REPO_ROOT / "updates" / "version.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    info = parse_update_manifest(data, current_version="1.1.0")
    assert info.version == data["desktop"]["version"]
    assert info.exe_url.endswith("/ZolTools-Desktop.exe")
    android = data["android"]
    assert android["apk_url"].startswith("https://") and android["apk_url"].endswith("/zoltools.apk")
    assert isinstance(android["version_code"], int) and android["version_code"] >= 1
    assert "sha256" in android
    assert android["changelog_en"] and android["changelog_ar"]


def test_i18n_en_ar_key_parity() -> None:
    en_keys = set(TRANSLATIONS["en"].keys())
    ar_keys = set(TRANSLATIONS["ar"].keys())
    assert en_keys == ar_keys
    assert tr("app_title", "en") == "ZolTools Desktop"
    assert tr("app_title", "ar") != ""
    assert tr("chk_show_macro_hud", "en") == "Show on-screen macro progress"
    assert tr("chk_show_macro_hud", "ar") == "إظهار شريط تقدم الماكرو على الشاشة"


def test_updater_validation_cancel_and_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    class ChunkResponse:
        def __init__(self, chunks: List[bytes], content_length: int) -> None:
            self._chunks = list(chunks)
            self.headers = {"Content-Length": str(content_length)}

        def read(self, _size: int = -1) -> bytes:
            return self._chunks.pop(0) if self._chunks else b""

        def __enter__(self) -> "ChunkResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    stage = tmp_path / "stage"
    url = "https://github.com/azmifatahi/Figma/releases/download/v2.2.0/ZolTool-Desktop.exe"

    # Reject HTML/captive-portal payload without MZ header when URL ends with .exe.
    html = b"<html><body>Blocked</body></html>"
    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", lambda req, timeout=30.0: ChunkResponse([html], len(html)))
    with pytest.raises(ValueError, match="valid Windows executable"):
        download_update(UpdateInfo(version="2.2.0", exe_url=url), dest_dir=stage)
    assert not (stage / f"{STAGED_EXE_NAME}.part").exists()

    # Reject truncated download when Content-Length doesn't match.
    monkeypatch.setattr(updater_mod.urllib.request, "urlopen", lambda req, timeout=30.0: ChunkResponse([b"MZ-short"], 999))
    with pytest.raises(ValueError, match="Incomplete download"):
        download_update(UpdateInfo(version="2.2.0", exe_url=url), dest_dir=stage)
    assert not (stage / f"{STAGED_EXE_NAME}.part").exists()

    # Cancel event aborts download cleanly and removes .part file.
    cancel = threading.Event()
    stages: List[str] = []

    def _on_prog(done: int, _total: int) -> None:
        if done > 0:
            cancel.set()

    monkeypatch.setattr(
        updater_mod.urllib.request,
        "urlopen",
        lambda req, timeout=30.0: ChunkResponse([b"MZ-part1", b"part2"], 13),
    )
    with pytest.raises(UpdateCancelledError):
        download_update(
            UpdateInfo(version="2.2.0", exe_url=url),
            dest_dir=stage,
            on_progress=_on_prog,
            cancel_event=cancel,
            on_stage=stages.append,
        )
    assert stages == ["downloading"]
    assert not (stage / f"{STAGED_EXE_NAME}.part").exists()

    # Multi-PID wait script (child + PyInstaller parent bootloader), non-interactive sleep, and markers.
    src = stage / STAGED_EXE_NAME
    src.write_bytes(b"MZ-v2.2.0")
    target = tmp_path / "app" / "ZolTool-Desktop.exe"
    target.parent.mkdir()
    target.write_bytes(b"MZ-v2.1.0")
    ok_write, _ = can_write_target_exe(target)
    assert ok_write is True

    bat = create_swap_batch_script(
        src,
        target,
        pid=1111,
        extra_pids=[2222, 1111],
        script_path=stage / SWAP_SCRIPT_NAME,
        version="2.2.0",
        relaunch=True,
    )
    txt = bat.read_text(encoding="utf-8")
    assert txt.count("PID eq 1111") == 1
    assert txt.count("PID eq 2222") == 1
    assert "call :sleep_1s" in txt
    assert "Start-Sleep -Milliseconds" in txt
    assert "DSTSIZE" in txt
    assert 'cd /d "%DSTDIR%"' in txt

    # apply_update_and_restart on win32 uses CREATE_NO_WINDOW without mutually exclusive DETACHED_PROCESS.
    captured: Dict[str, Any] = {}

    def _fake_popen(cmd: List[str], **kwargs: Any) -> object:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(updater_mod.sys, "platform", "win32")
    monkeypatch.setattr(updater_mod.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(updater_mod.subprocess, "DETACHED_PROCESS", 0x00000008, raising=False)
    monkeypatch.setattr(updater_mod.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    monkeypatch.setattr(updater_mod.subprocess, "Popen", _fake_popen)
    assert apply_update_and_restart(src, target_exe=target, version="2.2.0") is True
    flags = captured["kwargs"]["creationflags"]
    assert flags & 0x08000000  # CREATE_NO_WINDOW
    assert flags & 0x00000200  # CREATE_NEW_PROCESS_GROUP
    assert not (flags & 0x00000008)  # must NOT combine with DETACHED_PROCESS
    assert captured["kwargs"]["stdin"] is updater_mod.subprocess.DEVNULL

    # Error/success marker helpers consume once.
    (stage / LAST_ERROR_NAME).write_text("Rollback occurred", encoding="utf-8")
    (stage / LAST_SUCCESS_NAME).write_text("2.2.0\n", encoding="utf-8")
    assert consume_last_update_error(stage) == "Rollback occurred"
    assert consume_last_update_error(stage) == ""
    assert consume_last_update_success(stage) == "2.2.0"
    assert consume_last_update_success(stage) == ""

