from voice_shortcuts import available_voice_shortcuts


def test_voice_shortcuts_never_shadow_other_features_or_ambiguous_prefixes():
    clips = [{'id': '1', 'shortcut': 'ab'}, {'id': '2', 'shortcut': 'abc'},
             {'id': '3', 'shortcut': 'v3'}, {'id': '4', 'shortcut': 'same'}]
    assert available_voice_shortcuts(clips, ['sa', 'copy']) == {'3': 'v3'}
    assert available_voice_shortcuts(clips, ['v3']) == {'4': 'same'}
