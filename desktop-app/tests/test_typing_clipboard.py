from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from macro_recorder import LiveRecordingSession, _Win32KeyTranslator
from macro_storage import MacroStep
from screen_automator import NullInputBackend, ScreenAutomator


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class _SeqBackend(NullInputBackend):
    def __init__(self, copy_responses: list[Optional[str]]) -> None:
        super().__init__()
        self.seq = 1
        self._responses = list(copy_responses)
        self.copy_calls = 0

    def get_clipboard_sequence(self) -> Optional[int]:
        return self.seq

    def set_clipboard(self, text: str) -> None:
        super().set_clipboard(text)
        self.seq += 1

    def hotkey(self, keys) -> None:
        super().hotkey(keys)
        if list(keys) == ["ctrl", "c"]:
            self.copy_calls += 1
            if self._responses:
                resp = self._responses.pop(0)
                if resp is not None:
                    self.clipboard = resp
                    self.seq += 1


def test_live_recording_captures_exact_arabic_english_typing_and_backspace() -> None:
    clock = _FakeClock(10.0)
    rec = LiveRecordingSession(monotonic_fn=clock.monotonic, text_merge_ms=4000)
    rec.start()

    rec.record_click(300, 400, "left")
    clock.now += 0.2
    rec.record_text("م")
    clock.now += 0.05
    rec.record_text("ر")
    clock.now += 0.05
    rec.record_text("ح")
    clock.now += 0.05
    rec.record_text("ب")
    clock.now += 0.05
    rec.record_text("ا")
    clock.now += 0.05
    rec.record_text("ً")  # Arabic combining tanween mark
    clock.now += 0.05
    rec.record_text(" لا ")  # ligature
    clock.now += 0.05
    rec.record_text("ZolToolx")
    clock.now += 0.05
    rec.record_backspace()  # removes 'x'
    clock.now += 0.05
    rec.record_text("!😊")

    steps = rec.stop()
    assert len(steps) == 2
    assert steps[0].type == "CLICK"
    assert (steps[0].x, steps[0].y) == (300, 400)
    assert steps[1].type == "TYPE_TEXT"
    assert steps[1].text == "مرحباً لا ZolTool!😊"


def test_live_recording_splits_text_after_pause_and_maps_copy_paste_drag() -> None:
    clock = _FakeClock(0.0)
    rec = LiveRecordingSession(monotonic_fn=clock.monotonic, text_merge_ms=1000, drag_threshold_px=12)
    rec.start()

    # Drag select
    rec.record_click(100, 200, "left")
    clock.now += 0.1
    rec.record_mouse_release(320, 200, "left")

    # Ctrl+C -> COPY_SELECTION, Ctrl+V -> PASTE_TEXT(text="")
    clock.now += 0.2
    rec.record_hotkey(["ctrl", "c"])
    clock.now += 0.2
    rec.record_click(100, 350, "left")
    clock.now += 0.02
    rec.record_mouse_release(103, 351, "left")  # < 12px stays CLICK
    clock.now += 0.1
    rec.record_hotkey(["ctrl", "v"])

    # Ignored keys
    assert rec.record_hotkey(["ctrl"]) is None
    assert rec.record_hotkey(["esc"]) is None
    assert rec.record_hotkey(["f9"]) is None
    assert rec.record_hotkey(["win", "space"]) is None

    # Typing split across pause + backspace popping single char
    clock.now += 0.2
    rec.record_text("A")
    clock.now += 0.05
    rec.record_backspace()  # pops step
    clock.now += 0.05
    rec.record_backspace()  # emits HOTKEY backspace
    clock.now += 0.1
    rec.record_text("first")
    clock.now += 1.5
    rec.record_text("second")

    steps = rec.stop()
    assert [(s.type, s.x, s.y, s.end_x, s.end_y, s.text) for s in steps] == [
        ("DRAG", 100, 200, 320, 200, ""),
        ("COPY_SELECTION", 0, 0, 0, 0, ""),
        ("CLICK", 100, 350, 0, 0, ""),
        ("PASTE_TEXT", 0, 0, 0, 0, ""),
        ("HOTKEY", 0, 0, 0, 0, "backspace"),
        ("TYPE_TEXT", 0, 0, 0, 0, "first"),
        ("TYPE_TEXT", 0, 0, 0, 0, "second"),
    ]


