"""Offline Genesys Cloud call-drop watcher and smart wrap-up helper.

Runs 100% locally on Windows with zero TCP/UDP sockets, zero network I/O, and zero
browser extensions. Uses Windows UI Automation (reusing ``screen_scanner``'s dedicated
MTA worker thread) plus optional calibrated fallback coordinates and GDI red-button
pixel checks to:
1. Monitor the visible Genesys browser window (e.g. Chrome/Edge) while enabled.
   - Waiting state: ``On Queue`` (no active call).
   - Armed state: active call detected (``Disconnect`` / call controls visible) and
     elapsed duration is within ``[min_drop_seconds, max_drop_seconds]`` (default 1–14s).
   - Agent-owned state: once the call lasts longer than ``max_drop_seconds`` (15s+),
     or if the feature is toggled ON mid-call, this watcher stays hands-off until the
     call ends and the next call starts.
   - Grace wait: if the red ``Disconnect`` button disappears while Genesys remains in
     the foreground during the 1–14s window, waits ``grace_delay_seconds`` (default 1s)
     and cancels immediately if the user presses Esc, clicks, types, moves into the
     wrap-up area, or switches windows.
   - Wrap-up: uses standard OS clicks and ``SendInput`` Unicode typing (via
     ``ScreenAutomator``, preserving the clipboard) to open ``Wrap-up`` if needed,
     enter ``Call Center Service-Disconnected Call``, and select the matching option.
2. Provide an on-demand smart wrap-up helper for ``Call Center Service-Silent Call``
   (triggered from the Android floating overlay or Desktop UI), even during an active
   call before disconnect.

Safety guarantees:
- Read-only during calls: never clicks ``Disconnect``, ``Hold``, ``Mute``, ``Transfer``,
  ``Consult``, ``Conference``, ``Park``, ``Answer``, or ``Decline``.
- Uses standard, transparent OS automation (no screen-capture exclusion and no
  randomized human-impersonation delays/paths).
- Disabled by default; includes a ``dry_run`` observe-only mode.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import os
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

STATE_DISABLED = "DISABLED"
STATE_IDLE = "IDLE"
STATE_ARMED = "ARMED"
STATE_AGENT_OWNED = "AGENT_OWNED"
STATE_GRACE_WAIT = "GRACE_WAIT"
STATE_WRAPPING_UP = "WRAPPING_UP"
STATE_COOLDOWN = "COOLDOWN"

ACTION_NONE = "NONE"
ACTION_TRIGGER_DISCONNECTED = "TRIGGER_DISCONNECTED"

DEFAULT_DISCONNECTED_CODE = "Call Center Service-Disconnected Call"
DEFAULT_SILENT_CODE = "Call Center Service-Silent Call"
DEFAULT_WINDOW_FILTER = "Genesys, PureCloud, Workspace"

_INVISIBLE_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_DASH_SPACE_RE = re.compile(r"[\s\-\u2010\u2011\u2012\u2013\u2014\u2015\u2212_/]+")
_NON_ALNUM_RE = re.compile(r"[^0-9a-zA-Z\u0600-\u06FF]+")

# Labels strictly forbidden from ever being clicked automatically.
_FORBIDDEN_CALL_LABELS = (
    "disconnect",
    "end call",
    "end interaction",
    "hang up",
    "hangup",
    "hold",
    "resume",
    "mute",
    "unmute",
    "transfer",
    "blind transfer",
    "consult",
    "conference",
    "park",
    "decline",
    "reject",
    "answer",
    "pick up",
    "pickup",
    "إنهاء",
    "انهاء",
    "تعليق",
    "كتم",
    "تحويل",
)

_DISCONNECT_LABELS = ("disconnect", "end call", "hang up", "hangup", "إنهاء المكالمة", "انهاء المكالمة")
_CALL_CONTROL_LABELS = ("hold", "mute", "unmute", "transfer", "consult", "conference", "keypad", "secure pause")
_ON_QUEUE_LABELS = ("on queue", "متاح في قائمة الانتظار", "في قائمة الانتظار")
_WRAPUP_BTN_LABELS = ("wrap-up", "wrap up", "wrap-up codes", "wrap up codes", "after call work", "التصنيف")
_WRAPUP_SEARCH_LABELS = (
    "find wrap-up code",
    "find wrap up code",
    "select a wrap-up code",
    "select wrap-up code",
    "select wrap up code",
    "search wrap-up",
    "search wrap up",
    "filter wrap-up",
    "enter wrap-up",
    "wrap-up code",
    "wrap up code",
)
_DONE_BTN_LABELS = ("done", "complete wrap-up", "save wrap-up", "تم", "حفظ")

_RED_RATIO_THRESHOLD = 0.14
_RED_PATCH_HALF = 14
_FORBIDDEN_MARGIN_PX = 24


def _parse_point(raw: Any) -> Optional[Tuple[int, int]]:
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            x, y = int(raw[0]), int(raw[1])
            if -32000 <= x <= 32000 and -32000 <= y <= 32000:
                return (x, y)
        except (TypeError, ValueError):
            return None
    return None


@dataclass
class GenesysConfig:
    """User-configurable settings for Genesys Cloud auto-wrap-up and quick wrap-up."""

    enabled: bool = False
    dry_run: bool = False
    window_filter: str = DEFAULT_WINDOW_FILTER
    min_drop_seconds: float = 1.0
    max_drop_seconds: float = 14.0
    grace_delay_seconds: float = 1.0
    cooldown_seconds: float = 4.0
    disconnected_code: str = DEFAULT_DISCONNECTED_CODE
    silent_code: str = DEFAULT_SILENT_CODE
    auto_click_done: bool = False
    # Optional calibrated physical coordinates (disconnect_pt is WATCH-ONLY, never clicked).
    disconnect_pt: Optional[Tuple[int, int]] = None
    wrapup_btn_pt: Optional[Tuple[int, int]] = None
    search_box_pt: Optional[Tuple[int, int]] = None
    suggestion_pt: Optional[Tuple[int, int]] = None
    done_btn_pt: Optional[Tuple[int, int]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "dryRun": bool(self.dry_run),
            "windowFilter": str(self.window_filter or DEFAULT_WINDOW_FILTER).strip() or DEFAULT_WINDOW_FILTER,
            "minDropSeconds": round(max(0.2, min(10.0, float(self.min_drop_seconds or 1.0))), 2),
            "maxDropSeconds": round(max(2.0, min(60.0, float(self.max_drop_seconds or 14.0))), 2),
            "graceDelaySeconds": round(max(0.2, min(4.0, float(self.grace_delay_seconds or 1.0))), 2),
            "cooldownSeconds": round(max(1.5, min(20.0, float(self.cooldown_seconds or 4.0))), 2),
            "disconnectedCode": str(self.disconnected_code or DEFAULT_DISCONNECTED_CODE).strip()
            or DEFAULT_DISCONNECTED_CODE,
            "silentCode": str(self.silent_code or DEFAULT_SILENT_CODE).strip() or DEFAULT_SILENT_CODE,
            "autoClickDone": bool(self.auto_click_done),
            "disconnectPt": list(self.disconnect_pt) if self.disconnect_pt else None,
            "wrapupBtnPt": list(self.wrapup_btn_pt) if self.wrapup_btn_pt else None,
            "searchBoxPt": list(self.search_box_pt) if self.search_box_pt else None,
            "suggestionPt": list(self.suggestion_pt) if self.suggestion_pt else None,
            "doneBtnPt": list(self.done_btn_pt) if self.done_btn_pt else None,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "GenesysConfig":
        if not isinstance(data, dict):
            return cls()

        def _f(camel: str, snake: str, default: float) -> float:
            raw = data.get(camel, data.get(snake, default))
            try:
                return float(raw)
            except (TypeError, ValueError):
                return default

        min_s = max(0.2, min(10.0, _f("minDropSeconds", "min_drop_seconds", 1.0)))
        max_s = max(min_s + 0.5, min(60.0, _f("maxDropSeconds", "max_drop_seconds", 14.0)))
        return cls(
            enabled=bool(data.get("enabled", False)),
            dry_run=bool(data.get("dryRun", data.get("dry_run", False))),
            window_filter=str(data.get("windowFilter", data.get("window_filter", DEFAULT_WINDOW_FILTER)) or "").strip()
            or DEFAULT_WINDOW_FILTER,
            min_drop_seconds=min_s,
            max_drop_seconds=max_s,
            grace_delay_seconds=max(0.2, min(4.0, _f("graceDelaySeconds", "grace_delay_seconds", 1.0))),
            cooldown_seconds=max(1.5, min(20.0, _f("cooldownSeconds", "cooldown_seconds", 4.0))),
            disconnected_code=str(
                data.get("disconnectedCode", data.get("disconnected_code", DEFAULT_DISCONNECTED_CODE)) or ""
            ).strip()
            or DEFAULT_DISCONNECTED_CODE,
            silent_code=str(data.get("silentCode", data.get("silent_code", DEFAULT_SILENT_CODE)) or "").strip()
            or DEFAULT_SILENT_CODE,
            auto_click_done=bool(data.get("autoClickDone", data.get("auto_click_done", False))),
            disconnect_pt=_parse_point(data.get("disconnectPt", data.get("disconnect_pt"))),
            wrapup_btn_pt=_parse_point(data.get("wrapupBtnPt", data.get("wrapup_btn_pt"))),
            search_box_pt=_parse_point(data.get("searchBoxPt", data.get("search_box_pt"))),
            suggestion_pt=_parse_point(data.get("suggestionPt", data.get("suggestion_pt"))),
            done_btn_pt=_parse_point(data.get("doneBtnPt", data.get("done_btn_pt"))),
        )

    def calibrated_count(self) -> int:
        return sum(
            1
            for pt in (self.disconnect_pt, self.wrapup_btn_pt, self.search_box_pt, self.suggestion_pt, self.done_btn_pt)
            if pt is not None
        )


def normalize_label(text: str | None) -> str:
    """Normalize UI label/code for exact-ish comparison (case, spaces, dashes, BiDi)."""
    cleaned = _INVISIBLE_RE.sub("", str(text or "")).strip().lower()
    cleaned = _DASH_SPACE_RE.sub(" ", cleaned)
    return cleaned.strip()


def _compact_alnum(text: str | None) -> str:
    return _NON_ALNUM_RE.sub("", _INVISIBLE_RE.sub("", str(text or "")).lower())


def window_title_matches(title: str | None, window_filter: str | None) -> bool:
    """Return True if ``title`` matches any comma-separated keyword in ``window_filter``."""
    low = normalize_label(title)
    if not low:
        return False
    tokens = [normalize_label(part) for part in str(window_filter or "").split(",")]
    tokens = [t for t in tokens if t]
    if not tokens:
        return False
    return any(tok in low for tok in tokens)


def is_forbidden_call_control(label: str | None) -> bool:
    """Return True if ``label`` identifies an active call control that must never be clicked."""
    norm = normalize_label(label)
    if not norm:
        return False
    # Allow wrap-up codes like "Call Center Service-Disconnected Call" (contains "disconnected",
    # not bare "disconnect").
    words = norm.split()
    if "service" in words or "wrap" in words or "disconnected" in words:
        return False
    padded = f" {norm} "
    for bad in _FORBIDDEN_CALL_LABELS:
        if norm == bad or f" {bad} " in padded:
            return True
    return False


def is_point_near_forbidden(
    pt: Tuple[int, int],
    forbidden_rects: Sequence[Tuple[int, int, int, int]],
    disconnect_pt: Optional[Tuple[int, int]] = None,
    margin_px: int = _FORBIDDEN_MARGIN_PX,
) -> bool:
    """Return True if ``pt`` lies inside or too close to any forbidden call-control rect."""
    px, py = int(pt[0]), int(pt[1])
    if disconnect_pt is not None:
        if abs(px - int(disconnect_pt[0])) <= margin_px and abs(py - int(disconnect_pt[1])) <= margin_px:
            return True
    for rx, ry, rw, rh in forbidden_rects:
        if (rx - margin_px) <= px <= (rx + rw + margin_px) and (ry - margin_px) <= py <= (ry + rh + margin_px):
            return True
    return False


def is_red_button_bgra(bgra: bytes, width: int, height: int) -> float:
    """Return fraction ``[0.0, 1.0]`` of vibrant red pixels in a BGRA8 image patch."""
    if not bgra or width <= 0 or height <= 0:
        return 0.0
    total = min(len(bgra) // 4, int(width) * int(height))
    if total <= 0:
        return 0.0
    red_hits = 0
    mv = memoryview(bgra)
    for i in range(0, total * 4, 4):
        b = mv[i]
        g = mv[i + 1]
        r = mv[i + 2]
        if r >= 165 and (r - g) >= 65 and (r - b) >= 65 and g <= 130 and b <= 130:
            red_hits += 1
    return red_hits / float(total)


@dataclass(frozen=True)
class UiNode:
    """Minimal cached UI element returned by UI Automation or OCR."""

    label: str
    control_type: str  # "button" | "edit" | "item" | "text" | "other"
    rect: Tuple[int, int, int, int]  # (x, y, w, h)
    enabled: bool = True

    @property
    def center(self) -> Tuple[int, int]:
        x, y, w, h = self.rect
        return (int(x + w // 2), int(y + h // 2))


def find_best_matching_suggestion(
    nodes: Sequence[UiNode],
    target_code: str,
    *,
    search_rect: Optional[Tuple[int, int, int, int]] = None,
    window_rect: Optional[Tuple[int, int, int, int]] = None,
) -> Optional[UiNode]:
    """Find the dropdown suggestion node matching ``target_code``, never returning the input itself."""
    target_norm = normalize_label(target_code)
    target_compact = _compact_alnum(target_code)
    if not target_norm or not target_compact:
        return None
    segments = [normalize_label(s) for s in re.split(r"[\-\u2013\u2014]+", target_code) if normalize_label(s)]

    win_mid_x: Optional[int] = None
    if window_rect is not None:
        win_mid_x = int(window_rect[0] + (window_rect[2] - window_rect[0]) * 0.45)

    scored: List[Tuple[int, int, int, UiNode]] = []
    for node in nodes:
        if not node.enabled or node.control_type == "edit":
            continue
        x, y, w, h = node.rect
        if w < 16 or h < 10:
            continue
        # Exclude the exact search input box or anything vertically overlapping its center.
        if search_rect is not None:
            sx, sy, sw, sh = search_rect
            s_cy = sy + sh // 2
            n_cy = y + h // 2
            if abs(n_cy - s_cy) < max(10, sh // 2) and abs((x + w // 2) - (sx + sw // 2)) < max(40, sw // 2):
                continue
        if is_forbidden_call_control(node.label):
            continue

        norm = normalize_label(node.label)
        comp = _compact_alnum(node.label)
        tier: Optional[int] = None
        if norm == target_norm or comp == target_compact:
            tier = 0
        elif len(segments) >= 2 and all(seg in norm for seg in segments):
            tier = 1
        elif target_norm in norm and len(norm) <= len(target_norm) + 18:
            tier = 2
        if tier is None:
            continue

        # Prefer items in the right half of Genesys Cloud (wrap-up drawer) and below search box.
        side_rank = 0 if (win_mid_x is None or node.center[0] >= win_mid_x) else 1
        below_rank = 0 if (search_rect is None or node.center[1] >= search_rect[1] + search_rect[3] - 4) else 1
        type_rank = 0 if node.control_type == "item" else 1
        scored.append((tier, side_rank, below_rank * 2 + type_rank, node))

    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3].rect[1]))
    return scored[0][3]


@dataclass
class GenesysObservation:
    """Single poll snapshot of the Genesys Cloud window."""

    window_visible: bool = False
    window_foreground: bool = False
    on_queue: bool = False
    has_disconnect: bool = False
    has_call_controls: bool = False
    has_wrapup: bool = False
    user_interacted: bool = False
    esc_pressed: bool = False


class GenesysStateMachine:
    """Deterministic, pure-Python state machine for short-drop (1–14s) auto-wrap-up."""

    def __init__(self, config: GenesysConfig, *, monotonic_fn: Callable[[], float] = time.monotonic) -> None:
        self._cfg = config
        self._monotonic = monotonic_fn
        self.state: str = STATE_IDLE if config.enabled else STATE_DISABLED
        self._needs_initial_idle: bool = bool(config.enabled)
        self._call_seen_count: int = 0
        self._missing_count: int = 0
        self._idle_clear_count: int = 0
        self._call_started_at: float = 0.0
        self._grace_started_at: float = 0.0
        self._cooldown_until: float = 0.0
        self.last_drop_elapsed_s: float = 0.0
        self.last_reason: str = ""

    @property
    def config(self) -> GenesysConfig:
        return self._cfg

    def update_config(self, config: GenesysConfig) -> None:
        was_enabled = self._cfg.enabled
        self._cfg = config
        if not config.enabled:
            self.state = STATE_DISABLED
            self._needs_initial_idle = False
            self._call_seen_count = 0
            self._missing_count = 0
            self._idle_clear_count = 0
        elif not was_enabled and config.enabled:
            self.state = STATE_IDLE
            self._needs_initial_idle = True
            self._call_seen_count = 0
            self._missing_count = 0
            self._idle_clear_count = 0

    def elapsed_call_seconds(self) -> float:
        if self.state in (STATE_ARMED, STATE_AGENT_OWNED) and self._call_started_at > 0:
            return max(0.0, self._monotonic() - self._call_started_at)
        return 0.0

    def mark_agent_handled(self) -> None:
        """Called when the agent manually runs Silent Call wrap-up so we don't double-trigger."""
        if self.state in (STATE_ARMED, STATE_GRACE_WAIT):
            self.state = STATE_AGENT_OWNED
            self._missing_count = 0
            self.last_reason = "manual_wrap_up"

    def finish_wrap_up(self) -> None:
        now = self._monotonic()
        if not self._cfg.enabled:
            self.state = STATE_DISABLED
        else:
            self.state = STATE_COOLDOWN
            self._cooldown_until = now + self._cfg.cooldown_seconds
        self._call_seen_count = 0
        self._missing_count = 0

    def recommended_poll_ms(self) -> int:
        if self.state == STATE_DISABLED:
            return 600
        if self.state == STATE_GRACE_WAIT:
            return 80
        if self.state == STATE_ARMED:
            return 120
        if self.state == STATE_AGENT_OWNED:
            return 750
        if self.state == STATE_COOLDOWN:
            return 400
        return 250

    def step(self, obs: GenesysObservation) -> Tuple[str, str]:
        """Advance state machine by one observation; return ``(action, event_note)``."""
        now = self._monotonic()
        if not self._cfg.enabled or self.state == STATE_DISABLED:
            self.state = STATE_DISABLED
            return ACTION_NONE, ""

        # If enabled mid-call, stay hands-off until this ongoing call finishes.
        if self._needs_initial_idle:
            if not obs.window_visible:
                return ACTION_NONE, ""
            if obs.has_disconnect:
                self._needs_initial_idle = False
                self.state = STATE_AGENT_OWNED
                self._call_started_at = now
                self._idle_clear_count = 0
                return ACTION_NONE, "enabled_mid_call"
            self._needs_initial_idle = False

        if self.state == STATE_IDLE:
            if obs.window_visible and obs.has_disconnect:
                self._call_seen_count += 1
                if self._call_seen_count >= 2:
                    self.state = STATE_ARMED
                    self._call_started_at = now
                    self._missing_count = 0
                    self._call_seen_count = 0
                    return ACTION_NONE, "call_entered_armed"
            else:
                self._call_seen_count = 0
            return ACTION_NONE, ""

        if self.state == STATE_ARMED:
            elapsed = max(0.0, now - self._call_started_at)
            if elapsed > self._cfg.max_drop_seconds:
                self.state = STATE_AGENT_OWNED
                self._missing_count = 0
                self._idle_clear_count = 0
                return ACTION_NONE, f"call_agent_owned_{elapsed:.1f}s"

            # Never treat switching away to another tab or app as a call disconnect.
            if not obs.window_visible or not obs.window_foreground:
                self._missing_count = 0
                return ACTION_NONE, ""

            if obs.has_disconnect:
                self._missing_count = 0
                return ACTION_NONE, ""

            self._missing_count += 1
            if self._missing_count >= 2:
                self._missing_count = 0
                if elapsed < self._cfg.min_drop_seconds:
                    self.state = STATE_IDLE
                    return ACTION_NONE, f"ignored_flash_{elapsed:.2f}s"
                self.last_drop_elapsed_s = elapsed
                self.state = STATE_GRACE_WAIT
                self._grace_started_at = now
                return ACTION_NONE, f"call_dropped_{elapsed:.1f}s_grace"
            return ACTION_NONE, ""

        if self.state == STATE_GRACE_WAIT:
            if obs.esc_pressed:
                self.state = STATE_COOLDOWN
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_esc"
            if obs.user_interacted:
                self.state = STATE_COOLDOWN
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_user"
            if not obs.window_visible or not obs.window_foreground:
                self.state = STATE_COOLDOWN
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_focus"
            if obs.has_disconnect:
                self.state = STATE_ARMED
                self._missing_count = 0
                return ACTION_NONE, "disconnect_returned"
            if (now - self._grace_started_at) >= self._cfg.grace_delay_seconds:
                self.state = STATE_WRAPPING_UP
                return ACTION_TRIGGER_DISCONNECTED, f"trigger_disconnected_{self.last_drop_elapsed_s:.1f}s"
            return ACTION_NONE, ""

        if self.state == STATE_AGENT_OWNED:
            if obs.window_visible and not obs.has_disconnect:
                self._idle_clear_count += 1
                if obs.on_queue or self._idle_clear_count >= 3:
                    self.state = STATE_IDLE
                    self._idle_clear_count = 0
                    self._call_seen_count = 0
                    return ACTION_NONE, "call_finished_idle"
            elif obs.has_disconnect:
                self._idle_clear_count = 0
            return ACTION_NONE, ""

        if self.state == STATE_COOLDOWN:
            if now >= self._cooldown_until and not obs.has_disconnect:
                self.state = STATE_IDLE
                self._call_seen_count = 0
                return ACTION_NONE, "cooldown_done"
            return ACTION_NONE, ""

        return ACTION_NONE, ""

    def snapshot(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self._cfg.enabled),
            "dryRun": bool(self._cfg.dry_run),
            "state": self.state,
            "elapsed": round(self.elapsed_call_seconds(), 1),
            "maxDrop": round(self._cfg.max_drop_seconds, 1),
            "lastDrop": round(self.last_drop_elapsed_s, 1),
        }


