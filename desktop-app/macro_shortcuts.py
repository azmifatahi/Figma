"""Opt-in, fail-closed desktop macro text shortcuts; never logs typed characters."""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

MODES = ('off', 'f8', 'outside', 'anywhere')
_FOCUS_WORKER: Any = None
_FOCUS_WORKER_LOCK = threading.Lock()


def _focus_worker():
    # A single guarded COM worker is shared across mode changes, so repeatedly
    # toggling shortcuts cannot leak a thread per change.
    global _FOCUS_WORKER
    with _FOCUS_WORKER_LOCK:
        if _FOCUS_WORKER is None:
            import screen_scanner as ss
            _FOCUS_WORKER = ss._SingleSlotWorker('zoltool-shortcut-focus', max_recycles=1)
        return _FOCUS_WORKER


def enable_saved_shortcuts_if_unconfigured(config: Any) -> bool:
    """Enable direct matching once for saved shortcuts, without undoing a user's later choice."""
    if config.macro_shortcut_mode_configured or config.macro_shortcut_mode != 'off':
        return False
    if not any(normalize_shortcut(value) for key, value in config.macro_shortcuts.items()
               if not str(key).startswith('__text__:')):
        return False
    config.macro_shortcut_mode = 'anywhere'
    config.macro_shortcut_mode_configured = True
    return True


def normalize_shortcut(value: Any) -> str:
    text = str(value or '').strip().casefold()
    return text if 1 <= len(text) <= 24 and all(c.isprintable() for c in text) else ''


def shortcut_conflict(mapping: Dict[str, str], macro_id: str, candidate: str) -> bool:
    candidate = normalize_shortcut(candidate)
    if not candidate:
        return False
    for key, value in mapping.items():
        if key == macro_id:
            continue
        other = normalize_shortcut(value)
        if other and (candidate.startswith(other) or other.startswith(candidate)):
            return True
    return False


class ShortcutMatcher:
    """Only stores prefixes of configured shortcuts, never arbitrary typed text."""
    def __init__(self) -> None:
        self.prefix = ''
        self.armed_at: Optional[float] = None
        self.focus: Any = None
        self.last_at = 0.0

    def reset(self) -> None:
        self.prefix = ''
        self.armed_at = None
        self.focus = None
        self.last_at = 0.0

    def feed(self, char: str, mode: str, mapping: Dict[str, str], focus: Any,
             editable: bool, now: float, *, f8: bool = False) -> Optional[str]:
        if mode not in MODES or mode == 'off' or focus is None or (mode == 'outside' and editable):
            self.reset()
            return None
        if self.focus != focus or (self.last_at and now - self.last_at > 3):
            self.reset()
        self.focus, self.last_at = focus, now
        if f8:
            self.prefix = ''
            self.armed_at = now if mode == 'f8' else None
            return None
        if mode == 'f8' and (self.armed_at is None or now - self.armed_at > 3):
            self.reset()
            return None
        patterns = [(normalize_shortcut(v), k) for k, v in mapping.items() if normalize_shortcut(v)]
        for c in char.casefold():
            candidate = self.prefix + c
            if not any(p.startswith(candidate) for p, _ in patterns):
                candidate = c if any(p.startswith(c) for p, _ in patterns) else ''
            self.prefix = candidate
            matches = [k for p, k in patterns if p == candidate and candidate]
            # Ignore ambiguous/duplicate prefixes, including those restored from older backups.
            if len(matches) == 1 and not any(p != candidate and p.startswith(candidate) for p, _ in patterns):
                self.reset()
                return matches[0]
        return None


