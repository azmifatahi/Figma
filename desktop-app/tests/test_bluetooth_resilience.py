"""Regression tests for Windows Bluetooth SPP COM WinError 121 resilience and RFCOMM fallback."""

from __future__ import annotations

import errno
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, List
from unittest import mock

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import bluetooth_server as bs  # noqa: E402
from updater import APP_VERSION, create_swap_batch_script  # noqa: E402


def _make_fake_port(device: str, description: str = "Standard Serial over Bluetooth link", hwid: str = "") -> Any:
    return types.SimpleNamespace(device=device, description=description, hwid=hwid, manufacturer="Microsoft")


def test_classify_bluetooth_com_direction_windows_and_descriptions() -> None:
    # Incoming: LOCALMFG&0000 + all-zero 12-hex remote MAC + non-client suffix.
    assert (
        bs.classify_bluetooth_com_direction(
            "COM7",
            "Standard Serial over Bluetooth link (COM7)",
            r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000\7&2A3B4C5D&0&000000000000_00000000",
        )
        == "incoming"
    )
    # Outgoing: VID/PID + non-zero remote MAC + client suffix _C00000000.
    assert (
        bs.classify_bluetooth_com_direction(
            "COM6",
            "Standard Serial over Bluetooth link (COM6)",
            r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_VID&00010075_PID&0100\7&2A3B4C5D&0&3C5A37112233_C00000000",
        )
        == "outgoing"
    )
    # Outgoing: LOCALMFG&0000 with non-zero remote MAC (common when phone omits VID/PID).
    assert (
        bs.classify_bluetooth_com_direction(
            "COM6",
            "Standard Serial over Bluetooth link (COM6)",
            r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000\7&1234567&0&AABBCCDDEEFF_C00000000",
        )
        == "outgoing"
    )
    # Registry instance_id supplements truncated HWID.
    assert (
        bs.classify_bluetooth_com_direction(
            "COM6",
            "Standard Serial over Bluetooth link (COM6)",
            r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000",
            instance_id=r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000\7&1&0&112233445566_C00000000",
        )
        == "outgoing"
    )
    assert (
        bs.classify_bluetooth_com_direction(
            "COM8",
            "Standard Serial over Bluetooth link (COM8)",
            r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000",
            instance_id=r"BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000\7&1&0&000000000000_00000000",
        )
        == "incoming"
    )
    # Explicit labels / macOS / Linux rfcomm.
    assert bs.classify_bluetooth_com_direction("/dev/cu.Bluetooth-Incoming-Port") == "incoming"
    assert bs.classify_bluetooth_com_direction("COM4", "Bluetooth Incoming Port") == "incoming"
    assert bs.classify_bluetooth_com_direction("COM5", "منفذ بلوتوث وارد") == "incoming"
    assert bs.classify_bluetooth_com_direction("COM6", "منفذ بلوتوث صادر") == "outgoing"
    assert bs.classify_bluetooth_com_direction("/dev/rfcomm0") == "unknown"


def test_list_bluetooth_com_ports_sorts_incoming_first_and_numerically() -> None:
    fake_ports = [
        _make_fake_port("COM6", "BT (COM6)", r"BTHENUM\{00001101}_VID&0001\7&1&0&AABBCCDDEEFF_C00000000"),
        _make_fake_port("COM12", "BT (COM12)", r"BTHENUM\{00001101}_LOCALMFG&0000\7&1&0&000000000000_00000000"),
        _make_fake_port("COM3", "BT (COM3)", r"BTHENUM\{00001101}_LOCALMFG&0000\7&1&0&000000000000_00000000"),
        _make_fake_port("COM9", "BT (COM9)", r"BTHENUM\{00001101}_LOCALMFG&0000"),
        _make_fake_port("COM1", "Communications Port (COM1)", r"ACPI\PNP0501"),
    ]
    fake_list_ports = types.SimpleNamespace(comports=lambda: fake_ports)
    fake_tools = types.SimpleNamespace(list_ports=fake_list_ports)
    fake_serial = types.SimpleNamespace(tools=fake_tools)

    with (
        mock.patch.dict(
            sys.modules,
            {"serial": fake_serial, "serial.tools": fake_tools, "serial.tools.list_ports": fake_list_ports},
        ),
        mock.patch.object(bs, "_read_win_bthenum_instances", return_value={}),
    ):
        detailed = bs.list_bluetooth_com_ports_detailed()
        assert [item["device"] for item in detailed] == ["COM3", "COM12", "COM9", "COM6"]
        assert [item["direction"] for item in detailed] == ["incoming", "incoming", "unknown", "outgoing"]
        assert "[Incoming]" in detailed[0]["label"]
        assert "[Outgoing]" in detailed[3]["label"]


