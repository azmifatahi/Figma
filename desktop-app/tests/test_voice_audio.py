from array import array
import pytest
from voice_audio import VoiceAudio, VoiceStore, SAMPLE_RATE, _pcm_encode, _pcm_decode


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
    def start(self): pass
    def stop(self): pass
    def close(self): self.closed = True
    def block(self, samples):
        raw = _pcm_encode(array('h', samples))
        out = bytearray(len(raw))
        self.kwargs['callback'](raw, out, len(samples), None, False)
        return list(_pcm_decode(bytes(out)))


def test_explicit_routing_record_mix_and_close():
    audio = VoiceAudio(FakeStream)
    with pytest.raises(ValueError):
        audio.start(None, 2)
    audio.start(1, 2)
    stream = audio._stream
    assert stream.kwargs['device'] == (1, 2)
    audio.start_recording()
    assert stream.block([100] * 3000)[-1] == 0
    clip = audio.finish_recording()
    assert len(clip) == 3000 and audio.status()[0] is False
    audio.mixer.load(array('h', [5000] * 1000))
    audio.mixer.play()
    assert max(stream.block([100] * 500)) > 100
    audio.close()
    assert stream.closed
    with pytest.raises(RuntimeError):
        audio.start_recording()


def test_storage_roundtrip_and_id_validation(tmp_path):
    store = VoiceStore(tmp_path)
    samples = array('h', [-32768, -10, 0, 32767])
    clip_id = store.save('مرحبا', samples)
    assert store.read(clip_id) == samples
    assert store.list() == [{'id': clip_id, 'name': 'مرحبا', 'shortcut': ''}]
    with pytest.raises(ValueError):
        store.read('../secret')
    store.delete(clip_id)
    assert store.list() == []


def test_recording_limit_and_stream_failure():
    audio = VoiceAudio(FakeStream)
    audio.start(1, 2)
    audio.start_recording()
    audio._recorded = array('h', [0]) * (SAMPLE_RATE * 180 - 2)
    audio._stream.block([1, 2, 3])
    assert audio.status()[0] is False
    assert len(audio.finish_recording()) == SAMPLE_RATE * 180
    audio.close()
    class BadStream(FakeStream):
        def start(self): raise RuntimeError('driver error')
    bad = VoiceAudio(BadStream)
    with pytest.raises(RuntimeError):
        bad.start(1, 2)
    assert bad._stream is None


def test_corrupt_metadata_is_ignored_and_clipping_observed(tmp_path):
    store = VoiceStore(tmp_path)
    bad = 'a' * 32
    (tmp_path / (bad + '.json')).write_text('[]', encoding='utf-8')
    (tmp_path / (bad + '.wav')).write_bytes(b'broken')
    assert store.list() == []
    audio = VoiceAudio(FakeStream)
    audio.start(1, 2)
    audio.start_recording()
    audio._stream.block([32767] * 100)
    samples, duration, clipped, silence = audio.visual_status()
    assert samples and clipped and duration > 0 and silence == 0
    audio.close()


def test_input_only_recording_fallback_and_resampling():
    class Input:
        def __init__(self, **kw):
            self.kw = kw
            if kw['samplerate'] != 16000 or kw['channels'] != 1:
                raise ValueError('unsupported format')
        def start(self): pass
        def stop(self): pass
        def close(self): pass
        def block(self, samples):
            self.kw['callback'](_pcm_encode(array('h', samples)), len(samples), None, False)
    audio = VoiceAudio(FakeStream, Input)
    audio.start_recording(4)
    assert audio.route_status()[0] == 'off'
    audio._record_stream.block([1200] * 160)
    result = audio.finish_recording()
    assert len(result) == 480 and set(result) == {1200}


def test_route_fallback_stereo_mixes_and_duplicates_output():
    class Fallback(FakeStream):
        def __init__(self, **kw):
            if kw['samplerate'] != 44100 or kw['channels'] != (2, 2):
                raise ValueError('unsupported')
            super().__init__(**kw)
    audio = VoiceAudio(Fallback)
    audio.start(1, 2)
    assert audio._route_rate == 44100
    raw = _pcm_encode(array('h', [2000, 4000] * 100))
    out = bytearray(len(raw))
    audio._callback(raw, out, 100, None, False)
    assert list(_pcm_decode(out)) == [3000, 3000] * 100
    assert len(audio.prepare_clip(array('h', [1000] * 480))) == 441
    audio.close()


def test_disconnected_route_and_same_device_guard():
    audio = VoiceAudio(FakeStream)
    with pytest.raises(ValueError, match='feedback'):
        audio.start(2, 2)
    audio.start(1, 2)
    audio._stream.active = False
    assert audio.route_status()[0] == 'error'
    audio.close()


def test_fault_from_initial_callback_is_not_cleared_when_stream_starts():
    class FaultyStart(FakeStream):
        def start(self):
            self.kwargs['callback'](b'bad', bytearray(8), 4, None, False)
    audio = VoiceAudio(FaultyStart)
    audio.start(1, 2)
    assert audio.route_status() == ('error', 'Audio processing failed')
    audio.close()
