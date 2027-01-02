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


def test_duck_mute_and_return_are_smooth():
    mixer = VoiceMixer(8000, fade_ms=1, mic_fade_ms=50, duck_gain=0)
    mixer.load([1000] * 4000)
    mixer.play()
    down = mixer.mix([10000] * 500)
    assert 0 < down[0] < 11000 and down[-1] == 1000
    mixer.pause()
    back = mixer.mix([10000] * 500)
    assert back[-1] == 10000 and mixer.state == 'paused'
    mixer.set_recording_mute(True)
    assert mixer.mix([10000] * 500)[-1] == 0
    mixer.set_recording_mute(False)
    assert mixer.mix([10000] * 500)[-1] == 10000


def test_speaker_mode_attenuates_microphone_without_false_echo_cancellation_claim():
    mixer = VoiceMixer(8000, mic_fade_ms=50)
    mixer.set_speaker_gain(.35)
    assert abs(mixer.mix([10000] * 500)[-1] - 3500) <= 1
    mixer.set_speaker_gain(1.0)
    assert mixer.mix([10000] * 500)[-1] == 10000


def test_clip_waits_for_microphone_mute_and_stop_during_fade():
    mixer = VoiceMixer(8000, fade_ms=1, mic_fade_ms=50, duck_gain=0)
    mixer.load([10000] * 2000)
    mixer.play()
    fading = mixer.mix([2000] * 390)
    assert mixer.position == 0 and max(fading) <= 2000
    mixer.stop()
    mixer.mix([2000] * 500)
    assert mixer.position == 0 and mixer.state == 'stopped'
    mixer.play()
    output = mixer.mix([2000] * 500)
    assert max(output) == 10000
    assert mixer.position > 0
