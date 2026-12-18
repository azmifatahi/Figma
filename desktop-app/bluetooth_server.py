"""Native Windows Bluetooth Classic RFCOMM/SPP server with COM port fallback.

Opens ZERO TCP or UDP sockets (never binds 127.0.0.1 or 0.0.0.0) so ZolTools works
cleanly under strict enterprise firewalls and Symantec Endpoint Protection.
"""

from __future__ import annotations

import ctypes
import errno
import hmac
import json
import os
import re
import queue
import socket
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

SPP_UUID = "00001101-0000-1000-8000-00805F9B34FB"
MAX_LINE_BYTES = 256 * 1024
DEFAULT_BAUD_RATE = 115200
PIN_REGEX = re.compile(r"^\d{4,6}$")

# Win32 Winsock Bluetooth constants
AF_BTH = 32
BTHPROTO_RFCOMM = 3
SOCK_STREAM_CONST = 1
NS_BTH = 16
RNRSERVICE_REGISTER = 0
RNRSERVICE_DELETE = 2


class LineFramer:
    """Newline-delimited UTF-8 frame parser resilient to arbitrary RFCOMM chunk boundaries."""

    def __init__(
        self,
        max_line_bytes: int = MAX_LINE_BYTES,
        on_overflow: Optional[Callable[[int], None]] = None,
    ) -> None:
        self.max_line_bytes = max(64, int(max_line_bytes))
        self.on_overflow = on_overflow
        self._buffer = bytearray()
        self._discarding = False

    def feed(self, chunk: bytes | bytearray | memoryview | str) -> List[str]:
        if not chunk:
            return []
        data = chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)
        lines: List[str] = []
        offset = 0
        length = len(data)

        while offset < length:
            nl_idx = data.find(b"\n", offset)
            if self._discarding:
                if nl_idx == -1:
                    return lines
                self._discarding = False
                offset = nl_idx + 1
                continue

            if nl_idx == -1:
                remaining = data[offset:]
                if len(self._buffer) + len(remaining) > self.max_line_bytes:
                    self._buffer.clear()
                    self._discarding = True
                    if self.on_overflow is not None:
                        self.on_overflow(self.max_line_bytes)
                    return lines
                self._buffer.extend(remaining)
                return lines

            segment = data[offset:nl_idx]
            offset = nl_idx + 1
            if len(self._buffer) + len(segment) > self.max_line_bytes:
                self._buffer.clear()
                if self.on_overflow is not None:
                    self.on_overflow(self.max_line_bytes)
                continue

            if self._buffer:
                self._buffer.extend(segment)
                raw_line = bytes(self._buffer)
                self._buffer.clear()
            else:
                raw_line = segment

            decoded = raw_line.rstrip(b"\r").decode("utf-8", errors="replace").strip()
            if decoded:
                lines.append(decoded)

        return lines

    def reset(self) -> None:
        self._buffer.clear()
        self._discarding = False


class PinAuthenticator:
    """Constant-time 4–6 digit PIN verifier with brute-force cooldown."""

    def __init__(
        self,
        pin_provider: Callable[[], str],
        max_failures: int = 5,
        lockout_seconds: float = 30.0,
        monotonic_fn: Callable[[], float] = time.monotonic,
        grace_pin_provider: Optional[Callable[[], str]] = None,
    ) -> None:
        self._pin_provider = pin_provider
        self._grace_pin_provider = grace_pin_provider
        self._max_failures = max(1, int(max_failures))
        self._lockout_seconds = max(1.0, float(lockout_seconds))
        self._monotonic = monotonic_fn
        self._lock = threading.Lock()
        self._failures = 0
        self._locked_until = 0.0

    def verify(self, supplied_pin: object) -> Tuple[bool, str, str]:
        """Return (ok, error_code, message)."""
        candidate = str(supplied_pin or "").strip()
        now = self._monotonic()
        with self._lock:
            if now < self._locked_until:
                wait_s = max(1, int(round(self._locked_until - now)))
                return False, "RATE_LIMITED", f"Too many failed attempts. Retry in {wait_s}s."

            if not PIN_REGEX.fullmatch(candidate):
                self._record_failure(now)
                return False, "INVALID_PIN", "PIN must be 4 to 6 numeric digits."

            expected = str(self._pin_provider() or "").strip()
            matched = bool(PIN_REGEX.fullmatch(expected) and hmac.compare_digest(candidate, expected))
            if not matched and self._grace_pin_provider is not None:
                grace = str(self._grace_pin_provider() or "").strip()
                if PIN_REGEX.fullmatch(grace) and hmac.compare_digest(candidate, grace):
                    matched = True
            if not matched:
                self._record_failure(now)
                return False, "INVALID_PIN", "Incorrect pairing PIN."

            self._failures = 0
            self._locked_until = 0.0
            return True, "", "Authenticated"

    def _record_failure(self, now: float) -> None:
        self._failures += 1
        if self._failures >= self._max_failures:
            self._locked_until = now + self._lockout_seconds
            self._failures = 0

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._locked_until = 0.0


def _default_pin_generator() -> str:
    import secrets

    return f"{secrets.randbelow(10000):04d}"


