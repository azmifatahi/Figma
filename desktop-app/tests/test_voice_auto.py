from array import array
import pytest
from voice_auto import find_devices
from voice_audio import VoiceAudio
from voice_service import VoiceService


class Stream:
    def __init__(self, **kw):
        self.kw = kw
        self.active = False
    def start(self): self.active = True
    def stop(self): self.active = False
    def close(self): self.active = False


def test_device_selection_requires_mapper_and_unambiguous_virtual_cable():
    hosts = [{'name': 'MME'}, {'name': 'Windows WASAPI'}]
    devices = [
        {'name': 'Microsoft Sound Mapper - Input', 'hostapi': 0, 'max_input_channels': 2, 'max_output_channels': 0},
        {'name': 'CABLE Input (VB-Audio Virtual Cable)', 'hostapi': 0, 'max_input_channels': 0, 'max_output_channels': 2},
        {'name': 'CABLE Input (VB-Audio Virtual Cable)', 'hostapi': 1, 'max_input_channels': 0, 'max_output_channels': 2},
    ]
    assert find_devices(devices, hosts) == (0, 1)
    assert find_devices(devices[:1], hosts, need_cable=False) == (0, None)
    with pytest.raises(RuntimeError, match='not found or is ambiguous'):
        find_devices(devices[:1], hosts)
    with pytest.raises(RuntimeError, match='not found or is ambiguous'):
        find_devices(devices + [devices[1]], hosts)
    with pytest.raises(RuntimeError, match='mapper'):
        find_devices(devices[1:], hosts)


def test_auto_reconnect_follows_default_and_fails_closed(tmp_path):
    current = ['endpoint-a', 'Headset', 1, 2]
    def resolver(**kwargs):
        if current[0] is None:
            raise RuntimeError('No physical default microphone')
        return tuple(current)
    audio = VoiceAudio(Stream)
    service = VoiceService(tmp_path, audio=audio, auto_resolver=resolver)
    service._auto_enabled = True
    service._auto_check()
    assert service.routing_state() == ('active', '')
    old = audio._stream
    clip = service.store.save('Hello', array('h', [1000] * 1000))
    service.play(clip)
    current[:2] = ['endpoint-b', 'Bluetooth']
    service._auto_check()
    assert not old.active and audio._stream is not old
    assert service.auto_status()[1] == 'Bluetooth'
    assert audio.mixer.state == 'stopped'
    current[0] = None
    service._auto_check()
    assert service.routing_state()[0] == 'error'
    assert audio._stream is None
    with pytest.raises(RuntimeError, match='No physical'):
        service.play(clip)
    service.shutdown()


def test_default_change_during_recording_requires_finish(tmp_path):
    current = ['a', 'Mic', 1, 2]
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream), auto_resolver=lambda **kwargs: tuple(current))
    service._auto_enabled = True
    service._auto_check()
    service.start_recording()
    current[0] = 'b'
    service._auto_check()
    assert service.routing_state()[0] == 'error'
    assert service.audio.recording_pending()
    service.audio.finish_recording()
    service._auto_check()
    assert service.routing_state()[0] == 'active'
    service.shutdown()


def test_automatic_preference_restarts_and_can_be_disabled(tmp_path):
    import threading
    started = threading.Event()
    def resolver(**kwargs):
        started.set()
        return ('id-1', 'Wired headset', 1, 2)
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream), auto_resolver=resolver)
    service.enable_auto()
    assert started.wait(3)
    # Acquiring the lock waits for the connection attempt to finish.
    with service._lock:
        assert service.routing_state()[0] == 'active'
    service.shutdown()
    restored = VoiceService(tmp_path, audio=VoiceAudio(Stream), auto_resolver=resolver)
    with restored._lock:
        assert restored.auto_status()[0]
    restored.disable_auto()
    restored.shutdown()
    again = VoiceService(tmp_path, audio=VoiceAudio(Stream), auto_resolver=resolver)
    assert not again.auto_status()[0]
    again.shutdown()


def test_default_changed_before_recording_is_not_captured_from_old_route(tmp_path):
    current = ['a', 'Wired', 1, 2]
    service = VoiceService(tmp_path, audio=VoiceAudio(Stream), auto_resolver=lambda **kwargs: tuple(current))
    service._auto_enabled = True
    service._auto_check()
    current[0] = 'b'
    with pytest.raises(RuntimeError, match='Microphone changed'):
        service.start_default_recording()
    assert not service.audio.recording_pending()
    service.shutdown()
