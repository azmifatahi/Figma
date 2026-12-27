import threading
import pytest

from macro_storage import CustomMacro, MacroStep
from screen_automator import NullInputBackend, ScreenAutomator
from super_sequences import SuperSequence, SuperStep
from super_runtime import make_executor


def test_runtime_executes_snapshot_of_multiple_macros_and_tabs():
    backend = NullInputBackend()
    auto = ScreenAutomator(backend=backend)
    macro = CustomMacro(id='a', name='test', steps=[MacroStep(type='CLICK', x=15, y=25)])
    seq = SuperSequence.create('compound', [SuperStep('macro', macro_id='a'),
                                               SuperStep('tab_next', count=2), SuperStep('macro', macro_id='a')])
    ex = make_executor(auto, [macro], seq, choose=lambda *_: None, status=lambda _: None)
    macro.steps[0].x = 99
    assert ex.run(seq, threading.Event()).state == 'completed'
    assert backend.events == [('move_abs', 15, 25), ('click', 'left', False),
                              ('hotkey', ['ctrl', 'tab']), ('hotkey', ['ctrl', 'tab']),
                              ('move_abs', 15, 25), ('click', 'left', False)]


def test_missing_macro_fails_before_any_input():
    backend = NullInputBackend()
    auto = ScreenAutomator(backend=backend)
    seq = SuperSequence.create('compound', [SuperStep('tab_next'), SuperStep('macro', macro_id='gone')])
    with pytest.raises(ValueError, match='Macro not found'):
        make_executor(auto, [], seq, choose=lambda *_: None, status=lambda _: None)
    assert not backend.events


def test_escape_during_wait_prevents_following_input():
    backend = NullInputBackend()
    backend.is_escape_pressed = lambda: True
    auto = ScreenAutomator(backend=backend)
    seq = SuperSequence.create('compound', [SuperStep('wait', 500), SuperStep('tab_next')])
    ex = make_executor(auto, [], seq, choose=lambda *_: None, status=lambda _: None)
    assert ex.run(seq, threading.Event()).state == 'stopped'
    assert not backend.events


def test_beta_macro_replays_last_visible_step_and_stays_opt_in():
    from super_screen_probe import Frame
    from types import SimpleNamespace
    backend = NullInputBackend()
    auto = ScreenAutomator(backend=backend)
    macro = CustomMacro(id='a', name='test', steps=[MacroStep(type='CLICK', x=10, y=20), MacroStep(type='CLICK', x=30, y=40)])
    seq = SuperSequence.create('compound', [SuperStep('macro', macro_id='a')])
    # First click changes, second does not; then replay and second change.
    frames = iter([0, 50, 50, 50, 50, 100, 100, 150])
    class Probe:
        def guard(self): pass
        def capture(self): return Frame(1, 1, bytes([next(frames), 0, 0, 0]), 1, (0, 0, 1, 1))
    ex = make_executor(auto, [macro], seq, choose=lambda *_: None, status=lambda _: None, recovery_probe=Probe())
    # Avoid real sleeping in the test.
    import super_recovery
    original = super_recovery.run_observed_steps
    def quick(*args, **kwargs):
        kwargs['wait'] = lambda stop, seconds: stop.is_set()
        return original(*args, **kwargs)
    from unittest.mock import patch
    with patch.object(super_recovery, 'run_observed_steps', quick):
        assert ex.run(seq, threading.Event()).state == 'completed'
    assert [x for x in backend.events if x[0] == 'move_abs'] == [
        ('move_abs', 10, 20), ('move_abs', 30, 40), ('move_abs', 10, 20), ('move_abs', 30, 40)]


def test_beta_capture_failure_stops_before_input():
    backend = NullInputBackend()
    auto = ScreenAutomator(backend=backend)
    macro = CustomMacro(id='a', name='test', steps=[MacroStep(type='CLICK', x=10, y=20)])
    seq = SuperSequence.create('compound', [SuperStep('macro', macro_id='a')])
    class Probe:
        def capture(self): raise RuntimeError('unavailable')
        def guard(self): pass
    ex = make_executor(auto, [macro], seq, choose=lambda *_: None, status=lambda _: None, recovery_probe=Probe())
    assert ex.run(seq, threading.Event()).state == 'error'
    assert not backend.events


def test_beta_preference_roundtrip_defaults_off():
    from macro_storage import DesktopConfig
    assert not DesktopConfig.from_dict({}).super_recovery_beta
    assert not DesktopConfig.from_dict({'superRecoveryBeta': 'true'}).super_recovery_beta
    cfg = DesktopConfig.from_dict({'superRecoveryBeta': True})
    assert cfg.super_recovery_beta and DesktopConfig.from_dict(cfg.to_dict()).super_recovery_beta


def test_phone_and_laptop_recovery_switch_use_acknowledged_state():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    desktop = (root / 'desktop-app/main.py').read_text(encoding='utf-8')
    phone = (root / 'android-app/app/src/main/java/com/zoltool/app/BluetoothBridgeClient.kt').read_text(encoding='utf-8')
    activity = (root / 'android-app/app/src/main/java/com/zoltool/app/MainActivity.kt').read_text(encoding='utf-8')
    assert 'SET_SUPER_RECOVERY' in desktop and 'SUPER_RECOVERY_STATE' in desktop
    assert 'SET_SUPER_RECOVERY' in phone and 'SUPER_RECOVERY_STATE' in phone
    assert 'control.isEnabled = enabled != null' in activity