class PinRotationState:
    """Thread-safe controller for continuously rotating pairing PIN & QR codes."""

    def __init__(
        self,
        initial_pin: str,
        *,
        interval_s: float = 60.0,
        grace_s: float = 20.0,
        enabled: bool = True,
        pin_generator: Callable[[], str] = _default_pin_generator,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.Lock()
        self.interval_s = max(10.0, float(interval_s))
        self.grace_s = max(0.0, min(float(grace_s), self.interval_s))
        self._enabled = bool(enabled)
        self._pin_generator = pin_generator
        self._monotonic = monotonic_fn
        now = self._monotonic()
        self._current_pin = str(initial_pin or "").strip() or self._pin_generator()
        self._grace_pin = ""
        self._grace_until = 0.0
        self._next_rotate_at = now + self.interval_s
        self._connected = False

    def _pick_distinct_pin(self, avoid: str) -> str:
        candidate = avoid
        for _ in range(16):
            candidate = str(self._pin_generator() or "").strip()
            if candidate and candidate != avoid:
                return candidate
        return candidate or avoid

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    def current_pin(self) -> str:
        with self._lock:
            return self._current_pin

    def grace_pin(self) -> str:
        with self._lock:
            if not self._grace_pin or self._monotonic() >= self._grace_until:
                self._grace_pin = ""
                self._grace_until = 0.0
                return ""
            return self._grace_pin

    def seconds_remaining(self) -> int:
        with self._lock:
            if not self._enabled or self._connected:
                return int(round(self.interval_s))
            rem = self._next_rotate_at - self._monotonic()
            if rem <= 0:
                return 0
            whole = int(rem)
            return whole if rem == whole else whole + 1

    def rotate_now(self, *, keep_grace: bool = True) -> str:
        with self._lock:
            now = self._monotonic()
            old_pin = self._current_pin
            new_pin = self._pick_distinct_pin(old_pin)
            self._current_pin = new_pin
            if keep_grace and self.grace_s > 0 and old_pin and old_pin != new_pin:
                self._grace_pin = old_pin
                self._grace_until = now + self.grace_s
            else:
                self._grace_pin = ""
                self._grace_until = 0.0
            self._next_rotate_at = now + self.interval_s
            return new_pin

    def set_manual_pin(self, pin: str) -> None:
        with self._lock:
            now = self._monotonic()
            self._current_pin = str(pin or "").strip() or self._current_pin
            self._grace_pin = ""
            self._grace_until = 0.0
            self._next_rotate_at = now + self.interval_s

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)
            self._next_rotate_at = self._monotonic() + self.interval_s
            if not self._enabled:
                self._grace_pin = ""
                self._grace_until = 0.0

    def set_connected(self, connected: bool) -> bool:
        """Update connection state; returns True if PIN rotated immediately on disconnect."""
        with self._lock:
            was = self._connected
            self._connected = bool(connected)
            now = self._monotonic()
            if self._connected:
                self._grace_pin = ""
                self._grace_until = 0.0
                return False
            if was and self._enabled:
                new_pin = self._pick_distinct_pin(self._current_pin)
                self._current_pin = new_pin
                self._grace_pin = ""
                self._grace_until = 0.0
                self._next_rotate_at = now + self.interval_s
                return True
            self._next_rotate_at = now + self.interval_s
            return False

    def tick(self) -> bool:
        """Advance clock; returns True if PIN rotated."""
        with self._lock:
            now = self._monotonic()
            if self._grace_pin and now >= self._grace_until:
                self._grace_pin = ""
                self._grace_until = 0.0
            if not self._enabled or self._connected:
                return False
            if now >= self._next_rotate_at:
                old_pin = self._current_pin
                new_pin = self._pick_distinct_pin(old_pin)
                self._current_pin = new_pin
                if self.grace_s > 0 and old_pin and old_pin != new_pin:
                    self._grace_pin = old_pin
                    self._grace_until = now + self.grace_s
                self._next_rotate_at = now + self.interval_s
                return True
            return False


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SOCKADDR_BTH(ctypes.Structure):
    # ws2bth.h wraps SOCKADDR_BTH in #include <pshpack1.h> (exact size: 30 bytes).
    _pack_ = 1
    _fields_ = [
        ("addressFamily", ctypes.c_uint16),
        ("btAddr", ctypes.c_uint64),
        ("serviceClassId", _GUID),
        ("port", ctypes.c_uint32),
    ]


class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [
        ("lpSockaddr", ctypes.c_void_p),
        ("iSockaddrLength", ctypes.c_int),
    ]


class _CSADDR_INFO(ctypes.Structure):
    _fields_ = [
        ("LocalAddr", _SOCKET_ADDRESS),
        ("RemoteAddr", _SOCKET_ADDRESS),
        ("iSocketType", ctypes.c_int),
        ("iProtocol", ctypes.c_int),
    ]


class _WSAQUERYSETW(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("lpszServiceInstanceName", ctypes.c_wchar_p),
        ("lpServiceClassId", ctypes.POINTER(_GUID)),
        ("lpVersion", ctypes.c_void_p),
        ("lpszComment", ctypes.c_wchar_p),
        ("dwNameSpace", ctypes.c_uint32),
        ("lpNSProviderId", ctypes.c_void_p),
        ("lpszContext", ctypes.c_wchar_p),
        ("dwNumberOfProtocols", ctypes.c_uint32),
        ("lpafpProtocols", ctypes.c_void_p),
        ("lpszQueryString", ctypes.c_wchar_p),
        ("dwNumberOfCsAddrs", ctypes.c_uint32),
        ("lpcsaBuffer", ctypes.POINTER(_CSADDR_INFO)),
        ("dwOutputFlags", ctypes.c_uint32),
        ("lpBlob", ctypes.c_void_p),
    ]


def _make_spp_guid() -> _GUID:
    return _GUID(
        0x00001101,
        0x0000,
        0x1000,
        (ctypes.c_ubyte * 8)(0x80, 0x00, 0x00, 0x80, 0x5F, 0x9B, 0x34, 0xFB),
    )


