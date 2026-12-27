"""Bounded checkpoint planning for experimental Super recovery.

This module does not capture screens or send input. The caller must decide which
steps are observable, perform before/after capture, and honour the returned
plan. A visual difference is only a heuristic, not proof an action succeeded.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Observation(Enum):
    CHANGED = 'changed'
    UNCHANGED = 'unchanged'
    SKIP = 'skip'  # e.g. mouse movement or a wait, not a verification failure
    UNAVAILABLE = 'unavailable'  # capture failure is not a successful action


@dataclass(frozen=True)
class Decision:
    next_index: int | None
    state: str
    message: str = ''


class RecoveryPlanner:
    """Plan replay within a single macro. Indices refer to immutable snapshots.

    The retry budget applies to the entire run, not each checkpoint: otherwise a
    repeatedly flickering screen could create an endless sequence of retries.
    The caller must stop the enclosing Super on an ``error`` decision. It must
    not treat a replayed checkpoint as fresh evidence until replay completes.
    """

    def __init__(self, count: int, max_retries: int = 2) -> None:
        if count < 0 or not 0 <= max_retries <= 10:
            raise ValueError('Invalid recovery limits')
        self.count = count
        self.max_retries = max_retries
        self.retries = 0
        self.index = 0
        self.checkpoint: int | None = None
        self._replay_checkpoint: int | None = None
        self._terminal = False

    def observe(self, observation: Observation) -> Decision:
        if not isinstance(observation, Observation):
            raise ValueError('Invalid observation')
        if self._terminal or self.index >= self.count:
            raise RuntimeError('Recovery plan already stopped or completed')
        if observation is Observation.UNAVAILABLE:
            self._terminal = True
            return Decision(None, 'error', 'Screen capture unavailable')
        if self._replay_checkpoint is not None and observation is Observation.SKIP:
            self._terminal = True
            return Decision(None, 'error', 'Cannot verify checkpoint replay')
        if observation is Observation.UNCHANGED:
            if self.checkpoint is None:
                self._terminal = True
                return Decision(None, 'error', 'No successful visual checkpoint')
            if self.retries >= self.max_retries:
                self._terminal = True
                return Decision(None, 'error', 'Recovery retry limit reached')
            self.retries += 1
            self.index = self.checkpoint
            self._replay_checkpoint = self.checkpoint
            return Decision(self.index, 'retry', 'Replaying last visual checkpoint')
        if observation is Observation.CHANGED:
            # On replay, this is the existing checkpoint, not a later action.
            self.checkpoint = self.index
        self._replay_checkpoint = None
        self.index += 1
        self._terminal = self.index >= self.count
        return Decision(self.index if self.index < self.count else None,
                        'next' if self.index < self.count else 'completed')


def run_observed_steps(steps, *, execute, capture, changed, stop, wait, observable):
    """Run a snapshot with bounded recovery, using injected I/O for testability.

    Capture and comparison errors fail closed. This is intentionally not yet
    connected to the application's live execution path: that also requires safe
    foreground-target validation and explicit, synchronised user opt-in.
    """
    plan = RecoveryPlanner(len(steps))
    while plan.index < len(steps):
        if stop.is_set():
            return Decision(None, 'stopped', 'Stopped')
        step = steps[plan.index]
        if wait(stop, max(0, int(step.delay_ms)) / 1000):
            return Decision(None, 'stopped', 'Stopped')
        if stop.is_set():
            return Decision(None, 'stopped', 'Stopped')
        try:
            watching = observable(step)
            before = capture() if watching else None
            if watching and before is None:
                return plan.observe(Observation.UNAVAILABLE)
            execute(step)
            if stop.is_set() or (watching and wait(stop, 0.35)):
                return Decision(None, 'stopped', 'Stopped')
            if watching:
                after = capture()
                observation = (Observation.UNAVAILABLE if after is None else
                               Observation.CHANGED if changed(before, after) else Observation.UNCHANGED)
            else:
                observation = Observation.SKIP
            result = plan.observe(observation)
            if result.state in ('error', 'completed'):
                return result
        except Exception:
            return Decision(None, 'error', 'Unable to verify the screen safely')
    return Decision(None, 'completed')
