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
