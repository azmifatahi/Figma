from macro_shortcuts import ShortcutMatcher, normalize_shortcut, shortcut_conflict
from macro_storage import DesktopConfig


def test_match_modes_focus_timeout_and_prefixes():
    m = ShortcutMatcher(); mapping = {'a': 'm1', 'b': 'take', 'c': 'سلام'}
    assert m.feed('m', 'off', mapping, 'focus', False, 1) is None
    assert m.feed('m', 'f8', mapping, 'focus', False, 2) is None
    m.feed('', 'f8', mapping, 'focus', False, 3, f8=True)
    assert m.feed('m', 'f8', mapping, 'focus', False, 3.1) is None
    assert m.feed('1', 'f8', mapping, 'focus', False, 3.2) == 'a'
    m.feed('', 'f8', mapping, 'focus', False, 4, f8=True)
    assert m.feed('m', 'f8', mapping, 'focus', False, 7.1) is None
    assert m.feed('m', 'outside', mapping, 'input', True, 8) is None
    assert m.feed('1', 'outside', mapping, 'input', True, 8.1) is None
    assert m.feed('m', 'outside', mapping, 'page', False, 9) is None
    assert m.feed('1', 'outside', mapping, 'page', False, 9.1) == 'a'
    assert m.feed('m', 'anywhere', mapping, 'input', True, 10) is None
    assert m.feed('1', 'anywhere', mapping, 'other', True, 10.1) is None
    for i, c in enumerate('سلام'):
        result = m.feed(c, 'anywhere', mapping, 'input', True, 11 + i * .1)
    assert result == 'c'
    m.feed('m', 'anywhere', mapping, 'input', True, 12)
    m.feed('', 'anywhere', mapping, None, True, 12.1)
    assert m.feed('1', 'anywhere', mapping, 'input', True, 12.2) is None


def test_conflicting_duplicate_and_prefix_shortcuts_are_safe():
    assert shortcut_conflict({'1': 'take'}, '2', 'TA')
    assert shortcut_conflict({'1': 'take'}, '2', 'takeout')
    assert not shortcut_conflict({'1': 'take'}, '1', 'takeout')
    assert not shortcut_conflict({'1': 'take'}, '2', 'm1')
    assert normalize_shortcut('x' * 25) == ''
    m = ShortcutMatcher()
    assert m.feed('a', 'anywhere', {'1': 'a', '2': 'ab'}, 'field', True, 1) is None
    assert m.feed('b', 'anywhere', {'1': 'a', '2': 'ab'}, 'field', True, 1.1) == '2'
    m.reset()
    assert m.feed('a', 'anywhere', {'1': 'a', '2': 'a'}, 'field', True, 1) is None


def test_config_roundtrip_defaults_off_and_preserves_shortcuts():
    cfg = DesktopConfig.from_dict({'macroShortcutMode': 'anywhere', 'macroShortcuts': {'id': 'm1'}})
    assert cfg.macro_shortcut_mode == 'anywhere'
    assert DesktopConfig.from_dict(cfg.to_dict()).macro_shortcuts == {'id': 'm1'}
    assert DesktopConfig.from_dict({}).macro_shortcut_mode == 'off'
    assert DesktopConfig.from_dict({'macroShortcutMode': 'invalid'}).macro_shortcut_mode == 'off'


def test_worker_fails_closed_before_translating_password_or_unknown_focus(monkeypatch):
    import types
    import screen_scanner as ss
    from macro_shortcuts import GlobalMacroShortcuts
    events = []
    class FakeQueue:
        def __init__(self):
            self.items = [(65, 0, False, False, 10, 1), (66, 0, False, False, 10, 1), (77, 0, False, False, 10, 1), (49, 0, False, False, 10, 1)]
        def get(self, timeout):
            if self.items: return self.items.pop(0)
            service._stop.set()
            raise __import__('queue').Empty()
    class Element:
        def __init__(self, password): self.password = password
        def GetCachedPropertyValue(self, prop):
            return {30019: self.password, 30003: 50004, 30002: 42}[prop]
        def GetRuntimeId(self): return [42, 11]
    class Automation:
        def __init__(self): self.focuses = iter([Element(True), Element(None), Element(False), Element(False), Element(False)])
        def CreateCacheRequest(self): return types.SimpleNamespace(AddProperty=lambda _: None)
        def GetFocusedElementBuildCache(self, _): return next(self.focuses)
    class Worker:
        def __init__(self, *args, **kwargs): pass
        def run(self, fn, **kwargs): return fn()
    auto = Automation()
    monkeypatch.setattr(ss, '_SingleSlotWorker', Worker)
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (None, auto, ''))
    import macro_shortcuts as ms
    monkeypatch.setattr(ms, '_FOCUS_WORKER', None)
    monkeypatch.setattr(ms.time, 'monotonic', lambda: 1.1)
    service = GlobalMacroShortcuts(lambda: ('anywhere', {'id': 'm1'}, False), lambda mid, hwnd: events.append((mid, hwnd)))
    service._queue = FakeQueue()
    seen = []
    translator = types.SimpleNamespace(to_unicode=lambda vk, scan, shift, altgr: (seen.append(vk) or chr(vk).lower()))
    service._work(translator, types.SimpleNamespace(GetForegroundWindow=lambda: 10))
    assert seen == [77, 49]
    assert events == [('id', 10)]


