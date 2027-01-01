"""Experimental isolated voice storage and explicitly configured audio routing.

No device is opened or OS default changed until ``start`` is called. The output
must be the *playback* side of a separately installed virtual audio cable; the
other side is selected as microphone in the call application. A user must explicitly choose the devices.
"""
from __future__ import annotations

from array import array
from collections import deque
from pathlib import Path
import json
import os
import re
import sys
import threading
import uuid
import wave

from voice_engine import VoiceMixer, levels

SAMPLE_RATE = 48000
MAX_RECORD_SECONDS = 180
_ID = re.compile(r'^[0-9a-f]{32}$')


def _pcm_decode(data: bytes) -> array:
    if len(data) % 2:
        raise ValueError('Invalid PCM16 byte length')
    result = array('h')
    result.frombytes(data)
    if sys.byteorder != 'little':
        result.byteswap()
    return result


def _pcm_encode(samples: array) -> bytes:
    result = array('h', samples)
    if sys.byteorder != 'little':
        result.byteswap()
    return result.tobytes()


class VoiceStore:
    """Store clips separately from application settings, macros and Super."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, clip_id: str) -> Path:
        if not _ID.fullmatch(str(clip_id)):
            raise ValueError('Invalid clip ID')
        return self.folder / (clip_id + '.wav')

    def save(self, name: str, samples: array) -> str:
        if not samples or len(samples) > SAMPLE_RATE * MAX_RECORD_SECONDS:
            raise ValueError('Invalid recording length')
        name = str(name).strip()
        if not name or len(name) > 80:
            raise ValueError('Invalid clip name')
        clip_id = uuid.uuid4().hex
        target = self._path(clip_id)
        tmp = target.with_suffix('.tmp')
        try:
            with wave.open(str(tmp), 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(SAMPLE_RATE)
                output.writeframes(_pcm_encode(samples))
            os.replace(tmp, target)
            meta = self.folder / (clip_id + '.json')
            with meta.open('x', encoding='utf-8') as f:
                json.dump({'id': clip_id, 'name': name}, f, ensure_ascii=False)
        except Exception:
            tmp.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise
        return clip_id

    def read(self, clip_id: str) -> array:
        with wave.open(str(self._path(clip_id)), 'rb') as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, SAMPLE_RATE):
                raise ValueError('Unsupported recording format')
            if source.getnframes() > SAMPLE_RATE * MAX_RECORD_SECONDS:
                raise ValueError('Recording is too long')
            return _pcm_decode(source.readframes(source.getnframes()))

    def list(self) -> list[dict]:
        result = []
        for path in self.folder.glob('*.json'):
            if not _ID.fullmatch(path.stem):
                continue
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if data.get('id') == path.stem and isinstance(data.get('name'), str) and self._path(path.stem).is_file():
                    result.append({'id': path.stem, 'name': data['name'][:80], 'shortcut': str(data.get('shortcut', ''))[:24]})
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return sorted(result, key=lambda item: item['name'].casefold())

    def update_metadata(self, clip_id: str, *, name=None, shortcut=None) -> None:
        path = self._path(clip_id)
        meta = path.with_suffix('.json')
        if not path.is_file():
            raise FileNotFoundError('Voice clip not found')
        data = json.loads(meta.read_text(encoding='utf-8'))
        if data.get('id') != clip_id:
            raise ValueError('Invalid clip metadata')
        if name is not None:
            value = str(name).strip()
            if not value or len(value) > 80:
                raise ValueError('Invalid clip name')
            data['name'] = value
        if shortcut is not None:
            value = str(shortcut).strip().casefold()
            if len(value) > 24 or any(not ch.isprintable() for ch in value):
                raise ValueError('Invalid voice shortcut')
            data['shortcut'] = value
        temp = meta.with_suffix('.json.tmp')
        try:
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            os.replace(temp, meta)
        finally:
            temp.unlink(missing_ok=True)

    def replace(self, clip_id: str, samples: array) -> None:
        path = self._path(clip_id)
        if not path.is_file():
            raise FileNotFoundError('Voice clip not found')
        if not samples or len(samples) > SAMPLE_RATE * MAX_RECORD_SECONDS:
            raise ValueError('Invalid recording length')
        tmp = path.with_suffix('.edit.tmp')
        try:
            with wave.open(str(tmp), 'wb') as output:
                output.setnchannels(1); output.setsampwidth(2); output.setframerate(SAMPLE_RATE)
                output.writeframes(_pcm_encode(samples))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def delete(self, clip_id: str) -> None:
        path = self._path(clip_id)
        path.unlink(missing_ok=True)
        path.with_suffix('.json').unlink(missing_ok=True)


class VoiceAudio:
    """Mono PCM mixer and bounded recorder using an explicitly selected duplex stream."""

    def __init__(self, stream_factory=None):
        self.mixer = VoiceMixer(SAMPLE_RATE)
        self._factory = stream_factory
        self._stream = None
        self._lock = threading.Lock()
        self._recording = False
        self._recorded = array('h')
        self._peak = self._rms = 0.0
        self._overflow = False
        self._waveform = deque(maxlen=100)
        self._clipped = False
        self._quiet_samples = 0

    def start(self, input_device, virtual_output_device):
        if input_device is None or virtual_output_device is None:
            raise ValueError('Choose a physical input and virtual output explicitly')
        if self._stream is not None:
            raise RuntimeError('Audio routing is already running')
        factory = self._factory
        if factory is None:
            import sounddevice
            factory = sounddevice.RawStream
        stream = factory(samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                         device=(input_device, virtual_output_device), callback=self._callback)
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        self._stream = stream

    def _callback(self, indata, outdata, frames, time_info, status):
        try:
            mic = _pcm_decode(bytes(indata))
            if len(mic) != frames:
                raise ValueError('Invalid input frame count')
            peak, rms = levels(mic)
            with self._lock:
                self._peak, self._rms = peak, rms
                if self._recording:
                    self._quiet_samples = self._quiet_samples + frames if rms < .003 else 0
                if self._recording and peak >= .98:
                    self._clipped = True
                if status:
                    self._overflow = True
                if self._recording:
                    remain = SAMPLE_RATE * MAX_RECORD_SECONDS - len(self._recorded)
                    self._recorded.extend(mic[:remain])
                    if len(self._recorded) >= SAMPLE_RATE * MAX_RECORD_SECONDS:
                        self._recording = False
            mixed = self.mixer.mix(mic)
            visual_peak, _ = levels(mixed)
            with self._lock:
                self._waveform.append(visual_peak)
            outdata[:] = _pcm_encode(mixed)
        except Exception:
            # Fail silent rather than leaking stale audio buffers on callback errors.
            outdata[:] = bytes(len(outdata))
            with self._lock:
                self._overflow = True
                self._recording = False

    def start_recording(self):
        with self._lock:
            if self._stream is None:
                raise RuntimeError('Audio routing is not running')
            if self._recording:
                raise RuntimeError('Already recording')
            self._recorded = array('h')
            self._overflow = False
            self._clipped = False
            self._quiet_samples = 0
            self._waveform.clear()
            self._recording = True

    def finish_recording(self) -> array:
        with self._lock:
            self._recording = False
            result = self._recorded
            self._recorded = array('h')
            return result

    def status(self) -> tuple[bool, float, float, bool]:
        with self._lock:
            return self._recording, self._peak, self._rms, self._overflow

    def visual_status(self):
        with self._lock:
            return list(self._waveform), len(self._recorded) / SAMPLE_RATE, self._clipped, self._quiet_samples / SAMPLE_RATE

    def close(self):
        with self._lock:
            self._recording = False
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
