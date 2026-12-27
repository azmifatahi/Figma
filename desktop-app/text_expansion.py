"""Validation and lookup helpers for user-defined text snippets.

No keyboard hook is installed by this module. The caller must protect focus,
password fields and automation arbitration before modifying any input.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping
from macro_shortcuts import normalize_shortcut, shortcut_conflict

# Keep one escaped JSON text message below the current 256 KiB frame cap.
MAX_TEXT_UTF16_UNITS = 32768
MAX_SHORTCUTS = 12


@dataclass(frozen=True)
class TextSnippet:
    shortcut: str
    text: str


def utf16_units(text: str) -> int:
    return len(text.encode('utf-16-le')) // 2


def validate_snippet(shortcut: str, text: str, existing: Mapping[str, str], *,
                     editing_key: str = '', snippet_count: int = 0) -> TextSnippet:
    """Return validated data without normalising or trimming the saved text."""
    key = shortcut.strip()
    norm = normalize_shortcut(key)
    if not norm or len(key) > 16:
        raise ValueError('Invalid shortcut')
    if not isinstance(text, str) or not text.strip() or utf16_units(text) > MAX_TEXT_UTF16_UNITS:
        raise ValueError('Invalid snippet text')
    if not editing_key and snippet_count >= MAX_SHORTCUTS:
        raise ValueError('Snippet limit reached')
    if shortcut_conflict(dict(existing), editing_key, key):
        raise ValueError('Conflicting shortcut')
    return TextSnippet(key, text)


def verify_text_before_caret(automation, uia, focus_id, expected: str) -> bool:
    """Verify the exact shortcut immediately before a collapsed UIA caret.

    Refuses protected, non-editable, unavailable or unsupported controls.  This
    never records the contents of the surrounding field and reads only the
    expected number of characters.  Caller must also guard the foreground
    window and user input before modifying the control.
    """
    try:
        cache = automation.CreateCacheRequest()
        for prop in (30002, 30003, 30019):
            cache.AddProperty(prop)
        element = automation.GetFocusedElementBuildCache(cache)
        if element is None:
            return False
        import os
        password = element.GetCachedPropertyValue(30019)
        pid = element.GetCachedPropertyValue(30002)
        kind = element.GetCachedPropertyValue(30003)
        if not isinstance(password, (bool, int)) or password or int(pid) == os.getpid():
            return False
        if int(kind) not in (50004, 50030):
            return False
        if (int(pid), tuple(element.GetRuntimeId())) != focus_id:
            return False
        raw = element.GetCurrentPattern(10014)  # UIA_TextPatternId
        pattern = raw.QueryInterface(uia.IUIAutomationTextPattern)
        ranges = pattern.GetSelection()
        if ranges.Length != 1:
            return False
        caret = ranges.GetElement(0)
        if caret.GetText(-1):  # Non-empty selection must never be replaced.
            return False
        moved = caret.MoveEndpointByUnit(0, 0, -len(expected))  # Start, Character
        return moved == -len(expected) and caret.GetText(-1).casefold() == expected.casefold()
    except Exception:
        return False


def focus_matches(automation, focus_id) -> bool:
    """Re-check the same non-protected editable element during expansion."""
    try:
        import os
        cache = automation.CreateCacheRequest()
        for prop in (30002, 30003, 30019):
            cache.AddProperty(prop)
        element = automation.GetFocusedElementBuildCache(cache)
        if element is None:
            return False
        password = element.GetCachedPropertyValue(30019)
        pid = element.GetCachedPropertyValue(30002)
        kind = element.GetCachedPropertyValue(30003)
        return (isinstance(password, (bool, int)) and not password and int(pid) != os.getpid()
                and int(kind) in (50004, 50030)
                and (int(pid), tuple(element.GetRuntimeId())) == focus_id)
    except Exception:
        return False
