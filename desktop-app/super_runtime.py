"""Adapter from compound execution to existing desktop automation primitives.

The host must prevent other automation and direct phone input from running at the
same time. The adapter executes a snapshot of macro steps; it never changes or
restarts the ScreenAutomator's own asynchronous macro worker.
"""
from __future__ import annotations

import copy
import threading
from typing import Callable, Iterable

from macro_storage import CustomMacro
from super_sequences import SequenceStopped, SuperExecutor, SuperSequence, SuperStatus


def make_executor(automator, macros: Iterable[CustomMacro], sequence: SuperSequence, *,
                  choose: Callable, status: Callable[[SuperStatus], None],
                  on_copied: Callable[[str], None] = lambda _: None,
                  recovery_probe=None) -> SuperExecutor:
    snapshots = {m.id: copy.deepcopy(m) for m in macros}
    missing = [step.macro_id for step in sequence.steps if step.kind == 'macro' and step.macro_id not in snapshots]
    if missing:
        raise ValueError('Macro not found: ' + missing[0])

    def cancelled(stop: threading.Event) -> bool:
        return stop.is_set() or automator.backend.is_escape_pressed()

    def interruptible_wait(stop: threading.Event, seconds: float) -> bool:
        import time
        deadline = time.monotonic() + seconds
        while True:
            if cancelled(stop):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            stop.wait(min(.05, remaining))

    def run_macro(macro_id: str, stop: threading.Event) -> None:
        macro = snapshots[macro_id]
        if cancelled(stop):
            raise SequenceStopped()
        if recovery_probe is not None:
            recovery_probe.guard()
        if automator.prepare_macro(macro) and interruptible_wait(stop, .2):
            raise SequenceStopped()
        if recovery_probe is not None:
            from super_recovery import run_observed_steps
            from super_screen_probe import screen_changed
            def guarded_execute(step):
                recovery_probe.guard()
                automator.execute_step(step)
            result = run_observed_steps(
                macro.steps, execute=guarded_execute, capture=recovery_probe.capture,
                changed=screen_changed, stop=stop, wait=interruptible_wait,
                observable=lambda step: step.type.upper() not in ('WAIT', 'MOVE', 'MOUSE_MOVE'))
            if result.state == 'stopped':
                raise SequenceStopped()
            if result.state != 'completed':
                raise ValueError('Super beta: ' + result.message)
            return
        for step in macro.steps:
            if cancelled(stop) or interruptible_wait(stop, max(0, int(step.delay_ms)) / 1000):
                raise SequenceStopped()
            automator.execute_step(step)
            if cancelled(stop):
                raise SequenceStopped()

    def ensure_safe(operation):
        def wrapped(*args):
            if automator.backend.is_escape_pressed():
                raise SequenceStopped()
            return operation(*args)
        return wrapped

    return SuperExecutor(copy=ensure_safe(lambda: automator.copy_selection(auto_detect=True)),
                         choose=choose,
                         set_clipboard=ensure_safe(automator.backend.set_clipboard),
                         paste=ensure_safe(lambda: automator.paste_text(None, normalize_phone_clipboard=True)),
                         hotkey=ensure_safe(automator.hotkey), run_macro=run_macro,
                         status=status, on_copied=on_copied, wait=interruptible_wait)
