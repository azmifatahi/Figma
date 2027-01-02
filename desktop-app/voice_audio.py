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


def resample_pcm16(samples, source_rate, target_rate):
    """Linearly resample finite mono PCM; never access outside the clip."""
    data = array('h', samples)
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError('Invalid sample rate')
    if source_rate == target_rate or not data:
        return data
    count = max(1, round(len(data) * target_rate / source_rate))
    out = array('h')
    for i in range(count):
        index, fraction = divmod(i * source_rate, target_rate)
        if index >= len(data) - 1:
            out.append(data[-1])
        else:
            out.append(round((data[index] * (target_rate - fraction) + data[index + 1] * fraction) / target_rate))
    return out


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

    def __init__(self, stream_factory=None, input_stream_factory=None):
        self.mixer = VoiceMixer(SAMPLE_RATE, duck_gain=0.0)
        self._factory = stream_factory
        self._input_factory = input_stream_factory
        self._stream = None
        self._record_stream = None
        self._record_rate = SAMPLE_RATE
        self._record_channels = 1
        self._route_rate = SAMPLE_RATE
        self._input_channels = 1
        self._output_channels = 1
        self._duck_gain = 0.0
        self._speaker_gain = 1.0
        self._route_fault = ''
        self._lock = threading.Lock()
        self._recording = False
        self._record_pending = False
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
        if input_device == virtual_output_device:
            raise ValueError('Input and virtual output must be different devices (feedback risk)')
        failures = []
        for rate in (48000, 44100, 32000, 16000):
            for in_channels, out_channels in ((1, 1), (1, 2), (2, 2), (2, 1)):
                stream = None
                try:
                    self._route_rate = rate
                    self._input_channels, self._output_channels = in_channels, out_channels
                    self.mixer = VoiceMixer(rate, duck_gain=self._duck_gain)
                    self.mixer.set_speaker_gain(self._speaker_gain)
                    stream = factory(samplerate=rate, channels=(in_channels, out_channels), dtype='int16',
                                     device=(input_device, virtual_output_device), callback=self._callback)
                    stream.start()
                    self._route_fault = ''
                    self._stream = stream
                    return
                except Exception as exc:
                    failures.append(f'{rate}/{in_channels}/{out_channels}: {exc}')
                    if stream is not None:
                        try: stream.close()
                        except Exception: pass
        self._route_fault = 'Cannot open audio route: ' + '; '.join(failures)
        raise RuntimeError(self._route_fault)

    def set_duck_gain(self, gain):
        if not 0 <= float(gain) <= 1:
            raise ValueError('Invalid duck gain')
        self._duck_gain = float(gain)
        self.mixer.set_duck_gain(gain)

    def set_speaker_mode(self, enabled):
        self._speaker_gain = 0.35 if enabled else 1.0
        self.mixer.set_speaker_gain(self._speaker_gain)

    def route_status(self):
        if self._stream is None:
            return ('error', self._route_fault) if self._route_fault else ('off', '')
        try:
            if not getattr(self._stream, 'active', True):
                return 'error', 'Audio device stopped or disconnected'
        except Exception:
            return 'error', 'Audio device stopped or disconnected'
        if self._route_fault:
            return 'error', self._route_fault
        return 'active', ''

    def prepare_clip(self, samples):
        return resample_pcm16(samples, SAMPLE_RATE, self._route_rate)

    def _callback(self, indata, outdata, frames, time_info, status):
        try:
            mic = _pcm_decode(bytes(indata))
            if len(mic) != frames * self._input_channels:
                raise ValueError('Invalid input frame count')
            if self._input_channels == 2:
                mic = array('h', ((mic[i] + mic[i + 1]) // 2 for i in range(0, len(mic), 2)))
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
                    remain = self._record_rate * MAX_RECORD_SECONDS - len(self._recorded)
                    self._recorded.extend(mic[:remain])
                    if len(self._recorded) >= self._record_rate * MAX_RECORD_SECONDS:
                        self._recording = False
            mixed = self.mixer.mix(mic)
            visual_peak, _ = levels(mixed)
            with self._lock:
                self._waveform.append(visual_peak)
            if self._output_channels == 2:
                mixed = array('h', (sample for value in mixed for sample in (value, value)))
            outdata[:] = _pcm_encode(mixed)
        except Exception:
            # Fail silent rather than leaking stale audio buffers on callback errors.
            outdata[:] = bytes(len(outdata))
            with self._lock:
                self._overflow = True
                self._route_fault = 'Audio processing failed'
                self._recording = False

    def _record_callback(self, indata, frames, time_info, status):
        try:
            mic = _pcm_decode(bytes(indata))
            if len(mic) != frames * self._record_channels:
                raise ValueError('Invalid input frame count')
            if self._record_channels == 2:
                mic = array('h', ((mic[i] + mic[i + 1]) // 2 for i in range(0, len(mic), 2)))
            peak, rms = levels(mic)
            with self._lock:
                self._peak, self._rms = peak, rms
                self._waveform.append(peak)
                if status: self._overflow = True
                if self._recording:
                    self._quiet_samples = self._quiet_samples + frames if rms < .003 else 0
                    self._clipped |= peak >= .98
                    remaining = self._record_rate * MAX_RECORD_SECONDS - len(self._recorded)
                    self._recorded.extend(mic[:remaining])
                    if len(self._recorded) >= self._record_rate * MAX_RECORD_SECONDS:
                        self._recording = False
        except Exception:
            with self._lock:
                self._overflow = True
                self._recording = False

    def start_recording(self, input_device=None):
        with self._lock:
            if self._record_pending:
                raise RuntimeError('Already recording')
            if self._stream is None and input_device is None:
                raise RuntimeError('Choose a microphone before recording')
            self._recorded = array('h')
            self._overflow = self._clipped = False
            self._quiet_samples = 0
            self._waveform.clear()
            self._record_rate = self._route_rate if self._stream is not None else SAMPLE_RATE
            self._recording = True
            self._record_pending = True
            if self._stream is not None:
                self.mixer.set_recording_mute(True)
                return
        # Capture microphone alone when no call route is running.
        factory = self._input_factory
        if factory is None:
            try:
                import sounddevice
                factory = sounddevice.RawInputStream
            except Exception:
                with self._lock:
                    self._recording = False
                    self._record_pending = False
                raise
        failures = []
        for rate in (48000, 44100, 32000, 16000):
            for channels in (1, 2):
                stream = None
                try:
                    self._record_rate, self._record_channels = rate, channels
                    stream = factory(samplerate=rate, channels=channels, dtype='int16', device=input_device,
                                     callback=self._record_callback)
                    stream.start()
                    self._record_stream = stream
                    return
                except Exception as exc:
                    failures.append(f'{rate} Hz/{channels}ch: {exc}')
                    if stream is not None:
                        try: stream.close()
                        except Exception: pass
                    with self._lock:
                        self._recorded = array('h')
        with self._lock:
            self._recording = False
            self._record_pending = False
        raise RuntimeError('Cannot open microphone: ' + '; '.join(failures))

    def finish_recording(self) -> array:
        with self._lock:
            self._recording = False
            self._record_pending = False
            self.mixer.set_recording_mute(False)
            stream, self._record_stream = self._record_stream, None
        if stream is not None:
            try: stream.stop()
            finally: stream.close()
        with self._lock:
            result, self._recorded = self._recorded, array('h')
        if self._record_rate != SAMPLE_RATE:
            result = resample_pcm16(result, self._record_rate, SAMPLE_RATE)
        return result

    def recording_pending(self):
        with self._lock:
            return self._record_pending

    def status(self) -> tuple[bool, float, float, bool]:
        with self._lock:
            return self._recording, self._peak, self._rms, self._overflow

    def visual_status(self):
        with self._lock:
            return list(self._waveform), len(self._recorded) / self._record_rate, self._clipped, self._quiet_samples / self._record_rate

    def close(self):
        if self._record_stream is not None:
            self.finish_recording()
        with self._lock:
            self._recording = False
            self._record_pending = False
            self.mixer.set_recording_mute(False)
        stream, self._stream = self._stream, None
        self._route_fault = ''
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
