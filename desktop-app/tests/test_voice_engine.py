from voice_engine import VoiceMixer, levels


def test_pause_resume_and_stop_keep_microphone_and_ramp_clip():
    mixer = VoiceMixer(8000, fade_ms=1)
    mixer.load([8000] * 100)
    mixer.play()
    assert list(mixer.mix([100] * 8)) == [1100, 2100, 3100, 4100, 5100, 6100, 7100, 8100]
    mixer.pause()
    assert list(mixer.mix([100] * 8)) == [7100, 6100, 5100, 4100, 3100, 2100, 1100, 100]
    assert mixer.state == 'paused' and mixer.position == 16
    assert list(mixer.mix([100] * 5)) == [100] * 5
    mixer.play()
    assert list(mixer.mix([100] * 8))[-1] == 8100
    assert mixer.position == 24
    mixer.stop()
    mixer.mix([100] * 8)
    assert mixer.state == 'stopped' and mixer.position == 0


def test_saturation_and_levels():
    mixer = VoiceMixer(8000, fade_ms=1)
    mixer.load([32767] * 16)
    mixer.play()
    assert list(mixer.mix([32000] * 8)) == [32767] * 8
    assert levels([]) == (0.0, 0.0)
    assert levels([-32768, 0]) == (1.0, 2 ** -0.5)


def test_clip_end_fades_and_returns_to_microphone():
    mixer = VoiceMixer(8000, fade_ms=1)
    mixer.load([8000] * 16)
    mixer.play()
    output = list(mixer.mix([100] * 18))
    assert output[14:18] == [1100, 100, 100, 100]
    assert mixer.state == 'stopped'


def test_repeated_stop_preserves_fade():
    mixer = VoiceMixer(8000, fade_ms=1)
    mixer.load([8000] * 100)
    mixer.play(); mixer.mix([0] * 8)
    mixer.stop(); mixer.stop()
    assert list(mixer.mix([0] * 8)) == [7000, 6000, 5000, 4000, 3000, 2000, 1000, 0]
