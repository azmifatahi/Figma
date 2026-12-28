import threading
from macro_storage import CustomMacro, MacroStep
from screen_automator import NullInputBackend, ScreenAutomator
from super_sequences import SuperSequence, SuperStep
from super_runtime import make_executor


def test_start_scroll_roundtrip_and_backward_compatibility():
    assert CustomMacro.from_dict({'name': 'old'}).start_scroll == 'none'
    assert CustomMacro.from_dict({'name': 'bad', 'startScroll': 'other'}).start_scroll == 'none'
    for mode in ('none', 'top', 'bottom'):
        macro = CustomMacro(name='m', start_scroll=mode)
        assert CustomMacro.from_dict(macro.to_dict()).start_scroll == mode


def test_start_scroll_runs_once_before_macro_and_inside_super():
    for mode, expected in [('none', None), ('top', ['ctrl', 'home']), ('bottom', ['ctrl', 'end'])]:
        backend = NullInputBackend()
        automator = ScreenAutomator(backend=backend)
        macro = CustomMacro(id='a', name='m', start_scroll=mode, steps=[MacroStep(type='CLICK', x=2, y=3)])
        assert automator.run_macro(macro, blocking=True).status == 'completed'
        assert backend.events == ([('hotkey', expected)] if expected else []) + [('move_abs', 2, 3), ('click', 'left', False)]
        backend.events.clear()
        seq = SuperSequence.create('s', [SuperStep('macro', macro_id='a')])
        result = make_executor(automator, [macro], seq, choose=lambda *_: None, status=lambda _: None).run(seq, threading.Event())
        assert result.state == 'completed'
        assert backend.events == ([('hotkey', expected)] if expected else []) + [('move_abs', 2, 3), ('click', 'left', False)]


def test_escape_prevents_initial_scroll():
    backend = NullInputBackend()
    backend.escape_pressed = True
    automator = ScreenAutomator(backend=backend)
    result = automator.run_macro(CustomMacro(name='m', start_scroll='top'), blocking=True)
    assert result.status == 'stopped' and not backend.events


def test_page_hotkey_steps_roundtrip_between_clicks_in_normal_and_super():
    steps = [MacroStep(type='CLICK', x=2, y=3), MacroStep(type='HOTKEY', text='ctrl+home'),
             MacroStep(type='CLICK', x=5, y=6), MacroStep(type='HOTKEY', text='ctrl+end')]
    macro = CustomMacro.from_dict(CustomMacro(id='page', name='m', steps=steps).to_dict())
    expected = [('move_abs', 2, 3), ('click', 'left', False), ('hotkey', ['ctrl', 'home']),
                ('move_abs', 5, 6), ('click', 'left', False), ('hotkey', ['ctrl', 'end'])]
    backend = NullInputBackend()
    automator = ScreenAutomator(backend=backend)
    assert automator.run_macro(macro, blocking=True).status == 'completed'
    assert backend.events == expected
    backend.events.clear()
    seq = SuperSequence.create('s', [SuperStep('macro', macro_id='page')])
    assert make_executor(automator, [macro], seq, choose=lambda *_: None, status=lambda _: None).run(seq, threading.Event()).state == 'completed'
    assert backend.events == expected
