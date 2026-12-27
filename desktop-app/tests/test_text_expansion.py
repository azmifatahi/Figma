import pytest
from text_expansion import validate_snippet, utf16_units


def test_snippet_preserves_arabic_whitespace_and_newlines():
    snippet = validate_snippet(' s3 ', '  سلام\nالعالم  ', {})
    assert (snippet.shortcut, snippet.text) == ('s3', '  سلام\nالعالم  ')


def test_no_conflicts_with_existing_macro_or_other_snippet_shortcuts():
    with pytest.raises(ValueError, match='Conflicting'):
        validate_snippet('S3', 'some text', {'macro': 's3'})
    with pytest.raises(ValueError, match='Conflicting'):
        validate_snippet('s', 'some text', {'other': 's3'})
    assert validate_snippet('s3', 'updated', {'item': 's3'}, editing_key='item').text == 'updated'


def test_limits_use_utf16_not_python_unicode_codepoints():
    assert utf16_units('😄') == 2
    assert validate_snippet('s3', '😄' * 16384, {}).text
    with pytest.raises(ValueError):
        validate_snippet('s3', '😄' * 16385, {})
    with pytest.raises(ValueError):
        validate_snippet('s3', ' ', {})
    with pytest.raises(ValueError):
        validate_snippet('s3', 'x', {}, snippet_count=12)


def test_verify_caret_requires_exact_unselected_text_and_same_focus():
    from types import SimpleNamespace
    from text_expansion import verify_text_before_caret
    class Range:
        def __init__(self, preceding='s3', selected=''):
            self.preceding, self.selected, self.moved = preceding, selected, False
        def GetText(self, _): return self.preceding if self.moved else self.selected
        def MoveEndpointByUnit(self, endpoint, unit, count):
            self.moved = True
            return count
    class Element:
        def __init__(self): self.password = False; self.range = Range()
        def GetCachedPropertyValue(self, key): return {30002: 9876, 30003: 50004, 30019: self.password}[key]
        def GetRuntimeId(self): return [5, 4]
        def GetCurrentPattern(self, _): return SimpleNamespace(QueryInterface=lambda _: SimpleNamespace(GetSelection=lambda: SimpleNamespace(Length=1, GetElement=lambda _: self.range)))
    el = Element()
    auto = SimpleNamespace(CreateCacheRequest=lambda: SimpleNamespace(AddProperty=lambda _: None), GetFocusedElementBuildCache=lambda _: el)
    uia = SimpleNamespace(IUIAutomationTextPattern=object())
    assert verify_text_before_caret(auto, uia, (9876, (5, 4)), 's3')
    assert not verify_text_before_caret(auto, uia, (9876, (5, 5)), 's3')
    el.range = Range('other')
    assert not verify_text_before_caret(auto, uia, (9876, (5, 4)), 's3')
    el.range = Range('s3', selected='x')
    assert not verify_text_before_caret(auto, uia, (9876, (5, 4)), 's3')
    el.password = True
    assert not verify_text_before_caret(auto, uia, (9876, (5, 4)), 's3')


def test_text_snippets_persist_without_implicitly_enabling_shortcuts():
    from macro_storage import DesktopConfig
    from macro_shortcuts import enable_saved_shortcuts_if_unconfigured
    cfg = DesktopConfig.from_dict({'textSnippets': {'__text__:1': 'النص\nالكامل'},
                                   'macroShortcuts': {'__text__:1': 's3'}})
    assert cfg.text_snippets == {'__text__:1': 'النص\nالكامل'}
    assert DesktopConfig.from_dict(cfg.to_dict()).text_snippets == cfg.text_snippets
    assert not enable_saved_shortcuts_if_unconfigured(cfg)
    assert cfg.macro_shortcut_mode == 'off'
