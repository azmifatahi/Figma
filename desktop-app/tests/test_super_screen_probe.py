import pytest
from super_screen_probe import Frame, screen_changed


def frame(data, target=1, bounds=(0, 0, 2, 2)):
    return Frame(2, 2, bytes(data), target, bounds)


def test_ignores_alpha_and_small_colour_noise():
    base = frame([0, 0, 0, 0] * 4)
    alpha = frame([1, 2, 3, 255] * 4)
    assert not screen_changed(base, alpha)
    pixels = [0, 0, 0, 0] * 4
    pixels[4] = 40
    assert screen_changed(base, frame(pixels))


@pytest.mark.parametrize('other', [
    frame([0] * 16, target=2), frame([0] * 16, bounds=(1, 0, 3, 2)),
    Frame(2, 2, b'', 1, (0, 0, 2, 2)),
])
def test_capture_or_target_change_fails_closed(other):
    with pytest.raises(ValueError):
        screen_changed(frame([0] * 16), other)


def test_zero_channel_delta_is_rejected():
    a = frame([0] * 16)
    with pytest.raises(ValueError):
        screen_changed(a, a, channel_delta=0)


def test_moving_cursor_only_is_not_a_visual_change():
    width, height = 100, 100
    bounds = (0, 0, width, height)
    left = bytearray(width * height * 4)
    right = bytearray(left)
    # Simulate a software cursor disappearing at the old point and appearing at the new one.
    for x, y in ((20, 20), (80, 80)):
        buf = left if x == 20 else right
        buf[(y * width + x) * 4] = 255
    before = Frame(width, height, bytes(left), 1, bounds, (20, 20))
    after = Frame(width, height, bytes(right), 1, bounds, (80, 80))
    assert not screen_changed(before, after, threshold=0.0001)


def test_cursor_does_not_hide_unrelated_screen_change():
    width, height = 100, 100
    bounds = (0, 0, width, height)
    a = bytes(width * height * 4)
    b = bytearray(a)
    b[(50 * width + 50) * 4] = 255
    assert screen_changed(Frame(width, height, a, 1, bounds, (10, 10)),
                          Frame(width, height, bytes(b), 1, bounds, (20, 20)), threshold=0.0001)


def test_foreground_probe_checks_target_and_rechecks_after_capture(monkeypatch):
    import sys
    import screen_scanner
    import super_screen_probe as probe

    class User32:
        hwnd = 12
        def GetForegroundWindow(self): return self.hwnd
        def GetWindowThreadProcessId(self, hwnd, ptr): ptr._obj.value = 123456
        def IsWindowVisible(self, hwnd): return True
        def IsIconic(self, hwnd): return False
        def GetCursorPos(self, ptr):
            ptr._obj.x, ptr._obj.y = 1, 1
            return True
    user = User32()
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(screen_scanner, '_win32_libs', lambda: (user, None, None))
    monkeypatch.setattr(screen_scanner, '_get_visible_window_rect', lambda *_: (0, 0, 20, 20))
    monkeypatch.setattr(screen_scanner, '_capture_rect_bgra', lambda *a, **k: (bytes(20 * 20 * 4), 20, 20, 1.0))
    monitor = probe.ForegroundScreenProbe()
    assert monitor.capture().cursor == (1, 1)
    user.hwnd = 13
    with pytest.raises(RuntimeError, match='Target window changed'):
        monitor.capture()
    user.hwnd = 12
    def changed_during_capture(*args, **kwargs):
        user.hwnd = 13
        return bytes(20 * 20 * 4), 20, 20, 1.0
    monkeypatch.setattr(screen_scanner, '_capture_rect_bgra', changed_during_capture)
    with pytest.raises(RuntimeError, match='during capture'):
        monitor.capture()


def test_local_button_change_below_global_threshold_is_detected():
    width, height = 544, 400
    original = bytes(width * height * 4)
    changed = bytearray(original)
    for y in range(72, 82):
        for x in range(96, 106):
            changed[(y * width + x) * 4] = 100
    bounds = (0, 0, width, height)
    assert screen_changed(Frame(width, height, original, 1, bounds), Frame(width, height, bytes(changed), 1, bounds))


def test_sparse_local_noise_does_not_count_as_button_change():
    width, height = 544, 400
    original = bytes(width * height * 4)
    changed = bytearray(original)
    for i in range(20):
        changed[((72 + i // 5) * width + 96 + i % 5) * 4] = 100
    bounds = (0, 0, width, height)
    assert not screen_changed(Frame(width, height, original, 1, bounds), Frame(width, height, bytes(changed), 1, bounds))
