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
    assert service.list_clips() == [{'id': clip, 'name': 'Sample', 'shortcut': ''}]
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


def test_rename_shortcut_conflicts_and_edit(tmp_path):
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream))
    one = service.store.save('One', array('h', [0] * 4000 + [1000] * 100 + [0] * 4000))
    two = service.store.save('Two', array('h', [500] * 100))
    service.rename(one, 'Renamed')
    service.set_shortcut(one, 'abc')
    with pytest.raises(ValueError, match='conflicts'):
        service.set_shortcut(two, 'ab')
    with pytest.raises(ValueError, match='conflicts'):
        service.set_shortcut(two, 'copy1', ['copy'])
    service.edit_audio(one, 'trim')
    assert len(service.store.read(one)) == 4900
    service.edit_audio(one, 'normalize')
    assert max(service.store.read(one)) == 3000
    assert next(x for x in service.list_clips() if x['id'] == one)['shortcut'] == 'abc'


def test_control_shortcuts_are_independent_and_conflict_safe(tmp_path):
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream))
    clip = service.store.save('Clip', array('h', [100] * 100))
    service.set_control_shortcut('pause', 'p1')
    assert VoiceService(tmp_path, audio=VoiceAudio(Stream)).control_shortcuts() == {'pause': 'p1'}
    with pytest.raises(ValueError, match='conflicts'):
        service.set_shortcut(clip, 'p')
    with pytest.raises(ValueError, match='conflicts'):
        service.set_control_shortcut('stop', 'p12')
    service.set_control_shortcut('pause', '')
    assert service.control_shortcuts() == {}


def test_play_resume_offline_report_route_before_other_errors(tmp_path):
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream))
    with pytest.raises(RuntimeError, match='route is not active'):
        service.play('not-a-valid-id')
    with pytest.raises(RuntimeError, match='route is not active'):
        service.resume()
    service.start_route(1, 2)
    service.audio._stream.active = False
    assert service.routing_state()[0] == 'error'
    with pytest.raises(RuntimeError, match='device stopped'):
        service.play('not-a-valid-id')
    service.close_route()