def test_existing_or_new_shortcuts_enable_only_when_mode_not_chosen():
    from macro_shortcuts import enable_saved_shortcuts_if_unconfigured
    old = DesktopConfig.from_dict({'macroShortcutMode': 'off', 'macroShortcuts': {'id': 's1'}})
    assert enable_saved_shortcuts_if_unconfigured(old)
    assert old.macro_shortcut_mode == 'anywhere'
    old.macro_shortcut_mode = 'off'
    restored = DesktopConfig.from_dict(old.to_dict())
    assert not enable_saved_shortcuts_if_unconfigured(restored)
    assert restored.macro_shortcut_mode == 'off'
    fresh = DesktopConfig.from_dict({})
    assert not enable_saved_shortcuts_if_unconfigured(fresh)
    fresh.macro_shortcuts['id'] = 's1'
    assert enable_saved_shortcuts_if_unconfigured(fresh)
    for mode in ('f8', 'outside', 'anywhere'):
        cfg = DesktopConfig.from_dict({'macroShortcutMode': mode, 'macroShortcuts': {'id': 's1'}})
        assert not enable_saved_shortcuts_if_unconfigured(cfg)
        assert cfg.macro_shortcut_mode == mode


def test_s1_dispatches_macro_after_matching_physical_key_events(monkeypatch):
    import types
    import macro_shortcuts as ms
    import screen_scanner as ss
    class Element:
        def GetCachedPropertyValue(self, prop): return {30019: False, 30003: 50004, 30002: 42}[prop]
        def GetRuntimeId(self): return [42, 99]
    class Automation:
        def CreateCacheRequest(self): return types.SimpleNamespace(AddProperty=lambda _: None)
        def GetFocusedElementBuildCache(self, _): return Element()
    class Worker:
        def run(self, fn, **kwargs): return fn()
    class Events:
        def __init__(self): self.items = [(83, 0, False, False, 10, 1), (49, 0, False, False, 10, 1.1)]
        def get(self, timeout):
            if self.items: return self.items.pop(0)
            listener._stop.set()
            raise __import__('queue').Empty()
    monkeypatch.setattr(ms, '_FOCUS_WORKER', Worker())
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (None, Automation(), ''))
    monkeypatch.setattr(ms.time, 'monotonic', lambda: 1.2)
    from macro_storage import CustomMacro, MacroStep
    from screen_automator import ScreenAutomator, NullInputBackend
    backend = NullInputBackend()
    automator = ScreenAutomator(backend=backend)
    macros = {'id': CustomMacro(id='id', name='test', mode='macro', steps=[
        MacroStep(type='CLICK', x=15, y=25), MacroStep(type='CLICK', x=35, y=45)])}
    listener = ms.GlobalMacroShortcuts(lambda: ('anywhere', {'id': 's1'}, False),
                                       lambda mid, hwnd: automator.run_macro(macros[mid], blocking=True))
    listener._queue = Events()
    translator = types.SimpleNamespace(to_unicode=lambda vk, scan, shift, altgr: chr(vk).lower())
    listener._work(translator, types.SimpleNamespace(GetForegroundWindow=lambda: 10))
    assert backend.events == [('move_abs', 15, 25), ('click', 'left', False),
                              ('move_abs', 35, 45), ('click', 'left', False)]


def test_copy_scan_shortcut_is_persisted_and_conflicts_with_macros():
    from main import COPY_SCAN_SHORTCUT_ID
    cfg = DesktopConfig()
    cfg.macro_shortcuts = {COPY_SCAN_SHORTCUT_ID: 'cp1', 'macro-id': 's1'}
    restored = DesktopConfig.from_dict(cfg.to_dict())
    assert restored.macro_shortcuts[COPY_SCAN_SHORTCUT_ID] == 'cp1'
    assert shortcut_conflict(restored.macro_shortcuts, 'macro-id', 'cp')
    assert shortcut_conflict(restored.macro_shortcuts, COPY_SCAN_SHORTCUT_ID, 's1')
    matcher = ShortcutMatcher()
    for i, char in enumerate('cp1'):
        result = matcher.feed(char, 'anywhere', restored.macro_shortcuts, 'target', False, 1 + i * .1)
    assert result == COPY_SCAN_SHORTCUT_ID


def test_text_shortcut_dispatch_only_from_editable_focus(monkeypatch):
    import pytest
    import types
    import macro_shortcuts as ms
    import screen_scanner as ss
    class Element:
        def GetCachedPropertyValue(self, prop): return {30019: False, 30003: 50004, 30002: 42}[prop]
        def GetRuntimeId(self): return [42, 99]
    class Automation:
        def CreateCacheRequest(self): return types.SimpleNamespace(AddProperty=lambda _: None)
        def GetFocusedElementBuildCache(self, _): return Element()
    class Worker:
        def run(self, fn, **kwargs): return fn()
    class Events:
        def __init__(self): self.items = [(83, 0, False, False, 10, 1), (51, 0, False, False, 10, 1.1)]
        def get(self, timeout):
            if self.items: return self.items.pop(0)
            listener._stop.set()
            raise __import__('queue').Empty()
    monkeypatch.setattr(ms, '_FOCUS_WORKER', Worker())
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (None, Automation(), ''))
    monkeypatch.setattr(ms.time, 'monotonic', lambda: 1.2)
    events = []
    listener = ms.GlobalMacroShortcuts(lambda: ('anywhere', {'__text__:a': 's3'}, False),
                                       lambda *_: pytest.fail('macro handler must not run'),
                                       lambda key, hwnd, focus: events.append((key, hwnd, focus)))
    listener._queue = Events()
    listener._work(types.SimpleNamespace(to_unicode=lambda vk, scan, shift, altgr: chr(vk).lower()),
                   types.SimpleNamespace(GetForegroundWindow=lambda: 10))
    assert events == [('__text__:a', 10, (42, (42, 99)))]