class WindowsSdpAdvertiser:
    """Registers the Serial Port Profile (SPP) UUID in Windows Bluetooth SDP via WSASetServiceW."""

    def __init__(self) -> None:
        self._registered = False
        self._refs: Tuple[Any, ...] = ()
        self._queryset: Optional[_WSAQUERYSETW] = None

    def register(
        self,
        channel: int,
        service_name: str = "ZolTools Desktop",
        bt_addr: int = 0,
    ) -> Tuple[bool, str]:
        if sys.platform != "win32":
            return False, "SDP registration is only supported on Windows"
        self.unregister()
        try:
            ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
            ws2.WSASetServiceW.argtypes = [ctypes.POINTER(_WSAQUERYSETW), ctypes.c_int, ctypes.c_uint32]
            ws2.WSASetServiceW.restype = ctypes.c_int
            ws2.WSAGetLastError.argtypes = []
            ws2.WSAGetLastError.restype = ctypes.c_int

            guid = _make_spp_guid()
            sockaddr = _SOCKADDR_BTH(
                addressFamily=AF_BTH,
                btAddr=int(bt_addr) & 0xFFFFFFFFFFFF,
                serviceClassId=_GUID(),
                port=int(channel),
            )
            sa = _SOCKET_ADDRESS(
                lpSockaddr=ctypes.cast(ctypes.byref(sockaddr), ctypes.c_void_p),
                iSockaddrLength=ctypes.sizeof(_SOCKADDR_BTH),
            )
            csaddr = _CSADDR_INFO(
                LocalAddr=sa,
                RemoteAddr=sa,
                iSocketType=SOCK_STREAM_CONST,
                iProtocol=BTHPROTO_RFCOMM,
            )
            name_val = str(service_name)
            comment_val = "ZolTools Bluetooth Classic SPP Control Service"
            qs = _WSAQUERYSETW(
                dwSize=ctypes.sizeof(_WSAQUERYSETW),
                lpszServiceInstanceName=name_val,
                lpServiceClassId=ctypes.pointer(guid),
                lpszComment=comment_val,
                dwNameSpace=NS_BTH,
                dwNumberOfCsAddrs=1,
                lpcsaBuffer=ctypes.pointer(csaddr),
            )

            rc = ws2.WSASetServiceW(ctypes.byref(qs), RNRSERVICE_REGISTER, 0)
            if rc != 0:
                err = ws2.WSAGetLastError()
                return False, f"WSASetServiceW failed (WSA error {err})"

            # Keep references alive so ctypes pointers remain valid until unregister().
            self._refs = (guid, sockaddr, sa, csaddr, name_val, comment_val)
            self._queryset = qs
            self._registered = True
            return True, "ok"
        except Exception as exc:
            return False, str(exc)

    def unregister(self) -> None:
        if not self._registered or self._queryset is None or sys.platform != "win32":
            self._registered = False
            self._refs = ()
            self._queryset = None
            return
        try:
            ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
            ws2.WSASetServiceW.argtypes = [ctypes.POINTER(_WSAQUERYSETW), ctypes.c_int, ctypes.c_uint32]
            ws2.WSASetServiceW.restype = ctypes.c_int
            ws2.WSASetServiceW(ctypes.byref(self._queryset), RNRSERVICE_DELETE, 0)
        except Exception:
            pass
        finally:
            self._registered = False
            self._refs = ()
            self._queryset = None


_COM_NUM_RE = re.compile(r"^COM(\d+)$", re.IGNORECASE)
_BTHENUM_MAC_SUFFIX_RE = re.compile(r"&([0-9A-F]{12})_(C?[0-9A-F]{8})\b", re.IGNORECASE)
_BTHENUM_MAC_RE = re.compile(r"&([0-9A-F]{12})(?:_|\\|$)", re.IGNORECASE)


def _port_sort_key(device: str) -> Tuple[int, int, str]:
    dev = str(device or "").strip()
    m = _COM_NUM_RE.fullmatch(dev)
    if m:
        return (0, int(m.group(1)), dev.upper())
    return (1, 0, dev.lower())


def is_likely_bluetooth_com_port(
    device: str,
    description: str = "",
    hwid: str = "",
    manufacturer: str = "",
) -> bool:
    """Return True if serial port metadata looks like a Bluetooth Classic SPP port."""
    path = str(device or "").strip()
    lower = path.lower()
    if re.fullmatch(r"/dev/rfcomm\d+", lower):
        return True
    if lower.startswith("/dev/cu.") and "bluetooth" in lower:
        return True
    meta = " ".join(str(v or "") for v in (description, hwid, manufacturer)).lower()
    return any(tok in meta for tok in ("standard serial over bluetooth", "bthenum", "bluetooth"))


def _read_win_bthenum_instances() -> Dict[str, str]:
    """Map uppercase Windows COM port names (e.g. 'COM6') to full BTHENUM device instance paths."""
    if sys.platform != "win32":
        return {}
    try:
        import winreg  # type: ignore
    except Exception:
        return {}
    mapping: Dict[str, str] = {}
    root_path = r"SYSTEM\CurrentControlSet\Enum\BTHENUM"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path) as root_key:
            i = 0
            while True:
                try:
                    dev_class = winreg.EnumKey(root_key, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root_key, dev_class) as class_key:
                        j = 0
                        while True:
                            try:
                                instance_id = winreg.EnumKey(class_key, j)
                            except OSError:
                                break
                            j += 1
                            try:
                                with winreg.OpenKey(class_key, f"{instance_id}\\Device Parameters") as dp_key:
                                    port_name, _ = winreg.QueryValueEx(dp_key, "PortName")
                                    key = str(port_name or "").strip().upper()
                                    if key:
                                        mapping[key] = f"BTHENUM\\{dev_class}\\{instance_id}"
                            except OSError:
                                continue
                except OSError:
                    continue
    except OSError:
        return {}
    return mapping


def classify_bluetooth_com_direction(
    device: str,
    description: str = "",
    hwid: str = "",
    instance_id: str = "",
) -> str:
    """Classify a Bluetooth SPP COM port as 'incoming', 'outgoing', or 'unknown'.

    On Windows, opening an *outgoing* Bluetooth COM port as a listener blocks for ~10-15s
    attempting to dial the remote phone and fails with WinError 121 (ERROR_SEM_TIMEOUT).
    Windows incoming server ports use LOCALMFG&0000 with an all-zero remote MAC (000000000000)
    and a non-client instance suffix (_00000000), whereas outgoing ports carry a non-zero
    12-hex remote MAC, _VID&/_PID&, or a _C00000000 client suffix.
    """
    combined = " ".join(str(v or "") for v in (instance_id, hwid)).upper()
    desc_lower = f"{device or ''} {description or ''}".lower()

    if "bluetooth-incoming" in desc_lower or "incoming" in desc_lower or "وارد" in desc_lower:
        return "incoming"
    if "outgoing" in desc_lower or "صادر" in desc_lower:
        return "outgoing"

    m_full = _BTHENUM_MAC_SUFFIX_RE.search(combined)
    if m_full:
        mac, suffix = m_full.group(1), m_full.group(2)
        if suffix.startswith("C") or mac != "000000000000":
            return "outgoing"
        if "_VID&" in combined or "_PID&" in combined:
            return "outgoing"
        return "incoming"

    m_mac = _BTHENUM_MAC_RE.search(combined)
    if m_mac:
        mac = m_mac.group(1)
        if mac != "000000000000":
            return "outgoing"
        if "_VID&" in combined or "_PID&" in combined:
            return "outgoing"
        return "incoming"

    if "_VID&" in combined or "_PID&" in combined or "_C0000000" in combined:
        return "outgoing"

    return "unknown"


