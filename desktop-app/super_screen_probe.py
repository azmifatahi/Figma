"""Screen-comparison primitives for Super recovery (experimental).

Frames remain in memory only. A screen difference is not proof of success.
This module is not wired to live automation until the UI, focus guard, and
cross-device settings have been tested together.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    bgra: bytes
    target: int
    bounds: tuple[int, int, int, int]


def screen_changed(before: Frame, after: Frame, *, threshold: float = 0.003,
                   channel_delta: int = 24) -> bool:
    """Compare downsampled BGRA frames, ignoring alpha and small colour noise.

    Identical target, geometry and byte length are required; otherwise callers
    must stop rather than treating a window switch or capture failure as success.
    """
    if (before.target <= 0 or before.target != after.target or
        before.bounds != after.bounds or before.width != after.width or
        before.height != after.height or before.width <= 0 or before.height <= 0 or
        len(before.bgra) != before.width * before.height * 4 or
        len(after.bgra) != len(before.bgra)):
        raise ValueError('Target or screen capture changed')
    if not 0 < threshold <= 1 or not 1 <= channel_delta <= 255:
        raise ValueError('Invalid comparison threshold')
    changed = 0
    pixels = before.width * before.height
    for pos in range(0, len(before.bgra), 4):
        if any(abs(before.bgra[pos + c] - after.bgra[pos + c]) >= channel_delta for c in range(3)):
            changed += 1
    return changed / pixels >= threshold