@dataclass
class WrapUpResult:
    ok: bool
    mode: str  # "disconnected" | "silent"
    code: str
    method: str = ""
    message: str = ""
    dry_run: bool = False


# ---------------------------------------------------------------------------
# Windows-only UI Automation, GDI red-button check & smart wrap-up execution
# ---------------------------------------------------------------------------


def _find_genesys_window(window_filter: str) -> Tuple[int, Optional[Tuple[int, int, int, int]], bool, str]:
    """Return ``(hwnd, rect_ltrb, is_foreground, title)`` for the best matching visible window."""
    if sys.platform != "win32":
        return 0, None, False, ""
    from ctypes import wintypes
    import screen_scanner as ss

    user32, _, dwmapi = ss._win32_libs()
    own_pid = os.getpid()

    def _check_hwnd(hwnd: int) -> Optional[Tuple[int, Tuple[int, int, int, int], str]]:
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) == own_pid:
            return None
        if ss._is_window_cloaked(dwmapi, hwnd):
            return None
        title = ss._win32_read_window_text(user32, hwnd)
        if not window_title_matches(title, window_filter):
            return None
        rect = ss._get_visible_window_rect(user32, dwmapi, hwnd)
        if rect is None or (rect[2] - rect[0]) < 240 or (rect[3] - rect[1]) < 180:
            return None
        return (int(hwnd), rect, title)

    fg = int(user32.GetForegroundWindow() or 0)
    fg_match = _check_hwnd(fg)
    if fg_match is not None:
        return fg_match[0], fg_match[1], True, fg_match[2]

    found: List[Tuple[int, Tuple[int, int, int, int], str]] = []
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        hit = _check_hwnd(int(hwnd))
        if hit is not None:
            found.append(hit)
            return False
        return True

    cb = enum_proc_t(_cb)
    user32.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), 0)
    if found:
        return found[0][0], found[0][1], False, found[0][2]
    return 0, None, False, ""