def list_bluetooth_com_ports_detailed() -> List[Dict[str, str]]:
    """Return Bluetooth serial ports sorted with incoming ports first and outgoing ports last."""
    try:
        from serial.tools import list_ports  # type: ignore
    except Exception:
        return []
    reg_instances = _read_win_bthenum_instances()
    dir_rank = {"incoming": 0, "unknown": 1, "outgoing": 2}
    items: List[Dict[str, str]] = []
    for info in list_ports.comports():
        dev = str(getattr(info, "device", "") or "").strip()
        desc = str(getattr(info, "description", "") or "").strip()
        hwid = str(getattr(info, "hwid", "") or "").strip()
        mfg = str(getattr(info, "manufacturer", "") or "").strip()
        if not dev or not is_likely_bluetooth_com_port(dev, desc, hwid, mfg):
            continue
        inst = reg_instances.get(dev.upper(), "")
        direction = classify_bluetooth_com_direction(dev, desc, hwid, instance_id=inst)
        base_label = f"{dev} — {desc}" if desc and desc != dev else dev
        if direction == "incoming":
            label = f"{base_label} [Incoming]"
        elif direction == "outgoing":
            label = f"{base_label} [Outgoing]"
        else:
            label = base_label
        items.append(
            {
                "device": dev,
                "description": desc,
                "hwid": hwid or inst,
                "direction": direction,
                "label": label,
            }
        )
    items.sort(key=lambda item: (dir_rank.get(item["direction"], 1), _port_sort_key(item["device"])))
    return items


def list_bluetooth_com_ports() -> List[Tuple[str, str]]:
    """Return list of (port_device, label) for likely Bluetooth serial ports (incoming first)."""
    return [(item["device"], item["label"]) for item in list_bluetooth_com_ports_detailed()]


def _is_sem_timeout_error(exc: BaseException) -> bool:
    for err in (exc, getattr(exc, "__cause__", None), getattr(exc, "__context__", None)):
        if err is not None and getattr(err, "winerror", None) == 121:
            return True
    msg = str(exc or "").lower()
    return (
        "semaphore timeout" in msg
        or "winerror 121" in msg
        or bool(re.search(r"\bnone,\s*121\b", msg))
    )


def _is_access_denied_error(exc: BaseException) -> bool:
    for err in (exc, getattr(exc, "__cause__", None), getattr(exc, "__context__", None)):
        if err is not None and getattr(err, "winerror", None) == 5:
            return True
    return "access is denied" in str(exc or "").lower()


def _is_transient_accept_error(exc: BaseException) -> bool:
    winerr = getattr(exc, "winerror", None)
    if winerr in (10004, 10035, 10053, 10054):
        return True
    err_no = getattr(exc, "errno", None)
    return err_no in (errno.EINTR, errno.EAGAIN, errno.EWOULDBLOCK, errno.ECONNRESET, errno.ECONNABORTED)


def _mac_str_to_int(mac: str) -> int:
    hex_only = re.sub(r"[^0-9A-Fa-f]", "", str(mac or ""))
    if len(hex_only) != 12:
        return 0
    try:
        return int(hex_only, 16)
    except ValueError:
        return 0


class _BLUETOOTH_FIND_RADIO_PARAMS(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32)]


class _BLUETOOTH_RADIO_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("address", ctypes.c_uint64),
        ("szName", ctypes.c_wchar * 248),
        ("ulClassofDevice", ctypes.c_uint32),
        ("lmpSubversion", ctypes.c_uint16),
        ("manufacturer", ctypes.c_uint16),
    ]


def list_local_bluetooth_radios() -> List[Dict[str, str]]:
    """Return [{'mac': 'AA:BB:CC:DD:EE:FF', 'name': '...'}] for active local Windows Bluetooth radios."""
    if sys.platform != "win32":
        return []
    radios: List[Dict[str, str]] = []
    seen_macs = set()
    try:
        bth = ctypes.WinDLL("BluetoothAPIs", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        bth.BluetoothFindFirstRadio.argtypes = [ctypes.POINTER(_BLUETOOTH_FIND_RADIO_PARAMS), ctypes.POINTER(ctypes.c_void_p)]
        bth.BluetoothFindFirstRadio.restype = ctypes.c_void_p
        bth.BluetoothFindNextRadio.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        bth.BluetoothFindNextRadio.restype = ctypes.c_bool
        bth.BluetoothFindRadioClose.argtypes = [ctypes.c_void_p]
        bth.BluetoothFindRadioClose.restype = ctypes.c_bool
        bth.BluetoothGetRadioInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BLUETOOTH_RADIO_INFO)]
        bth.BluetoothGetRadioInfo.restype = ctypes.c_uint32
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool

        params = _BLUETOOTH_FIND_RADIO_PARAMS(dwSize=ctypes.sizeof(_BLUETOOTH_FIND_RADIO_PARAMS))
        h_radio = ctypes.c_void_p()
        h_find = bth.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(h_radio))
        if not h_find:
            return []
        try:
            while True:
                try:
                    info = _BLUETOOTH_RADIO_INFO(dwSize=ctypes.sizeof(_BLUETOOTH_RADIO_INFO))
                    if bth.BluetoothGetRadioInfo(h_radio, ctypes.byref(info)) == 0 and info.address:
                        mac = ":".join(f"{(info.address >> (8 * shift)) & 0xFF:02X}" for shift in range(5, -1, -1))
                        if mac != "00:00:00:00:00:00" and mac not in seen_macs:
                            seen_macs.add(mac)
                            radio_name = str(info.szName or "").strip() or socket.gethostname()
                            radios.append({"mac": mac, "name": radio_name})
                finally:
                    if h_radio.value:
                        k32.CloseHandle(h_radio)
                h_radio = ctypes.c_void_p()
                if not bth.BluetoothFindNextRadio(h_find, ctypes.byref(h_radio)):
                    break
        finally:
            bth.BluetoothFindRadioClose(h_find)
    except Exception:
        return []
    return radios


def _list_local_bluetooth_addresses() -> List[str]:
    """Return MAC strings ('AA:BB:CC:DD:EE:FF') for active local Windows Bluetooth radios."""
    return [radio["mac"] for radio in list_local_bluetooth_radios()]


@dataclass
class ServerStatus:
    state: str  # stopped | listening_rfcomm | listening_com | connected | unavailable | error
    detail: str = ""
    channel: int = 0
    port: str = ""
    device_name: str = ""
    device_address: str = ""


