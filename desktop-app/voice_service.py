"""Independent, explicit voice routing and command service (experimental).

Creating a service opens no microphone or audio device. The caller must invoke
``start_route`` with a physical capture device and a virtual playback device.
The service intentionally exposes no macro/Super or Bluetooth dependencies.
"""
from __future__ import annotations

from pathlib import Path
import threading

from voice_audio import VoiceAudio, VoiceStore


class VoiceService:
    def __init__(self, directory: Path, *, audio=None):
        self.store = VoiceStore(directory)
        self.audio = audio if audio is not None else VoiceAudio()
        self._lock = threading.RLock()
        self._route_active = False
        self._loaded_id = None

    def start_route(self, physical_input, virtual_output):
        with self._lock:
            if self._route_active:
                raise RuntimeError('Voice routing is already active')
            self.audio.start(physical_input, virtual_output)
            self._route_active = True

    def close_route(self):
        with self._lock:
            try:
                self.audio.close()
            finally:
                self.audio.mixer.load([])
                self._loaded_id = None
                self._route_active = False

    def list_clips(self):
        return self.store.list()

    def start_recording(self):
        with self._lock:
            if not self._route_active:
                raise RuntimeError('Configure voice routing first')
            self.audio.start_recording()

    def take_recording(self):
        with self._lock:
            samples = self.audio.finish_recording()
            if self.audio.status()[3]:
                raise RuntimeError('Audio capture failed or overflowed; recording discarded')
            if not samples:
                raise RuntimeError('Recording is empty')
            return samples

    def finish_recording(self, name):
        return self.store.save(name, self.take_recording())

    def play(self, clip_id):
        with self._lock:
            if not self._route_active:
                raise RuntimeError('Configure voice routing first')
            if self.audio.status()[0]:
                raise RuntimeError('Finish recording before playing a clip')
            if self.audio.mixer.state in ('playing', 'pausing', 'stopping'):
                raise RuntimeError('Stop the current clip before playing another')
            # Resume is explicit and only for the currently loaded clip.
            self.audio.mixer.load(self.store.read(clip_id))
            self._loaded_id = clip_id
            self.audio.mixer.play()

    def pause(self):
        with self._lock:
            self.audio.mixer.pause()

    def resume(self):
        with self._lock:
            if not self._route_active or self.audio.mixer.state != 'paused':
                raise RuntimeError('No paused clip to resume')
            self.audio.mixer.play()

    def stop(self):
        with self._lock:
            self.audio.mixer.stop()

    def delete(self, clip_id):
        with self._lock:
            if clip_id == self._loaded_id and self.audio.mixer.state != 'stopped':
                raise RuntimeError('Stop the clip before deleting it')
            self.store.delete(clip_id)
            if clip_id == self._loaded_id:
                self._loaded_id = None
                self.audio.mixer.load([])