def _query_window_ui_nodes(hwnd: int, *, include_text: bool = True, timeout_s: float = 0.45) -> List[UiNode]:
    """Query visible UIA nodes inside ``hwnd`` using ``screen_scanner``'s MTA worker thread."""
    if sys.platform != "win32" or not hwnd:
        return []
    import screen_scanner as ss

    def _worker() -> List[UiNode]:
        uia, automation, _err = ss._get_uia_client()
        if uia is None or automation is None:
            return []
        try:
            cache_req = automation.CreateCacheRequest()
            for prop_id in (30001, 30003, 30005, 30010, 30013, 30022, 30092):
                # BoundingRectangle, ControlType, Name, IsEnabled, HelpText, IsOffscreen, LegacyName
                cache_req.AddProperty(prop_id)
            root = automation.ElementFromHandle(int(hwnd))
            if root is None:
                return []
            ct_ids = [
                getattr(uia, "UIA_ButtonControlTypeId", 50000),
                getattr(uia, "UIA_EditControlTypeId", 50004),
                getattr(uia, "UIA_ComboBoxControlTypeId", 50003),
                getattr(uia, "UIA_ListItemControlTypeId", 50007),
                getattr(uia, "UIA_MenuItemControlTypeId", 50011),
                getattr(uia, "UIA_TabItemControlTypeId", 50019),
            ]
            if include_text:
                ct_ids.extend(
                    [
                        getattr(uia, "UIA_TextControlTypeId", 50020),
                        getattr(uia, "UIA_CustomControlTypeId", 50025),
                    ]
                )
            cond = automation.CreatePropertyCondition(30003, ct_ids[0])
            for cid in ct_ids[1:]:
                cond = automation.CreateOrCondition(cond, automation.CreatePropertyCondition(30003, cid))
            arr = root.FindAllBuildCache(getattr(uia, "TreeScope_Subtree", 7), cond, cache_req)
            if arr is None:
                return []
            total = min(int(arr.Length or 0), 1200)
            deadline = time.monotonic() + max(0.2, timeout_s - 0.05)
            out: List[UiNode] = []
            for i in range(total):
                if (i & 63) == 63 and time.monotonic() > deadline:
                    break
                el = arr.GetElement(i)
                try:
                    if bool(el.CachedIsOffscreen):
                        continue
                except Exception:
                    pass
                try:
                    rc = el.CachedBoundingRectangle
                    w = int(rc.right) - int(rc.left)
                    h = int(rc.bottom) - int(rc.top)
                    if w <= 2 or h <= 2:
                        continue
                    rect = (int(rc.left), int(rc.top), w, h)
                except Exception:
                    continue
                ct = 0
                try:
                    ct = int(el.CachedControlType or 0)
                except Exception:
                    pass
                kind = "other"
                if ct in (50000, 50019):
                    kind = "button"
                elif ct in (50003, 50004):
                    kind = "edit"
                elif ct in (50007, 50011):
                    kind = "item"
                elif ct in (50020, 50025):
                    kind = "text"
                enabled = True
                try:
                    enabled = bool(el.CachedIsEnabled)
                except Exception:
                    pass
                label = ""
                for getter in (
                    lambda e: getattr(e, "CachedName", ""),
                    lambda e: e.GetCachedPropertyValue(30092),
                    lambda e: getattr(e, "CachedHelpText", ""),
                ):
                    try:
                        val = getter(el)
                        if isinstance(val, str) and val.strip():
                            label = val.strip()
                            break
                    except Exception:
                        pass
                if label:
                    out.append(UiNode(label=label, control_type=kind, rect=rect, enabled=enabled))
            return out
        except Exception:
            return []

    try:
        return list(ss._get_uia_executor().submit(_worker).result(timeout=max(0.25, timeout_s + 0.25)))
    except Exception:
        return []