def test_is_sem_timeout_error_variants() -> None:
    assert bs._is_sem_timeout_error(
        Exception("could not open port 'COM6': OSError(22, 'The semaphore timeout period has expired.', None, 121)")
    )
    err = OSError("failed")
    err.winerror = 121  # type: ignore[attr-defined]
    assert bs._is_sem_timeout_error(err)
    assert bs._is_sem_timeout_error(OSError(22, "WinError 121 timeout"))
    assert not bs._is_sem_timeout_error(OSError(5, "Access is denied."))


def test_open_serial_with_timeout_disables_modem_lines_and_closes_late_open() -> None:
    opened_instances: List[Any] = []
    release_open = threading.Event()

    class SlowSerial:
        def __init__(self) -> None:
            self.port = ""
            self.baudrate = 0
            self.timeout = 0.0
            self.write_timeout = 0.0
            self.dsrdtr = True
            self.rtscts = True
            self.xonxoff = True
            self.dtr = True
            self.rts = True
            self.closed = threading.Event()
            opened_instances.append(self)

        def open(self) -> None:
            release_open.wait(timeout=3.0)

        def close(self) -> None:
            self.closed.set()

    fake_serial = types.SimpleNamespace(Serial=SlowSerial)
    stop_evt = threading.Event()

    def _cancel_soon() -> None:
        time.sleep(0.1)
        stop_evt.set()

    threading.Thread(target=_cancel_soon, daemon=True).start()
    t0 = time.monotonic()
    with pytest.raises(InterruptedError):
        bs._open_serial_with_timeout(fake_serial, "COM6", 115200, open_timeout_s=5.0, stop_event=stop_evt)
    assert time.monotonic() - t0 < 1.0
    assert opened_instances
    inst = opened_instances[0]
    assert (inst.dtr, inst.rts, inst.dsrdtr, inst.rtscts, inst.xonxoff) == (False, False, False, False, False)

    # Once the hung CreateFileW finally returns, the worker closes the leaked handle automatically.
    release_open.set()
    assert inst.closed.wait(timeout=1.5)


