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
_LEGACY_WINDOW_FILTER = "Genesys, PureCloud, Workspace"
DEFAULT_WINDOW_FILTER = "Genesys, PureCloud, Pure.Cloud, MyPureCloud, Workspace"

_BROWSER_EXES = frozenset(
    {
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "browser.exe",
        "arc.exe",
    }
)

_WRAP_LOCK = threading.Lock()
_POLL_WORKER_LOCK = threading.Lock()
_POLL_WORKER: Any = None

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
_WRAPUP_BTN_LABELS = (
    "wrap up",
    "wrap up codes",
    "add wrap up",
    "after call work",
    "acw",
    "wrap up code",
    "التصنيف",
)
_WRAPUP_SEARCH_LABELS = (
    "find wrap up code",
    "find a wrap up code",
    "select a wrap up code",
    "select wrap up code",
    "choose a wrap up code",
    "choose wrap up code",
    "search wrap up",
    "filter wrap up",
    "enter wrap up",
    "wrap up code",
    "wrap up codes",
    "add wrap up code",
    "ابحث عن التصنيف",
    "اختر التصنيف",
)
_DONE_BTN_LABELS = ("done", "complete wrap up", "save wrap up", "save", "تم", "حفظ")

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
    manual_points: bool = False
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
            "manualPoints": bool(self.manual_points),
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
            window_filter=(
                DEFAULT_WINDOW_FILTER
                if str(data.get("windowFilter", data.get("window_filter", DEFAULT_WINDOW_FILTER)) or "").strip()
                == _LEGACY_WINDOW_FILTER
                else (
                    str(data.get("windowFilter", data.get("window_filter", DEFAULT_WINDOW_FILTER)) or "").strip()
                    or DEFAULT_WINDOW_FILTER
                )
            ),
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
            manual_points=bool(data.get("manualPoints", data.get("manual_points", False))),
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


def is_disconnect_control_label(label: str | None) -> bool:
    """Recognize call-control labels/automation IDs, never wrap-up code text."""
    raw = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(label or ""))
    norm = normalize_label(_NON_ALNUM_RE.sub(" ", raw))
    if not norm or any(word in norm.split() for word in ("service", "wrap", "disconnected")):
        return False
    padded = f" {norm} "
    return any(f" {lbl} " in padded for lbl in _DISCONNECT_LABELS)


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
        if not norm or not comp:
            continue
        raw_stripped = node.label.strip()
        is_truncated = raw_stripped.endswith("...") or raw_stripped.endswith("…")
        tier: Optional[int] = None
        if norm == target_norm or comp == target_compact:
            tier = 0
        elif len(segments) >= 2 and all(seg in norm for seg in segments):
            tier = 1
        elif target_norm in norm and len(norm) <= len(target_norm) + 24:
            tier = 2
        elif is_truncated and len(comp) >= 12 and target_compact.startswith(comp):
            tier = 3
        elif len(segments) >= 2 and segments[-1] in norm and len(segments[-1]) >= 8 and segments[0][:10] in norm:
            tier = 4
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
    uia_timed_out: bool = False