def _classify_genesys_nodes(nodes: Sequence[UiNode]) -> Dict[str, Any]:
    """Classify UIA nodes into disconnect, call controls, wrap-up, search box, done, on-queue."""
    disconnect_nodes: List[UiNode] = []
    call_control_nodes: List[UiNode] = []
    wrapup_btns: List[UiNode] = []
    search_boxes: List[UiNode] = []
    done_btns: List[UiNode] = []
    on_queue = False

    for n in nodes:
        norm = normalize_label(n.label)
        if not norm:
            continue
        if any(lbl == norm or norm.startswith(lbl + " ") for lbl in _ON_QUEUE_LABELS):
            on_queue = True
        if n.control_type in ("button", "other") and any(
            norm == lbl or norm.startswith(lbl + " ") for lbl in _DISCONNECT_LABELS
        ):
            disconnect_nodes.append(n)
            call_control_nodes.append(n)
            continue
        if n.control_type in ("button", "other") and is_forbidden_call_control(n.label):
            if any(lbl in norm for lbl in _CALL_CONTROL_LABELS):
                call_control_nodes.append(n)
            continue
        if n.control_type == "edit" and any(lbl in norm for lbl in _WRAPUP_SEARCH_LABELS):
            search_boxes.append(n)
            continue
        if n.control_type == "button" and any(norm == lbl or norm.startswith(lbl + " ") for lbl in _WRAPUP_BTN_LABELS):
            wrapup_btns.append(n)
            continue
        if n.control_type == "button" and any(norm == lbl for lbl in _DONE_BTN_LABELS):
            done_btns.append(n)

    return {
        "on_queue": on_queue,
        "disconnect": disconnect_nodes,
        "call_controls": call_control_nodes,
        "wrapup_btns": wrapup_btns,
        "search_boxes": search_boxes,
        "done_btns": done_btns,
    }