class BluetoothSession:
    """Manages one connected Bluetooth peer stream with framing and PIN authentication."""

    def __init__(
        self,
        send_bytes: Callable[[bytes], None],
        close_fn: Callable[[], None],
        authenticator: PinAuthenticator,
        desktop_info_provider: Callable[[], Dict[str, Any]],
        on_authenticated: Callable[["BluetoothSession", str], None],
        on_auth_failed: Callable[[str, str], None],
        on_message: Callable[[Dict[str, Any], "BluetoothSession"], None],
        peer_address: str = "",
        max_line_bytes: int = MAX_LINE_BYTES,
    ) -> None:
        self._send_bytes = send_bytes
        self._close_fn = close_fn
        self._authenticator = authenticator
        self._desktop_info_provider = desktop_info_provider
        self._on_authenticated = on_authenticated
        self._on_auth_failed = on_auth_failed
        self._on_message = on_message
        self.peer_address = peer_address
        self.device_name = peer_address or "Android Phone"
        self.authenticated = False
        self._write_lock = threading.Lock()
        self._closed = False
        self._framer = LineFramer(max_line_bytes=max_line_bytes, on_overflow=self._handle_overflow)

    def _handle_overflow(self, limit: int) -> None:
        self.send_json({"type": "ERROR", "code": "FRAME_TOO_LARGE", "message": f"Frame exceeded {limit} bytes."})

    def send_json(self, payload: Dict[str, Any]) -> bool:
        if self._closed:
            return False
        try:
            encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        except (TypeError, ValueError):
            return False
        with self._write_lock:
            if self._closed:
                return False
            try:
                self._send_bytes(encoded)
                return True
            except Exception:
                return False

    def feed_bytes(self, chunk: bytes | str) -> bool:
        """Process incoming bytes. Returns False if the session should be closed (e.g. auth error)."""
        for line in self._framer.feed(chunk):
            if not self._handle_line(line):
                return False
        return True

    def _handle_line(self, line: str) -> bool:
        try:
            msg = json.loads(line)
        except ValueError:
            self.send_json({"type": "ERROR", "code": "INVALID_JSON", "message": "Malformed JSON frame."})
            return True

        if not isinstance(msg, dict):
            self.send_json({"type": "ERROR", "code": "INVALID_MESSAGE", "message": "Expected JSON object."})
            return True

        msg_type = str(msg.get("type") or "").strip().upper()
        if msg_type == "PING":
            self.send_json({"type": "PONG", "ts": msg.get("ts", int(time.time() * 1000))})
            return True

        if msg_type == "AUTH":
            ok, code, reason = self._authenticator.verify(msg.get("pin"))
            if not ok:
                self.send_json({"type": "AUTH_ERROR", "code": code, "message": reason})
                self._on_auth_failed(code, reason)
                return False
            self.authenticated = True
            self.device_name = str(msg.get("deviceName") or "").strip() or self.peer_address or "Android Phone"
            info = self._desktop_info_provider() or {}
            ack = {
                "type": "AUTH_OK",
                "deviceId": str(info.get("deviceId") or "").strip(),
                "desktopName": info.get("desktopName", socket.gethostname()),
                "version": info.get("version", "2.0.0"),
                "screenWidth": info.get("screenWidth", 1920),
                "screenHeight": info.get("screenHeight", 1080),
                "autoWrapEnabled": bool(info.get("autoWrapEnabled", False)),
                "autoWrapDryRun": bool(info.get("autoWrapDryRun", False)),
                "autoWrapState": str(info.get("autoWrapState") or "DISABLED"),
                "peers": {"extensions": 1, "phones": 1},
            }
            self.send_json(ack)
            self._on_authenticated(self, self.device_name)
            return True

        if not self.authenticated:
            self.send_json({"type": "AUTH_ERROR", "code": "UNAUTHORIZED", "message": "Send AUTH with PIN first."})
            self._on_auth_failed("UNAUTHORIZED", "Command sent before AUTH")
            return False

        try:
            self._on_message(msg, self)
        except Exception as exc:
            self.send_json(
                {
                    "type": "ERROR",
                    "code": "HANDLER_ERROR",
                    "command": msg_type,
                    "requestId": msg.get("requestId"),
                    "message": str(exc) or "Internal handler error.",
                }
            )
        return True

    def reset_auth(self) -> None:
        self.authenticated = False
        self._framer.reset()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.authenticated = False
        try:
            self._close_fn()
        except Exception:
            pass


def _bind_rfcomm_socket() -> Tuple[Any, int, int]:
    """Create and bind a Bluetooth Classic RFCOMM socket (never TCP/UDP).

    Returns (socket, rfcomm_channel, bound_bt_addr_int).
    Tries BDADDR_ANY first, then explicit local Windows Bluetooth radio MAC addresses.
    """
    if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
        raise OSError("Python socket module does not expose AF_BLUETOOTH/BTPROTO_RFCOMM on this platform.")

    af_bt = socket.AF_BLUETOOTH
    proto = socket.BTPROTO_RFCOMM
    bdaddr_any = getattr(socket, "BDADDR_ANY", "00:00:00:00:00:00")
    bt_port_any = getattr(socket, "BT_PORT_ANY", -1)

    candidate_addrs: List[str] = []
    for addr in (bdaddr_any, "00:00:00:00:00:00", *_list_local_bluetooth_addresses()):
        s_addr = str(addr or "").strip()
        if s_addr and s_addr not in candidate_addrs:
            candidate_addrs.append(s_addr)

    candidate_ports: List[int] = []
    for p in (bt_port_any, -1, 0, *range(1, 31)):
        if isinstance(p, int) and p not in candidate_ports:
            candidate_ports.append(p)

    # Probe socket creation once so unsupported/disabled radio fails immediately without 30*N calls.
    probe = None
    try:
        probe = socket.socket(af_bt, socket.SOCK_STREAM, proto)
    except OSError as exc:
        raise OSError(f"Unable to create Bluetooth RFCOMM socket: {exc}") from exc
    finally:
        if probe is not None:
            try:
                probe.close()
            except Exception:
                pass

    last_err: Optional[Exception] = None
    for addr in candidate_addrs:
        for port in candidate_ports:
            sock = None
            try:
                sock = socket.socket(af_bt, socket.SOCK_STREAM, proto)
                sock.bind((addr, port))
                sock.listen(1)
                sock.settimeout(1.0)
                local = sock.getsockname()
                channel = int(local[1]) if isinstance(local, tuple) and len(local) >= 2 else int(port)
                if not (1 <= channel <= 30):
                    raise OSError(f"Invalid RFCOMM channel assigned: {channel}")
                bound_int = 0 if addr in (bdaddr_any, "00:00:00:00:00:00") else _mac_str_to_int(addr)
                return sock, channel, bound_int
            except Exception as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                # Stop iterating ports for this address if the Bluetooth stack reports network/radio down.
                if getattr(exc, "winerror", None) in (10047, 10050, 10093):
                    break
    raise OSError(f"Unable to bind Bluetooth RFCOMM socket: {last_err}")