class GenesysStateMachine:
    """Deterministic, pure-Python state machine for short-drop (1–14s) auto-wrap-up."""

    def __init__(self, config: GenesysConfig, *, monotonic_fn: Callable[[], float] = time.monotonic) -> None:
        # The UI edits its config object in place. Keep an owned snapshot so
        # enable/disable transitions cannot be hidden by aliasing.
        self._cfg = GenesysConfig.from_dict(config.to_dict())
        self._monotonic = monotonic_fn
        self.state: str = STATE_IDLE if config.enabled else STATE_DISABLED
        self._needs_initial_idle: bool = bool(config.enabled)
        self._call_seen_count: int = 0
        self._missing_count: int = 0
        self._idle_clear_count: int = 0
        self._call_started_at: float = 0.0
        self._first_seen_at: Optional[float] = None
        self._first_missing_at: Optional[float] = None
        self._grace_started_at: float = 0.0
        self._cooldown_until: float = 0.0
        self.last_drop_elapsed_s: float = 0.0
        self.last_reason: str = ""

    @property
    def config(self) -> GenesysConfig:
        return self._cfg

    def update_config(self, config: GenesysConfig) -> None:
        was_enabled = self._cfg.enabled
        self._cfg = GenesysConfig.from_dict(config.to_dict())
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
        # The completed operation already followed a confirmed disappearance.
        self._idle_clear_count = 1

    def recommended_poll_ms(self) -> int:
        if self.state == STATE_DISABLED:
            return 800
        if self.state == STATE_GRACE_WAIT:
            return 100
        if self.state == STATE_ARMED:
            return 150
        if self.state == STATE_AGENT_OWNED:
            return 1200
        if self.state == STATE_COOLDOWN:
            return 200
        return 200

    def step(self, obs: GenesysObservation) -> Tuple[str, str]:
        """Advance state machine by one observation; return ``(action, event_note)``."""
        now = self._monotonic()
        if not self._cfg.enabled or self.state == STATE_DISABLED:
            self.state = STATE_DISABLED
            return ACTION_NONE, ""

        # Never treat a busy/timed-out browser UIA poll as "Disconnect disappeared" or "call ended".
        if obs.uia_timed_out:
            return ACTION_NONE, ""

        # If enabled mid-call, stay hands-off until this ongoing call finishes.
        if self._needs_initial_idle:
            if not obs.window_visible or not obs.window_foreground:
                return ACTION_NONE, ""
            if obs.has_disconnect:
                self._needs_initial_idle = False
                self.state = STATE_AGENT_OWNED
                self._call_started_at = now
                self._idle_clear_count = 0
                return ACTION_NONE, "enabled_mid_call"
            self._needs_initial_idle = False

        if self.state == STATE_IDLE:
            if obs.window_visible and obs.window_foreground and obs.has_disconnect:
                if self._call_seen_count == 0:
                    self._first_seen_at = now
                self._call_seen_count += 1
                if self._call_seen_count >= 2:
                    self.state = STATE_ARMED
                    self._call_started_at = self._first_seen_at if self._first_seen_at is not None else now
                    self._first_seen_at = None
                    self._first_missing_at = None
                    self._missing_count = 0
                    self._call_seen_count = 0
                    return ACTION_NONE, "call_entered_armed"
            else:
                self._call_seen_count = 0
                self._first_seen_at = None
            return ACTION_NONE, ""

        if self.state == STATE_ARMED:
            # Use the first missing sample as the drop time, not the confirmation poll.
            drop_time = self._first_missing_at if not obs.has_disconnect and self._first_missing_at is not None else now
            elapsed = max(0.0, drop_time - self._call_started_at)
            if elapsed > self._cfg.max_drop_seconds:
                self.state = STATE_AGENT_OWNED
                self._missing_count = 0
                self._idle_clear_count = 0
                return ACTION_NONE, f"call_agent_owned_{elapsed:.1f}s"

            # Never treat switching away to another tab or app as a call disconnect.
            if not obs.window_visible or not obs.window_foreground:
                self._missing_count = 0
                self._first_missing_at = None
                return ACTION_NONE, ""

            if obs.has_disconnect:
                self._missing_count = 0
                self._first_missing_at = None
                return ACTION_NONE, ""

            if self._missing_count == 0:
                self._first_missing_at = now
            self._missing_count += 1
            if self._missing_count >= 2:
                self._missing_count = 0
                self._first_missing_at = None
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
                self._idle_clear_count = 0
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_esc"
            if obs.user_interacted:
                self.state = STATE_COOLDOWN
                self._idle_clear_count = 0
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_user"
            if not obs.window_visible or not obs.window_foreground:
                self.state = STATE_COOLDOWN
                self._idle_clear_count = 0
                self._cooldown_until = now + self._cfg.cooldown_seconds
                return ACTION_NONE, "grace_cancelled_focus"
            if obs.has_disconnect:
                self.state = STATE_ARMED
                self._missing_count = 0
                return ACTION_NONE, "disconnect_returned"
            # Calibrated sequences need a short grace period for brief ACW windows.
            # Smart detection keeps the configured delay unchanged.
            grace = min(self._cfg.grace_delay_seconds, 0.30) if self._cfg.manual_points else self._cfg.grace_delay_seconds
            if (now - self._grace_started_at) >= grace:
                self.state = STATE_WRAPPING_UP
                return ACTION_TRIGGER_DISCONNECTED, f"trigger_disconnected_{self.last_drop_elapsed_s:.1f}s"
            return ACTION_NONE, ""

        if self.state == STATE_AGENT_OWNED:
            # Background observations do not inspect call controls and cannot prove
            # that a manually handled call has ended.
            if not obs.window_visible or not obs.window_foreground:
                self._idle_clear_count = 0
                return ACTION_NONE, ""
            if not obs.has_disconnect:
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
            if obs.window_visible and obs.window_foreground and not obs.has_disconnect:
                self._idle_clear_count += 1
                if obs.on_queue or self._idle_clear_count >= 2 or now >= self._cooldown_until:
                    self.state = STATE_IDLE
                    self._call_seen_count = 0
                    self._idle_clear_count = 0
                    return ACTION_NONE, "cooldown_done"
            elif obs.has_disconnect:
                self._idle_clear_count = 0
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
    automatic: bool = False


# ---------------------------------------------------------------------------
# Windows-only UI Automation, GDI red-button check & smart wrap-up execution
# ---------------------------------------------------------------------------


def _is_browser_exe(exe_name: str) -> bool:
    return str(exe_name or "").strip().lower() in _BROWSER_EXES


def select_best_genesys_window_candidate(
    candidates: Sequence[Tuple[int, Tuple[int, int, int, int], bool, str, str]],
    window_filter: str,
    *,
    allow_browser_fallback: bool = False,
) -> Optional[Tuple[int, Tuple[int, int, int, int], bool, str, bool]]:
    """Pick the best visible Genesys window from ``(hwnd, rect, is_fg, title, exe_name)`` rows."""
    matched: List[Tuple[int, int, int, Tuple[int, int, int, int], bool, str, bool]] = []
    browsers: List[Tuple[int, int, int, Tuple[int, int, int, int], bool, str, bool]] = []
    for idx, (hwnd, rect, is_fg, title, exe_name) in enumerate(candidates):
        is_browser = _is_browser_exe(exe_name)
        if window_title_matches(title, window_filter):
            rank = (0 if is_fg else 2) + (0 if is_browser else 1)
            matched.append((rank, idx, int(hwnd), rect, bool(is_fg), str(title), is_browser))
        elif is_browser:
            rank = 0 if is_fg else 1
            browsers.append((rank, idx, int(hwnd), rect, bool(is_fg), str(title), True))
    if matched:
        matched.sort(key=lambda r: (r[0], r[1]))
        top = matched[0]
        return (top[2], top[3], top[4], top[5], top[6])
    if allow_browser_fallback and browsers:
        browsers.sort(key=lambda r: (r[0], r[1]))
        top = browsers[0]
        return (top[2], top[3], top[4], top[5], top[6])
    return None


def _get_poll_worker() -> Any:
    global _POLL_WORKER
    with _POLL_WORKER_LOCK:
        if _POLL_WORKER is None:
            import screen_scanner as ss

            _POLL_WORKER = ss._SingleSlotWorker("zoltool-genesys-uia", max_recycles=6)
        return _POLL_WORKER


