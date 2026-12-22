"""Interactive Manual Point Picker (crosshair overlay) and Live Click & Timing Recorder.

Core recording state machines (ManualPickSession, LiveRecordingSession) have zero GUI
dependencies so they run cleanly in headless unit tests. PySide6 overlay widgets are
imported lazily via build_qt_recorder_classes().
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from i18n import combine_delay_ms, tr
from macro_storage import MacroStep
from input_tags import PHONE_SCROLL_EXTRA_INFO


class MacroHudController:
    """Lazily manages the optional on-screen MacroRunHud widget.

    Defaults to disabled (silent execution) so no overlay widget is created or shown
    while macros run unless the user explicitly enables `show_macro_hud`.
    """

    def __init__(self, factory: Callable[[], Any], enabled: bool = False) -> None:
        self._factory = factory
        self._enabled = bool(enabled)
        self._widget: Optional[Any] = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def widget(self) -> Optional[Any]:
        return self._widget

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.hide()

    def show_status(self, message: str, hint: str) -> bool:
        """Display status if enabled, instantiating the HUD lazily. Returns True if shown."""
        if not self._enabled:
            return False
        if self._widget is None:
            self._widget = self._factory()
        self._widget.show_status(message, hint)
        return True

    def hide(self) -> None:
        if self._widget is not None:
            self._widget.hide()


@dataclass
class PickedPoint:
    x: int
    y: int
    click_type: str = "CLICK"  # CLICK | DOUBLE_CLICK | RIGHT_CLICK
    delay_ms: int = 0
    display_x: int = 0
    display_y: int = 0
    step_id: str = field(default_factory=lambda: str(uuid.uuid4()))


class ManualPickSession:
    """Stores ordered screen points placed in the Manual Point-by-Point Picker."""

    def __init__(self, default_next_delay_ms: int = 1000) -> None:
        self.default_next_delay_ms = max(0, int(default_next_delay_ms))
        self.points: List[PickedPoint] = []

    def add_point(
        self,
        x: int,
        y: int,
        click_type: str = "CLICK",
        delay_ms: Optional[int] = None,
        display_x: int = 0,
        display_y: int = 0,
    ) -> PickedPoint:
        if delay_ms is None:
            computed_delay = 0 if not self.points else self.default_next_delay_ms
        else:
            computed_delay = max(0, int(delay_ms))
        point = PickedPoint(
            x=int(x),
            y=int(y),
            click_type=click_type if click_type in ("CLICK", "DOUBLE_CLICK", "RIGHT_CLICK") else "CLICK",
            delay_ms=computed_delay,
            display_x=int(display_x),
            display_y=int(display_y),
        )
        self.points.append(point)
        return point

    def set_delay(self, index: int, minutes: int | float = 0, seconds: int | float = 0.0) -> None:
        if 0 <= index < len(self.points):
            self.points[index].delay_ms = combine_delay_ms(minutes, seconds)

    def undo(self) -> Optional[PickedPoint]:
        if not self.points:
            return None
        return self.points.pop()

    def clear(self) -> None:
        self.points.clear()

    def to_macro_steps(self) -> List[MacroStep]:
        return [
            MacroStep(
                id=pt.step_id,
                type=pt.click_type,
                x=pt.x,
                y=pt.y,
                delay_ms=max(0, int(pt.delay_ms)),
            )
            for pt in self.points
        ]


_MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")
_MODIFIER_NAMES = {
    "ctrl", "control", "lctrl", "rctrl",
    "alt", "menu", "lalt", "ralt", "alt_gr",
    "shift", "lshift", "rshift",
    "win", "lwin", "rwin", "cmd", "super", "meta",
    "capslock", "numlock", "scrolllock",
}
_MODIFIER_CANON: Dict[str, str] = {
    "ctrl": "ctrl", "control": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl",
    "alt": "alt", "menu": "alt", "lalt": "alt", "ralt": "alt", "alt_gr": "alt",
    "shift": "shift", "lshift": "shift", "rshift": "shift",
    "win": "win", "lwin": "win", "rwin": "win", "cmd": "win", "super": "win", "meta": "win",
}

_SHIFT_VKS = {0x10, 0xA0, 0xA1}
_CTRL_VKS = {0x11, 0xA2, 0xA3}
_ALT_VKS = {0x12, 0xA4, 0xA5}
_WIN_VKS = {0x5B, 0x5C}
_ALL_MOD_VKS = _SHIFT_VKS | _CTRL_VKS | _ALT_VKS | _WIN_VKS
_LOCK_VKS = {0x14, 0x90, 0x91}

_VK_TO_NAME: Dict[int, str] = {
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x13: "pause",
    0x1B: "esc",
    0x20: "space",
    0x21: "pageup",
    0x22: "pagedown",
    0x23: "end",
    0x24: "home",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x2C: "printscreen",
    0x2D: "insert",
    0x2E: "delete",
    0x5D: "apps",
    **{0x6F + i: f"f{i}" for i in range(1, 25)},
    **{c: chr(c) for c in range(ord("0"), ord("9") + 1)},
    **{c: chr(c).lower() for c in range(ord("A"), ord("Z") + 1)},
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}

# Non-printable navigation/function keys that always record as HOTKEY steps even without modifiers.
_ALWAYS_HOTKEY_VKS = {
    0x09, 0x0D, 0x13, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5D,
    *{0x6F + i for i in range(1, 25)},
}

_NUMPAD_NAV_VKS: Dict[int, str] = {
    0x60: "insert",
    0x61: "end",
    0x62: "down",
    0x63: "pagedown",
    0x64: "left",
    0x66: "right",
    0x67: "home",
    0x68: "up",
    0x69: "pageup",
    0x6E: "delete",
}


def _is_recordable_char(ch: str) -> bool:
    if not ch or len(ch) != 1:
        return False
    code = ord(ch)
    if code < 0x20 or 0x7F <= code <= 0x9F or 0xD800 <= code <= 0xDFFF:
        return False
    if ch == " " or ch.isprintable():
        return True
    # Preserve Arabic/Unicode combining marks (tashkeel/shadda) and joiners.
    if unicodedata.category(ch) in ("Mn", "Mc", "Me") or ch in ("\u200c", "\u200d"):
        return True
    return False


def _filter_recordable_text(text: str) -> str:
    return "".join(ch for ch in str(text or "") if _is_recordable_char(ch))


class LiveRecordingSession:
    """Captures live mouse clicks, drags, exact Unicode typing, shortcuts, and timing."""

    def __init__(
        self,
        double_click_ms: int = 450,
        double_click_px: int = 6,
        monotonic_fn: Callable[[], float] = time.monotonic,
        ignore_point_fn: Optional[Callable[[int, int], bool]] = None,
        text_merge_ms: int = 4000,
        drag_threshold_px: int = 12,
    ) -> None:
        self.double_click_ms = max(0, int(double_click_ms))
        self.double_click_px = max(0, int(double_click_px))
        self.text_merge_ms = max(0, int(text_merge_ms))
        self.drag_threshold_px = max(4, int(drag_threshold_px))
        self._monotonic = monotonic_fn
        self._ignore_point_fn = ignore_point_fn
        self._lock = threading.Lock()

        self.active = False
        self.started_at: float = 0.0
        self._last_click_at: Optional[float] = None
        self._last_event_at: Optional[float] = None
        self._mouse_down_pos: Optional[Tuple[int, int]] = None
        self._steps: List[MacroStep] = []

    @property
    def steps(self) -> List[MacroStep]:
        with self._lock:
            return list(self._steps)

    @property
    def step_count(self) -> int:
        with self._lock:
            return len(self._steps)

    def start(self) -> None:
        with self._lock:
            self._steps.clear()
            self.started_at = self._monotonic()
            self._last_click_at = None
            self._last_event_at = None
            self._mouse_down_pos = None
            self.active = True

    def _elapsed_ms_locked(self, now: float) -> int:
        if self._last_event_at is None:
            return 0
        return max(0, int(round((now - self._last_event_at) * 1000.0)))

    def _is_ignored_point(self, px: int, py: int) -> bool:
        if self._ignore_point_fn is None:
            return False
        try:
            return bool(self._ignore_point_fn(px, py))
        except Exception:
            return False

    def record_click(
        self,
        x: int,
        y: int,
        button: str = "left",
        timestamp: Optional[float] = None,
    ) -> Optional[MacroStep]:
        """Record a mouse button press. Collapses rapid left clicks into DOUBLE_CLICK."""
        px = int(round(x))
        py = int(round(y))
        if self._is_ignored_point(px, py):
            with self._lock:
                self._mouse_down_pos = None
            return None

        btn = str(button or "left").lower()
        if btn == "right":
            action = "RIGHT_CLICK"
        elif btn == "left":
            action = "CLICK"
        else:
            return None

        with self._lock:
            if not self.active:
                return None

            now = self._monotonic() if timestamp is None else float(timestamp)
            elapsed_ms = self._elapsed_ms_locked(now)
            click_elapsed_ms = (
                max(0, int(round((now - self._last_click_at) * 1000.0)))
                if self._last_click_at is not None
                else elapsed_ms
            )

            # Collapse two rapid consecutive left clicks at the same spot into DOUBLE_CLICK,
            # preserving the first click's delay before it occurred.
            if (
                action == "CLICK"
                and self._steps
                and self._steps[-1].type == "CLICK"
                and self._last_click_at is not None
                and click_elapsed_ms <= self.double_click_ms
                and math.hypot(px - self._steps[-1].x, py - self._steps[-1].y) <= self.double_click_px
            ):
                self._steps[-1].type = "DOUBLE_CLICK"
                self._last_click_at = now
                self._last_event_at = now
                self._mouse_down_pos = None
                return self._steps[-1]

            step = MacroStep(
                id=str(uuid.uuid4()),
                type=action,
                x=px,
                y=py,
                delay_ms=elapsed_ms,
            )
            self._steps.append(step)
            self._last_click_at = now
            self._last_event_at = now
            self._mouse_down_pos = (px, py) if action == "CLICK" else None
            return step

    def record_mouse_release(
        self,
        x: int,
        y: int,
        button: str = "left",
        timestamp: Optional[float] = None,
    ) -> Optional[MacroStep]:
        """Upgrade the previous left CLICK into DRAG if the pointer moved significantly while held."""
        if str(button or "left").lower() != "left":
            return None
        px = int(round(x))
        py = int(round(y))
        with self._lock:
            down = self._mouse_down_pos
            self._mouse_down_pos = None
            if not self.active or down is None or not self._steps:
                return None
            last = self._steps[-1]
            if last.type != "CLICK" or (last.x, last.y) != down:
                return None
            if math.hypot(px - down[0], py - down[1]) < self.drag_threshold_px:
                return None
            last.type = "DRAG"
            last.end_x = px
            last.end_y = py
            now = self._monotonic() if timestamp is None else float(timestamp)
            self._last_event_at = now
            return last

    def record_scroll(
        self, x: int, y: int, dx: int = 0, dy: int = 0,
        timestamp: Optional[float] = None,
        ignore_toolbar: bool = True,
    ) -> Optional[MacroStep]:
        """Capture raw wheel units using the same signs as ScreenAutomator.scroll.

        Keep each event, including its timing, so direction changes and intervening
        clicks/typing replay in order without rounding away high-resolution input.
        """
        px, py, sx, sy = int(x), int(y), int(dx), int(dy)
        if (sx == 0 and sy == 0) or (ignore_toolbar and self._is_ignored_point(px, py)):
            return None
        with self._lock:
            if not self.active:
                return None
            now = self._monotonic() if timestamp is None else float(timestamp)
            step = MacroStep(id=str(uuid.uuid4()), type="SCROLL", x=px, y=py,
                             scroll_dx=sx, scroll_dy=sy,
                             delay_ms=self._elapsed_ms_locked(now))
            self._steps.append(step)
            self._mouse_down_pos = None
            self._last_event_at = now
            return step

    def record_text(
        self,
        text: str,
        timestamp: Optional[float] = None,
    ) -> Optional[MacroStep]:
        """Record exact typed Unicode characters, merging rapid keystrokes into one TYPE_TEXT step."""
        filtered = _filter_recordable_text(text)
        if not filtered:
            return None
        with self._lock:
            if not self.active:
                return None
            self._mouse_down_pos = None
            now = self._monotonic() if timestamp is None else float(timestamp)
            elapsed_ms = self._elapsed_ms_locked(now)
            if (
                self._steps
                and self._steps[-1].type == "TYPE_TEXT"
                and self._steps[-1].x == 0
                and self._steps[-1].y == 0
                and elapsed_ms <= self.text_merge_ms
            ):
                self._steps[-1].text += filtered
                self._last_event_at = now
                return self._steps[-1]
            step = MacroStep(
                id=str(uuid.uuid4()),
                type="TYPE_TEXT",
                text=filtered,
                delay_ms=elapsed_ms,
            )
            self._steps.append(step)
            self._last_event_at = now
            return step

    def record_backspace(self, timestamp: Optional[float] = None) -> Optional[MacroStep]:
        """Erase the last typed character in an active TYPE_TEXT step, or record HOTKEY backspace."""
        with self._lock:
            if not self.active:
                return None
            self._mouse_down_pos = None
            now = self._monotonic() if timestamp is None else float(timestamp)
            elapsed_ms = self._elapsed_ms_locked(now)
            if (
                self._steps
                and self._steps[-1].type == "TYPE_TEXT"
                and self._steps[-1].x == 0
                and self._steps[-1].y == 0
                and elapsed_ms <= self.text_merge_ms
                and len(self._steps[-1].text) > 0
            ):
                self._steps[-1].text = self._steps[-1].text[:-1]
                self._last_event_at = now
                if not self._steps[-1].text:
                    self._steps.pop()
                    return None
                return self._steps[-1]
        return self.record_hotkey(["backspace"], timestamp=now)

    def record_hotkey(
        self,
        keys: Sequence[str],
        timestamp: Optional[float] = None,
    ) -> Optional[MacroStep]:
        """Record a keyboard shortcut or special key; maps Ctrl+C/Ctrl+V to semantic clipboard steps."""
        mods_set: Set[str] = set()
        mains: List[str] = []
        for raw in keys:
            k = str(raw or "").strip().lower()
            if not k:
                continue
            if k in _MODIFIER_CANON:
                mods_set.add(_MODIFIER_CANON[k])
            elif k in _MODIFIER_NAMES:
                continue
            elif k not in mains:
                mains.append(k)

        if not mains:
            return None
        ordered = [m for m in _MODIFIER_ORDER if m in mods_set] + mains
        if ordered in (["esc"], ["escape"], ["f9"], ["win", "space"]):
            return None

        with self._lock:
            if not self.active:
                return None
            self._mouse_down_pos = None
            now = self._monotonic() if timestamp is None else float(timestamp)
            elapsed_ms = self._elapsed_ms_locked(now)

            if ordered == ["ctrl", "c"]:
                step = MacroStep(id=str(uuid.uuid4()), type="COPY_SELECTION", delay_ms=elapsed_ms)
            elif ordered == ["ctrl", "v"]:
                # Empty text tells ScreenAutomator to paste the latest item from the clipboard.
                step = MacroStep(id=str(uuid.uuid4()), type="PASTE_TEXT", text="", delay_ms=elapsed_ms)
            else:
                step = MacroStep(
                    id=str(uuid.uuid4()),
                    type="HOTKEY",
                    text="+".join(ordered),
                    keys=list(ordered),
                    delay_ms=elapsed_ms,
                )
            self._steps.append(step)
            self._last_event_at = now
            return step

    def stop(self) -> List[MacroStep]:
        with self._lock:
            self.active = False
            self._mouse_down_pos = None
            return list(self._steps)

    def cancel(self) -> None:
        with self._lock:
            self.active = False
            self._steps.clear()
            self._last_click_at = None
            self._last_event_at = None
            self._mouse_down_pos = None


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("hwndActive", ctypes.c_void_p),
        ("hwndFocus", ctypes.c_void_p),
        ("hwndCapture", ctypes.c_void_p),
        ("hwndMenuOwner", ctypes.c_void_p),
        ("hwndMoveSize", ctypes.c_void_p),
        ("hwndCaret", ctypes.c_void_p),
        ("rcCaret", _RECT),
    ]


class _Win32KeyTranslator:
    """Resolves Win32 virtual-key presses using the active focused window's keyboard layout (HKL).

    Handles Arabic/English layout switching, UWP apps (Windows 11 Notepad, WhatsApp Desktop)
    via GetGUIThreadInfo, Shift/CapsLock/NumLock/AltGr, multi-char ligatures (e.g. Arabic 'لا'),
    and VK_PACKET Unicode surrogate pairs without mutating Windows dead-key state.
    """

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.GetForegroundWindow.argtypes = []
        self._user32.GetForegroundWindow.restype = ctypes.c_void_p
        self._user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        self._user32.GetGUIThreadInfo.argtypes = [ctypes.c_uint32, ctypes.POINTER(_GUITHREADINFO)]
        self._user32.GetGUIThreadInfo.restype = ctypes.c_bool
        self._user32.GetKeyboardLayout.argtypes = [ctypes.c_uint32]
        self._user32.GetKeyboardLayout.restype = ctypes.c_void_p
        self._user32.GetKeyState.argtypes = [ctypes.c_int]
        self._user32.GetKeyState.restype = ctypes.c_short
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = ctypes.c_short
        self._user32.ToUnicodeEx.argtypes = [
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_wchar_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        self._user32.ToUnicodeEx.restype = ctypes.c_int
        self._pending_high_surrogate: Optional[int] = None

    def is_async_down(self, vk: int) -> bool:
        try:
            return bool(self._user32.GetAsyncKeyState(int(vk)) & 0x8000)
        except Exception:
            return False

    def is_toggled(self, vk: int) -> bool:
        try:
            return bool(self._user32.GetKeyState(int(vk)) & 0x0001)
        except Exception:
            return False

    def foreground_hkl(self) -> Any:
        try:
            gti = _GUITHREADINFO()
            gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
            hwnd = None
            if self._user32.GetGUIThreadInfo(0, ctypes.byref(gti)):
                hwnd = gti.hwndFocus or gti.hwndActive
            if not hwnd:
                hwnd = self._user32.GetForegroundWindow()
            tid = self._user32.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
            hkl = self._user32.GetKeyboardLayout(tid)
            if hkl:
                return hkl
            return self._user32.GetKeyboardLayout(0)
        except Exception:
            return None

    def decode_packet(self, scan_code: int) -> str:
        unit = int(scan_code) & 0xFFFF
        if 0xD800 <= unit <= 0xDBFF:
            self._pending_high_surrogate = unit
            return ""
        if 0xDC00 <= unit <= 0xDFFF and self._pending_high_surrogate is not None:
            hi = self._pending_high_surrogate
            self._pending_high_surrogate = None
            raw = hi.to_bytes(2, "little") + unit.to_bytes(2, "little")
            return raw.decode("utf-16-le", errors="ignore")
        self._pending_high_surrogate = None
        if unit > 0:
            return chr(unit)
        return ""

    def to_unicode(self, vk: int, scan_code: int, shift: bool, altgr: bool) -> str:
        self._pending_high_surrogate = None
        try:
            state = (ctypes.c_ubyte * 256)()
            if shift:
                state[0x10] = 0x80
                state[0xA0] = 0x80
            if altgr:
                state[0x11] = 0x80
                state[0xA2] = 0x80
                state[0x12] = 0x80
                state[0xA5] = 0x80
            if self.is_toggled(0x14):  # CapsLock
                state[0x14] = 0x01
            if self.is_toggled(0x90):  # NumLock
                state[0x90] = 0x01
            hkl = self.foreground_hkl()
            buf = ctypes.create_unicode_buffer(8)
            # Flag 0x04 (Win10 1607+): do not disturb keyboard/dead-key state in this call.
            rc = int(self._user32.ToUnicodeEx(int(vk), int(scan_code), state, buf, 8, 0x04, hkl))
            if rc > 0:
                return buf.value[:rc]
        except Exception:
            pass
        return ""


def dispatch_phone_scroll(automator: Any, runner: Optional["GlobalInputRecorder"], dx: int, dy: int) -> None:
    """Record the actual Bluetooth command, not a possibly missing injected OS hook."""
    # Match the Windows backend's per-axis limits, so playback equals the original.
    dx = max(-1200, min(1200, int(dx)))
    dy = max(-1200, min(1200, int(dy)))
    if runner is not None and (dx or dy):
        try:
            x, y = automator.get_cursor_pos()
            runner.session.record_scroll(x, y, dx, dy, ignore_toolbar=False)
            runner._emit_count_if_changed()
        except Exception:
            # Failure to record must never interrupt ordinary remote scrolling.
            pass
    automator.scroll(dx=dx, dy=dy)


def _win32_wheel_delta(msg: int, mouse_data: int) -> Tuple[int, int]:
    """Decode Win32's signed high-word delta into the app's scroll signs."""
    delta = ctypes.c_int16((int(mouse_data) >> 16) & 0xffff).value
    if msg == 0x020A:
        return 0, -delta
    if msg == 0x020E:
        return delta, 0
    return 0, 0


class GlobalInputRecorder:
    """Hooks global mouse clicks/drags and exact keyboard typing/shortcuts using pynput."""

    def __init__(
        self,
        session: LiveRecordingSession,
        on_step_recorded: Optional[Callable[[int], None]] = None,
        on_stop_hotkey: Optional[Callable[[], None]] = None,
    ) -> None:
        self.session = session
        self._on_step_recorded = on_step_recorded
        self._on_stop_hotkey = on_stop_hotkey
        self._mouse_listener = None
        self._key_listener = None
        self._last_emitted_count = 0
        self._stop_emitted = False

    def _emit_count_if_changed(self) -> None:
        count = self.session.step_count
        if count != self._last_emitted_count:
            self._last_emitted_count = count
            if self._on_step_recorded is not None:
                try:
                    self._on_step_recorded(count)
                except Exception:
                    pass

    def _trigger_stop(self) -> None:
        if self._stop_emitted:
            return
        self._stop_emitted = True
        if self._on_stop_hotkey is not None:
            try:
                self._on_stop_hotkey()
            except Exception:
                pass

    def start(self) -> None:
        from pynput import keyboard, mouse  # type: ignore

        self.stop()
        self.session.start()
        self._last_emitted_count = 0
        self._stop_emitted = False

        def _on_click(x: float, y: float, button: object, pressed: bool) -> None:
            if not self.session.active:
                return
            btn_name = "left" if button == mouse.Button.left else ("right" if button == mouse.Button.right else "other")
            px, py = int(round(x)), int(round(y))
            if pressed:
                self.session.record_click(px, py, button=btn_name)
                self._emit_count_if_changed()
            else:
                self.session.record_mouse_release(px, py, button=btn_name)

        if sys.platform == "win32":
            def _mouse_filter(msg: int, data: Any) -> bool:
                # pynput's on_scroll divides by 120, losing small precision-wheel
                # deltas. Capture the signed high word before that conversion.
                if (msg in (0x020A, 0x020E) and
                        int(getattr(data, "dwExtraInfo", 0) or 0) != PHONE_SCROLL_EXTRA_INFO):
                    dx, dy = _win32_wheel_delta(msg, data.mouseData)
                    self.session.record_scroll(data.pt.x, data.pt.y, dx=dx, dy=dy)
                    self._emit_count_if_changed()
                return True  # Observe only; never suppress the actual input.
            self._mouse_listener = mouse.Listener(on_click=_on_click, win32_event_filter=_mouse_filter)
        else:
            def _on_scroll(x: float, y: float, dx: float, dy: float) -> None:
                self.session.record_scroll(round(x), round(y), round(dx * 120), round(-dy * 120))
                self._emit_count_if_changed()
            self._mouse_listener = mouse.Listener(on_click=_on_click, on_scroll=_on_scroll)
        self._mouse_listener.daemon = True

        if sys.platform == "win32":
            translator = _Win32KeyTranslator()
            pressed_mods: Set[int] = {vk for vk in _ALL_MOD_VKS if translator.is_async_down(vk)}
            pressed_non_mods: Set[int] = set()

            def _win32_filter(msg: int, data: Any) -> bool:
                try:
                    if not self.session.active:
                        return False
                    is_down = msg in (0x0100, 0x0104)  # WM_KEYDOWN / WM_SYSKEYDOWN
                    is_up = msg in (0x0101, 0x0105)    # WM_KEYUP / WM_SYSKEYUP
                    if not (is_down or is_up):
                        return False
                    vk = int(getattr(data, "vkCode", 0))
                    scan = int(getattr(data, "scanCode", 0))
                    flags = int(getattr(data, "flags", 0))

                    if is_up:
                        pressed_mods.discard(vk)
                        pressed_non_mods.discard(vk)
                        return False

                    if vk in _ALL_MOD_VKS:
                        pressed_mods.add(vk)
                        return False
                    if vk in _LOCK_VKS:
                        return False
                    if vk in (0x1B, 0x78):  # Esc or F9
                        self._trigger_stop()
                        return False

                    # Skip synthetic injected keys except VK_PACKET (touch keyboard / emoji picker / IME).
                    if (flags & 0x10) and vk != 0xE7:
                        return False

                    if vk == 0xE7:  # VK_PACKET
                        text = translator.decode_packet(scan)
                        if text:
                            self.session.record_text(text)
                            self._emit_count_if_changed()
                        return False

                    is_repeat = vk in pressed_non_mods
                    pressed_non_mods.add(vk)

                    shift = bool(pressed_mods & _SHIFT_VKS)
                    ctrl = bool(pressed_mods & _CTRL_VKS)
                    alt = bool(pressed_mods & _ALT_VKS)
                    win = bool(pressed_mods & _WIN_VKS)
                    altgr = (0xA5 in pressed_mods) and (not win)

                    # Ctrl / Alt / Win shortcuts use physical VK codes so Ctrl+C / Ctrl+V work
                    # identically whether the active keyboard layout is Arabic or English.
                    if (ctrl and not altgr) or (alt and not altgr) or win:
                        name = _VK_TO_NAME.get(vk)
                        if name:
                            combo: List[str] = []
                            if ctrl:
                                combo.append("ctrl")
                            if alt:
                                combo.append("alt")
                            if shift:
                                combo.append("shift")
                            if win:
                                combo.append("win")
                            combo.append(name)
                            if is_repeat and combo in (["ctrl", "c"], ["ctrl", "v"]):
                                return False
                            self.session.record_hotkey(combo)
                            self._emit_count_if_changed()
                        return False

                    if vk == 0x08:  # Backspace
                        self.session.record_backspace()
                        self._emit_count_if_changed()
                        return False

                    if vk in _ALWAYS_HOTKEY_VKS:
                        name = _VK_TO_NAME.get(vk)
                        if name:
                            combo = (["shift"] if shift else []) + [name]
                            self.session.record_hotkey(combo)
                            self._emit_count_if_changed()
                        return False

                    # Translate printable character(s) using the foreground window's layout.
                    chars = translator.to_unicode(vk, scan, shift=shift, altgr=altgr)
                    if chars and _filter_recordable_text(chars):
                        self.session.record_text(chars)
                        self._emit_count_if_changed()
                        return False

                    # NumPad keys when NumLock is OFF produce navigation actions.
                    nav = _NUMPAD_NAV_VKS.get(vk)
                    if nav and not translator.is_toggled(0x90):
                        combo = (["shift"] if shift else []) + [nav]
                        self.session.record_hotkey(combo)
                        self._emit_count_if_changed()
                except Exception:
                    pass
                return False

            self._key_listener = keyboard.Listener(
                on_press=lambda _k: None,
                on_release=lambda _k: None,
                win32_event_filter=_win32_filter,
            )
        else:
            pressed_mod_names: Set[str] = set()

            def _key_mod_name(key: object) -> Optional[str]:
                name = getattr(key, "name", None)
                if not name:
                    return None
                base = str(name).lower().replace("_l", "").replace("_r", "")
                return _MODIFIER_CANON.get(base)

            def _on_press(key: object) -> None:
                if not self.session.active:
                    return
                if key in (keyboard.Key.esc, keyboard.Key.f9):
                    self._trigger_stop()
                    return
                mod = _key_mod_name(key)
                if mod is not None:
                    pressed_mod_names.add(mod)
                    return
                kname = getattr(key, "name", None)
                if kname == "backspace" and not (pressed_mod_names & {"ctrl", "alt", "win"}):
                    self.session.record_backspace()
                    self._emit_count_if_changed()
                    return
                if kname == "space" and not (pressed_mod_names & {"ctrl", "alt", "win"}):
                    self.session.record_text(" ")
                    self._emit_count_if_changed()
                    return
                char = getattr(key, "char", None)
                vk = getattr(key, "vk", None)
                if pressed_mod_names & {"ctrl", "alt", "win"}:
                    target = None
                    if kname:
                        target = str(kname).lower()
                    elif isinstance(vk, int) and vk in _VK_TO_NAME:
                        target = _VK_TO_NAME[vk]
                    elif isinstance(char, str) and len(char) == 1:
                        if 1 <= ord(char) <= 26:
                            target = chr(ord("a") + ord(char) - 1)
                        else:
                            target = char.lower()
                    if target:
                        self.session.record_hotkey(list(pressed_mod_names) + [target])
                        self._emit_count_if_changed()
                    return
                if kname:
                    norm = str(kname).lower()
                    if norm not in _MODIFIER_NAMES:
                        combo = (["shift"] if "shift" in pressed_mod_names else []) + [norm]
                        self.session.record_hotkey(combo)
                        self._emit_count_if_changed()
                    return
                if isinstance(char, str) and char:
                    self.session.record_text(char)
                    self._emit_count_if_changed()

            def _on_release(key: object) -> None:
                mod = _key_mod_name(key)
                if mod is not None:
                    pressed_mod_names.discard(mod)

            self._key_listener = keyboard.Listener(on_press=_on_press, on_release=_on_release)

        self._key_listener.daemon = True
        self._mouse_listener.start()
        self._key_listener.start()

    def stop(self) -> List[MacroStep]:
        steps = self.session.stop()
        for attr in ("_mouse_listener", "_key_listener"):
            listener = getattr(self, attr, None)
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
                setattr(self, attr, None)
        return steps


def build_qt_recorder_classes():
    """Lazily define PySide6 visual overlay widgets for point picking, recording, and HUD."""
    from PySide6.QtCore import QPoint, QRect, QTimer, Qt, Signal  # type: ignore
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen  # type: ignore
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget  # type: ignore

    class ManualPointPickerOverlay(QWidget):
        """Full virtual-desktop crosshair overlay with numbered badges (#1, #2, #3)."""

        completed = Signal(list)  # list[MacroStep]
        cancelled = Signal()
        count_changed = Signal(int)

        def __init__(
            self,
            get_physical_cursor: Callable[[], Tuple[int, int]],
            lang: str = "en",
            single_point: bool = False,
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._get_physical_cursor = get_physical_cursor
            self._lang = lang
            self._single_point = single_point
            self._session = ManualPickSession(default_next_delay_ms=1000)
            self._cursor_local = QPoint(-100, -100)
            self._cursor_phys = (0, 0)

            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            self.setMouseTracking(True)
            self.setCursor(Qt.CursorShape.CrossCursor)

            # Span all connected monitors.
            virtual = QRect()
            for screen in QGuiApplication.screens():
                virtual = virtual.united(screen.geometry())
            if virtual.isNull():
                virtual = QRect(0, 0, 1920, 1080)
            self.setGeometry(virtual)

            # Floating top control toolbar.
            self._toolbar = QFrame(self)
            self._toolbar.setCursor(Qt.CursorShape.ArrowCursor)
            self._toolbar.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 238);
                    border: 1.5px solid #6366F1;
                    border-radius: 14px;
                }
                QLabel {
                    color: #F8FAFC;
                    border: none;
                    background: transparent;
                    font-size: 13px;
                    font-weight: 600;
                }
                QPushButton {
                    background-color: #1E293B;
                    color: #F8FAFC;
                    border: 1px solid #334155;
                    border-radius: 8px;
                    padding: 6px 14px;
                    font-size: 12.5px;
                    font-weight: 600;
                }
                QPushButton:hover { background-color: #334155; }
                QPushButton#btnDone { background-color: #4F46E5; border-color: #6366F1; }
                QPushButton#btnDone:hover { background-color: #4338CA; }
                QPushButton#btnCancel { background-color: #7F1D1D; border-color: #DC2626; }
                QPushButton#btnCancel:hover { background-color: #991B1B; }
                """
            )
            bar_layout = QHBoxLayout(self._toolbar)
            bar_layout.setContentsMargins(16, 10, 16, 10)
            bar_layout.setSpacing(10)

            title_key = "picker_title_single" if single_point else "picker_title_multi"
            self._lbl_title = QLabel(tr(title_key, lang))
            self._lbl_count = QLabel(tr("picker_count", lang, count=0))
            self._lbl_count.setStyleSheet("color: #22D3EE; font-weight: 700; border: none; background: transparent;")

            bar_layout.addWidget(self._lbl_title)
            if not single_point:
                bar_layout.addWidget(self._lbl_count)
                self._btn_undo = QPushButton(tr("btn_undo", lang))
                self._btn_undo.clicked.connect(self._undo)
                self._btn_clear = QPushButton(tr("btn_clear", lang))
                self._btn_clear.clicked.connect(self._clear)
                self._btn_done = QPushButton(tr("btn_done", lang))
                self._btn_done.setObjectName("btnDone")
                self._btn_done.clicked.connect(self._finish)
                bar_layout.addWidget(self._btn_undo)
                bar_layout.addWidget(self._btn_clear)
                bar_layout.addWidget(self._btn_done)

            self._btn_cancel = QPushButton(tr("btn_cancel", lang))
            self._btn_cancel.setObjectName("btnCancel")
            self._btn_cancel.clicked.connect(self._cancel)
            bar_layout.addWidget(self._btn_cancel)

            self._position_toolbar()

        def _position_toolbar(self) -> None:
            self._toolbar.adjustSize()
            primary = QGuiApplication.primaryScreen()
            p_rect = primary.geometry() if primary is not None else self.geometry()
            top_left = self.mapFromGlobal(p_rect.topLeft())
            x = top_left.x() + max(16, (p_rect.width() - self._toolbar.width()) // 2)
            y = top_left.y() + 20
            self._toolbar.move(x, y)

        def start(self) -> None:
            self.show()
            self.raise_()
            self.activateWindow()
            self._position_toolbar()

        def _update_count(self) -> None:
            count = len(self._session.points)
            self._lbl_count.setText(tr("picker_count", self._lang, count=count))
            self.count_changed.emit(count)
            self._position_toolbar()
            self.update()

        def _undo(self) -> None:
            self._session.undo()
            self._update_count()

        def _clear(self) -> None:
            self._session.clear()
            self._update_count()

        def _finish(self) -> None:
            steps = self._session.to_macro_steps()
            self.hide()
            self.completed.emit(steps)

        def _cancel(self) -> None:
            self._session.clear()
            self.hide()
            self.cancelled.emit()

        def keyPressEvent(self, event) -> None:  # noqa: N802
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self._cancel()
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self._single_point:
                self._finish()
            elif key == Qt.Key.Key_Z and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self._undo()

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            self._cursor_local = event.position().toPoint()
            phys = self._get_physical_cursor()
            if phys == (0, 0) and (self._cursor_local.x() > 0 or self._cursor_local.y() > 0):
                gp = event.globalPosition().toPoint()
                self._cursor_phys = (gp.x(), gp.y())
            else:
                self._cursor_phys = phys
            self.update()

        def mousePressEvent(self, event) -> None:  # noqa: N802
            pos = event.position().toPoint()
            if self._toolbar.geometry().contains(pos):
                return
            btn = event.button()
            if btn == Qt.MouseButton.RightButton and not self._single_point:
                click_type = "RIGHT_CLICK"
            elif btn == Qt.MouseButton.LeftButton:
                click_type = "CLICK"
            else:
                return

            phys_x, phys_y = self._get_physical_cursor()
            if phys_x == 0 and phys_y == 0 and (pos.x() > 0 or pos.y() > 0):
                gp = event.globalPosition().toPoint()
                phys_x, phys_y = gp.x(), gp.y()

            self._session.add_point(
                x=phys_x,
                y=phys_y,
                click_type=click_type,
                display_x=pos.x(),
                display_y=pos.y(),
            )
            if self._single_point:
                self._finish()
            else:
                self._update_count()

        def paintEvent(self, _event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            # Subtle tinted veil across the screen.
            painter.fillRect(self.rect(), QColor(15, 23, 42, 68))

            # Dashed connector line linking placed points in order.
            if len(self._session.points) >= 2:
                pen = QPen(QColor(6, 182, 212, 210), 2.0, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                for a, b in zip(self._session.points, self._session.points[1:]):
                    painter.drawLine(a.display_x, a.display_y, b.display_x, b.display_y)

            # Draw numbered badges (#1, #2, #3...)
            badge_font = QFont("Segoe UI", 10, QFont.Weight.Bold)
            coord_font = QFont("Consolas", 8)
            for idx, pt in enumerate(self._session.points, start=1):
                color = QColor("#D97706") if pt.click_type == "RIGHT_CLICK" else QColor("#4F46E5")
                painter.setPen(QPen(QColor("#FFFFFF"), 2.5))
                painter.setBrush(color)
                painter.drawEllipse(QPoint(pt.display_x, pt.display_y), 15, 15)

                painter.setFont(badge_font)
                painter.setPen(QColor("#FFFFFF"))
                rect = QRect(pt.display_x - 16, pt.display_y - 16, 32, 32)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"#{idx}")

                tag = f"({pt.x}, {pt.y})"
                painter.setFont(coord_font)
                tw = painter.fontMetrics().horizontalAdvance(tag) + 12
                pill = QRect(pt.display_x - tw // 2, pt.display_y + 18, tw, 18)
                path = QPainterPath()
                path.addRoundedRect(pill, 6, 6)
                painter.fillPath(path, QColor(15, 23, 42, 220))
                painter.setPen(QColor("#E2E8F0"))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

            # Live crosshair at current pointer position.
            cx, cy = self._cursor_local.x(), self._cursor_local.y()
            if cx >= 0 and cy >= 0 and not self._toolbar.geometry().contains(self._cursor_local):
                guide_pen = QPen(QColor(99, 102, 241, 185), 1.2, Qt.PenStyle.DashLine)
                painter.setPen(guide_pen)
                painter.drawLine(0, cy, self.width(), cy)
                painter.drawLine(cx, 0, cx, self.height())

                painter.setPen(QPen(QColor("#22D3EE"), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPoint(cx, cy), 10, 10)

                label = f"#{len(self._session.points) + 1}  ({self._cursor_phys[0]}, {self._cursor_phys[1]})"
                painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
                lw = painter.fontMetrics().horizontalAdvance(label) + 16
                bx = cx + 16 if cx + lw + 24 < self.width() else cx - lw - 16
                by = cy + 16 if cy + 38 < self.height() else cy - 34
                box = QRect(bx, by, lw, 24)
                p = QPainterPath()
                p.addRoundedRect(box, 7, 7)
                painter.fillPath(p, QColor(15, 23, 42, 235))
                painter.setPen(QPen(QColor("#22D3EE"), 1.0))
                painter.drawPath(p)
                painter.setPen(QColor("#F8FAFC"))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    class LiveRecordingToolbar(QWidget):
        """Compact always-on-top pill bar shown while capturing live mouse clicks."""

        stop_requested = Signal()
        cancel_requested = Signal()

        def __init__(self, lang: str = "en", parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self._lang = lang
            self._started_at = time.monotonic()
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            frame = QFrame(self)
            frame.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 242);
                    border: 2px solid #EF4444;
                    border-radius: 14px;
                }
                QLabel { color: #F8FAFC; border: none; background: transparent; font-size: 13px; font-weight: 600; }
                QPushButton {
                    border-radius: 8px; padding: 6px 14px; font-size: 12.5px; font-weight: 700;
                }
                QPushButton#btnStop { background-color: #DC2626; color: #FFFFFF; border: none; }
                QPushButton#btnStop:hover { background-color: #B91C1C; }
                QPushButton#btnCancel { background-color: #1E293B; color: #E2E8F0; border: 1px solid #475569; }
                QPushButton#btnCancel:hover { background-color: #334155; }
                """
            )
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(frame)

            layout = QHBoxLayout(frame)
            layout.setContentsMargins(16, 9, 16, 9)
            layout.setSpacing(12)

            self._dot = QLabel("●")
            self._dot.setStyleSheet("color: #EF4444; font-size: 15px; border: none; background: transparent;")
            self._lbl_title = QLabel(tr("rec_title", lang))
            self._lbl_timer = QLabel("00:00")
            self._lbl_timer.setStyleSheet("color: #FCA5A5; font-family: Consolas, monospace; font-size: 13px;")
            self._lbl_count = QLabel(tr("rec_count", lang, count=0))
            self._lbl_count.setStyleSheet("color: #22D3EE; font-weight: 700;")

            btn_stop = QPushButton(tr("rec_stop_save", lang))
            btn_stop.setObjectName("btnStop")
            btn_stop.clicked.connect(self.stop_requested.emit)

            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.setObjectName("btnCancel")
            btn_cancel.clicked.connect(self.cancel_requested.emit)

            layout.addWidget(self._dot)
            layout.addWidget(self._lbl_title)
            layout.addWidget(self._lbl_timer)
            layout.addWidget(self._lbl_count)
            layout.addWidget(btn_stop)
            layout.addWidget(btn_cancel)

            self._pulse = False
            self._phys_rect: Optional[Tuple[float, float, float, float]] = None
            self._timer = QTimer(self)
            self._timer.setInterval(500)
            self._timer.timeout.connect(self._tick)

        def _refresh_phys_rect(self) -> None:
            screen = self.screen() or QGuiApplication.primaryScreen()
            dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
            origin = screen.geometry().topLeft() if screen is not None else QPoint(0, 0)
            geo = self.frameGeometry()
            left = origin.x() + (geo.left() - origin.x()) * dpr - 8
            top = origin.y() + (geo.top() - origin.y()) * dpr - 8
            self._phys_rect = (left, top, left + geo.width() * dpr + 16, top + geo.height() * dpr + 16)

        def moveEvent(self, event) -> None:  # noqa: N802
            super().moveEvent(event)
            self._refresh_phys_rect()

        def resizeEvent(self, event) -> None:  # noqa: N802
            super().resizeEvent(event)
            self._refresh_phys_rect()

        def start(self) -> None:
            self._started_at = time.monotonic()
            self._lbl_timer.setText("00:00")
            self._lbl_count.setText(tr("rec_count", self._lang, count=0))
            self.adjustSize()
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                geo = primary.availableGeometry()
                self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 18)
            self.show()
            self.raise_()
            self._refresh_phys_rect()
            self._timer.start()

        def set_count(self, count: int) -> None:
            self._lbl_count.setText(tr("rec_count", self._lang, count=count))
            self.adjustSize()
            self._refresh_phys_rect()

        def stop_timer(self) -> None:
            self._timer.stop()
            self._phys_rect = None
            self.hide()

        def contains_physical_point(self, px: int, py: int) -> bool:
            rect = self._phys_rect
            if rect is None:
                return False
            return rect[0] <= px <= rect[2] and rect[1] <= py <= rect[3]

        def _tick(self) -> None:
            elapsed = max(0, int(time.monotonic() - self._started_at))
            mm, ss = divmod(elapsed, 60)
            self._lbl_timer.setText(f"{mm:02d}:{ss:02d}")
            self._pulse = not self._pulse
            color = "#EF4444" if self._pulse else "#7F1D1D"
            self._dot.setStyleSheet(f"color: {color}; font-size: 15px; border: none; background: transparent;")

    class MacroRunHud(QWidget):
        """Subtle non-blocking floating HUD shown on laptop while executing a macro."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            frame = QFrame(self)
            frame.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 224);
                    border: 1.5px solid #06B6D4;
                    border-radius: 12px;
                }
                QLabel { color: #F8FAFC; border: none; background: transparent; font-size: 12.5px; font-weight: 600; }
                """
            )
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(frame)

            layout = QHBoxLayout(frame)
            layout.setContentsMargins(14, 8, 14, 8)
            layout.setSpacing(10)

            self._lbl_text = QLabel("")
            self._lbl_hint = QLabel("")
            self._lbl_hint.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 500;")
            layout.addWidget(self._lbl_text)
            layout.addWidget(self._lbl_hint)

        def show_status(self, message: str, hint: str) -> None:
            self._lbl_text.setText(message)
            self._lbl_hint.setText(hint)
            self.adjustSize()
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                geo = primary.availableGeometry()
                self.move(geo.x() + geo.width() - self.width() - 22, geo.y() + geo.height() - self.height() - 22)
            if not self.isVisible():
                self.show()

    return ManualPointPickerOverlay, LiveRecordingToolbar, MacroRunHud