def _open_serial_with_timeout(
    serial_module: Any,
    port: str,
    baud_rate: int,
    open_timeout_s: float = 4.0,
    stop_event: Optional[threading.Event] = None,
) -> Any:
    """Open a Bluetooth COM port without letting a hung Windows CreateFileW block shutdown.

    On Windows, opening an outgoing or wedged Bluetooth SPP COM port blocks inside the kernel
    for ~10-15s before raising WinError 121 (ERROR_SEM_TIMEOUT). Running open() in a daemon
    thread lets stop()/restart() and automatic fallback proceed immediately; if the late open
    eventually returns after cancellation/timeout, the handle is closed immediately.
    """
    done = threading.Event()
    result: Dict[str, Any] = {"ser": None, "err": None}
    abandoned = threading.Event()

    def _worker() -> None:
        ser = None
        try:
            ser = serial_module.Serial()
            ser.port = port
            ser.baudrate = int(baud_rate)
            ser.timeout = 0.5
            ser.write_timeout = 2.0
            ser.dsrdtr = False
            ser.rtscts = False
            ser.xonxoff = False
            try:
                # Avoid toggling modem control lines on virtual Bluetooth SPP drivers (bthmodem.sys).
                ser.dtr = False
                ser.rts = False
            except Exception:
                pass
            ser.open()
            if abandoned.is_set() or (stop_event is not None and stop_event.is_set()):
                try:
                    ser.close()
                except Exception:
                    pass
                return
            result["ser"] = ser
        except BaseException as exc:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
            result["err"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=_worker, name=f"zoltool-com-open-{port}", daemon=True)
    worker.start()

    deadline = time.monotonic() + max(0.5, float(open_timeout_s))
    while not done.is_set():
        if stop_event is not None and stop_event.is_set():
            abandoned.set()
            raise InterruptedError(f"Aborted opening {port}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            abandoned.set()
            raise OSError(
                errno.EINVAL,
                f"Timed out waiting to open {port} after {open_timeout_s:.1f}s (semaphore timeout / outgoing port).",
            )
        done.wait(timeout=min(0.1, remaining))

    if result["err"] is not None:
        raise result["err"]
    if result["ser"] is None:
        raise InterruptedError(f"Aborted opening {port}")
    return result["ser"]


class BluetoothServer:
    """Background Bluetooth Classic SPP listener (RFCOMM primary + COM port fallback)."""

    def __init__(
        self,
        pin_provider: Callable[[], str],
        on_message: Callable[[Dict[str, Any], BluetoothSession], None],
        on_status: Optional[Callable[[ServerStatus], None]] = None,
        on_auth_failed: Optional[Callable[[str, str], None]] = None,
        desktop_info_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        mode: str = "auto",
        com_port: str = "",
        baud_rate: int = DEFAULT_BAUD_RATE,
        retry_interval_s: float = 5.0,
        grace_pin_provider: Optional[Callable[[], str]] = None,
    ) -> None:
        self._pin_provider = pin_provider
        self._on_message = on_message
        self._on_status = on_status
        self._on_auth_failed = on_auth_failed
        self._desktop_info_provider = desktop_info_provider or (lambda: {"desktopName": socket.gethostname()})
        self.mode = mode if mode in ("auto", "rfcomm", "com") else "auto"
        self.com_port = str(com_port or "").strip()
        self.baud_rate = int(baud_rate)
        self.retry_interval_s = max(1.0, float(retry_interval_s))

        self._authenticator = PinAuthenticator(
            pin_provider=self._pin_provider,
            grace_pin_provider=grace_pin_provider,
        )
        self._sdp = WindowsSdpAdvertiser()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._server_sock: Any = None
        self._active_serial: Any = None
        self._active_session: Optional[BluetoothSession] = None
        self._port_cooldown_until: Dict[str, float] = {}
        self._status = ServerStatus(state="stopped")
        self._send_queue: "queue.Queue[Optional[Tuple[BluetoothSession, Dict[str, Any]]]]" = queue.Queue(maxsize=64)
        self._send_thread: Optional[threading.Thread] = None

    @property
    def status(self) -> ServerStatus:
        return self._status

    @property
    def is_connected(self) -> bool:
        session = self._active_session
        return bool(session is not None and session.authenticated)

    def configure(self, mode: str, com_port: str = "") -> None:
        self.mode = mode if mode in ("auto", "rfcomm", "com") else "auto"
        self.com_port = str(com_port or "").strip()
        self._port_cooldown_until.clear()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="zoltool-bt-server", daemon=True)
            self._thread.start()
            self._ensure_send_thread_locked()

    def stop(self, timeout: float = 2.5) -> None:
        self._stop_event.set()
        self._close_active_session()
        with self._lock:
            sock = self._server_sock
            self._server_sock = None
            ser = self._active_serial
            self._active_serial = None
        if ser is not None:
            for fn_name in ("cancel_read", "cancel_write", "close"):
                fn = getattr(ser, fn_name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        self._sdp.unregister()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, float(timeout)))
        self._thread = None
        try:
            self._send_queue.put_nowait(None)
        except queue.Full:
            try:
                self._send_queue.get_nowait()
                self._send_queue.put_nowait(None)
            except Exception:
                pass
        st = self._send_thread
        if st is not None and st.is_alive() and st is not threading.current_thread():
            st.join(timeout=0.5)
        self._send_thread = None
        self._set_status(ServerStatus(state="stopped"))

    def restart(self) -> None:
        # Serialize concurrent restart calls so rapid UI toggles/clicks never race stop() and start().
        with self._lifecycle_lock:
            self._port_cooldown_until.clear()
            self.stop()
            self.start()

    def _ensure_send_thread_locked(self) -> None:
        if self._send_thread is None or not self._send_thread.is_alive():
            self._send_thread = threading.Thread(target=self._send_loop, name="zoltool-bt-writer", daemon=True)
            self._send_thread.start()

    def _send_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._send_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                continue
            session, payload = item
            if session is not self._active_session or session._closed or not session.authenticated:
                continue
            try:
                session.send_json(payload)
            except Exception:
                pass

    def send(self, payload: Dict[str, Any]) -> bool:
        """Queue a JSON frame for asynchronous transmission so the Qt UI thread never blocks on BT I/O."""
        session = self._active_session
        if session is None or session._closed or not session.authenticated or self._stop_event.is_set():
            return False
        with self._lock:
            self._ensure_send_thread_locked()
        item = (session, payload)
        try:
            self._send_queue.put_nowait(item)
            return True
        except queue.Full:
            # Drop the oldest queued frame (typically a superseded status/state tick) to stay live.
            try:
                self._send_queue.get_nowait()
                self._send_queue.put_nowait(item)
                return True
            except Exception:
                return False

    def _set_status(self, status: ServerStatus) -> None:
        self._status = status
        if self._on_status is not None:
            try:
                self._on_status(status)
            except Exception:
                pass

    def _close_active_session(self) -> None:
        with self._lock:
            prev = self._active_session
            self._active_session = None
        if prev is not None:
            prev.close()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            mode = self.mode
            rfcomm_error = ""
            if mode in ("auto", "rfcomm"):
                # Retry RFCOMM briefly before falling back to COM so post-update/sleep Windows
                # Bluetooth stack release never drops us onto a dead outgoing COM port.
                max_bind_tries = 3 if mode == "auto" else 2
                served = False
                for attempt in range(max_bind_tries):
                    if self._stop_event.is_set():
                        return
                    try:
                        self._serve_rfcomm()
                        served = True
                        break
                    except Exception as exc:
                        rfcomm_error = str(exc)
                        if attempt + 1 < max_bind_tries:
                            self._stop_event.wait(0.75)
                if served or self._stop_event.is_set():
                    continue
                if mode == "rfcomm":
                    self._set_status(ServerStatus(state="unavailable", detail=rfcomm_error))
                    self._stop_event.wait(self.retry_interval_s)
                    continue

            if mode in ("auto", "com"):
                com_error, should_rescue_rfcomm = self._serve_com_port(allow_auto_skip=(mode == "auto"))
                if self._stop_event.is_set():
                    break
                # If the user was stuck on a stale/outgoing COM port (WinError 121 semaphore timeout)
                # in COM mode, automatically rescue via native RFCOMM instead of staying disconnected.
                if mode == "com" and should_rescue_rfcomm:
                    try:
                        self._serve_rfcomm(
                            note=f"auto-recovered after {self.com_port or 'COM'} timeout (WinError 121)"
                        )
                        continue
                    except Exception as exc:
                        rfcomm_error = str(exc)

                if rfcomm_error and com_error:
                    detail = f"{com_error} | RFCOMM: {rfcomm_error}"
                else:
                    detail = com_error or rfcomm_error or "No Bluetooth RFCOMM radio or incoming COM port found."
                self._set_status(ServerStatus(state="unavailable", detail=detail))
                self._stop_event.wait(self.retry_interval_s)

    def _serve_rfcomm(self, note: str = "") -> None:
        sock, channel, bound_addr_int = _bind_rfcomm_socket()
        with self._lock:
            self._server_sock = sock

        sdp_ok, sdp_msg = self._sdp.register(channel, service_name="ZolTools Desktop", bt_addr=bound_addr_int)
        notes: List[str] = []
        if not sdp_ok:
            notes.append(f"SDP note: {sdp_msg}")
        if note:
            notes.append(note)
        suffix = f" ({'; '.join(notes)})" if notes else ""
        detail = f"Bluetooth RFCOMM Ch {channel}{suffix}"
        listening_status = ServerStatus(state="listening_rfcomm", detail=detail, channel=channel)
        self._set_status(listening_status)

        consecutive_accept_errors = 0
        try:
            while not self._stop_event.is_set():
                try:
                    client_sock, peer = sock.accept()
                    consecutive_accept_errors = 0
                except socket.timeout:
                    continue
                except OSError as exc:
                    if self._stop_event.is_set():
                        return
                    if _is_transient_accept_error(exc) and consecutive_accept_errors < 5:
                        consecutive_accept_errors += 1
                        self._stop_event.wait(0.15)
                        continue
                    raise

                peer_addr = str(peer[0]) if isinstance(peer, tuple) and peer else str(peer or "")
                self._handle_rfcomm_client(client_sock, peer_addr, listening_status)
        finally:
            self._sdp.unregister()
            with self._lock:
                if self._server_sock is sock:
                    self._server_sock = None
            try:
                sock.close()
            except Exception:
                pass

    def _handle_rfcomm_client(self, client_sock: Any, peer_addr: str, listening_status: ServerStatus) -> None:
        self._close_active_session()
        try:
            client_sock.settimeout(1.0)
        except Exception:
            pass

        def _on_authed(sess: BluetoothSession, device_name: str) -> None:
            self._set_status(
                ServerStatus(
                    state="connected",
                    detail=f"{device_name} ({listening_status.detail})",
                    channel=listening_status.channel,
                    device_name=device_name,
                    device_address=peer_addr,
                )
            )

        def _on_auth_fail(code: str, reason: str) -> None:
            if self._on_auth_failed is not None:
                self._on_auth_failed(code, reason)

        session = BluetoothSession(
            send_bytes=client_sock.sendall,
            close_fn=client_sock.close,
            authenticator=self._authenticator,
            desktop_info_provider=self._desktop_info_provider,
            on_authenticated=_on_authed,
            on_auth_failed=_on_auth_fail,
            on_message=self._on_message,
            peer_address=peer_addr,
        )
        with self._lock:
            self._active_session = session

        connected_at = time.monotonic()
        unauth_timeout_s = 15.0
        try:
            while not self._stop_event.is_set():
                try:
                    chunk = client_sock.recv(4096)
                except socket.timeout:
                    if not session.authenticated and (time.monotonic() - connected_at) > unauth_timeout_s:
                        break
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                try:
                    if not session.feed_bytes(chunk):
                        break
                except Exception:
                    continue
        finally:
            session.close()
            with self._lock:
                if self._active_session is session:
                    self._active_session = None
            if not self._stop_event.is_set():
                self._set_status(listening_status)

    def _serve_com_port(self, allow_auto_skip: bool = False) -> Tuple[str, bool]:
        """Listen on an incoming Bluetooth SPP COM port.

        Returns (error_message, should_rescue_rfcomm).
        Never opens confirmed 'outgoing' Bluetooth COM ports as a server listener during
        auto-detection, because Windows blocks ~10-15s and fails with WinError 121
        (ERROR_SEM_TIMEOUT) trying to dial the remote phone.
        """
        try:
            import serial  # type: ignore
        except Exception:
            return "pyserial is not installed.", False

        detailed = list_bluetooth_com_ports_detailed()
        dir_by_dev = {item["device"].upper(): item["direction"] for item in detailed}
        outgoing_ports = [item["device"] for item in detailed if item["direction"] == "outgoing"]
        non_outgoing_ports = [item["device"] for item in detailed if item["direction"] != "outgoing"]

        explicit = str(self.com_port or "").strip()
        candidates: List[str] = []
        skipped_outgoing: List[str] = []
        should_rescue = False

        if explicit:
            exp_dir = dir_by_dev.get(explicit.upper(), "unknown")
            if exp_dir == "outgoing":
                skipped_outgoing.append(explicit)
                should_rescue = True
            else:
                candidates.append(explicit)
            # In auto mode (or when an explicitly chosen port is outgoing), also allow trying
            # detected incoming/unknown ports so a stale saved COM6 never blocks connection.
            if allow_auto_skip or exp_dir == "outgoing":
                for dev in non_outgoing_ports:
                    if dev.upper() != explicit.upper():
                        candidates.append(dev)
        else:
            candidates.extend(non_outgoing_ports)
            skipped_outgoing.extend(outgoing_ports)
            if not candidates and outgoing_ports:
                should_rescue = True

        if not candidates:
            if skipped_outgoing:
                joined = ", ".join(dict.fromkeys(skipped_outgoing))
                return (
                    f"Skipped outgoing Bluetooth COM port(s) ({joined}) — outgoing ports cannot listen "
                    f"for incoming phone connections (WinError 121). Use Auto (Native RFCOMM) or add an "
                    f"Incoming Bluetooth COM port in Windows settings.",
                    True,
                )
            return "No incoming Bluetooth SPP COM port detected.", bool(not allow_auto_skip)

        now = time.monotonic()
        errors: List[str] = []
        ser = None
        target_port = ""

        # Prefer ports that are not currently in error-121 cooldown.
        ready = [p for p in candidates if now >= self._port_cooldown_until.get(p.upper(), 0.0)]
        ordered_candidates = list(ready if ready else candidates)
        seen_upper = {p.upper() for p in ordered_candidates}
        incoming_ports = [item["device"] for item in detailed if item["direction"] == "incoming"]

        idx = 0
        while idx < len(ordered_candidates):
            port = ordered_candidates[idx]
            idx += 1
            if self._stop_event.is_set():
                return "", False
            if now < self._port_cooldown_until.get(port.upper(), 0.0):
                errors.append(f"{port}: timed out recently (WinError 121, retrying shortly)")
                should_rescue = True
                for inc in incoming_ports:
                    if inc.upper() not in seen_upper:
                        ordered_candidates.append(inc)
                        seen_upper.add(inc.upper())
                continue
            try:
                ser = _open_serial_with_timeout(
                    serial,
                    port=port,
                    baud_rate=self.baud_rate,
                    open_timeout_s=4.0,
                    stop_event=self._stop_event,
                )
                target_port = port
                self._port_cooldown_until.pop(port.upper(), None)
                break
            except InterruptedError:
                return "", False
            except Exception as exc:
                if _is_sem_timeout_error(exc):
                    self._port_cooldown_until[port.upper()] = time.monotonic() + 60.0
                    should_rescue = True
                    errors.append(
                        f"Could not open {port}: timeout (WinError 121 — likely an Outgoing or stuck Bluetooth port)"
                    )
                    # If a pinned port timed out with 121, also try any detected incoming port next.
                    for inc in incoming_ports:
                        if inc.upper() not in seen_upper:
                            ordered_candidates.append(inc)
                            seen_upper.add(inc.upper())
                elif _is_access_denied_error(exc):
                    errors.append(
                        f"Could not open {port}: access denied (port in use by another app or ZolTools instance)"
                    )
                else:
                    errors.append(f"Could not open {port}: {exc}")

        if ser is None:
            return "; ".join(errors) if errors else "No incoming Bluetooth SPP COM port could be opened.", should_rescue

        with self._lock:
            self._active_serial = ser

        recovered_note = f" (skipped {explicit})" if (explicit and target_port.upper() != explicit.upper()) else ""
        listening_status = ServerStatus(
            state="listening_com",
            detail=f"Bluetooth COM ({target_port}){recovered_note}",
            port=target_port,
        )
        self._set_status(listening_status)

        def _write(data: bytes) -> None:
            ser.write(data)
            ser.flush()

        def _on_authed(_sess: BluetoothSession, device_name: str) -> None:
            self._set_status(
                ServerStatus(
                    state="connected",
                    detail=f"{device_name} ({target_port})",
                    port=target_port,
                    device_name=device_name,
                )
            )

        def _on_auth_fail(code: str, reason: str) -> None:
            if self._on_auth_failed is not None:
                self._on_auth_failed(code, reason)

        session = BluetoothSession(
            send_bytes=_write,
            close_fn=ser.close,
            authenticator=self._authenticator,
            desktop_info_provider=self._desktop_info_provider,
            on_authenticated=_on_authed,
            on_auth_failed=_on_auth_fail,
            on_message=self._on_message,
            peer_address=target_port,
        )
        with self._lock:
            self._active_session = session

        try:
            while not self._stop_event.is_set():
                try:
                    waiting = getattr(ser, "in_waiting", 0) or 1
                    chunk = ser.read(min(4096, waiting))
                except Exception:
                    return f"Disconnected from {target_port}.", False
                if not chunk:
                    continue
                try:
                    if not session.feed_bytes(chunk):
                        # Keep the COM port open for the next pairing attempt, just require AUTH again.
                        session.reset_auth()
                        self._set_status(listening_status)
                except Exception:
                    continue
            return "", False
        finally:
            session.close()
            with self._lock:
                if self._active_session is session:
                    self._active_session = None
                if self._active_serial is ser:
                    self._active_serial = None