class GlobalMacroShortcuts:
    """One listener and a bounded worker; no key hook is installed while disabled."""
    def __init__(self, snapshot: Callable[[], Tuple[str, Dict[str, str], bool]],
                 on_match: Callable[[str, int], None],
                 on_text_match: Optional[Callable[[str, int, Any], None]] = None) -> None:
        self.snapshot, self.on_match = snapshot, on_match
        self.on_text_match = on_text_match
        self._listener: Any = None
        self._stop = threading.Event()
        self._queue: queue.Queue = queue.Queue(maxsize=64)
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if sys.platform != 'win32' or self._listener is not None:
            return
        from pynput import keyboard  # type: ignore
        from macro_recorder import _Win32KeyTranslator
        translator = _Win32KeyTranslator()
        self._stop.clear()
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.GetForegroundWindow.restype = ctypes.c_void_p

        def event_filter(msg: int, data: Any) -> bool:
            if msg not in (0x100, 0x104) or int(data.flags) & 0x10:  # keydown; ignore injected input
                return False
            vk, scan = int(data.vkCode), int(data.scanCode)
            ctrl_alt = any(translator.is_async_down(v) for v in (0x11, 0x12, 0x5b, 0x5c))
            shift = translator.is_async_down(0x10)
            hwnd = int(user32.GetForegroundWindow() or 0)
            try:
                self._queue.put_nowait((vk, scan, shift, ctrl_alt, hwnd, time.monotonic()))
            except queue.Full:
                # Queue loss invalidates any partial shortcut.
                try:
                    while True: self._queue.get_nowait()
                except queue.Empty: pass
                try: self._queue.put_nowait((0, 0, False, True, 0, time.monotonic()))
                except queue.Full: pass
            return False  # Observe only: do not suppress the user's keystrokes.

        self._listener = keyboard.Listener(on_press=lambda _k: None, win32_event_filter=event_filter)
        self._listener.daemon = True
        self._thread = threading.Thread(target=self._work, args=(translator, user32), daemon=True, name='zoltool-shortcuts')
        self._thread.start()
        try:
            self._listener.start()
        except Exception:
            self.stop()
            raise

    def _work(self, translator: Any, user32: Any) -> None:
        import screen_scanner as ss
        worker = _focus_worker()
        matcher = ShortcutMatcher()
        def probe() -> Optional[Tuple[Tuple[Any, ...], bool]]:
            _, automation, _ = ss._get_uia_client()
            if automation is None:
                return None
            cache = automation.CreateCacheRequest()
            for prop in (30002, 30003, 30019): cache.AddProperty(prop)
            el = automation.GetFocusedElementBuildCache(cache)
            if el is None:
                return None
            password = el.GetCachedPropertyValue(30019)  # UIA_IsPasswordPropertyId
            kind = el.GetCachedPropertyValue(30003)
            pid = el.GetCachedPropertyValue(30002)
            if not isinstance(password, (bool, int)) or bool(password) or int(pid) == os.getpid():
                return None
            runtime_id = tuple(el.GetRuntimeId())
            if not runtime_id:
                return None
            return ((int(pid), runtime_id), int(kind) in (50003, 50004, 50030))

        while not self._stop.is_set():
            try: vk, scan, shift, modified, hwnd, timestamp = self._queue.get(timeout=.2)
            except queue.Empty: continue
            try:
                mode, mapping, blocked = self.snapshot()
                if blocked or mode == 'off' or modified or not hwnd or time.monotonic() - timestamp > 1:
                    matcher.reset(); continue
                if int(user32.GetForegroundWindow() or 0) != hwnd:
                    matcher.reset(); continue
                focus = worker.run(probe, timeout_s=.25, skip_if_busy=True, recycle_on_timeout=False)
                if focus is None or int(user32.GetForegroundWindow() or 0) != hwnd:
                    matcher.reset(); continue
                focus_id, editable = focus
                if vk == 0x77:  # F8
                    matcher.feed('', mode, mapping, (hwnd, focus_id), editable, timestamp, f8=True)
                    continue
                if vk in (0x10, 0xA0, 0xA1, 0x14):
                    continue
                text = translator.to_unicode(vk, scan, shift=shift, altgr=False)
                if not text or not all(c.isprintable() for c in text):
                    matcher.reset(); continue
                match = matcher.feed(text, mode, mapping, (hwnd, focus_id), editable, timestamp)
                if match and int(user32.GetForegroundWindow() or 0) == hwnd:
                    # Recheck before dispatch, especially after a focus change in
                    # the same browser window. Failure/timeout always cancels.
                    confirmed = worker.run(probe, timeout_s=.25, skip_if_busy=True, recycle_on_timeout=False)
                    if (confirmed == focus and int(user32.GetForegroundWindow() or 0) == hwnd
                            and (mode != 'outside' or not confirmed[1])):
                        if match.startswith('__text__:') and self.on_text_match is not None:
                            if confirmed[1]:
                                self.on_text_match(match, hwnd, focus_id)
                        else:
                            self.on_match(match, hwnd)
            except Exception:
                matcher.reset()

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try: self._listener.stop()
            except Exception: pass
            self._listener = None
        if self._thread is not None:
            self._thread.join(timeout=.5)
            self._thread = None
        try:
            while True: self._queue.get_nowait()
        except queue.Empty: pass