def _find_genesys_window(
    window_filter: str,
    *,
    allow_browser_fallback: bool = False,
) -> Tuple[int, Optional[Tuple[int, int, int, int]], bool, str]:
    """Return ``(hwnd, rect_ltrb, is_foreground, title)`` for the best matching visible window."""
    if sys.platform != "win32":
        return 0, None, False, ""
    from ctypes import wintypes
    import screen_scanner as ss

    user32, _, dwmapi = ss._win32_libs()
    own_pid = os.getpid()
    fg = int(user32.GetForegroundWindow() or 0)

    def _inspect_hwnd(hwnd: int) -> Optional[Tuple[int, Tuple[int, int, int, int], bool, str, str]]:
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) == own_pid:
            return None
        if ss._is_window_cloaked(dwmapi, hwnd):
            return None
        title = ss._win32_read_window_title_fast(user32, hwnd)
        is_match = window_title_matches(title, window_filter)
        if not is_match and not allow_browser_fallback:
            return None
        rect = ss._get_visible_window_rect(user32, dwmapi, hwnd)
        if rect is None or (rect[2] - rect[0]) < 240 or (rect[3] - rect[1]) < 180:
            return None
        exe_name = ss.get_process_basename(hwnd)
        if not is_match and not _is_browser_exe(exe_name):
            return None
        return (int(hwnd), rect, int(hwnd) == fg, title, exe_name)

    fg_hit = _inspect_hwnd(fg)
    if fg_hit is not None and window_title_matches(fg_hit[3], window_filter):
        return fg_hit[0], fg_hit[1], True, fg_hit[3]

    candidates: List[Tuple[int, Tuple[int, int, int, int], bool, str, str]] = []
    if fg_hit is not None:
        candidates.append(fg_hit)
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        ih = int(hwnd)
        if ih == fg:
            return True
        hit = _inspect_hwnd(ih)
        if hit is not None:
            candidates.append(hit)
            if len(candidates) >= 12:
                return False
        return True

    cb = enum_proc_t(_cb)
    user32.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), 0)
    chosen = select_best_genesys_window_candidate(
        candidates,
        window_filter,
        allow_browser_fallback=allow_browser_fallback,
    )
    if chosen is not None:
        return chosen[0], chosen[1], chosen[2], chosen[3]
    return 0, None, False, ""


def _query_window_ui_nodes_ex(
    hwnd: int,
    *,
    mode: str = "wrapup",
    include_text: bool = True,
    timeout_s: float = 0.90,
    window_rect: Optional[Tuple[int, int, int, int]] = None,
    use_poll_worker: bool = False,
    skip_if_busy: bool = False,
) -> Tuple[List[UiNode], bool]:
    """Query UIA nodes inside ``hwnd``. Returns ``(nodes, timed_out_or_busy)``."""
    if sys.platform != "win32" or not hwnd:
        return [], False
    import screen_scanner as ss

    is_poll = mode == "poll"
    max_nodes = 1200 if is_poll else 3000

    def _worker() -> List[UiNode]:
        uia, automation, _err = ss._get_uia_client()
        if uia is None or automation is None:
            raise RuntimeError("UI Automation unavailable")
        try:
            cache_req = automation.CreateCacheRequest()
            prop_ids = [30001, 30003, 30005, 30010, 30011, 30013, 30022, 30092]
            # Icon-only call controls often expose their description through
            # accessibility properties rather than their visible name.
            prop_ids.extend([30026, 30045, 30094, 30159])
            for prop_id in prop_ids:
                try:
                    cache_req.AddProperty(prop_id)
                except Exception:
                    pass
            root = automation.ElementFromHandle(int(hwnd))
            if root is None:
                if is_poll:
                    raise RuntimeError("UI Automation root unavailable")
                return []
            if is_poll:
                ct_ids = [getattr(uia, "UIA_ButtonControlTypeId", 50000),
                          getattr(uia, "UIA_ImageControlTypeId", 50006),
                          getattr(uia, "UIA_CustomControlTypeId", 50025)]
            else:
                ct_ids = [
                    getattr(uia, "UIA_EditControlTypeId", 50004),
                    getattr(uia, "UIA_ComboBoxControlTypeId", 50003),
                    getattr(uia, "UIA_ButtonControlTypeId", 50000),
                    getattr(uia, "UIA_ListItemControlTypeId", 50007),
                    getattr(uia, "UIA_MenuItemControlTypeId", 50011),
                    getattr(uia, "UIA_TabItemControlTypeId", 50019),
                    getattr(uia, "UIA_TreeItemControlTypeId", 50024),
                    getattr(uia, "UIA_DataItemControlTypeId", 50029),
                    getattr(uia, "UIA_HyperlinkControlTypeId", 50005),
                ]
                if include_text:
                    ct_ids.append(getattr(uia, "UIA_TextControlTypeId", 50020))
            cond = automation.CreatePropertyCondition(30003, ct_ids[0])
            for cid in ct_ids[1:]:
                cond = automation.CreateOrCondition(cond, automation.CreatePropertyCondition(30003, cid))
            arr = root.FindAllBuildCache(getattr(uia, "TreeScope_Subtree", 7), cond, cache_req)
            if arr is None:
                if is_poll:
                    raise RuntimeError("UI Automation query unavailable")
                return []
            available = int(arr.Length or 0)
            total = min(available, max_nodes)
            incomplete = available > max_nodes
            deadline = time.monotonic() + max(0.2, timeout_s - 0.05)
            out: List[UiNode] = []
            for i in range(total):
                if (i & 63) == 63 and time.monotonic() > deadline:
                    incomplete = True
                    break
                el = arr.GetElement(i)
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
                if ct in (50000, 50019, 50005):
                    kind = "button"
                elif ct in (50003, 50004):
                    kind = "edit"
                elif ct in (50007, 50011, 50024, 50029):
                    kind = "item"
                elif ct in (50020, 50025) and not is_poll:
                    kind = "text"
                offscreen = False
                try:
                    offscreen = bool(el.CachedIsOffscreen)
                except Exception:
                    pass
                if offscreen:
                    if is_poll or window_rect is None:
                        continue
                    cx = rect[0] + rect[2] // 2
                    cy = rect[1] + rect[3] // 2
                    if not (window_rect[0] - 8 <= cx <= window_rect[2] + 8 and window_rect[1] - 8 <= cy <= window_rect[3] + 8):
                        continue
                enabled = True
                try:
                    enabled = bool(el.CachedIsEnabled)
                except Exception:
                    pass
                parts: List[str] = []
                getters = [
                    lambda e: getattr(e, "CachedName", ""),
                    lambda e: getattr(e, "CachedAutomationId", ""),
                    lambda e: e.GetCachedPropertyValue(30011),
                    lambda e: e.GetCachedPropertyValue(30092),
                    lambda e: getattr(e, "CachedHelpText", ""),
                ]
                getters.extend([
                    lambda e: e.GetCachedPropertyValue(30045),
                    lambda e: e.GetCachedPropertyValue(30094),
                    lambda e: e.GetCachedPropertyValue(30159),
                    lambda e: e.GetCachedPropertyValue(30026),
                ])
                for getter in getters:
                    try:
                        val = getter(el)
                        if isinstance(val, str):
                            sv = val.strip()
                            if sv and sv not in parts:
                                parts.append(sv)
                                if len(parts) >= 6:
                                    break
                    except Exception:
                        pass
                # Preserve a control's accessible label/ID even if another property
                # contains a generic name first (e.g. "Call" + "disconnectButton").
                label = next((p for p in parts if is_disconnect_control_label(p)), " ".join(parts))
                if label or (not is_poll and kind == "edit" and w >= 60 and 18 <= h <= 72):
                    out.append(UiNode(label=label, control_type=kind, rect=rect, enabled=enabled))
            if is_poll and incomplete and not any(is_disconnect_control_label(n.label) for n in out):
                raise RuntimeError("Incomplete UI Automation poll")
            return out
        except Exception:
            if is_poll:
                raise
            return []

    wait_s = max(0.25, float(timeout_s) + 0.15)
    try:
        if use_poll_worker:
            res = _get_poll_worker().run(
                _worker,
                timeout_s=wait_s,
                skip_if_busy=skip_if_busy,
                recycle_on_timeout=True,
            )
        else:
            res = ss.run_uia_task(_worker, timeout_s=wait_s, skip_if_busy=skip_if_busy)
        return list(res), False
    except TimeoutError:
        return [], True
    except Exception:
        return [], is_poll


