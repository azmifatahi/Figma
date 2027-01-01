"""Conflict-safe shortcut mapping for Voice, without modifying macro settings."""
from macro_shortcuts import normalize_shortcut


def available_voice_shortcuts(clips, external):
    """Return unambiguous voice shortcuts, rejecting any prefix conflicts."""
    candidates = [(str(item['id']), normalize_shortcut(item.get('shortcut'))) for item in clips]
    external = [normalize_shortcut(value) for value in external]
    result = {}
    for clip_id, value in candidates:
        if not value:
            continue
        others = [other for other_id, other in candidates if other_id != clip_id] + external
        if any(other and (value.startswith(other) or other.startswith(value)) for other in others):
            continue
        result[clip_id] = value
    return result
