"""Native Windows Bluetooth Classic RFCOMM/SPP server with COM port fallback.

Opens ZERO TCP or UDP sockets (never binds 127.0.0.1 or 0.0.0.0) so ZolTool works
cleanly under strict enterprise firewalls and Symantec Endpoint Protection.
"""

from __future__ import annotations

import ctypes
import hmac
import json
import os
import re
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
    ) -> None:
        self._pin_provider = pin_provider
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
            if not PIN_REGEX.fullmatch(expected) or not hmac.compare_digest(candidate, expected):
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

    def register(self, channel: int, service_name: str = "ZolTool Desktop") -> Tuple[bool, str]:
        if sys.platform != "win32":
            return False, "SDP registration is only supported on Windows"
        self.unregister()
        try:
            ws2 = ctypes.windll.ws2_32
            ws2.WSASetServiceW.argtypes = [ctypes.POINTER(_WSAQUERYSETW), ctypes.c_int, ctypes.c_uint32]
            ws2.WSASetServiceW.restype = ctypes.c_int
            ws2.WSAGetLastError.restype = ctypes.c_int

            guid = _make_spp_guid()
            sockaddr = _SOCKADDR_BTH(
                addressFamily=AF_BTH,
                btAddr=0,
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
            comment_val = "ZolTool Bluetooth Classic SPP Control Service"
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
            ctypes.windll.ws2_32.WSASetServiceW(ctypes.byref(self._queryset), RNRSERVICE_DELETE, 0)
        except Exception:
            pass
        finally:
            self._registered = False
            self._refs = ()
            self._queryset = None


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


def list_bluetooth_com_ports() -> List[Tuple[str, str]]:
    """Return list of (port_device, label) for likely Bluetooth serial ports."""
    try:
        from serial.tools import list_ports  # type: ignore
    except Exception:
        return []
    results: List[Tuple[str, str]] = []
    for info in list_ports.comports():
        dev = getattr(info, "device", "") or ""
        desc = getattr(info, "description", "") or ""
        hwid = getattr(info, "hwid", "") or ""
        mfg = getattr(info, "manufacturer", "") or ""
        if is_likely_bluetooth_com_port(dev, desc, hwid, mfg):
            label = f"{dev} — {desc}" if desc and desc != dev else dev
            results.append((dev, label))
    results.sort(key=lambda item: item[0])
    return results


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
                "desktopName": info.get("desktopName", socket.gethostname()),
                "version": info.get("version", "2.0.0"),
                "screenWidth": info.get("screenWidth", 1920),
                "screenHeight": info.get("screenHeight", 1080),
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


def _bind_rfcomm_socket() -> Tuple[Any, int]:
    """Create and bind a Bluetooth Classic RFCOMM socket (never TCP/UDP)."""
    if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
        raise OSError("Python socket module does not expose AF_BLUETOOTH/BTPROTO_RFCOMM on this platform.")

    af_bt = socket.AF_BLUETOOTH
    proto = socket.BTPROTO_RFCOMM
    bdaddr_any = getattr(socket, "BDADDR_ANY", "00:00:00:00:00:00")
    bt_port_any = getattr(socket, "BT_PORT_ANY", -1)

    candidate_ports: List[int] = []
    for p in (bt_port_any, 0, *range(1, 31)):
        if isinstance(p, int) and p not in candidate_ports:
            candidate_ports.append(p)

    last_err: Optional[Exception] = None
    for port in candidate_ports:
        sock = None
        try:
            sock = socket.socket(af_bt, socket.SOCK_STREAM, proto)
            sock.bind((bdaddr_any, port))
            sock.listen(1)
            sock.settimeout(1.0)
            local = sock.getsockname()
            channel = int(local[1]) if isinstance(local, tuple) and len(local) >= 2 else max(1, port)
            return sock, channel
        except Exception as exc:
            last_err = exc
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    raise OSError(f"Unable to bind Bluetooth RFCOMM socket: {last_err}")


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

        self._authenticator = PinAuthenticator(pin_provider=self._pin_provider)
        self._sdp = WindowsSdpAdvertiser()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._server_sock: Any = None
        self._active_session: Optional[BluetoothSession] = None
        self._status = ServerStatus(state="stopped")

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

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="zoltool-bt-server", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.5) -> None:
        self._stop_event.set()
        self._close_active_session()
        sock = None
        with self._lock:
            sock = self._server_sock
            self._server_sock = None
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
        self._set_status(ServerStatus(state="stopped"))

    def restart(self) -> None:
        # Serialize concurrent restart calls so rapid UI toggles/clicks never race stop() and start().
        with self._lifecycle_lock:
            self.stop()
            self.start()

    def send(self, payload: Dict[str, Any]) -> bool:
        session = self._active_session
        if session is None or not session.authenticated:
            return False
        return session.send_json(payload)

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
                try:
                    self._serve_rfcomm()
                    continue
                except Exception as exc:
                    rfcomm_error = str(exc)
                    if mode == "rfcomm":
                        self._set_status(ServerStatus(state="unavailable", detail=rfcomm_error))
                        self._stop_event.wait(self.retry_interval_s)
                        continue

            if mode in ("auto", "com"):
                com_error = self._serve_com_port()
                if self._stop_event.is_set():
                    break
                detail = com_error or rfcomm_error or "No Bluetooth RFCOMM radio or COM port found."
                self._set_status(ServerStatus(state="unavailable", detail=detail))
                self._stop_event.wait(self.retry_interval_s)

    def _serve_rfcomm(self) -> None:
        sock, channel = _bind_rfcomm_socket()
        with self._lock:
            self._server_sock = sock

        sdp_ok, sdp_msg = self._sdp.register(channel, service_name="ZolTool Desktop")
        detail = f"Bluetooth RFCOMM Ch {channel}" + ("" if sdp_ok else f" (SDP note: {sdp_msg})")
        listening_status = ServerStatus(state="listening_rfcomm", detail=detail, channel=channel)
        self._set_status(listening_status)

        try:
            while not self._stop_event.is_set():
                try:
                    client_sock, peer = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if self._stop_event.is_set():
                        return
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

    def _serve_com_port(self) -> str:
        try:
            import serial  # type: ignore
        except Exception:
            return "pyserial is not installed."

        target_port = self.com_port
        if not target_port:
            ports = list_bluetooth_com_ports()
            if not ports:
                return "No incoming Bluetooth SPP COM port detected."
            target_port = ports[0][0]

        ser = None
        try:
            ser = serial.Serial(port=target_port, baudrate=self.baud_rate, timeout=0.5, write_timeout=2.0)
        except Exception as exc:
            return f"Could not open {target_port}: {exc}"

        listening_status = ServerStatus(state="listening_com", detail=f"Bluetooth COM ({target_port})", port=target_port)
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
                    return f"Disconnected from {target_port}."
                if not chunk:
                    continue
                if not session.feed_bytes(chunk):
                    # Keep the COM port open for the next pairing attempt, just require AUTH again.
                    session.reset_auth()
                    self._set_status(listening_status)
            return ""
        finally:
            session.close()
            with self._lock:
                if self._active_session is session:
                    self._active_session = None