def test_macro_step_drag_and_paste_clipboard_serialization() -> None:
    drag = MacroStep(type="DRAG", x=10, y=20, end_x=300, end_y=25)
    raw = drag.to_dict()
    assert raw["endX"] == 300 and raw["endY"] == 25
    restored = MacroStep.from_dict(raw)
    assert (restored.type, restored.end_x, restored.end_y) == ("DRAG", 300, 25)

    click = MacroStep(type="CLICK", x=10, y=20)
    assert "endX" not in click.to_dict()

    paste_clip = MacroStep.from_dict({"type": "PASTE_CLIPBOARD", "text": "stale text"})
    assert paste_clip.type == "PASTE_TEXT"
    assert paste_clip.text == ""

    paste_last = MacroStep.from_dict({"type": "PASTE_LAST_COPIED", "text": "stale"})
    assert paste_last.type == "PASTE_TEXT"
    assert paste_last.text == ""


def test_copy_selection_sequence_detects_same_text_retries_and_unchanged() -> None:
    clock = _FakeClock()
    backend = _SeqBackend(["same text"])
    backend.clipboard = "same text"
    auto = ScreenAutomator(backend=backend, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    res = auto.copy_selection(normalize_phone=False, wait_timeout_s=0.1)
    assert res["ok"] is True
    assert res["text"] == "same text"
    assert res["unchanged"] is False

    # First Ctrl+C missed, second succeeds
    backend2 = _SeqBackend([None, "مرحبا 2026"])
    auto2 = ScreenAutomator(backend=backend2, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    res2 = auto2.copy_selection(normalize_phone=False, wait_timeout_s=0.1)
    assert res2["ok"] is True
    assert res2["text"] == "مرحبا 2026"
    assert backend2.copy_calls == 2

    # Never changed -> honest failure
    backend3 = _SeqBackend([None, None])
    backend3.clipboard = "old stale"
    auto3 = ScreenAutomator(backend=backend3, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    res3 = auto3.copy_selection(normalize_phone=False, wait_timeout_s=0.1)
    assert res3["ok"] is False
    assert res3["unchanged"] is True
    assert backend3.clipboard == "old stale"


def test_paste_text_preserves_clipboard_and_type_text_never_touches_clipboard() -> None:
    clock = _FakeClock()
    backend = NullInputBackend()
    backend.clipboard = "user copied item"
    auto = ScreenAutomator(backend=backend, sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)

    # Paste last copied
    auto.paste_text(None)
    assert backend.clipboard == "user copied item"
    assert ("hotkey", ["ctrl", "v"]) in backend.events

    # Paste fixed text restores prior non-empty clipboard
    auto.paste_text("fixed snippet")
    assert ("set_clipboard", "fixed snippet") in backend.events
    assert backend.clipboard == "user copied item"

    # TYPE_TEXT never alters clipboard
    backend.events.clear()
    auto.execute_step(MacroStep(type="TYPE_TEXT", text="Hello مرحبا"))
    assert ("type_text", "Hello مرحبا") in backend.events
    assert not any(ev[0] == "set_clipboard" for ev in backend.events)
    assert backend.clipboard == "user copied item"

    # DRAG dispatches backend.drag
    auto.execute_step(MacroStep(type="DRAG", x=5, y=6, end_x=50, end_y=60))
    assert ("drag", 5, 6, 50, 60, "left") in backend.events

    # PASTE_CLIPBOARD ignores stale text
    backend.events.clear()
    auto.execute_step(MacroStep(type="PASTE_CLIPBOARD", text="should ignore"))
    assert not any(ev[0] == "set_clipboard" for ev in backend.events)
    assert ("hotkey", ["ctrl", "v"]) in backend.events


def test_win32_packet_surrogate_decoder() -> None:
    tr = object.__new__(_Win32KeyTranslator)
    tr._pending_high_surrogate = None
    assert tr.decode_packet(ord("م")) == "م"
    assert tr.decode_packet(0xD83D) == ""
    assert tr.decode_packet(0xDE0A) == "😊"


def test_record_scroll_order_sign_precision_and_replay():
    from macro_recorder import _win32_wheel_delta
    assert _win32_wheel_delta(0x020A, (0xffe2 << 16)) == (0, 30)
    assert _win32_wheel_delta(0x020A, 30 << 16) == (0, -30)
    assert _win32_wheel_delta(0x020E, 25 << 16) == (25, 0)
    assert _win32_wheel_delta(0x020E, 0xffe7 << 16) == (-25, 0)
    clock = _FakeClock(10)
    rec = LiveRecordingSession(monotonic_fn=clock.monotonic, ignore_point_fn=lambda x, y: x == 999)
    rec.start()
    rec.record_click(100, 200)
    clock.now += .1
    rec.record_scroll(110, 210, dy=30)
    clock.now += .05
    rec.record_scroll(110, 210, dx=-25)
    assert rec.record_scroll(999, 0, dy=100) is None
    clock.now += .2
    rec.record_text('hello')
    clock.now += .1
    rec.record_click(300, 400)
    steps = rec.stop()
    assert [s.type for s in steps] == ['CLICK', 'SCROLL', 'SCROLL', 'TYPE_TEXT', 'CLICK']
    assert [s.delay_ms for s in steps] == [0, 100, 50, 200, 100]
    assert [(s.scroll_dx, s.scroll_dy) for s in steps[1:3]] == [(0, 30), (-25, 0)]
    backend = NullInputBackend()
    auto = ScreenAutomator(backend=backend, sleep_fn=lambda _: None)
    for step in steps:
        auto.execute_step(MacroStep.from_dict(step.to_dict()))
    assert [e for e in backend.events if e[0] in ('click', 'scroll', 'type_text')] == [
        ('click', 'left', False), ('scroll', 0, 30), ('scroll', -25, 0),
        ('type_text', 'hello'), ('click', 'left', False)]
    assert rec.record_scroll(1, 2, dy=10) is None


def test_windows_mouse_hook_observes_raw_injected_scroll(monkeypatch):
    import types
    import macro_recorder as mr
    listeners = []
    class Listener:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            listeners.append(self)
        def start(self): pass
        def stop(self): pass
    mouse = types.SimpleNamespace(Listener=Listener, Button=types.SimpleNamespace(left=1, right=2))
    keyboard = types.SimpleNamespace(Listener=Listener)
    monkeypatch.setitem(sys.modules, 'pynput', types.SimpleNamespace(mouse=mouse, keyboard=keyboard))
    monkeypatch.setattr(mr.sys, 'platform', 'win32')
    monkeypatch.setattr(mr, '_Win32KeyTranslator', lambda: types.SimpleNamespace(is_async_down=lambda _: False))
    rec = mr.GlobalInputRecorder(mr.LiveRecordingSession())
    rec.start()
    hook = listeners[0].kwargs['win32_event_filter']
    data = types.SimpleNamespace(pt=types.SimpleNamespace(x=120, y=250), mouseData=0xffe2 << 16, flags=1)
    assert hook(0x020A, data) is True
    result = rec.stop()
    assert len(result) == 1
    assert (result[0].type, result[0].x, result[0].y, result[0].scroll_dy) == ('SCROLL', 120, 250, 30)


def test_phone_scroll_records_directly_once_with_exact_order_and_playback(monkeypatch):
    import types
    import macro_recorder as mr
    from input_tags import PHONE_SCROLL_EXTRA_INFO
    listeners = []
    class Listener:
        def __init__(self, **kwargs): self.kwargs = kwargs; listeners.append(self)
        def start(self): pass
        def stop(self): pass
    mouse = types.SimpleNamespace(Listener=Listener, Button=types.SimpleNamespace(left=1, right=2))
    keyboard = types.SimpleNamespace(Listener=Listener)
    monkeypatch.setitem(sys.modules, 'pynput', types.SimpleNamespace(mouse=mouse, keyboard=keyboard))
    monkeypatch.setattr(mr.sys, 'platform', 'win32')
    monkeypatch.setattr(mr, '_Win32KeyTranslator', lambda: types.SimpleNamespace(is_async_down=lambda _: False))
    clock = _FakeClock(1)
    session = mr.LiveRecordingSession(monotonic_fn=clock.monotonic, ignore_point_fn=lambda x, y: True)
    # Phone wheel commands must be recorded even if their cursor is over the toolbar.
    counts = []
    rec = mr.GlobalInputRecorder(session, on_step_recorded=counts.append)
    rec.start()
    backend = NullInputBackend()
    backend.cursor_x, backend.cursor_y = 150, 220
    auto = ScreenAutomator(backend=backend, sleep_fn=lambda _: None)
    hook = listeners[0].kwargs['win32_event_filter']
    session.record_text('before')
    for dx, dy in [(0, 35), (0, -25), (40, 0), (-10, 0)]:
        clock.now += .1
        mr.dispatch_phone_scroll(auto, rec, dx, dy)
        # Even if Windows echoes the app's own wheel injection, it is not duplicated.
        delta = dx if dx else -dy
        data = types.SimpleNamespace(pt=types.SimpleNamespace(x=150, y=220),
            mouseData=(delta & 0xffff) << 16, flags=1, dwExtraInfo=PHONE_SCROLL_EXTRA_INFO)
        assert hook(0x020E if dx else 0x020A, data) is True
    clock.now += .1
    session.record_text('after')
    steps = rec.stop()
    assert [s.type for s in steps] == ['TYPE_TEXT', 'SCROLL', 'SCROLL', 'SCROLL', 'SCROLL', 'TYPE_TEXT']
    assert [(s.scroll_dx, s.scroll_dy) for s in steps[1:-1]] == [(0, 35), (0, -25), (40, 0), (-10, 0)]
    assert all((s.x, s.y) == (150, 220) for s in steps[1:-1])
    assert counts == [2, 3, 4, 5]
    playback = NullInputBackend()
    replay = ScreenAutomator(backend=playback, sleep_fn=lambda _: None)
    for step in steps: replay.execute_step(MacroStep.from_dict(step.to_dict()))
    assert [e for e in playback.events if e[0] in ('scroll', 'type_text')] == [
        ('type_text', 'before'), ('scroll', 0, 35), ('scroll', 0, -25),
        ('scroll', 40, 0), ('scroll', -10, 0), ('type_text', 'after')]
    mr.dispatch_phone_scroll(auto, None, 0, 20)
    assert backend.events[-1] == ('scroll', 0, 20)


def test_live_text_edits_apply_in_order_without_clipboard():
    backend = NullInputBackend()
    backend.clipboard = 'unchanged'
    auto = ScreenAutomator(backend=backend, sleep_fn=lambda _: None)
    auto.live_text_edit(0, 'teh')
    auto.live_text_edit(2, 'he')
    auto.live_text_edit(1, '')
    assert backend.events == [
        ('type_text', 'teh'), ('hotkey', ['backspace']), ('hotkey', ['backspace']),
        ('type_text', 'he'), ('hotkey', ['backspace'])]
    assert backend.clipboard == 'unchanged'
