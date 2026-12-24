"""Thread-safe coordination for compound buttons; independent of Qt and transport."""
from __future__ import annotations

import threading
import uuid
from typing import Any, Callable, Mapping, Optional, Sequence

from super_sequences import SuperExecutor, SuperSequence, SuperStatus


class SuperController:
    """Own a single run and correlate candidate replies to one outstanding prompt.

    The host owns shared desktop-input arbitration. The ``executor_factory`` must
    construct a SuperExecutor and may run its callbacks on the worker thread.
    Prompt and status callbacks must marshal UI work onto the appropriate thread.
    """
    def __init__(self, executor_factory: Callable[..., SuperExecutor],
                 on_status: Callable[[SuperSequence, SuperStatus], None],
                 on_candidates: Callable[[str, Sequence[Mapping[str, Any]]], None],
                 on_stop_macro: Callable[[], None] = lambda: None,
                 prompt_timeout_s: float = 120.0) -> None:
        self._factory = executor_factory
        self._on_status = on_status
        self._on_candidates = on_candidates
        self._on_stop_macro = on_stop_macro
        self._timeout = max(1.0, float(prompt_timeout_s))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._prompt_id: Optional[str] = None
        self._candidates: tuple[Mapping[str, Any], ...] = ()
        self._choice: Optional[int] = None
        self._choice_ready = threading.Event()

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._worker is not None

    def start(self, sequence: SuperSequence) -> bool:
        with self._lock:
            if self._worker is not None:
                return False
            stop = threading.Event()
            self._stop = stop
            worker = threading.Thread(target=self._run, args=(sequence, stop), daemon=True,
                                      name='zoltool-super-' + sequence.id[:8])
            self._worker = worker
            worker.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self._worker is None:
                return
            self._stop.set()
            self._choice_ready.set()
        # Do not hold our lock while invoking application callbacks.
        self._on_stop_macro()

    def choose(self, prompt_id: str, index: int) -> bool:
        with self._lock:
            if (self._prompt_id != prompt_id or self._choice_ready.is_set() or self._stop.is_set()
                    or not isinstance(index, int) or isinstance(index, bool)
                    or not 0 <= index < len(self._candidates)):
                return False
            self._choice = index
            self._choice_ready.set()
            return True

    def _ask(self, candidates: Sequence[Mapping[str, Any]], stop: threading.Event) -> Optional[Mapping[str, Any]]:
        with self._lock:
            if stop.is_set():
                return None
            self._prompt_id = str(uuid.uuid4())
            prompt_id = self._prompt_id
            self._candidates = tuple(dict(c) for c in candidates)
            self._choice = None
            self._choice_ready.clear()
        try:
            self._on_candidates(prompt_id, self._candidates)
            self._choice_ready.wait(self._timeout)
            with self._lock:
                if stop.is_set() or self._choice is None:
                    return None
                return self._candidates[self._choice]
        finally:
            with self._lock:
                if self._prompt_id == prompt_id:
                    self._prompt_id = None
                    self._choice = None
                    self._candidates = ()
                    self._choice_ready.clear()

    def _run(self, sequence: SuperSequence, stop: threading.Event) -> None:
        try:
            executor = self._factory(choose=self._ask,
                                     status=lambda s: self._on_status(sequence, s))
            executor.run(sequence, stop)
        except Exception as exc:
            try:
                self._on_status(sequence, SuperStatus('error', 0, len(sequence.steps), str(exc)))
            except Exception:
                pass
        finally:
            with self._lock:
                if self._stop is stop:
                    self._worker = None
