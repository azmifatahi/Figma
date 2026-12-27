"""OS-level DPI-aware input automation, clipboard phone normalization, and macro runner."""

from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from macro_storage import CustomMacro, MacroStep
from input_tags import PHONE_SCROLL_EXTRA_INFO
from screen_scanner import extract_screen_phone_candidates

# Matches phone-like strings with ASCII, Arabic-Indic, or Extended Arabic-Indic digits.
_ARABIC_INDIC_TRANS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹＋\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u00a0\u2009\u202f",
    "01234567890123456789+-------   ",
)
_BIDI_CONTROL_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_PHONE_CANDIDATE_RE = re.compile(r"^\s*(?:\+|00|\(\s*\+)?[\d\s().\-/]{7,26}\+?\s*$")
_PHONE_EXTRACT_RE = re.compile(r"(?:\+|00)?\d[\d\s().\-]{6,18}\d")

# Windows Virtual-Key codes for common shortcuts.
VK_MAP: Dict[str, int] = {
    "backspace": 0x08,
    "bs": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "alt": 0x12,
    "menu": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "pause": 0x13,
    "capslock": 0x14,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "super": 0x5B,
    "meta": 0x5B,
    "cmd": 0x5B,
    **{f"num{i}": 0x60 + i for i in range(10)},
    "num*": 0x6A,
    "num+": 0x6B,
    "num-": 0x6D,
    "num.": 0x6E,
    "num/": 0x6F,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    **{chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)},
    ";": 0xBA,
    "=": 0xBB,
    "plus": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5,
}

MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
_MODIFIER_FAMILIES = (
    {0x10, 0xA0, 0xA1},  # Shift
    {0x11, 0xA2, 0xA3},  # Ctrl
    {0x12, 0xA4, 0xA5},  # Alt
    {0x5B, 0x5C},        # Win
)

VK_ESCAPE = 0x1B


def to_ascii_digits(text: str | None) -> str:
    """Convert Arabic-Indic and Persian digits to ASCII 0-9."""
    return str(text or "").translate(_ARABIC_INDIC_TRANS)


def normalize_phone_number(raw: str | None, country_code: str = "249") -> str:
    """Normalize a Sudanese/Arabic/international phone number string.

    Converts Arabic-Indic/Persian digits to ASCII, strips BiDi controls and punctuation,
    and removes leading +<code>, 00<code>, bare <code> (when length fits), as well as
    any leading local zero so numbers start directly with the subscriber prefix
    (e.g. 249913014126 / +249 91 301 4126 / 0913014126 -> 913014126).
    Returns empty string if fewer than 7 digits remain.
    """
    cc = re.sub(r"\D", "", str(country_code or "249"))
    cleaned = _BIDI_CONTROL_RE.sub("", to_ascii_digits(raw)).strip()
    if not cleaned:
        return ""

    has_plus = cleaned.lstrip("( ").startswith("+") or cleaned.endswith("+")
    digits = re.sub(r"\D", "", cleaned)
    if len(digits) < 7:
        return ""

    if cc:
        if has_plus and digits.startswith(cc):
            rest = digits[len(cc):]
            return rest.lstrip("0") or rest
        if digits.startswith(f"00{cc}"):
            rest = digits[len(cc) + 2:]
            return rest.lstrip("0") or rest
        if not has_plus and digits.startswith(cc) and (len(cc) + 8) <= len(digits) <= (len(cc) + 11):
            rest = digits[len(cc):]
            return rest.lstrip("0") or rest
        if not has_plus and digits.startswith("0") and not digits.startswith("00") and 9 <= len(digits) <= 11:
            rest = digits.lstrip("0")
            return rest or digits

    return f"+{digits}" if has_plus else digits


def normalize_clipboard_text(raw: str | None, country_code: str = "249") -> Tuple[str, bool]:
    """Normalize copied text if it represents a phone number; otherwise preserve it unchanged."""
    text = str(raw or "")
    stripped = _BIDI_CONTROL_RE.sub("", to_ascii_digits(text)).strip()
    if not stripped:
        return "", False

    if _PHONE_CANDIDATE_RE.fullmatch(stripped):
        normalized = normalize_phone_number(stripped, country_code=country_code)
        if normalized:
            return normalized, True

    # Also allow short labels containing a single phone number like "tel:+249912345678".
    if stripped.lower().startswith("tel:"):
        normalized = normalize_phone_number(stripped[4:], country_code=country_code)
        if normalized:
            return normalized, True

    return text.strip(), False


def extract_first_phone(text: str | None, country_code: str = "249") -> str:
    """Extract and normalize the first phone-like sequence found inside arbitrary text."""
    ascii_text = _BIDI_CONTROL_RE.sub("", to_ascii_digits(text))
    for match in _PHONE_EXTRACT_RE.finditer(ascii_text):
        normalized = normalize_phone_number(match.group(0), country_code=country_code)
        if len(re.sub(r"\D", "", normalized)) >= 8:
            return normalized
    return ""


