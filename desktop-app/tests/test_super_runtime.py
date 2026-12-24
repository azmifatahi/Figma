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
