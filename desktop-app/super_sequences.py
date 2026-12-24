"""Validated compound-action definitions and a cancellable sequential executor.

This module deliberately has no UI or Bluetooth dependencies. Callers must arrange
exclusive access to desktop input, and supply an interactive candidate chooser.
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
import uuid
from typing import Any, Callable, Mapping, Optional, Sequence


@dataclass(frozen=True)
class SuperStep:
    kind: str
    delay_ms: int = 0
    macro_id: str = ""
    count: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or self.kind not in {"copy", "paste", "macro", "tab_next", "tab_previous", "wait"}:
            raise ValueError("Unknown compound step")
        if not isinstance(self.delay_ms, int) or isinstance(self.delay_ms, bool) or not 0 <= self.delay_ms <= 600_000:
            raise ValueError("Delay must be between 0 and 600000 ms")
        if not isinstance(self.count, int) or isinstance(self.count, bool) or not 1 <= self.count <= 50:
            raise ValueError("Tab count must be between 1 and 50")
        if not isinstance(self.macro_id, str):
            raise ValueError("Invalid macro ID")
        if self.kind == "macro" and not self.macro_id.strip():
            raise ValueError("Select a macro")

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "delayMs": self.delay_ms, "macroId": self.macro_id, "count": self.count}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SuperStep":
        return cls(kind=data.get("kind", ""), delay_ms=data.get("delayMs", 0),
                   macro_id=data.get("macroId", ""), count=data.get("count", 1))


@dataclass(frozen=True)
class SuperSequence:
    id: str
    name: str
    steps: tuple[SuperStep, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip() or len(self.id) > 128:
            raise ValueError("Invalid compound button ID")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 80:
            raise ValueError("Enter a name of at most 80 characters")
        if not 1 <= len(self.steps) <= 100 or not all(isinstance(s, SuperStep) for s in self.steps):
            raise ValueError("A compound button needs between 1 and 100 steps")

    @classmethod
    def create(cls, name: str, steps: Sequence[SuperStep]) -> "SuperSequence":
        return cls(str(uuid.uuid4()), name.strip(), tuple(steps))

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "steps": [step.to_dict() for step in self.steps]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SuperSequence":
        steps = data.get("steps")
        if not isinstance(steps, list) or not all(isinstance(item, dict) for item in steps):
            raise ValueError("Invalid steps")
        return cls(data.get("id", ""), data.get("name", ""), tuple(SuperStep.from_dict(item) for item in steps))


@dataclass(frozen=True)
class SuperStatus:
    state: str
    step_index: int
    total_steps: int
    message: str = ""


class SequenceStopped(Exception):
    pass


class SuperExecutor:
    """Execute one validated sequence. Methods passed in must be thread-safe.

    ``choose`` receives the exact candidate dictionaries and a stop event. It must
    return one of them, or None on cancellation. ``run_macro`` must run to
    completion, honour the stop event, and raise if its macro failed.
    """
    def __init__(self, *, copy: Callable[[], Mapping[str, Any]],
                 choose: Callable[[Sequence[Mapping[str, Any]], threading.Event], Optional[Mapping[str, Any]]],
                 set_clipboard: Callable[[str], None], paste: Callable[[], None],
                 hotkey: Callable[[list[str]], Any],
                 run_macro: Callable[[str, threading.Event], None],
                 status: Callable[[SuperStatus], None] = lambda _: None,
                 on_copied: Callable[[str], None] = lambda _: None,
                 wait: Optional[Callable[[threading.Event, float], bool]] = None) -> None:
        self.copy = copy
        self.choose = choose
        self.set_clipboard = set_clipboard
        self.paste = paste
        self.hotkey = hotkey
        self.run_macro = run_macro
        self.status = status
        self.on_copied = on_copied
        self.wait = wait or (lambda event, seconds: event.wait(seconds))

    def run(self, sequence: SuperSequence, stop: threading.Event) -> SuperStatus:
        total = len(sequence.steps)
        index = 0
        # Keep a copy from this run, not a stale clipboard value, for later paste.
        copied: Optional[str] = None
        saw_copy = False

        def check() -> None:
            if stop.is_set():
                raise SequenceStopped()

        def report(state: str, message: str = "") -> SuperStatus:
            result = SuperStatus(state, index, total, message)
            self.status(result)
            return result

        try:
            for index, step in enumerate(sequence.steps, 1):
                check()
                report("running", step.kind)
                if step.delay_ms and self.wait(stop, step.delay_ms / 1000):
                    raise SequenceStopped()
                check()
                if step.kind == "copy":
                    saw_copy = True
                    copied = None
                    result = self.copy()
                    check()
                    if not result.get("ok") or not str(result.get("text") or "").strip():
                        raise ValueError(str(result.get("error_code") or "Copy failed"))
                    raw_candidates = result.get("candidates")
                    candidates = []
                    seen = set()
                    if isinstance(raw_candidates, list):
                        for candidate in raw_candidates:
                            if not isinstance(candidate, dict):
                                continue
                            phone = str(candidate.get("phone") or "").strip()
                            if phone and phone not in seen:
                                seen.add(phone)
                                candidates.append(candidate)
                            if len(candidates) == 4:
                                break
                    if len(candidates) > 1:
                        report("running", "choose_candidate")
                        selected = self.choose(candidates, stop)
                        check()
                        if selected is None:
                            raise SequenceStopped()
                        if selected not in candidates:
                            raise ValueError("Invalid candidate")
                        copied = str(selected["phone"]).strip()
                        self.set_clipboard(copied)
                    else:
                        copied = str(result["text"])
                    check()
                    self.on_copied(copied)
                elif step.kind == "paste":
                    if saw_copy:
                        if not copied:
                            raise ValueError("No successful copy in this run")
                        self.set_clipboard(copied)
                    check()
                    self.paste()
                elif step.kind == "macro":
                    self.run_macro(step.macro_id, stop)
                    check()
                elif step.kind in ("tab_next", "tab_previous"):
                    keys = ["ctrl", "tab"] if step.kind == "tab_next" else ["ctrl", "shift", "tab"]
                    for _ in range(step.count):
                        check()
                        self.hotkey(keys)
                # A wait step uses its delay and has no additional action.
            check()
            return report("completed", "Completed")
        except SequenceStopped:
            return report("stopped", "Stopped")
        except Exception as exc:
            return report("error", str(exc))


class SuperStorage:
    """Store definitions separately; never overwrite unreadable or invalid data on load."""
    def __init__(self, path: Any) -> None:
        from pathlib import Path
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> list[SuperSequence]:
        import json
        from macro_storage import _read_text_with_retry
        with self._lock:
            try:
                text = _read_text_with_retry(self.path)
            except FileNotFoundError:
                return []
            payload = json.loads(text)
            if not isinstance(payload, dict) or payload.get('version') != 1 or not isinstance(payload.get('sequences'), list):
                raise ValueError('Invalid compound button storage')
            items = payload['sequences']
            if len(items) > 200 or not all(isinstance(item, dict) for item in items):
                raise ValueError('Invalid compound button list')
            sequences = [SuperSequence.from_dict(item) for item in items]
            if len({s.id for s in sequences}) != len(sequences):
                raise ValueError('Duplicate compound button ID')
            return sequences

    def save(self, sequences: Sequence[SuperSequence]) -> None:
        from macro_storage import _atomic_write_json
        with self._lock:
            items = list(sequences)
            if len(items) > 200 or not all(isinstance(item, SuperSequence) for item in items):
                raise ValueError('Invalid compound button list')
            if len({s.id for s in items}) != len(items):
                raise ValueError('Duplicate compound button ID')
            _atomic_write_json(self.path, {'version': 1, 'sequences': [s.to_dict() for s in items]})
