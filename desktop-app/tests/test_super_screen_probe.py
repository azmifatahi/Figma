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
