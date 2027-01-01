from array import array
import pytest
from voice_audio import VoiceAudio
from voice_service import VoiceService


class Stream:
    def __init__(self, **kwargs): self.kwargs = kwargs
    def start(self): pass
    def stop(self): pass
    def close(self): pass


def test_route_lifecycle_is_explicit_and_independent(tmp_path):
    audio = VoiceAudio(Stream)
    service = VoiceService(tmp_path, audio=audio)
    clip = service.store.save('Sample', array('h', [100] * 1000))
    assert service.list_clips() == [{'id': clip, 'name': 'Sample'}]
    with pytest.raises(RuntimeError): service.play(clip)
    service.start_route(1, 2)
    service.play(clip)
    audio.mixer.mix([0] * 500)
    service.pause()
    audio.mixer.mix([0] * 400)
    pos = audio.mixer.position
    assert audio.mixer.state == 'paused'
    service.resume()
    assert audio.mixer.position == pos
    with pytest.raises(RuntimeError): service.delete(clip)
    service.stop()
    audio.mixer.mix([0] * 400)
    service.delete(clip)
    service.close_route()
    assert service.list_clips() == []


def test_recording_overflow_does_not_save_bad_audio(tmp_path):
    audio = VoiceAudio(Stream)
    service = VoiceService(tmp_path, audio=audio)
    service.start_route(1, 2)
    service.start_recording()
    audio._recorded = array('h', [1, 2, 3])
    audio._overflow = True
    with pytest.raises(RuntimeError, match='overflowed'):
        service.finish_recording('bad')
    assert service.list_clips() == []
    service.close_route()