def _query_window_ui_nodes(hwnd: int, *, include_text: bool = True, timeout_s: float = 0.65) -> List[UiNode]:
    """Query visible UIA nodes inside ``hwnd`` using the guarded MTA worker."""
    nodes, _ = _query_window_ui_nodes_ex(hwnd, mode="wrapup", include_text=include_text, timeout_s=timeout_s)
    return nodes


def _classify_genesys_nodes(nodes: Sequence[UiNode]) -> Dict[str, Any]:
    """Classify UIA nodes into disconnect, call controls, wrap-up, search box, done, on-queue."""
    disconnect_nodes: List[UiNode] = []
    call_control_nodes: List[UiNode] = []
    wrapup_btns: List[UiNode] = []
    search_boxes: List[UiNode] = []
    unlabeled_edits: List[UiNode] = []
    wrapup_headings: List[UiNode] = []
    done_btns: List[UiNode] = []
    on_queue = False

    for n in nodes:
        _, _, nw, nh = n.rect
        is_button_sized = nw <= 340 and nh <= 160
        norm = normalize_label(n.label)
        if not norm:
            if n.control_type == "edit" and n.enabled:
                unlabeled_edits.append(n)
            continue
        if any(lbl == norm or norm.startswith(lbl + " ") for lbl in _ON_QUEUE_LABELS):
            on_queue = True
        if n.enabled and n.control_type in ("button", "other") and is_button_sized and is_disconnect_control_label(n.label):
            disconnect_nodes.append(n)
            call_control_nodes.append(n)
            continue
        if n.control_type in ("button", "other") and is_button_sized and is_forbidden_call_control(n.label):
            if any(lbl in norm for lbl in _CALL_CONTROL_LABELS):
                call_control_nodes.append(n)
            continue
        if n.enabled and n.control_type == "edit" and any(lbl in norm for lbl in _WRAPUP_SEARCH_LABELS):
            search_boxes.append(n)
            continue
        if n.control_type == "button" and (
            any(norm == lbl or norm.startswith(lbl + " ") for lbl in _WRAPUP_BTN_LABELS)
            or ("wrap up" in norm and len(norm) <= 36)
        ):
            wrapup_btns.append(n)
            continue
        if n.control_type == "text" and ("wrap up" in norm or "التصنيف" in norm) and len(norm) <= 40:
            wrapup_headings.append(n)
            continue
        if n.control_type == "button" and any(norm == lbl for lbl in _DONE_BTN_LABELS):
            done_btns.append(n)

    return {
        "on_queue": on_queue,
        "disconnect": disconnect_nodes,
        "call_controls": call_control_nodes,
        "wrapup_btns": wrapup_btns,
        "search_boxes": search_boxes,
        "unlabeled_edits": unlabeled_edits,
        "wrapup_headings": wrapup_headings,
        "done_btns": done_btns,
    }


