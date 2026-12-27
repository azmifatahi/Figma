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