def _check_red_patch(pt: Tuple[int, int]) -> float:
    if sys.platform != "win32":
        return 0.0
    import screen_scanner as ss

    x, y = int(pt[0]), int(pt[1])
    rect = (x - _RED_PATCH_HALF, y - _RED_PATCH_HALF, x + _RED_PATCH_HALF, y + _RED_PATCH_HALF)
    bgra, w, h, _ = ss._capture_rect_bgra(rect, scale_override=1.0)
    return is_red_button_bgra(bgra, w, h)


def _poll_user_activity(
    user32: Any,
    anchor_cursor: Tuple[int, int],
    window_rect: Optional[Tuple[int, int, int, int]],
) -> Tuple[bool, bool]:
    """Return ``(esc_pressed, user_interacted)`` during GRACE_WAIT (no key logging)."""
    from ctypes import wintypes

    if not hasattr(user32, "GetAsyncKeyState"):
        return False, False
    try:
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
    except Exception:
        pass
    esc = bool(user32.GetAsyncKeyState(0x1B) & 0x8001)
    if esc:
        return True, True
    # Mouse buttons, Enter, Backspace, Tab, Space, or A-Z keys pressed while waiting.
    for vk in (0x01, 0x02, 0x08, 0x09, 0x0D, 0x20, *range(0x41, 0x5B)):
        if user32.GetAsyncKeyState(vk) & 0x8001:
            return False, True
    pt = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        cx, cy = int(pt.x), int(pt.y)
        dx = abs(cx - anchor_cursor[0])
        dy = abs(cy - anchor_cursor[1])
        if (dx * dx + dy * dy) >= (18 * 18) and window_rect is not None:
            right_zone_x = window_rect[0] + int((window_rect[2] - window_rect[0]) * 0.55)
            if cx >= right_zone_x:
                return False, True
    return False, False