def _check_red_patch(pt: Tuple[int, int]) -> float:
    if sys.platform != "win32":
        return 0.0
    import screen_scanner as ss

    x, y = int(pt[0]), int(pt[1])
    rect = (x - _RED_PATCH_HALF, y - _RED_PATCH_HALF, x + _RED_PATCH_HALF, y + _RED_PATCH_HALF)
    bgra, w, h, _ = ss._capture_rect_bgra(rect, scale_override=1.0)
    if w <= 0 or h <= 0 or len(bgra) != w * h * 4:
        raise RuntimeError("Disconnect button capture unavailable")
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
    esc = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
    if esc:
        return True, True
    # Mouse buttons, Enter, Backspace, Tab, Space, or A-Z keys currently held while waiting.
    for vk in (0x01, 0x02, 0x08, 0x09, 0x0D, 0x20, *range(0x41, 0x5B)):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            return False, True
    pt = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        cx, cy = int(pt.x), int(pt.y)
        dx = abs(cx - anchor_cursor[0])
        dy = abs(cy - anchor_cursor[1])
        if (dx * dx + dy * dy) >= (28 * 28) and window_rect is not None:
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


def _ocr_find_node(
    rect_ltrb: Tuple[int, int, int, int],
    labels: Sequence[str],
    *,
    kind: str,
    scale: float = 1.85,
    timeout_s: float = 1.8,
) -> Optional[UiNode]:
    if sys.platform != "win32":
        return None
    import screen_scanner as ss

    for inv in (False, True):
        lines = ss.ocr_rect_lines(rect_ltrb, scale=scale, timeout_s=timeout_s, invert=inv)
        if not lines:
            continue
        for ltext, lrect in lines:
            norm = normalize_label(ltext)
            if not norm or is_forbidden_call_control(ltext):
                continue
            if any(lbl in norm for lbl in labels):
                return UiNode(label=ltext, control_type=kind, rect=lrect, enabled=True)
    return None


def _pick_right_pane_edit(
    nodes: Sequence[UiNode],
    info: Dict[str, Any],
    wrect: Tuple[int, int, int, int],
) -> Optional[UiNode]:
    right_x = wrect[0] + int((wrect[2] - wrect[0]) * 0.50)
    body_y = wrect[1] + 115
    labeled = [
        n
        for n in nodes
        if n.enabled
        and n.control_type == "edit"
        and n.center[0] >= right_x
        and n.center[1] >= body_y
        and not is_forbidden_call_control(n.label)
        and any(
            k in normalize_label(n.label)
            for k in ("search", "find", "select", "filter", "choose", "wrap up", "code", "بحث", "اختر", "التصنيف")
        )
    ]
    if labeled:
        labeled.sort(key=lambda n: (0 if n.control_type == "edit" else 1, -n.center[0], n.rect[1]))
        return labeled[0]
    headings = [h for h in info.get("wrapup_headings", ()) if h.center[0] >= right_x and h.center[1] >= body_y - 30]
    unlabeled = [
        n
        for n in info.get("unlabeled_edits", ())
        if n.center[0] >= right_x and n.center[1] >= body_y and n.rect[2] >= 90
    ]
    if headings and unlabeled:
        hy = min(h.rect[1] for h in headings)
        below = [n for n in unlabeled if n.rect[1] >= hy - 10]
        if below:
            below.sort(key=lambda n: n.rect[1])
            return below[0]
    return None