def test_serve_com_skips_outgoing_and_rescues_via_incoming_or_rfcomm() -> None:
    statuses: List[bs.ServerStatus] = []
    server: bs.BluetoothServer

    def _on_status(st: bs.ServerStatus) -> None:
        statuses.append(st)
        if st.state == "listening_com":
            server._stop_event.set()

    server = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        on_status=_on_status,
        mode="auto",
        com_port="COM6",
    )

    attempted: List[str] = []
    closed_ports: List[str] = []

    class FakeSerial:
        def __init__(self) -> None:
            self.port = ""
            self.in_waiting = 0

        def open(self) -> None:
            attempted.append(self.port)

        def read(self, _n: int = 1) -> bytes:
            return b""

        def write(self, _data: bytes) -> int:
            return len(_data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            closed_ports.append(self.port)

    fake_serial = types.SimpleNamespace(Serial=FakeSerial)
    detailed = [
        {"device": "COM7", "description": "BT", "hwid": "", "direction": "incoming", "label": "COM7 [Incoming]"},
        {"device": "COM6", "description": "BT", "hwid": "", "direction": "outgoing", "label": "COM6 [Outgoing]"},
    ]

    with (
        mock.patch.dict(sys.modules, {"serial": fake_serial}),
        mock.patch.object(bs, "list_bluetooth_com_ports_detailed", return_value=detailed),
    ):
        err, rescue = server._serve_com_port(allow_auto_skip=True)
        assert err == ""
        assert rescue is False
        assert attempted == ["COM7"]
        assert "COM7" in closed_ports
        assert any(s.state == "listening_com" and s.port == "COM7" and "skipped COM6" in s.detail for s in statuses)


def test_com_mode_pinned_unknown_port_121_falls_back_to_incoming_and_cools_down() -> None:
    server = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        mode="com",
        com_port="COM6",
    )
    attempted: List[str] = []

    class FakeSerial:
        def __init__(self) -> None:
            self.port = ""
            self.in_waiting = 0

        def open(self) -> None:
            attempted.append(self.port)
            if self.port == "COM6":
                raise RuntimeError("could not open port 'COM6': OSError(22, 'The semaphore timeout period has expired.', None, 121)")
            server._stop_event.set()

        def read(self, _n: int = 1) -> bytes:
            return b""

        def write(self, _data: bytes) -> int:
            return len(_data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

    fake_serial = types.SimpleNamespace(Serial=FakeSerial)
    detailed = [
        {"device": "COM7", "description": "BT", "hwid": "", "direction": "incoming", "label": "COM7 [Incoming]"},
        {"device": "COM6", "description": "BT", "hwid": "", "direction": "unknown", "label": "COM6"},
    ]
    with (
        mock.patch.dict(sys.modules, {"serial": fake_serial}),
        mock.patch.object(bs, "list_bluetooth_com_ports_detailed", return_value=detailed),
    ):
        server._serve_com_port(allow_auto_skip=False)
    assert attempted == ["COM6", "COM7"]
    assert "COM6" in server._port_cooldown_until


def test_run_loop_preserves_rfcomm_error_and_rescues_com_mode_via_rfcomm() -> None:
    statuses: List[bs.ServerStatus] = []
    server = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        on_status=lambda st: (statuses.append(st), server._stop_event.set() if st.state == "unavailable" else None),
        mode="auto",
        retry_interval_s=0.05,
    )

    with (
        mock.patch.object(server, "_serve_rfcomm", side_effect=OSError("Bluetooth radio off")),
        mock.patch.object(server, "_serve_com_port", return_value=("Skipped outgoing COM6", True)),
        mock.patch.object(server._stop_event, "wait", side_effect=lambda _t=None: server._stop_event.is_set()),
    ):
        server._run_loop()

    unavail = [s for s in statuses if s.state == "unavailable"]
    assert unavail
    assert "Bluetooth radio off" in unavail[0].detail
    assert "Skipped outgoing COM6" in unavail[0].detail

    # Now test COM-mode rescue onto RFCOMM when COM6 is outgoing/121.
    rescue_notes: List[str] = []
    server2 = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        mode="com",
        com_port="COM6",
    )

    def _fake_rfcomm(note: str = "") -> None:
        rescue_notes.append(note)
        server2._stop_event.set()

    with (
        mock.patch.object(server2, "_serve_com_port", return_value=("Could not open COM6: timeout", True)),
        mock.patch.object(server2, "_serve_rfcomm", side_effect=_fake_rfcomm),
    ):
        server2._run_loop()

    assert len(rescue_notes) == 1
    assert "COM6" in rescue_notes[0]