def _pick_rightmost(nodes: Sequence[UiNode], window_rect: Optional[Tuple[int, int, int, int]]) -> Optional[UiNode]:
    if not nodes:
        return None
    if len(nodes) == 1 or window_rect is None:
        return nodes[0]
    mid_x = window_rect[0] + (window_rect[2] - window_rect[0]) * 0.5
    return sorted(nodes, key=lambda n: (0 if n.center[0] >= mid_x else 1, -n.center[0], n.center[1]))[0]


def run_smart_wrap_up(
    cfg: GenesysConfig,
    automator: Any,
    *,
    code: str,
    mode: str,
    allow_focus_window: bool = False,
) -> WrapUpResult:
    """Locate Genesys wrap-up search box & matching code via UIA (+ optional calibration) and select it."""
    target_code = str(code or "").strip()
    if not target_code:
        return WrapUpResult(ok=False, mode=mode, code="", message="Wrap-up code text is empty.")
    if sys.platform != "win32":
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Windows only.")

    import screen_scanner as ss

    hwnd, wrect, is_fg, _title = _find_genesys_window(cfg.window_filter)
    if not hwnd or wrect is None:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message=f"Genesys window matching '{cfg.window_filter}' not visible.",
        )
    if not is_fg:
        if allow_focus_window:
            try:
                user32, _, _ = ss._win32_libs()
                user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
                user32.SetForegroundWindow.restype = ctypes.c_int
                user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                time.sleep(0.10)
            except Exception:
                pass
        else:
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window is not active.")

    nodes = _query_window_ui_nodes(hwnd, include_text=True, timeout_s=0.55)
    info = _classify_genesys_nodes(nodes)
    forbidden_rects = [n.rect for n in info["call_controls"]]
    search_node = _pick_rightmost(info["search_boxes"], wrect)
    wrapup_btn = _pick_rightmost(info["wrapup_btns"], wrect)

    if cfg.dry_run:
        return WrapUpResult(
            ok=True,
            mode=mode,
            code=target_code,
            method="dry_run",
            dry_run=True,
            message=(
                f"Dry-run: would select '{target_code}' "
                f"(search={'uia' if search_node else ('cal' if cfg.search_box_pt else 'none')}, "
                f"wrapup={'uia' if wrapup_btn else ('cal' if cfg.wrapup_btn_pt else 'none')})"
            ),
        )

    def _safe_click(pt: Tuple[int, int]) -> bool:
        if is_point_near_forbidden(pt, forbidden_rects, disconnect_pt=cfg.disconnect_pt):
            return False
        automator.click("left", double=False, x=int(pt[0]), y=int(pt[1]))
        return True

    # Step 1: Open Wrap-up drawer if search box is not already visible.
    if search_node is None:
        open_pt = wrapup_btn.center if wrapup_btn is not None else cfg.wrapup_btn_pt
        if open_pt is not None:
            if not _safe_click(open_pt):
                return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
            deadline = time.monotonic() + 0.55
            while time.monotonic() < deadline:
                time.sleep(0.10)
                nodes = _query_window_ui_nodes(hwnd, include_text=True, timeout_s=0.45)
                info = _classify_genesys_nodes(nodes)
                forbidden_rects = [n.rect for n in info["call_controls"]]
                search_node = _pick_rightmost(info["search_boxes"], wrect)
                if search_node is not None:
                    break

    # Step 2: Click the Find wrap-up code search box & type the exact target code.
    if search_node is None and (wrapup_btn is not None or cfg.wrapup_btn_pt is not None):
        right_x = wrect[0] + int((wrect[2] - wrect[0]) * 0.55)
        body_y = wrect[1] + 140
        right_edits = [
            n
            for n in nodes
            if n.enabled
            and n.control_type == "edit"
            and n.center[0] >= right_x
            and n.center[1] >= body_y
            and not is_forbidden_call_control(n.label)
            and any(k in normalize_label(n.label) for k in ("search", "find", "select", "filter", "code", "بحث", "اختر"))
        ]
        if right_edits:
            right_edits.sort(key=lambda n: n.rect[1])
            search_node = right_edits[0]
    search_pt = search_node.center if search_node is not None else cfg.search_box_pt
    search_rect = search_node.rect if search_node is not None else (
        (search_pt[0] - 80, search_pt[1] - 14, 160, 28) if search_pt is not None else None
    )
    if search_pt is None:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message="Wrap-up search box not found (open Wrap-up or calibrate once in Desktop).",
        )
    if not _safe_click(search_pt):
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    time.sleep(0.05)
    automator.hotkey(["ctrl", "a"])
    time.sleep(0.03)
    automator.type_text(target_code)

    # Step 3: Wait for filtered suggestion list and click the exact matching option.
    matched_node: Optional[UiNode] = None
    deadline = time.monotonic() + 0.80
    while time.monotonic() < deadline:
        time.sleep(0.12)
        nodes = _query_window_ui_nodes(hwnd, include_text=True, timeout_s=0.45)
        matched_node = find_best_matching_suggestion(
            nodes,
            target_code,
            search_rect=search_rect,
            window_rect=wrect,
        )
        if matched_node is not None:
            break

    method = "uia" if search_node is not None else "calibrated"
    if matched_node is not None:
        if not _safe_click(matched_node.center):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    elif cfg.suggestion_pt is not None:
        method = f"{method}+cal_item"
        if not _safe_click(cfg.suggestion_pt):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    else:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message=f"Typed '{target_code}', but matching suggestion was not found automatically.",
        )

    # Step 4: Optional Done button click (Genesys Cloud auto-saves selected wrap-up codes).
    if cfg.auto_click_done:
        time.sleep(0.12)
        done_nodes = _classify_genesys_nodes(_query_window_ui_nodes(hwnd, include_text=False, timeout_s=0.40))["done_btns"]
        done_btn = _pick_rightmost(done_nodes, wrect)
        done_pt = done_btn.center if done_btn is not None else cfg.done_btn_pt
        if done_pt is not None:
            _safe_click(done_pt)

    return WrapUpResult(
        ok=True,
        mode=mode,
        code=target_code,
        method=method,
        message=f"Selected wrap-up: {target_code}",
    )