def parse_hotkey(spec: str | Sequence[str] | None) -> List[str]:
    """Parse a hotkey string ('ctrl+shift+tab') or sequence into normalized key names."""
    if spec is None:
        return []
    if isinstance(spec, str):
        raw_parts = [p.strip().lower() for p in re.split(r"[+,\s]+", spec) if p.strip()]
    else:
        raw_parts = [str(p).strip().lower() for p in spec if str(p).strip()]
    return [part for part in raw_parts if part in VK_MAP]


def compute_absolute_coords(
    x: int,
    y: int,
    vx: int,
    vy: int,
    vw: int,
    vh: int,
) -> Tuple[int, int]:
    """Map physical virtual-desktop pixel (x, y) to Win32 SendInput 0..65535 range."""
    span_x = max(1, int(vw) - 1)
    span_y = max(1, int(vh) - 1)
    nx = int(round((int(x) - int(vx)) * 65535.0 / span_x))
    ny = int(round((int(y) - int(vy)) * 65535.0 / span_y))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def sleep_interruptible(
    delay_ms: int,
    stop_event: threading.Event,
    on_tick: Optional[Callable[[int], None]] = None,
    poll_interval_ms: int = 25,
    tick_interval_ms: int = 1000,
    is_aborted: Optional[Callable[[], bool]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> bool:
    """Sleep for delay_ms while checking stop_event/is_aborted.

    Returns True if completed without interruption, False if aborted early.
    """
    total_ms = max(0, int(delay_ms))
    if total_ms == 0:
        if stop_event.is_set() or (is_aborted is not None and is_aborted()):
            return False
        return True

    deadline = monotonic_fn() + (total_ms / 1000.0)
    poll_s = max(0.005, poll_interval_ms / 1000.0)
    tick_s = max(0.05, tick_interval_ms / 1000.0)
    next_tick = monotonic_fn()

    while True:
        if stop_event.is_set() or (is_aborted is not None and is_aborted()):
            return False
        now = monotonic_fn()
        remaining_s = deadline - now
        if remaining_s <= 0:
            return True
        if on_tick is not None and now >= next_tick:
            on_tick(max(0, int(round(remaining_s * 1000.0))))
            next_tick = now + tick_s
        step_s = min(poll_s, remaining_s)
        if on_tick is not None and next_tick > now:
            step_s = min(step_s, max(0.005, next_tick - now))
        sleep_fn(step_s)


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows for exact physical screen coordinates."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = ctypes.c_bool
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class InputBackend(ABC):
    """Abstract OS input & clipboard backend (implemented for Win32 SendInput + Null fallback)."""

    @abstractmethod
    def get_cursor_pos(self) -> Tuple[int, int]:
        ...

    @abstractmethod
    def get_virtual_screen_rect(self) -> Tuple[int, int, int, int]:
        ...

    @abstractmethod
    def move_relative(self, dx: int, dy: int) -> None:
        ...

    @abstractmethod
    def move_absolute(self, x: int, y: int) -> None:
        ...

    @abstractmethod
    def click(self, button: str = "left", double: bool = False) -> None:
        ...

    @abstractmethod
    def scroll(self, dx: int = 0, dy: int = 0) -> None:
        ...

    @abstractmethod
    def hotkey(self, keys: Sequence[str]) -> None:
        ...

    def delete_backwards(self, count: int) -> None:
        for _ in range(max(0, min(500, int(count)))):
            self.hotkey(["backspace"])

    @abstractmethod
    def type_text(self, text: str) -> None:
        ...

    @abstractmethod
    def get_clipboard(self) -> str:
        ...

    @abstractmethod
    def set_clipboard(self, text: str) -> None:
        ...

    def get_clipboard_sequence(self) -> Optional[int]:
        """Return OS clipboard change counter if supported, else None."""
        return None

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration_s: float = 0.14) -> None:
        self.move_absolute(x1, y1)
        self.move_absolute(x2, y2)

    def is_escape_pressed(self) -> bool:
        return False


class NullInputBackend(InputBackend):
    """Safe no-op backend used on non-Windows platforms or in headless tests."""

    def __init__(self, width: int = 1920, height: int = 1080) -> None:
        self.cursor_x = 0
        self.cursor_y = 0
        self.width = width
        self.height = height
        self.clipboard = ""
        self.events: List[Tuple[object, ...]] = []
        self.escape_pressed = False

    def get_cursor_pos(self) -> Tuple[int, int]:
        return self.cursor_x, self.cursor_y

    def get_virtual_screen_rect(self) -> Tuple[int, int, int, int]:
        return 0, 0, self.width, self.height

    def move_relative(self, dx: int, dy: int) -> None:
        self.cursor_x += int(dx)
        self.cursor_y += int(dy)
        self.events.append(("move_rel", int(dx), int(dy)))

    def move_absolute(self, x: int, y: int) -> None:
        self.cursor_x = int(x)
        self.cursor_y = int(y)
        self.events.append(("move_abs", int(x), int(y)))

    def click(self, button: str = "left", double: bool = False) -> None:
        self.events.append(("click", button, bool(double)))

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration_s: float = 0.14) -> None:
        self.cursor_x = int(x2)
        self.cursor_y = int(y2)
        self.events.append(("drag", int(x1), int(y1), int(x2), int(y2), str(button)))

    def scroll(self, dx: int = 0, dy: int = 0) -> None:
        self.events.append(("scroll", int(dx), int(dy)))

    def hotkey(self, keys: Sequence[str]) -> None:
        self.events.append(("hotkey", list(keys)))

    def type_text(self, text: str) -> None:
        self.events.append(("type_text", str(text)))

    def get_clipboard(self) -> str:
        return self.clipboard

    def set_clipboard(self, text: str) -> None:
        self.clipboard = str(text)
        self.events.append(("set_clipboard", str(text)))

    def is_escape_pressed(self) -> bool:
        return self.escape_pressed


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


