import threading

from super_controller import SuperController
from super_sequences import SuperExecutor, SuperSequence, SuperStep


def test_one_run_prompt_is_correlated_and_cancel_unblocks():
    prompted = threading.Event()
    completed = threading.Event()
    data = {}
    events = []
    candidates = [{'phone': '111'}, {'phone': '222'}]
    def factory(**callbacks):
        return SuperExecutor(copy=lambda: {'ok': True, 'text': '111', 'candidates': candidates},
                             set_clipboard=lambda s: events.append(('clipboard', s)),
                             paste=lambda: events.append(('paste',)), hotkey=lambda keys: None,
                             run_macro=lambda mid, stop: None, **callbacks)
    def on_status(seq, status):
        events.append(('status', status.state))
        if status.state in ('completed', 'stopped', 'error'): completed.set()
    def on_candidates(prompt_id, items):
        data['id'] = prompt_id
        prompted.set()
    ctl = SuperController(factory, on_status, on_candidates)
    seq = SuperSequence.create('test', [SuperStep('copy'), SuperStep('paste')])
    assert ctl.start(seq)
    assert prompted.wait(2)
    assert not ctl.start(seq)
    assert not ctl.choose('stale', 0)
    assert not ctl.choose(data['id'], 9)
    assert ctl.choose(data['id'], 1)
    assert not ctl.choose(data['id'], 0)
    assert completed.wait(2)
    assert ('paste',) in events and ('clipboard', '222') in events

    # Wait for worker cleanup (the terminal notification can precede it).
    for _ in range(100):
        if not ctl.is_running: break
        threading.Event().wait(.01)
    prompted.clear(); completed.clear(); events.clear()
    assert ctl.start(seq)
    assert prompted.wait(2)
    ctl.stop()
    assert completed.wait(2)
    assert ('status', 'stopped') in events and ('paste',) not in events
    assert not ctl.choose(data['id'], 0)


def test_factory_failure_is_reported_without_leaving_controller_busy():
    completed = threading.Event()
    statuses = []
    def factory(**kwargs): raise RuntimeError('factory failed')
    def status(seq, result):
        statuses.append(result)
        completed.set()
    ctl = SuperController(factory, status, lambda *_: None)
    assert ctl.start(SuperSequence.create('test', [SuperStep('paste')]))
    assert completed.wait(2)
    assert statuses[-1].state == 'error' and statuses[-1].message == 'factory failed'