def _run_smart_wrap_up_locked(
    cfg: GenesysConfig,
    automator: Any,
    *,
    target_code: str,
    mode: str,
    allow_focus_window: bool,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> WrapUpResult:
    import screen_scanner as ss

    allow_fallback = bool(allow_focus_window or mode == "silent")
    hwnd, wrect, is_fg, title = _find_genesys_window(cfg.window_filter, allow_browser_fallback=allow_fallback)
    if not hwnd or wrect is None:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message=f"Genesys window matching '{cfg.window_filter}' not visible.",
        )
    short_title = (title or "window")[:42]
    user32, _, _ = ss._win32_libs()
    if not is_fg:
        if allow_focus_window:
            try:
                user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
                user32.ShowWindow.restype = ctypes.c_int
                user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
                user32.BringWindowToTop.restype = ctypes.c_int
                user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
                user32.SetForegroundWindow.restype = ctypes.c_int
                user32.ShowWindow(ctypes.c_void_p(hwnd), 5)
                user32.BringWindowToTop(ctypes.c_void_p(hwnd))
                user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                time.sleep(0.16)
            except Exception:
                pass
        else:
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window is not active.")

    def _query(include_text: bool = True, timeout_s: float = 1.25) -> Tuple[List[UiNode], Dict[str, Any]]:
        ns, _to = _query_window_ui_nodes_ex(
            hwnd,
            mode="poll" if cfg.manual_points and mode == "disconnected" else "wrapup",
            include_text=include_text,
            timeout_s=timeout_s,
            window_rect=wrect,
            use_poll_worker=False,
            skip_if_busy=False,
        )
        return ns, _classify_genesys_nodes(ns)

    nodes, info = _query(include_text=not (cfg.manual_points and mode == "disconnected"),
                         timeout_s=0.35 if cfg.manual_points and mode == "disconnected" else 1.25)
    forbidden_rects = [n.rect for n in info["call_controls"]]
    search_node = _pick_rightmost(info["search_boxes"], wrect)
    wrapup_btn = _pick_rightmost(info["wrapup_btns"], wrect)

    def _still_foreground() -> bool:
        if is_cancelled is not None and is_cancelled():
            return False
        try:
            return int(user32.GetForegroundWindow() or 0) == int(hwnd)
        except Exception:
            return False

    def _safe_click(pt: Tuple[int, int]) -> bool:
        if not _still_foreground() or not (wrect[0] <= pt[0] < wrect[2] and wrect[1] <= pt[1] < wrect[3]):
            return False
        if is_point_near_forbidden(pt, forbidden_rects, disconnect_pt=cfg.disconnect_pt):
            return False
        automator.click("left", double=False, x=int(pt[0]), y=int(pt[1]))
        return True

    if cfg.manual_points:
        # In explicit manual mode, never guess or click another search/result/Done.
        points = [("search box", cfg.search_box_pt), ("suggestion", cfg.suggestion_pt)]
        if cfg.auto_click_done:
            points.append(("Done", cfg.done_btn_pt))
        for name, pt in points:
            if pt is None:
                return WrapUpResult(ok=False, mode=mode, code=target_code,
                                    message=f"Manual wrap-up: set the {name} point in Desktop first.")
            if not (wrect[0] <= pt[0] < wrect[2] and wrect[1] <= pt[1] < wrect[3]):
                return WrapUpResult(ok=False, mode=mode, code=target_code,
                                    message=f"Manual wrap-up: {name} point is outside the Genesys window. Recalibrate it.")
            if is_point_near_forbidden(pt, forbidden_rects, disconnect_pt=cfg.disconnect_pt):
                return WrapUpResult(ok=False, mode=mode, code=target_code,
                                    message=f"Manual wrap-up: {name} point is near a call control. Recalibrate it.")
        if is_cancelled is not None and is_cancelled():
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Automatic wrap-up cancelled.")
        if cfg.dry_run:
            return WrapUpResult(ok=True, mode=mode, code=target_code, method="manual_points",
                                dry_run=True, message=f"Dry-run: manual search and suggestion points ready for '{target_code}'.")
        if not _safe_click(cfg.search_box_pt):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Manual wrap-up: search click blocked or window lost focus.")
        time.sleep(0.16)
        if not _still_foreground():
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window lost focus.")
        automator.hotkey(["ctrl", "a"])
        if not _still_foreground():
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Automatic wrap-up cancelled or window lost focus.")
        automator.hotkey(["backspace"])
        if not _still_foreground():
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Automatic wrap-up cancelled or window lost focus.")
        automator.type_text(target_code)
        # Allow the browser to populate the filtered result; no UIA/OCR guesses here.
        time.sleep(0.8)
        if not _safe_click(cfg.suggestion_pt):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Manual wrap-up: suggestion click blocked or window lost focus.")
        if cfg.auto_click_done:
            time.sleep(0.25)
            if not _safe_click(cfg.done_btn_pt):
                return WrapUpResult(ok=False, mode=mode, code=target_code, message="Manual wrap-up: Done click blocked or window lost focus.")
        return WrapUpResult(ok=True, mode=mode, code=target_code, method="manual_points",
                            message=f"Manual wrap-up clicks sent: {target_code}. Verify the selection in Genesys.")

    if cfg.dry_run:
        return WrapUpResult(
            ok=True,
            mode=mode,
            code=target_code,
            method="dry_run",
            dry_run=True,
            message=(
                f"Dry-run [{short_title}]: would select '{target_code}' "
                f"(nodes={len(nodes)}, search={'uia' if search_node else ('cal' if cfg.search_box_pt else 'none')}, "
                f"wrapup={'uia' if wrapup_btn else ('cal' if cfg.wrapup_btn_pt else 'none')})"
            ),
        )

    right_pane_rect = (
        wrect[0] + int((wrect[2] - wrect[0]) * 0.48),
        wrect[1] + 90,
        wrect[2],
        max(wrect[1] + 200, wrect[3] - 20),
    )

    search_via = "uia"
    if search_node is None:
        search_node = _pick_right_pane_edit(nodes, info, wrect)
    # A manually calibrated search point deliberately overrides automatic guesses.
    # Otherwise look for the actual placeholder before clicking a panel heading.
    if cfg.search_box_pt is not None:
        search_node = None
        search_via = "calibrated"
    elif search_node is None:
        ocr_search = _ocr_find_node(right_pane_rect, _WRAPUP_SEARCH_LABELS[:9], kind="edit", scale=1.85, timeout_s=1.8)
        if ocr_search is not None:
            search_node = ocr_search
            search_via = "ocr"
    if search_node is None and cfg.search_box_pt is None:
        open_pt = wrapup_btn.center if wrapup_btn is not None else None
        if open_pt is None:
            ocr_wrapup = _ocr_find_node(right_pane_rect, _WRAPUP_BTN_LABELS, kind="button", scale=1.6, timeout_s=1.4)
            if ocr_wrapup is not None:
                open_pt = ocr_wrapup.center
        if open_pt is None:
            open_pt = cfg.wrapup_btn_pt
        if open_pt is not None:
            if not _still_foreground():
                return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window lost focus.")
            if not _safe_click(open_pt):
                return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
            deadline = time.monotonic() + 1.25
            while time.monotonic() < deadline:
                time.sleep(0.18)
                nodes, info = _query(include_text=True, timeout_s=0.95)
                forbidden_rects = [n.rect for n in info["call_controls"]]
                search_node = _pick_rightmost(info["search_boxes"], wrect) or _pick_right_pane_edit(nodes, info, wrect)
                if search_node is not None:
                    break

    if search_node is None and cfg.search_box_pt is None:
        ocr_search = _ocr_find_node(right_pane_rect, _WRAPUP_SEARCH_LABELS[:9], kind="edit", scale=1.85, timeout_s=1.8)
        if ocr_search is not None:
            search_node = ocr_search
            search_via = "ocr"

    if search_node is not None:
        search_pt: Optional[Tuple[int, int]] = search_node.center
        search_rect: Optional[Tuple[int, int, int, int]] = search_node.rect
    elif cfg.search_box_pt is not None:
        search_via = "calibrated"
        search_pt = cfg.search_box_pt
        search_rect = (search_pt[0] - 90, search_pt[1] - 16, 180, 32)
    else:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message=(
                f"Wrap-up search box not found in '{short_title}' (nodes={len(nodes)}). "
                "Open Wrap-up or calibrate the search box once in Desktop."
            ),
        )

    if not _still_foreground():
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window lost focus.")
    if not _safe_click(search_pt):
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    time.sleep(0.16)

    if search_via != "calibrated" and (search_node is None or search_node.control_type != "edit" or search_via != "uia"):
        post_nodes, post_info = _query(include_text=False, timeout_s=0.75)
        sx, sy, sw, sh = search_rect or (search_pt[0] - 80, search_pt[1] - 14, 160, 28)
        near_edits = [
            n
            for n in list(post_nodes) + list(post_info.get("unlabeled_edits", ()))
            if n.control_type == "edit"
            and n.enabled
            and (sy - 16) <= n.center[1] <= (sy + sh + 110)
            and abs(n.center[0] - (sx + sw // 2)) <= max(160, sw)
        ]
        if near_edits:
            near_edits.sort(key=lambda n: abs(n.center[1] - (sy + sh // 2)))
            inner = near_edits[0]
            if abs(inner.center[1] - search_pt[1]) > 14:
                _safe_click(inner.center)
                search_rect = inner.rect
                time.sleep(0.08)

    if not _still_foreground():
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window lost focus.")
    automator.hotkey(["ctrl", "a"])
    time.sleep(0.04)
    automator.hotkey(["backspace"])
    time.sleep(0.05)
    automator.type_text(target_code)

    time.sleep(0.22)
    matched_node: Optional[UiNode] = None
    match_via = "uia"
    last_nodes_count = 0
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        nodes, _ = _query(include_text=True, timeout_s=0.85)
        last_nodes_count = len(nodes)
        matched_node = find_best_matching_suggestion(
            nodes,
            target_code,
            search_rect=search_rect,
            window_rect=wrect,
        )
        if matched_node is not None:
            break
        time.sleep(0.16)

    ocr_seen = 0
    if matched_node is None:
        sx, sy, sw, sh = search_rect or (search_pt[0] - 90, search_pt[1] - 16, 180, 32)
        drop_rect = (
            max(wrect[0], sx - 80),
            max(wrect[1], sy + sh - 4),
            min(wrect[2], sx + max(sw, 280) + 140),
            min(wrect[3], sy + sh + 360),
        )
        for inv in (False, True):
            lines = ss.ocr_rect_lines(drop_rect, scale=2.0, timeout_s=1.8, invert=inv)
            ocr_seen += len(lines)
            if not lines:
                continue
            ocr_nodes = [UiNode(label=lt, control_type="item", rect=lr, enabled=True) for lt, lr in lines]
            matched_node = find_best_matching_suggestion(
                ocr_nodes,
                target_code,
                search_rect=search_rect,
                window_rect=wrect,
            )
            if matched_node is not None:
                match_via = "ocr"
                break

    method = f"{search_via}+{match_via}" if matched_node is not None else search_via
    if matched_node is not None:
        if not _still_foreground():
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Genesys window lost focus.")
        if not _safe_click(matched_node.center):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    elif cfg.suggestion_pt is not None:
        method = f"{search_via}+cal_item"
        if not _safe_click(cfg.suggestion_pt):
            return WrapUpResult(ok=False, mode=mode, code=target_code, message="Blocked click near call control.")
    else:
        return WrapUpResult(
            ok=False,
            mode=mode,
            code=target_code,
            message=(
                f"Typed '{target_code}' in '{short_title}', but matching option was not found "
                f"(nodes={last_nodes_count}, ocr={ocr_seen})."
            ),
        )

    if cfg.auto_click_done:
        time.sleep(0.16)
        _, dinfo = _query(include_text=False, timeout_s=0.75)
        done_btn = _pick_rightmost(dinfo["done_btns"], wrect)
        done_pt = done_btn.center if done_btn is not None else cfg.done_btn_pt
        if done_pt is not None:
            _safe_click(done_pt)

    return WrapUpResult(
        ok=True,
        mode=mode,
        code=target_code,
        method=method,
        message=f"Selected wrap-up ({method}): {target_code}",
    )


def run_smart_wrap_up(
    cfg: GenesysConfig,
    automator: Any,
    *,
    code: str,
    mode: str,
    allow_focus_window: bool = False,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> WrapUpResult:
    """Locate Genesys wrap-up search box & matching code via UIA/OCR (+ calibration) and select it."""
    target_code = str(code or "").strip()
    if not target_code:
        return WrapUpResult(ok=False, mode=mode, code="", message="Wrap-up code text is empty.")
    if sys.platform != "win32":
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Windows only.")
    if not _WRAP_LOCK.acquire(blocking=False):
        return WrapUpResult(ok=False, mode=mode, code=target_code, message="Wrap-up is already running.")
    try:
        return _run_smart_wrap_up_locked(
            cfg,
            automator,
            target_code=target_code,
            mode=mode,
            allow_focus_window=allow_focus_window,
            is_cancelled=is_cancelled,
        )
    except Exception as exc:
        return WrapUpResult(ok=False, mode=mode, code=target_code, message=f"Wrap-up error: {type(exc).__name__}: {exc}")
    finally:
        _WRAP_LOCK.release()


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
        self._config_generation = 0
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
        self._last_emitted_monitor_status: str = ""
        self._last_window_title: Optional[str] = None
        self._monitor_status: str = "waiting"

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
            snap = self._sm.snapshot()
            snap["monitorStatus"] = self._monitor_status
            return snap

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
            if self._sm.config.to_dict() != config.to_dict():
                self._config_generation += 1
            self._sm.update_config(config)
            self._grace_anchor = None
        self._wake_event.set()
        self._emit_state(force=True)

    def _auto_cancelled(self, generation: int) -> bool:
        with self._lock:
            return (self._stop_event.is_set() or not self._sm.config.enabled or
                    self._config_generation != generation)

    def trigger_manual_wrap_up(self, *, mode: str = "silent", on_done: Optional[Callable[[WrapUpResult], None]] = None) -> None:
        """Run Silent Call (or Disconnected Call) wrap-up asynchronously without blocking Qt/BT."""
        with self._lock:
            cfg = GenesysConfig.from_dict(self._sm.config.to_dict())
            self._sm.mark_agent_handled()
        code = cfg.silent_code if mode == "silent" else cfg.disconnected_code

        def _exec() -> None:
            try:
                res = run_smart_wrap_up(cfg, self._automator, code=code, mode=mode, allow_focus_window=True)
            except Exception as exc:
                res = WrapUpResult(ok=False, mode=mode, code=code, message=f"Wrap-up error: {exc}")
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
            and snap["monitorStatus"] == self._last_emitted_monitor_status
        ):
            return
        self._last_emitted_state = snap["state"]
        self._last_emitted_enabled = bool(snap["enabled"])
        self._last_emitted_sec = sec
        self._last_emitted_monitor_status = snap["monitorStatus"]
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

        hwnd, wrect, is_fg, title = _find_genesys_window(cfg.window_filter, allow_browser_fallback=False)
        if not hwnd or wrect is None:
            self._grace_anchor = None
            if self._last_window_title != "":
                self._last_window_title = ""
                self._emit_log(f"[Genesys] waiting for window ({cfg.window_filter})")
            return GenesysObservation(window_visible=False, window_foreground=False)

        short_title = (title or "window")[:48]
        if self._last_window_title != short_title:
            self._last_window_title = short_title
            self._emit_log(f"[Genesys] tracking: {short_title}")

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
            else:
                esc_pressed, user_interacted = _poll_user_activity(user32, self._grace_anchor, wrect)
        else:
            self._grace_anchor = None

        red_ok = False
        red_unknown = False
        if is_fg and cfg.disconnect_pt is not None:
            x, y = cfg.disconnect_pt
            # A moved/resized window or failed capture is not evidence that a
            # call ended. Never sample another application's pixels instead.
            if not (wrect[0] + _RED_PATCH_HALF <= x < wrect[2] - _RED_PATCH_HALF and
                    wrect[1] + _RED_PATCH_HALF <= y < wrect[3] - _RED_PATCH_HALF):
                red_unknown = True
            else:
                try:
                    red_ok = _check_red_patch(cfg.disconnect_pt) >= _RED_RATIO_THRESHOLD
                except Exception:
                    red_unknown = True

        if in_grace and (user_interacted or esc_pressed or not is_fg):
            return GenesysObservation(window_visible=True, window_foreground=is_fg,
                                      user_interacted=user_interacted, esc_pressed=esc_pressed)
        if red_ok:
            return GenesysObservation(window_visible=True, window_foreground=is_fg, has_disconnect=True)
        if not is_fg:
            return GenesysObservation(window_visible=True, window_foreground=False)

        nodes, timed_out = _query_window_ui_nodes_ex(
            hwnd,
            mode="poll",
            include_text=False,
            timeout_s=0.65,
            window_rect=wrect,
            use_poll_worker=True,
            skip_if_busy=True,
        )
        if timed_out:
            return GenesysObservation(window_visible=True, window_foreground=is_fg, uia_timed_out=True)

        info = _classify_genesys_nodes(nodes)
        uia_disc = bool(info["disconnect"])
        if red_unknown and not uia_disc:
            return GenesysObservation(window_visible=True, window_foreground=is_fg, uia_timed_out=True)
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
            poll_ms = 650
            try:
                with self._lock:
                    cfg = GenesysConfig.from_dict(self._sm.config.to_dict())
                    state = self._sm.state
                    poll_ms = self._sm.recommended_poll_ms()

                if not cfg.enabled or state == STATE_DISABLED:
                    self._last_window_title = None
                    self._wake_event.wait(timeout=0.8)
                    self._wake_event.clear()
                    continue

                obs = self._observe(cfg, in_grace=(state == STATE_GRACE_WAIT))
                with self._lock:
                    self._monitor_status = ("window_missing" if not obs.window_visible else
                                            "background" if not obs.window_foreground else
                                            "uia_busy" if obs.uia_timed_out else "watching")
                    action, note = self._sm.step(obs)
                    poll_ms = self._sm.recommended_poll_ms()
                    generation = self._config_generation
                    cfg = GenesysConfig.from_dict(self._sm.config.to_dict())

                if not obs.window_visible:
                    poll_ms = max(poll_ms, 1200)
                elif not obs.window_foreground and state != STATE_GRACE_WAIT:
                    poll_ms = max(poll_ms, 900)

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
                        is_cancelled=lambda: self._auto_cancelled(generation),
                    )
                    res.automatic = True
                    with self._lock:
                        if self._config_generation == generation and self._sm.state == STATE_WRAPPING_UP:
                            self._sm.finish_wrap_up()
                    if self._on_wrap_result is not None:
                        try:
                            self._on_wrap_result(res)
                        except Exception:
                            pass
                    self._emit_state(force=True)
            except Exception as exc:
                self._emit_log(f"[Genesys] watcher error: {type(exc).__name__}: {exc}")
                poll_ms = 1000

            self._wake_event.wait(timeout=max(0.05, poll_ms / 1000.0))
            self._wake_event.clear()