class WindowsSendInputBackend(InputBackend):
    """Direct user32.dll SendInput backend (DPI-aware, multi-monitor, Unicode-safe)."""

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1

    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x01000
    MOUSEEVENTF_VIRTUALDESK = 0x4000
    MOUSEEVENTF_ABSOLUTE = 0x8000

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    SM_XVIRTUALSCREEN = 76
    SM_YVIRTUALSCREEN = 77
    SM_CXVIRTUALSCREEN = 78
    SM_CYVIRTUALSCREEN = 79

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    MAPVK_VK_TO_VSC = 0

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsSendInputBackend is only supported on Windows")
        enable_dpi_awareness()
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._us_hkl = ctypes.c_void_p(0x04090409)

        self._user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        self._user32.SendInput.restype = ctypes.c_uint
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = ctypes.c_short
        self._user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self._user32.MapVirtualKeyW.restype = ctypes.c_uint
        self._user32.MapVirtualKeyExW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
        self._user32.MapVirtualKeyExW.restype = ctypes.c_uint

        self._user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        self._user32.OpenClipboard.restype = ctypes.c_bool
        self._user32.CloseClipboard.argtypes = []
        self._user32.CloseClipboard.restype = ctypes.c_bool
        self._user32.EmptyClipboard.argtypes = []
        self._user32.EmptyClipboard.restype = ctypes.c_bool
        self._user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        self._user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
        self._user32.GetClipboardData.argtypes = [ctypes.c_uint]
        self._user32.GetClipboardData.restype = ctypes.c_void_p
        self._user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self._user32.SetClipboardData.restype = ctypes.c_void_p
        self._user32.GetClipboardSequenceNumber.argtypes = []
        self._user32.GetClipboardSequenceNumber.restype = ctypes.c_uint32

        self._kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        self._kernel32.GlobalAlloc.restype = ctypes.c_void_p
        self._kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalLock.restype = ctypes.c_void_p
        self._kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalUnlock.restype = ctypes.c_bool
        self._kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        self._kernel32.GlobalFree.restype = ctypes.c_void_p

        self._input_size = ctypes.sizeof(_INPUT)
        self._move_lock = threading.Lock()
        self._clipboard_lock = threading.Lock()
        self._move_arr = (_INPUT * 1)(
            _INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dwFlags=self.MOUSEEVENTF_MOVE))
        )

    def _send_inputs(self, items: List[_INPUT]) -> int:
        if not items:
            return 0
        arr = (_INPUT * len(items))(*items)
        return int(self._user32.SendInput(len(items), arr, self._input_size))

    def _vk_to_scan(self, vk: int) -> int:
        try:
            scan = int(self._user32.MapVirtualKeyW(int(vk), self.MAPVK_VK_TO_VSC))
            if scan:
                return scan & 0xFFFF
            return int(self._user32.MapVirtualKeyExW(int(vk), self.MAPVK_VK_TO_VSC, self._us_hkl)) & 0xFFFF
        except Exception:
            return 0

    def _release_modifiers(self, keep_vks: Iterable[int] = ()) -> None:
        """Release any currently-held modifier keys outside keep_vks so stray keys never alter input."""
        keep = set(keep_vks)
        protected: set[int] = set(keep)
        for fam in _MODIFIER_FAMILIES:
            if keep & fam:
                protected.update(fam)
        releases: List[_INPUT] = []
        for vk in (0xA0, 0xA1, 0x10, 0xA2, 0xA3, 0x11, 0xA4, 0xA5, 0x12, 0x5B, 0x5C):
            if vk in protected:
                continue
            try:
                if self._user32.GetAsyncKeyState(vk) & 0x8000:
                    ext = self.KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
                    releases.append(
                        _INPUT(
                            type=self.INPUT_KEYBOARD,
                            ki=_KEYBDINPUT(
                                wVk=vk,
                                wScan=self._vk_to_scan(vk),
                                dwFlags=ext | self.KEYEVENTF_KEYUP,
                            ),
                        )
                    )
            except Exception:
                continue
        if releases:
            self._send_inputs(releases)
            time.sleep(0.015)

    def get_cursor_pos(self) -> Tuple[int, int]:
        pt = _POINT()
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return 0, 0

    def get_virtual_screen_rect(self) -> Tuple[int, int, int, int]:
        vx = int(self._user32.GetSystemMetrics(self.SM_XVIRTUALSCREEN))
        vy = int(self._user32.GetSystemMetrics(self.SM_YVIRTUALSCREEN))
        vw = int(self._user32.GetSystemMetrics(self.SM_CXVIRTUALSCREEN)) or 1920
        vh = int(self._user32.GetSystemMetrics(self.SM_CYVIRTUALSCREEN)) or 1080
        return vx, vy, vw, vh

    def move_relative(self, dx: int, dy: int) -> None:
        ix = int(dx)
        iy = int(dy)
        if ix == 0 and iy == 0:
            return
        with self._move_lock:
            mi = self._move_arr[0].mi
            mi.dx = ix
            mi.dy = iy
            mi.dwFlags = self.MOUSEEVENTF_MOVE
            self._user32.SendInput(1, self._move_arr, self._input_size)

    def move_absolute(self, x: int, y: int) -> None:
        vx, vy, vw, vh = self.get_virtual_screen_rect()
        nx, ny = compute_absolute_coords(x, y, vx, vy, vw, vh)
        flags = self.MOUSEEVENTF_MOVE | self.MOUSEEVENTF_ABSOLUTE | self.MOUSEEVENTF_VIRTUALDESK
        inp = _INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dx=nx, dy=ny, dwFlags=flags))
        self._send_inputs([inp])
        # Also call SetCursorPos to ensure exact pixel placement on fractional DPI scaling.
        self._user32.SetCursorPos(int(x), int(y))

    def click(self, button: str = "left", double: bool = False) -> None:
        btn = str(button or "left").lower()
        if btn == "right":
            down_f, up_f = self.MOUSEEVENTF_RIGHTDOWN, self.MOUSEEVENTF_RIGHTUP
        elif btn == "middle":
            down_f, up_f = self.MOUSEEVENTF_MIDDLEDOWN, self.MOUSEEVENTF_MIDDLEUP
        else:
            down_f, up_f = self.MOUSEEVENTF_LEFTDOWN, self.MOUSEEVENTF_LEFTUP

        count = 2 if double else 1
        for i in range(count):
            self._send_inputs([
                _INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dwFlags=down_f)),
                _INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dwFlags=up_f)),
            ])
            if i == 0 and count == 2:
                time.sleep(0.04)

    def scroll(self, dx: int = 0, dy: int = 0) -> None:
        events: List[_INPUT] = []
        # Android sends positive dy for "scroll down"; Win32 WHEEL_DELTA negative scrolls down.
        if dy != 0:
            delta_y = max(-1200, min(1200, int(round(-dy))))
            if delta_y == 0:
                delta_y = -120 if dy > 0 else 120
            events.append(
                _INPUT(
                    type=self.INPUT_MOUSE,
                    mi=_MOUSEINPUT(mouseData=ctypes.c_uint32(delta_y).value, dwFlags=self.MOUSEEVENTF_WHEEL,
                                   dwExtraInfo=PHONE_SCROLL_EXTRA_INFO),
                )
            )
        if dx != 0:
            delta_x = max(-1200, min(1200, int(round(dx))))
            if delta_x == 0:
                delta_x = 120 if dx > 0 else -120
            events.append(
                _INPUT(
                    type=self.INPUT_MOUSE,
                    mi=_MOUSEINPUT(mouseData=ctypes.c_uint32(delta_x).value, dwFlags=self.MOUSEEVENTF_HWHEEL,
                                   dwExtraInfo=PHONE_SCROLL_EXTRA_INFO),
                )
            )
        self._send_inputs(events)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left", duration_s: float = 0.14) -> None:
        btn = str(button or "left").lower()
        down_f, up_f = (
            (self.MOUSEEVENTF_RIGHTDOWN, self.MOUSEEVENTF_RIGHTUP)
            if btn == "right"
            else (self.MOUSEEVENTF_LEFTDOWN, self.MOUSEEVENTF_LEFTUP)
        )
        sx, sy, ex, ey = int(x1), int(y1), int(x2), int(y2)
        self.move_absolute(sx, sy)
        time.sleep(0.03)
        self._send_inputs([_INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dwFlags=down_f))])
        try:
            steps = 10
            step_sleep = max(0.004, float(duration_s) / steps)
            for i in range(1, steps + 1):
                t = i / steps
                self.move_absolute(int(round(sx + (ex - sx) * t)), int(round(sy + (ey - sy) * t)))
                time.sleep(step_sleep)
            time.sleep(0.03)
        finally:
            self._send_inputs([_INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(dwFlags=up_f))])

    def hotkey(self, keys: Sequence[str]) -> None:
        vks = [VK_MAP[k] for k in keys if k in VK_MAP]
        if not vks:
            return
        mods = [vk for vk in vks if vk in MODIFIER_VKS]
        mains = [vk for vk in vks if vk not in MODIFIER_VKS]
        self._release_modifiers(keep_vks=mods)

        def _make_key(vk: int, key_up: bool = False) -> _INPUT:
            ext = self.KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
            flags = ext | (self.KEYEVENTF_KEYUP if key_up else 0)
            return _INPUT(
                type=self.INPUT_KEYBOARD,
                ki=_KEYBDINPUT(wVk=vk, wScan=self._vk_to_scan(vk), dwFlags=flags),
            )

        try:
            if mods:
                self._send_inputs([_make_key(vk, False) for vk in mods])
                if mains:
                    time.sleep(0.02)
            if mains:
                self._send_inputs([_make_key(vk, False) for vk in mains])
                time.sleep(0.04)
                self._send_inputs([_make_key(vk, True) for vk in reversed(mains)])
                if mods:
                    time.sleep(0.02)
            elif mods:
                time.sleep(0.03)
        finally:
            if mods:
                self._send_inputs([_make_key(vk, True) for vk in reversed(mods)])

    def delete_backwards(self, count: int) -> None:
        count = max(0, min(500, int(count)))
        if not count:
            return
        self._release_modifiers()
        scan = self._vk_to_scan(0x08)
        events: List[_INPUT] = []
        for _ in range(count):
            events.extend([
                _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x08, wScan=scan)),
                _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x08, wScan=scan, dwFlags=self.KEYEVENTF_KEYUP)),
            ])
        self._send_inputs(events)

    def type_text(self, text: str) -> None:
        if not text:
            return
        normalized = str(text).replace("\r\n", "\n").replace("\r", "\n")
        self._release_modifiers()
        # Pace Unicode events gently so Chrome/Electron/WhatsApp/Office never drop or reorder chars,
        # without ever touching the user's clipboard.
        char_delay = 0.005 if len(normalized) <= 120 else 0.0015
        for ch in normalized:
            if ch == "\n":
                scan = self._vk_to_scan(0x0D)
                self._send_inputs([
                    _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x0D, wScan=scan)),
                    _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x0D, wScan=scan, dwFlags=self.KEYEVENTF_KEYUP)),
                ])
                time.sleep(0.015)
            elif ch == "\t":
                scan = self._vk_to_scan(0x09)
                self._send_inputs([
                    _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x09, wScan=scan)),
                    _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0x09, wScan=scan, dwFlags=self.KEYEVENTF_KEYUP)),
                ])
                time.sleep(0.015)
            else:
                cp = ord(ch)
                if cp <= 0xFFFF:
                    self._send_inputs([
                        _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0, wScan=cp, dwFlags=self.KEYEVENTF_UNICODE)),
                        _INPUT(
                            type=self.INPUT_KEYBOARD,
                            ki=_KEYBDINPUT(wVk=0, wScan=cp, dwFlags=self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP),
                        ),
                    ])
                else:
                    raw = ch.encode("utf-16-le")
                    hi = int.from_bytes(raw[0:2], "little")
                    lo = int.from_bytes(raw[2:4], "little")
                    self._send_inputs([
                        _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0, wScan=hi, dwFlags=self.KEYEVENTF_UNICODE)),
                        _INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=0, wScan=lo, dwFlags=self.KEYEVENTF_UNICODE)),
                        _INPUT(
                            type=self.INPUT_KEYBOARD,
                            ki=_KEYBDINPUT(wVk=0, wScan=lo, dwFlags=self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP),
                        ),
                        _INPUT(
                            type=self.INPUT_KEYBOARD,
                            ki=_KEYBDINPUT(wVk=0, wScan=hi, dwFlags=self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP),
                        ),
                    ])
                if char_delay > 0:
                    time.sleep(char_delay)

    def _open_clipboard(self, retries: int = 12, delay_s: float = 0.015) -> bool:
        for attempt in range(max(1, retries)):
            if self._user32.OpenClipboard(None):
                return True
            if attempt + 1 < retries:
                time.sleep(delay_s)
        return False

    def get_clipboard_sequence(self) -> Optional[int]:
        try:
            return int(self._user32.GetClipboardSequenceNumber())
        except Exception:
            return None

    def get_clipboard(self) -> str:
        with self._clipboard_lock:
            try:
                if self._open_clipboard():
                    try:
                        if not self._user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                            return ""
                        handle = self._user32.GetClipboardData(self.CF_UNICODETEXT)
                        if not handle:
                            return ""
                        ptr = self._kernel32.GlobalLock(handle)
                        if not ptr:
                            return ""
                        try:
                            return str(ctypes.wstring_at(ptr))
                        finally:
                            self._kernel32.GlobalUnlock(handle)
                    finally:
                        self._user32.CloseClipboard()
            except Exception:
                pass
            try:
                import pyperclip  # type: ignore

                val = pyperclip.paste()
                return "" if val is None else str(val)
            except Exception:
                return ""

    def set_clipboard(self, text: str) -> None:
        content = str(text)
        with self._clipboard_lock:
            try:
                raw = content.encode("utf-16-le") + b"\x00\x00"
                hmem = self._kernel32.GlobalAlloc(self.GMEM_MOVEABLE, len(raw))
                if hmem:
                    ptr = self._kernel32.GlobalLock(hmem)
                    if not ptr:
                        self._kernel32.GlobalFree(hmem)
                    else:
                        try:
                            ctypes.memmove(ptr, raw, len(raw))
                        finally:
                            self._kernel32.GlobalUnlock(hmem)
                        if self._open_clipboard():
                            transferred = False
                            try:
                                self._user32.EmptyClipboard()
                                if self._user32.SetClipboardData(self.CF_UNICODETEXT, hmem):
                                    transferred = True
                            finally:
                                self._user32.CloseClipboard()
                            if transferred:
                                return
                        self._kernel32.GlobalFree(hmem)
            except Exception:
                pass
            try:
                import pyperclip  # type: ignore

                pyperclip.copy(content)
            except Exception:
                pass

    def is_escape_pressed(self) -> bool:
        try:
            return bool(self._user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
        except Exception:
            return False


def create_default_backend() -> InputBackend:
    if sys.platform == "win32":
        return WindowsSendInputBackend()
    return NullInputBackend()


@dataclass
class MacroRunStatus:
    macro_id: str
    name: str
    status: str  # running | completed | stopped | error
    step_index: int
    total_steps: int
    next_delay_ms: int = 0
    message: str = ""

    def to_wire_dict(self) -> Dict[str, object]:
        return {
            "type": "MACRO_STATUS",
            "macroId": self.macro_id,
            "name": self.name,
            "status": self.status,
            "stepIndex": self.step_index,
            "totalSteps": self.total_steps,
            "nextDelayMs": max(0, int(self.next_delay_ms)),
            "message": self.message,
        }


class ScreenAutomator:
    """High-level input & macro executor with interruptible delays and Esc/remote abort."""

    def __init__(
        self,
        backend: Optional[InputBackend] = None,
        country_code: str = "249",
        normalize_phone: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        poll_interval_ms: int = 25,
        tick_interval_ms: int = 1000,
        screen_scanner: Optional[Callable[[str, Tuple[int, int]], Sequence[Any]]] = None,
    ) -> None:
        self.backend = backend if backend is not None else create_default_backend()
        self.country_code = country_code
        self.normalize_phone = normalize_phone
        self._sleep_fn = sleep_fn
        self._monotonic_fn = monotonic_fn
        self._poll_interval_ms = poll_interval_ms
        self._tick_interval_ms = tick_interval_ms
        self._screen_scanner = screen_scanner

        self._lock = threading.Lock()
        self._mouse_lock = threading.Lock()
        self._mouse_rem_x = 0.0
        self._mouse_rem_y = 0.0
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def get_cursor_pos(self) -> Tuple[int, int]:
        return self.backend.get_cursor_pos()

    def get_screen_size(self) -> Tuple[int, int]:
        _, _, w, h = self.backend.get_virtual_screen_rect()
        return w, h

    def move_mouse(self, dx: float, dy: float, sensitivity: float = 1.0) -> None:
        factor = max(0.1, float(sensitivity))
        with self._mouse_lock:
            fx = self._mouse_rem_x + float(dx) * factor
            fy = self._mouse_rem_y + float(dy) * factor
            mx = int(round(fx))
            my = int(round(fy))
            self._mouse_rem_x = fx - mx
            self._mouse_rem_y = fy - my
        if mx != 0 or my != 0:
            self.backend.move_relative(mx, my)

    def click(self, button: str = "left", double: bool = False, x: Optional[int] = None, y: Optional[int] = None) -> None:
        if x is not None and y is not None:
            self.backend.move_absolute(int(x), int(y))
        self.backend.click(button=button, double=double)

    def scroll(self, dx: int = 0, dy: int = 0, x: Optional[int] = None, y: Optional[int] = None) -> None:
        if x is not None and y is not None:
            self.backend.move_absolute(int(x), int(y))
        self.backend.scroll(dx=int(dx), dy=int(dy))

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left") -> None:
        self.backend.drag(int(x1), int(y1), int(x2), int(y2), button=button)

    def copy_selection(
        self,
        country_code: Optional[str] = None,
        normalize_phone: Optional[bool] = None,
        wait_timeout_s: float = 0.60,
        auto_detect: bool = False,
    ) -> Dict[str, object]:
        cc = self.country_code if country_code is None else country_code
        do_norm = self.normalize_phone if normalize_phone is None else normalize_phone
        can_scan = bool(auto_detect and self._screen_scanner is not None)

        prev_seq = self.backend.get_clipboard_sequence()
        previous = self.backend.get_clipboard() if prev_seq is None else ""
        changed = False
        copied = ""

        # On OS backends exposing a clipboard sequence counter, poll it without locking the
        # clipboard during the target app's copy. When auto_detect is enabled, run a single
        # brisk Ctrl+C probe so an empty selection falls through immediately to screen scan.
        attempts = 1 if (prev_seq is None or can_scan) else 2
        effective_wait = min(wait_timeout_s, 0.38) if can_scan else wait_timeout_s
        for attempt in range(attempts):
            self.backend.hotkey(["ctrl", "c"])
            attempt_wait = max(0.0, effective_wait) if attempt == 0 else min(0.35, max(0.0, effective_wait))
            deadline = self._monotonic_fn() + attempt_wait
            while self._monotonic_fn() < deadline:
                cur_seq = self.backend.get_clipboard_sequence()
                if prev_seq is not None and cur_seq is not None:
                    if cur_seq != prev_seq:
                        self._sleep_fn(0.03)
                        copied = self.backend.get_clipboard()
                        changed = True
                        break
                else:
                    current = self.backend.get_clipboard()
                    if current != previous and current != "":
                        copied = current
                        changed = True
                        break
                self._sleep_fn(0.025)
            if changed:
                break
            if prev_seq is None:
                current = self.backend.get_clipboard()
                if current != previous and current != "":
                    copied = current
                    changed = True
                    break
            else:
                cur_seq = self.backend.get_clipboard_sequence()
                if cur_seq is not None and cur_seq != prev_seq:
                    self._sleep_fn(0.03)
                    copied = self.backend.get_clipboard()
                    changed = True
                    break
                if attempt + 1 < attempts:
                    self._sleep_fn(0.05)

        if not changed or not copied.strip():
            if can_scan and self._screen_scanner is not None:
                raw_candidates = list(self._screen_scanner(cc, self.get_cursor_pos()) or [])
                if raw_candidates:
                    best = raw_candidates[0]
                    best_phone = str(best.phone if hasattr(best, "phone") else best.get("phone", "")).strip()
                    best_raw = str(best.raw if hasattr(best, "raw") else best.get("raw", best_phone)).strip()
                    best_bbox = best.bbox if hasattr(best, "bbox") else best.get("bbox")
                    if best_phone:
                        self.backend.set_clipboard(best_phone)
                        serialized = [
                            c.to_dict() if hasattr(c, "to_dict") else dict(c)
                            for c in raw_candidates[:4]
                        ]
                        return {
                            "ok": True,
                            "text": best_phone,
                            "phone": best_phone,
                            "raw": best_raw,
                            "normalized": True,
                            "unchanged": False,
                            "source": "screen",
                            "bbox": [int(v) for v in best_bbox] if best_bbox is not None else None,
                            "candidates": serialized,
                        }
                return {
                    "ok": False,
                    "text": "",
                    "phone": "",
                    "raw": "",
                    "normalized": False,
                    "unchanged": True,
                    "source": "screen",
                    "error_code": "NO_PHONE_ON_SCREEN",
                }
            if not changed and prev_seq is None and previous.strip():
                copied = previous
            else:
                return {"ok": False, "text": "", "phone": "", "raw": "", "normalized": False, "unchanged": not changed}

        if not copied.strip():
            return {"ok": False, "text": "", "phone": "", "raw": "", "normalized": False, "unchanged": False}

        if do_norm:
            out_text, was_norm = normalize_clipboard_text(copied, country_code=cc)
            if not was_norm and auto_detect and "\n" not in copied and len(copied.strip()) <= 160:
                extracted = extract_screen_phone_candidates(copied, country_code=cc, source="selection")
                unique_phones = list(dict.fromkeys(c.phone for c in extracted if c.phone))
                if len(unique_phones) == 1:
                    out_text = unique_phones[0]
                    was_norm = True
            if was_norm and out_text != copied:
                self.backend.set_clipboard(out_text)
        else:
            out_text, was_norm = copied.strip(), False

        phone = out_text if was_norm else extract_first_phone(out_text, country_code=cc)
        return {
            "ok": True,
            "text": out_text,
            "phone": phone,
            "raw": copied,
            "normalized": was_norm,
            "unchanged": False,
            "source": "selection",
            "bbox": None,
            "candidates": [],
        }

    def paste_text(
        self,
        text: Optional[str] = None,
        preserve_clipboard: bool = True,
        normalize_phone_clipboard: bool = False,
    ) -> None:
        if text is not None and str(text) != "":
            target = str(text)
            previous = self.backend.get_clipboard() if preserve_clipboard else ""
            if previous != target:
                self.backend.set_clipboard(target)
                self._sleep_fn(0.03)
            self.backend.hotkey(["ctrl", "v"])
            if preserve_clipboard and previous != "" and previous != target:
                # Allow the target app (Chrome/Electron/Office) time to read Ctrl+V before restoring.
                self._sleep_fn(0.15)
                self.backend.set_clipboard(previous)
        else:
            if normalize_phone_clipboard:
                current = self.backend.get_clipboard()
                norm, was_norm = normalize_clipboard_text(current, country_code=self.country_code)
                if was_norm and norm and norm != current:
                    self.backend.set_clipboard(norm)
                    self._sleep_fn(0.03)
            self.backend.hotkey(["ctrl", "v"])

    def type_text(self, text: str) -> None:
        if text:
            self.backend.type_text(str(text))

    def live_text_edit(self, backspaces: int, text: str) -> None:
        """Apply a single ordered live-keyboard edit without touching the clipboard."""
        self.backend.delete_backwards(max(0, min(500, int(backspaces))))
        if text:
            self.backend.type_text(str(text)[:500])

    def hotkey(self, keys: str | Sequence[str]) -> List[str]:
        parsed = parse_hotkey(keys)
        if parsed:
            self.backend.hotkey(parsed)
        return parsed

    def prepare_macro(self, macro: CustomMacro) -> bool:
        """Navigate the focused page before the macro; defaults to no action."""
        direction = getattr(macro, "start_scroll", "none")
        if direction == "top":
            self.hotkey(["ctrl", "home"])
            return True
        if direction == "bottom":
            self.hotkey(["ctrl", "end"])
            return True
        return False

    def execute_step(self, step: MacroStep) -> None:
        action = step.type.upper()
        has_coords = (step.x != 0 or step.y != 0)

        if action in ("CLICK", "LEFT_CLICK"):
            self.click("left", double=False, x=step.x if has_coords else None, y=step.y if has_coords else None)
        elif action == "DOUBLE_CLICK":
            self.click("left", double=True, x=step.x if has_coords else None, y=step.y if has_coords else None)
        elif action == "RIGHT_CLICK":
            self.click("right", double=False, x=step.x if has_coords else None, y=step.y if has_coords else None)
        elif action == "DRAG":
            if has_coords or step.end_x != 0 or step.end_y != 0:
                self.drag(step.x, step.y, step.end_x, step.end_y, button="left")
        elif action == "WAIT":
            return
        elif action in ("COPY_SELECTION", "COPY_PHONE"):
            if has_coords:
                self.click("left", double=False, x=step.x, y=step.y)
                self._sleep_fn(0.05)
            self.copy_selection()
        elif action in ("PASTE_CLIPBOARD", "PASTE_LAST_COPIED"):
            if has_coords:
                self.click("left", double=False, x=step.x, y=step.y)
                self._sleep_fn(0.05)
            self.paste_text(None)
        elif action == "PASTE_TEXT":
            if has_coords:
                self.click("left", double=False, x=step.x, y=step.y)
                self._sleep_fn(0.05)
            self.paste_text(step.text if step.text else None)
        elif action == "TYPE_TEXT":
            if has_coords:
                self.click("left", double=False, x=step.x, y=step.y)
                self._sleep_fn(0.08)
            self.type_text(step.text)
        elif action == "HOTKEY":
            if has_coords:
                self.click("left", double=False, x=step.x, y=step.y)
                self._sleep_fn(0.04)
            spec: str | Sequence[str] = step.keys if step.keys else step.text
            self.hotkey(spec)
        elif action == "SCROLL":
            self.scroll(
                dx=step.scroll_dx,
                dy=step.scroll_dy,
                x=step.x if has_coords else None,
                y=step.y if has_coords else None,
            )

    def stop_macro(self) -> None:
        self._stop_event.set()
        worker = None
        with self._lock:
            worker = self._worker
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.5)

    def run_macro(
        self,
        macro: CustomMacro,
        on_status: Optional[Callable[[MacroRunStatus], None]] = None,
        blocking: bool = False,
    ) -> Optional[MacroRunStatus]:
        self.stop_macro()
        with self._lock:
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._running = True

        if blocking:
            return self._execute_macro_loop(macro, stop_event, on_status)

        worker = threading.Thread(
            target=self._execute_macro_loop,
            args=(macro, stop_event, on_status),
            name=f"zoltool-macro-{macro.id[:8]}",
            daemon=True,
        )
        with self._lock:
            self._worker = worker
        worker.start()
        return None

    def _emit(
        self,
        callback: Optional[Callable[[MacroRunStatus], None]],
        status: MacroRunStatus,
    ) -> MacroRunStatus:
        if callback is not None:
            try:
                callback(status)
            except Exception:
                pass
        return status

    def _execute_macro_loop(
        self,
        macro: CustomMacro,
        stop_event: threading.Event,
        on_status: Optional[Callable[[MacroRunStatus], None]],
    ) -> MacroRunStatus:
        total = len(macro.steps)
        try:
            if stop_event.is_set() or self.backend.is_escape_pressed():
                return self._emit(on_status, MacroRunStatus(macro.id, macro.name, "stopped", 0, total, 0, "Stopped"))
            if self.prepare_macro(macro):
                if not sleep_interruptible(200, stop_event=stop_event,
                        is_aborted=self.backend.is_escape_pressed, sleep_fn=self._sleep_fn,
                        monotonic_fn=self._monotonic_fn):
                    return self._emit(on_status, MacroRunStatus(macro.id, macro.name, "stopped", 0, total, 0, "Stopped"))
            for idx, step in enumerate(macro.steps, start=1):
                if stop_event.is_set() or self.backend.is_escape_pressed():
                    return self._emit(
                        on_status,
                        MacroRunStatus(macro.id, macro.name, "stopped", idx, total, 0, "Stopped"),
                    )

                delay_ms = max(0, int(step.delay_ms))
                if delay_ms > 0:
                    def _on_tick(rem_ms: int, _idx: int = idx) -> None:
                        self._emit(
                            on_status,
                            MacroRunStatus(macro.id, macro.name, "running", _idx, total, rem_ms, "Waiting"),
                        )

                    completed = sleep_interruptible(
                        delay_ms,
                        stop_event=stop_event,
                        on_tick=_on_tick,
                        poll_interval_ms=self._poll_interval_ms,
                        tick_interval_ms=self._tick_interval_ms,
                        is_aborted=self.backend.is_escape_pressed,
                        sleep_fn=self._sleep_fn,
                        monotonic_fn=self._monotonic_fn,
                    )
                    if not completed:
                        return self._emit(
                            on_status,
                            MacroRunStatus(macro.id, macro.name, "stopped", idx, total, 0, "Stopped"),
                        )

                self._emit(
                    on_status,
                    MacroRunStatus(macro.id, macro.name, "running", idx, total, 0, step.type),
                )
                self.execute_step(step)

            return self._emit(
                on_status,
                MacroRunStatus(macro.id, macro.name, "completed", total, total, 0, "Completed"),
            )
        except Exception as exc:
            return self._emit(
                on_status,
                MacroRunStatus(macro.id, macro.name, "error", 0, total, 0, str(exc)),
            )
        finally:
            with self._lock:
                if self._stop_event is stop_event:
                    self._running = False
                    self._worker = None