class GenesysWatcherService:
    """Background daemon thread running ``GenesysStateMachine`` against Genesys Cloud."""

    def __init__(
        self,
        config: GenesysConfig,
        automator: Any,
        *,
        on_state_changed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_wrap_result: Optional[Callable[[WrapUpResult], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._sm = GenesysStateMachine(config)
        self._automator = automator
        self._on_state_changed = on_state_changed
        self._on_log = on_log
        self._on_wrap_result = on_wrap_result
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._grace_anchor: Optional[Tuple[int, int]] = None
        self._last_emitted_state: str = ""
        self._last_emitted_enabled: Optional[bool] = None
        self._last_emitted_sec: int = -1

    @property
    def state_name(self) -> str:
        with self._lock:
            return self._sm.state

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._sm.config.enabled

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self._sm.snapshot()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="zoltool-genesys", daemon=True)
        self._thread.start()
        self._emit_state(force=True)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def update_config(self, config: GenesysConfig) -> None:
        with self._lock:
            self._sm.update_config(config)
            self._grace_anchor = None
        self._wake_event.set()
        self._emit_state(force=True)

    def trigger_manual_wrap_up(self, *, mode: str = "silent", on_done: Optional[Callable[[WrapUpResult], None]] = None) -> None:
        """Run Silent Call (or Disconnected Call) wrap-up asynchronously without blocking Qt/BT."""
        with self._lock:
            cfg = GenesysConfig.from_dict(self._sm.config.to_dict())
            self._sm.mark_agent_handled()
        code = cfg.silent_code if mode == "silent" else cfg.disconnected_code

        def _exec() -> None:
            res = run_smart_wrap_up(cfg, self._automator, code=code, mode=mode, allow_focus_window=True)
            if self._on_wrap_result is not None:
                try:
                    self._on_wrap_result(res)
                except Exception:
                    pass
            if on_done is not None:
                try:
                    on_done(res)
                except Exception:
                    pass
            self._emit_state(force=True)

        threading.Thread(target=_exec, name=f"zoltool-wrap-{mode}", daemon=True).start()

    def _emit_log(self, msg: str) -> None:
        if msg and self._on_log is not None:
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _emit_state(self, *, force: bool = False) -> None:
        snap = self.snapshot()
        sec = int(snap["elapsed"]) if snap["state"] == STATE_ARMED else -1
        if (
            not force
            and snap["state"] == self._last_emitted_state
            and snap["enabled"] == self._last_emitted_enabled
            and sec == self._last_emitted_sec
        ):
            return
        self._last_emitted_state = snap["state"]
        self._last_emitted_enabled = bool(snap["enabled"])
        self._last_emitted_sec = sec
        if self._on_state_changed is not None:
            try:
                self._on_state_changed(snap)
            except Exception:
                pass

    def _observe(self, cfg: GenesysConfig, in_grace: bool) -> GenesysObservation:
        if sys.platform != "win32":
            return GenesysObservation()
        from ctypes import wintypes
        import screen_scanner as ss

        hwnd, wrect, is_fg, _title = _find_genesys_window(cfg.window_filter)
        if not hwnd or wrect is None:
            self._grace_anchor = None
            return GenesysObservation(window_visible=False, window_foreground=False)

        esc_pressed = False
        user_interacted = False
        if in_grace and is_fg:
            user32, _, _ = ss._win32_libs()
            if self._grace_anchor is None:
                pt = wintypes.POINT()
                if user32.GetCursorPos(ctypes.byref(pt)):
                    self._grace_anchor = (int(pt.x), int(pt.y))
                else:
                    self._grace_anchor = (0, 0)
                # Clear stale GetAsyncKeyState latch bits on first entry to grace wait.
                if hasattr(user32, "GetAsyncKeyState"):
                    try:
                        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
                        user32.GetAsyncKeyState.restype = ctypes.c_short
                    except Exception:
                        pass
                    for vk in (0x01, 0x02, 0x08, 0x09, 0x0D, 0x1B, 0x20, *range(0x41, 0x5B)):
                        user32.GetAsyncKeyState(vk)
            else:
                esc_pressed, user_interacted = _poll_user_activity(user32, self._grace_anchor, wrect)
        else:
            self._grace_anchor = None

        red_ok = False
        if is_fg and cfg.disconnect_pt is not None:
            red_ok = _check_red_patch(cfg.disconnect_pt) >= _RED_RATIO_THRESHOLD

        nodes = _query_window_ui_nodes(hwnd, include_text=True, timeout_s=0.32)
        info = _classify_genesys_nodes(nodes)
        uia_disc = bool(info["disconnect"])
        return GenesysObservation(
            window_visible=True,
            window_foreground=is_fg,
            on_queue=bool(info["on_queue"]),
            has_disconnect=(uia_disc or red_ok),
            has_call_controls=bool(info["call_controls"]),
            has_wrapup=bool(info["wrapup_btns"] or info["search_boxes"]),
            user_interacted=user_interacted,
            esc_pressed=esc_pressed,
        )

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                cfg = GenesysConfig.from_dict(self._sm.config.to_dict())
                state = self._sm.state
                poll_ms = self._sm.recommended_poll_ms()

            if not cfg.enabled or state == STATE_DISABLED:
                self._wake_event.wait(timeout=0.6)
                self._wake_event.clear()
                continue

            obs = self._observe(cfg, in_grace=(state == STATE_GRACE_WAIT))
            with self._lock:
                action, note = self._sm.step(obs)
                poll_ms = self._sm.recommended_poll_ms()

            if note:
                self._emit_log(f"[Genesys] {note}")
            self._emit_state(force=False)

            if action == ACTION_TRIGGER_DISCONNECTED:
                res = run_smart_wrap_up(
                    cfg,
                    self._automator,
                    code=cfg.disconnected_code,
                    mode="disconnected",
                    allow_focus_window=False,
                )
                with self._lock:
                    self._sm.finish_wrap_up()
                if self._on_wrap_result is not None:
                    try:
                        self._on_wrap_result(res)
                    except Exception:
                        pass
                self._emit_state(force=True)

            self._wake_event.wait(timeout=max(0.05, poll_ms / 1000.0))
            self._wake_event.clear()
