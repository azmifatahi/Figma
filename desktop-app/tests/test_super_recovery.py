import pytest
from super_recovery import Observation, RecoveryPlanner


def test_retry_last_successful_visual_step_then_continue():
    p = RecoveryPlanner(4, max_retries=2)
    assert p.observe(Observation.CHANGED).next_index == 1
    assert p.observe(Observation.SKIP).next_index == 2
    decision = p.observe(Observation.UNCHANGED)
    assert (decision.state, decision.next_index) == ('retry', 0)
    assert p.observe(Observation.CHANGED).next_index == 1
    assert p.observe(Observation.SKIP).next_index == 2
    assert p.observe(Observation.CHANGED).next_index == 3
    assert p.observe(Observation.CHANGED).state == 'completed'


def test_missing_checkpoint_and_capture_failure_stop():
    assert RecoveryPlanner(2).observe(Observation.UNCHANGED).state == 'error'
    p = RecoveryPlanner(2)
    p.observe(Observation.CHANGED)
    assert p.observe(Observation.UNAVAILABLE).state == 'error'


def test_retry_budget_is_global_even_if_checkpoint_changes():
    p = RecoveryPlanner(4, max_retries=1)
    p.observe(Observation.CHANGED)
    assert p.observe(Observation.UNCHANGED).state == 'retry'
    p.observe(Observation.CHANGED)
    p.observe(Observation.CHANGED)
    assert p.observe(Observation.UNCHANGED).state == 'error'


def test_zero_retries_and_bad_arguments():
    p = RecoveryPlanner(2, 0)
    p.observe(Observation.CHANGED)
    assert p.observe(Observation.UNCHANGED).state == 'error'
    with pytest.raises(ValueError): RecoveryPlanner(-1)
    with pytest.raises(ValueError): RecoveryPlanner(1, 11)
    with pytest.raises(ValueError): RecoveryPlanner(1).observe('changed')


def test_failed_capture_and_unverifiable_replay_are_terminal():
    p = RecoveryPlanner(2)
    p.observe(Observation.CHANGED)
    p.observe(Observation.UNCHANGED)
    assert p.observe(Observation.SKIP).state == 'error'
    with pytest.raises(RuntimeError):
        p.observe(Observation.CHANGED)
    p = RecoveryPlanner(1)
    assert p.observe(Observation.UNAVAILABLE).state == 'error'
    with pytest.raises(RuntimeError):
        p.observe(Observation.CHANGED)


def test_observed_execution_replays_checkpoint_and_skips_mouse_move():
    import threading
    from types import SimpleNamespace
    from super_recovery import run_observed_steps
    steps = [SimpleNamespace(type=x, delay_ms=0) for x in ('CLICK_A', 'MOVE', 'CLICK_B')]
    # A succeeds, B fails, replay A succeeds, then B succeeds.
    frames = iter([0, 1, 1, 1, 1, 2, 2, 3])
    calls = []
    result = run_observed_steps(steps, execute=lambda s: calls.append(s.type),
                                capture=lambda: next(frames), changed=lambda a, b: a != b,
                                stop=threading.Event(), wait=lambda *_: False,
                                observable=lambda s: s.type != 'MOVE')
    assert result.state == 'completed'
    assert calls == ['CLICK_A', 'MOVE', 'CLICK_B', 'CLICK_A', 'MOVE', 'CLICK_B']


def test_observed_execution_capture_failure_never_sends_input():
    import threading
    from types import SimpleNamespace
    from super_recovery import run_observed_steps
    calls = []
    result = run_observed_steps([SimpleNamespace(delay_ms=0)], execute=calls.append,
                                capture=lambda: None, changed=lambda *_: True,
                                stop=threading.Event(), wait=lambda *_: False,
                                observable=lambda _: True)
    assert result.state == 'error' and not calls
