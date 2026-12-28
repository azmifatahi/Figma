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
    # Cursor position in frame pixels; absent when outside the captured area.
    cursor: tuple[int, int] | None = None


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
    compared = 0
    # A button can change while occupying far less than the global threshold.
    # Count dense changes in small tiles as well as the whole window. Sparse
    # isolated noise still cannot qualify as a localized transition.
    tile_size = 24
    tiles = {}
    # Ignore both cursor locations: either an old cursor image disappears or a
    # new cursor image appears when the mouse moves. GDI generally excludes the
    # hardware pointer but software-rendered pointers must also be masked.
    masks = [point for point in (before.cursor, after.cursor) if point is not None]
    radius = max(2, min(24, max(before.width, before.height) // 50))
    for pixel in range(before.width * before.height):
        x, y = pixel % before.width, pixel // before.width
        if any(abs(x - cx) <= radius and abs(y - cy) <= radius for cx, cy in masks):
            continue
        compared += 1
        pos = pixel * 4
        tile = (x // tile_size, y // tile_size)
        tile_changed, tile_compared = tiles.get(tile, (0, 0))
        pixel_changed = any(abs(before.bgra[pos + c] - after.bgra[pos + c]) >= channel_delta for c in range(3))
        if pixel_changed:
            changed += 1
            tile_changed += 1
        tiles[tile] = (tile_changed, tile_compared + 1)
    if compared == 0:
        raise ValueError('No unmasked screen area available')
    if changed / compared >= threshold:
        return True
    # Avoid treating a few noisy pixels or a tiny unmasked edge as a button.
    return any(total >= 144 and count >= 48 and count / total >= .12
               for count, total in tiles.values())


class ForegroundScreenProbe:
    """Capture only the original visible external foreground window on Windows.

    Pixel data stays in memory. Any foreground or geometry change fails closed.
    The caller must still guard input before *every* action; capture by itself
    does not prevent focus changing between capture and injected input.
    """
    def __init__(self):
        import ctypes
        import os
        import sys
        from ctypes import wintypes
        if sys.platform != 'win32':
            raise RuntimeError('Screen monitoring requires Windows')
        import screen_scanner as scanner
        self._scanner = scanner
        user32, _gdi32, dwmapi = scanner._win32_libs()
        self._target = int(user32.GetForegroundWindow() or 0)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(self._target, ctypes.byref(pid))
        if not self._target or not pid.value or pid.value == os.getpid():
            raise RuntimeError('Select an external window before starting')
        self._pid = pid.value
        self._bounds = scanner._get_visible_window_rect(user32, dwmapi, self._target)
        if not self._bounds or not user32.IsWindowVisible(self._target) or user32.IsIconic(self._target):
            raise RuntimeError('The target window is not visible')

    def guard(self):
        import ctypes
        from ctypes import wintypes
        user32, _gdi32, dwmapi = self._scanner._win32_libs()
        target = int(user32.GetForegroundWindow() or 0)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(target, ctypes.byref(pid))
        bounds = self._scanner._get_visible_window_rect(user32, dwmapi, target)
        if (target != self._target or pid.value != self._pid or bounds != self._bounds or
                not user32.IsWindowVisible(target) or user32.IsIconic(target)):
            raise RuntimeError('Target window changed')
        return user32, target, bounds

    def capture(self) -> Frame:
        import ctypes
        from ctypes import wintypes
        user32, target, bounds = self.guard()
        raw, width, height, _scale = self._scanner._capture_rect_bgra(bounds, max_dim=544)
        if not raw or len(raw) != width * height * 4:
            raise RuntimeError('Screen capture failed')
        point = wintypes.POINT()
        cursor = None
        if user32.GetCursorPos(ctypes.byref(point)):
            left, top, right, bottom = bounds
            if left <= point.x < right and top <= point.y < bottom:
                cursor = (int((point.x - left) * width / (right - left)),
                          int((point.y - top) * height / (bottom - top)))
        # Catch a target change during capture, not just before it.
        if int(user32.GetForegroundWindow() or 0) != target:
            raise RuntimeError('Target window changed during capture')
        return Frame(width, height, raw, target, bounds, cursor)
