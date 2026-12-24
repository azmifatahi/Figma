import threading

import pytest

from super_sequences import SuperExecutor, SuperSequence, SuperStep


def make_executor(events, *, copy=None, choose=None, run_macro=None, wait=None):
    return SuperExecutor(
        copy=copy or (lambda: {'ok': True, 'text': '123', 'candidates': []}),
        choose=choose or (lambda candidates, stop: candidates[0]),
        set_clipboard=lambda text: events.append(('clipboard', text)),
        paste=lambda: events.append(('paste',)),
        hotkey=lambda keys: events.append(('hotkey', keys)),
        run_macro=run_macro or (lambda macro_id, stop: events.append(('macro', macro_id))),
        status=lambda status: events.append(('status', status.state, status.step_index, status.message)),
        wait=wait,
    )


def test_sequence_runs_in_order_with_explicit_wait_and_macros():
    events = []
    seq = SuperSequence.create('test', [SuperStep('copy'), SuperStep('wait', 3000),
        SuperStep('tab_next', count=2), SuperStep('macro', macro_id='one'),
        SuperStep('macro', macro_id='two'), SuperStep('tab_previous', count=2), SuperStep('paste')])
    ex = make_executor(events, wait=lambda stop, sec: events.append(('wait', sec)) or False)
    result = ex.run(seq, threading.Event())
    assert result.state == 'completed'
    assert [x for x in events if x[0] != 'status'] == [('wait', 3.0), ('hotkey', ['ctrl', 'tab']),
        ('hotkey', ['ctrl', 'tab']), ('macro', 'one'), ('macro', 'two'),
        ('hotkey', ['ctrl', 'shift', 'tab']), ('hotkey', ['ctrl', 'shift', 'tab']),
        ('clipboard', '123'), ('paste',)]


def test_copy_failure_never_pastes_stale_clipboard():
    events = []
    seq = SuperSequence.create('test', [SuperStep('copy'), SuperStep('paste')])
    result = make_executor(events, copy=lambda: {'ok': False, 'error_code': 'NO_PHONE_ON_SCREEN'}).run(seq, threading.Event())
    assert result.state == 'error' and result.message == 'NO_PHONE_ON_SCREEN'
    assert not any(event[0] in ('paste', 'clipboard') for event in events)


def test_candidate_choice_is_required_and_reused_for_paste():
    events = []
    candidates = [{'phone': '111'}, {'phone': '222'}]
    seq = SuperSequence.create('test', [SuperStep('copy'), SuperStep('paste')])
    ex = make_executor(events, copy=lambda: {'ok': True, 'text': '111', 'candidates': candidates},
        choose=lambda items, stop: items[1])
    assert ex.run(seq, threading.Event()).state == 'completed'
    assert [x for x in events if x[0] == 'clipboard'] == [('clipboard', '222'), ('clipboard', '222')]
    events.clear()
    ex.choose = lambda items, stop: None
    assert ex.run(seq, threading.Event()).state == 'stopped'
    assert not any(x[0] == 'paste' for x in events)


def test_interrupt_and_macro_failure_stop_the_sequence():
    events = []
    seq = SuperSequence.create('test', [SuperStep('wait', 5000), SuperStep('paste')])
    assert make_executor(events, wait=lambda stop, sec: True).run(seq, threading.Event()).state == 'stopped'
    assert not any(e[0] == 'paste' for e in events)
    events.clear()
    seq = SuperSequence.create('test', [SuperStep('macro', macro_id='missing'), SuperStep('paste')])
    def fail(mid, stop):
        raise ValueError('Macro not found')
    result = make_executor(events, run_macro=fail).run(seq, threading.Event())
    assert result.state == 'error' and result.step_index == 1
    assert not any(e[0] == 'paste' for e in events)


def test_roundtrip_and_reject_invalid_actions():
    seq = SuperSequence.create('name', [SuperStep('tab_next', 500, count=3)])
    assert SuperSequence.from_dict(seq.to_dict()) == seq
    with pytest.raises(ValueError): SuperStep('unknown')
    with pytest.raises(ValueError): SuperStep('macro')
    with pytest.raises(ValueError): SuperStep('tab_next', count=0)
    with pytest.raises(ValueError): SuperStep('wait', delay_ms=-1)
    with pytest.raises(ValueError): SuperSequence.create('x', [])


def test_storage_roundtrip_and_corruption_does_not_get_overwritten(tmp_path):
    from super_sequences import SuperStorage
    store = SuperStorage(tmp_path / 'super.json')
    assert store.load() == []
    seq = SuperSequence.create('نسخ ونقل', [SuperStep('copy'), SuperStep('paste')])
    store.save([seq])
    assert store.load() == [seq]
    with pytest.raises(ValueError): store.save([seq, seq])
    assert store.load() == [seq]
    store.path.write_text('{invalid', encoding='utf-8')
    with pytest.raises(ValueError): store.load()
    assert store.path.read_text(encoding='utf-8') == '{invalid'


def test_duplicate_screen_candidates_are_deduplicated_before_choice():
    events = []
    candidates = [{'phone': '111'}, {'phone': '111'}, {'phone': '222'}]
    selected = []
    def choose(items, stop):
        selected.extend(c['phone'] for c in items)
        return items[1]
    ex = make_executor(events, copy=lambda: {'ok': True, 'text': '111', 'candidates': candidates}, choose=choose)
    seq = SuperSequence.create('test', [SuperStep('copy'), SuperStep('paste')])
    assert ex.run(seq, threading.Event()).state == 'completed'
    assert selected == ['111', '222']
    assert ('clipboard', '222') in events