def test_serve_rfcomm_tolerates_transient_accept_error() -> None:
    statuses: List[bs.ServerStatus] = []
    server = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        on_status=statuses.append,
        mode="rfcomm",
    )
    calls = {"n": 0}

    class FakeSock:
        def accept(self) -> Any:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise OSError(errno.ECONNRESET, "Connection reset by peer")
            server._stop_event.set()
            raise TimeoutError("stop")

        def close(self) -> None:
            pass

    with (
        mock.patch.object(bs, "_bind_rfcomm_socket", return_value=(FakeSock(), 4, 0)),
        mock.patch.object(server._sdp, "register", return_value=(True, "ok")),
        mock.patch.object(server._sdp, "unregister"),
    ):
        try:
            server._serve_rfcomm()
        except TimeoutError:
            pass

    assert calls["n"] == 3
    assert any(s.state == "listening_rfcomm" and s.channel == 4 for s in statuses)


def test_bind_rfcomm_socket_falls_back_to_local_radio_mac() -> None:
    bind_calls: List[Any] = []

    class FakeBtSock:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self._bound = ("", 0)

        def bind(self, addr: Any) -> None:
            bind_calls.append(addr)
            if addr[0] == "00:00:00:00:00:00":
                raise OSError("BDADDR_ANY not available")
            self._bound = addr

        def listen(self, _n: int) -> None:
            pass

        def settimeout(self, _t: float) -> None:
            pass

        def getsockname(self) -> Any:
            # Return channel 0 for BT_PORT_ANY to confirm invalid channel 0 is rejected.
            return (self._bound[0], 0 if self._bound[1] <= 0 else self._bound[1])

        def close(self) -> None:
            pass

    fake_socket = types.SimpleNamespace(
        AF_BLUETOOTH=32,
        BTPROTO_RFCOMM=3,
        SOCK_STREAM=1,
        BDADDR_ANY="00:00:00:00:00:00",
        BT_PORT_ANY=-1,
        socket=FakeBtSock,
    )
    with (
        mock.patch.object(bs, "socket", fake_socket),
        mock.patch.object(bs, "_list_local_bluetooth_addresses", return_value=["AA:BB:CC:DD:EE:FF"]),
    ):
        sock, ch, addr_int = bs._bind_rfcomm_socket()
        assert sock is not None
        assert ch == 1
        assert addr_int == 0xAABBCCDDEEFF


def test_updater_version_and_post_swap_settle_pause(tmp_path: Path) -> None:
    import json

    manifest = json.loads((APP_DIR.parent / "updates" / "version.json").read_text(encoding="utf-8"))
    assert APP_VERSION == manifest["desktop"]["version"]
    bat = create_swap_batch_script(
        downloaded_exe=tmp_path / "new.exe",
        target_exe=tmp_path / "ZolTool-Desktop.exe",
        pid=99999,
        script_path=tmp_path / "apply_update.bat",
        relaunch=True,
        version=APP_VERSION,
    )
    text = bat.read_text(encoding="utf-8")
    swap_ok_part = text.split(":swap_ok", 1)[1]
    assert "call :sleep_1s" in swap_ok_part
    assert 'start "" "%DST%"' in swap_ok_part
    assert swap_ok_part.index("call :sleep_1s") < swap_ok_part.index('start "" "%DST%"')


def test_serve_com_only_outgoing_skips_without_opening_and_signals_rescue() -> None:
    server = bs.BluetoothServer(
        pin_provider=lambda: "1234",
        on_message=lambda _m, _s: None,
        mode="auto",
        com_port="",
    )
    opened: List[str] = []

    class FakeSerial:
        def __init__(self) -> None:
            self.port = ""

        def open(self) -> None:
            opened.append(self.port)

    fake_serial = types.SimpleNamespace(Serial=FakeSerial)
    detailed = [
        {"device": "COM6", "description": "BT", "hwid": "", "direction": "outgoing", "label": "COM6 [Outgoing]"},
    ]
    with (
        mock.patch.dict(sys.modules, {"serial": fake_serial}),
        mock.patch.object(bs, "list_bluetooth_com_ports_detailed", return_value=detailed),
    ):
        err, rescue = server._serve_com_port(allow_auto_skip=True)
    assert opened == []
    assert rescue is True
    assert "COM6" in err and "121" in err
