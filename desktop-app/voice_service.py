"""Independent, explicit voice routing and command service (experimental).

No device opens until Voice routing is enabled, or automatic routing was
previously enabled by the user. The service has no macro/Super or Bluetooth dependencies.
"""
from __future__ import annotations

from pathlib import Path
import logging
from logging.handlers import RotatingFileHandler
import json
import os
import threading

from voice_audio import VoiceAudio, VoiceStore


class VoiceService:
    def __init__(self, directory: Path, *, audio=None, auto_resolver=None):
        self.store = VoiceStore(directory)
        self.audio = audio if audio is not None else VoiceAudio()
        self._lock = threading.RLock()
        self._route_active = False
        self._loaded_id = None
        self._control_path = Path(directory) / 'voice_controls.json'
        self._log = logging.getLogger('zoltool.voice.' + str(Path(directory).resolve()))
        if not self._log.handlers:
            handler = RotatingFileHandler(Path(directory) / 'voice.log', maxBytes=256000, backupCount=2, encoding='utf-8')
            self._log.addHandler(handler)
        self._log.setLevel(logging.WARNING)
        self._log.propagate = False
        from voice_auto import resolve_devices
        self._auto_resolver = auto_resolver or resolve_devices
        self._auto_path = Path(directory) / 'voice_auto.json'
        self._auto_enabled = False
        self._auto_endpoint = None
        self._auto_name = ''
        self._auto_error = ''
        self._auto_wake = threading.Event()
        self._auto_stop = threading.Event()
        self._auto_worker = None
        try:
            self._auto_enabled = json.loads(self._auto_path.read_text(encoding='utf-8')).get('enabled') is True
        except (OSError, ValueError, AttributeError):
            pass
        if self._auto_enabled:
            self._start_auto_worker()

    def _save_auto(self):
        tmp = self._auto_path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps({'enabled': self._auto_enabled}), encoding='utf-8')
            os.replace(tmp, self._auto_path)
        finally:
            tmp.unlink(missing_ok=True)

    def _start_auto_worker(self):
        if self._auto_worker and self._auto_worker.is_alive():
            self._auto_wake.set()
            return
        self._auto_stop.clear()
        self._auto_worker = threading.Thread(target=self._auto_loop, name='VoiceAutoRoute', daemon=True)
        self._auto_worker.start()

    def enable_auto(self):
        with self._lock:
            if self.audio.recording_pending():
                raise RuntimeError('Finish recording before connecting Voice')
            self._auto_enabled = True
            self._auto_error = 'Connecting default microphone and virtual cable...'
            self._save_auto()
            self._start_auto_worker()
            self._auto_wake.set()

    def disable_auto(self):
        with self._lock:
            self._auto_enabled = False
            self._save_auto()
            self.close_route()
            self._auto_endpoint = None
            self._auto_error = ''
        self._auto_wake.set()

    def _auto_loop(self):
        import sys
        com = None
        try:
            if sys.platform == 'win32':
                import comtypes as com
                com.CoInitialize()
            while not self._auto_stop.is_set():
                self._auto_check()
                self._auto_wake.wait(2.0)
                self._auto_wake.clear()
        except Exception as exc:
            with self._lock:
                self._auto_error = 'Automatic route monitor failed: ' + str(exc)
                self._log.warning('%s', self._auto_error)
                if self._route_active and not self.audio.recording_pending():
                    self.close_route()
        finally:
            if com is not None:
                com.CoUninitialize()

    def _auto_check(self):
        with self._lock:
            if not self._auto_enabled or self._auto_stop.is_set():
                return
            try:
                endpoint, name, microphone, cable = self._auto_resolver()
                self._auto_name = name
                if self._route_active and endpoint == self._auto_endpoint and self.audio.route_status()[0] == 'active':
                    self._auto_error = ''
                    return
                if self.audio.recording_pending():
                    raise RuntimeError('Microphone changed or route stopped; finish recording before reconnecting')
                if self._route_active:
                    self.close_route()
                self.audio.set_duck_gain(0.0)
                self.audio.set_speaker_mode(False)
                self.start_route(microphone, cable)
                self._auto_endpoint = endpoint
                self._auto_error = ''
            except Exception as exc:
                error = str(exc) or 'Automatic audio route failed'
                if error != self._auto_error:
                    self._log.warning('Automatic route: %s', error)
                self._auto_error = error
                # Do not keep sending an outdated microphone when Windows has
                # no safe default. Preserve an in-progress recording for saving.
                if self._route_active and not self.audio.recording_pending():
                    self.close_route()
                self._auto_endpoint = None

    def shutdown(self):
        self._auto_stop.set()
        self._auto_wake.set()
        worker = self._auto_worker
        if worker and worker is not threading.current_thread():
            worker.join(timeout=10)
        with self._lock:
            self.close_route()

    def auto_status(self):
        return self._auto_enabled, self._auto_name, self._auto_error

    def start_default_recording(self):
        endpoint, _, microphone, _ = self._auto_resolver(need_cable=False)
        with self._lock:
            if self._auto_enabled and self._route_active and endpoint != self._auto_endpoint:
                self._auto_wake.set()
                raise RuntimeError('تغيّر المايك؛ انتظر إعادة الاتصال / Microphone changed; wait for reconnect')
            self.start_recording(microphone)

    def device_preferences(self):
        path = self.store.folder / 'voice_devices.json'
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return {k: data[k] for k in ('input', 'output', 'preview') if isinstance(data.get(k), str)}
        except (OSError, ValueError):
            pass
        return {}

    def save_device_preferences(self, **devices):
        path = self.store.folder / 'voice_devices.json'
        data = {key: str(value) for key, value in devices.items() if key in ('input', 'output', 'preview') and value}
        tmp = path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def control_shortcuts(self):
        try:
            data = json.loads(self._control_path.read_text(encoding='utf-8'))
            if not isinstance(data, dict): return {}
            from macro_shortcuts import normalize_shortcut
            return {action: normalize_shortcut(data.get(action)) for action in ('pause', 'resume', 'stop')
                    if normalize_shortcut(data.get(action))}
        except (OSError, ValueError, TypeError):
            return {}

    def set_control_shortcut(self, action, shortcut, external_shortcuts=()):
        from macro_shortcuts import normalize_shortcut
        if action not in ('pause', 'resume', 'stop'): raise ValueError('Unknown voice action')
        value = str(shortcut or '').strip().casefold()
        if value and normalize_shortcut(value) != value: raise ValueError('Invalid shortcut')
        with self._lock:
            controls = self.control_shortcuts()
            others = [value for key, value in controls.items() if key != action]
            others.extend(clip['shortcut'] for clip in self.store.list())
            others.extend(str(x or '').strip().casefold() for x in external_shortcuts)
            if value and any(x and (x.startswith(value) or value.startswith(x)) for x in others):
                raise ValueError('Shortcut conflicts with an existing shortcut')
            if value: controls[action] = value
            else: controls.pop(action, None)
            tmp = self._control_path.with_suffix('.tmp')
            try:
                tmp.write_text(json.dumps(controls, ensure_ascii=False), encoding='utf-8')
                os.replace(tmp, self._control_path)
            finally:
                tmp.unlink(missing_ok=True)

    def start_route(self, physical_input, virtual_output):
        with self._lock:
            if self._route_active:
                raise RuntimeError('Voice routing is already active')
            if self.audio.recording_pending():
                raise RuntimeError('Stop recording before starting the route')
            try:
                self.audio.start(physical_input, virtual_output)
            except Exception as exc:
                self._log.warning('Route open failed: %s', exc)
                raise
            self._route_active = True
            if (self.audio._route_rate, self.audio._input_channels, self.audio._output_channels) != (48000, 1, 1):
                self._log.warning('Route format fallback: %s Hz, input %s ch, output %s ch',
                                  self.audio._route_rate, self.audio._input_channels, self.audio._output_channels)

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

    def start_recording(self, input_device=None):
        with self._lock:
            if self.audio.mixer.state != 'stopped':
                raise RuntimeError('Stop the current clip before recording')
            if self._route_active and self.routing_state()[0] != 'active':
                raise RuntimeError('Voice route is not ready; finish reconnecting before recording')
            try:
                self.audio.start_recording(input_device)
                if self.audio._record_rate != 48000 or (self.audio._record_stream is not None and self.audio._record_channels != 1):
                    self._log.warning('Recording format fallback: %s Hz', self.audio._record_rate)
            except Exception as exc:
                self._log.warning('Recording input failed: %s', exc)
                raise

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

    def routing_state(self):
        state, detail = self.audio.route_status()
        if self._auto_enabled and self._auto_error:
            return 'error', self._auto_error
        if self._route_active and state != 'active':
            return 'error', detail or 'Audio device unavailable'
        return state, detail

    def play(self, clip_id):
        with self._lock:
            state, detail = self.routing_state()
            if state != 'active':
                raise RuntimeError('مسار Voice غير جاهز؛ وصّل Voice في اللابتوب. / Voice route is not active. Connect Voice on the laptop. ' + detail)
            if self.audio.recording_pending():
                raise RuntimeError('Finish recording before playing a clip')
            if self.audio.mixer.state in ('playing', 'pausing', 'stopping'):
                raise RuntimeError('Stop the current clip before playing another')
            # Resume is explicit and only for the currently loaded clip.
            self.audio.mixer.load(self.audio.prepare_clip(self.store.read(clip_id)))
            self._loaded_id = clip_id
            self.audio.mixer.play()

    def pause(self):
        with self._lock:
            self.audio.mixer.pause()

    def resume(self):
        with self._lock:
            state, detail = self.routing_state()
            if state != 'active':
                raise RuntimeError('مسار Voice غير جاهز؛ وصّل Voice في اللابتوب. / Voice route is not active. Connect Voice on the laptop. ' + detail)
            if self.audio.mixer.state != 'paused':
                raise RuntimeError('No paused clip to resume')
            self.audio.mixer.play()

    def stop(self):
        with self._lock:
            self.audio.mixer.stop()

    def rename(self, clip_id, name):
        with self._lock:
            self.store.update_metadata(clip_id, name=name)

    def set_shortcut(self, clip_id, shortcut, external_shortcuts=()):
        from macro_shortcuts import normalize_shortcut
        value = str(shortcut or '').strip().casefold()
        if value and normalize_shortcut(value) != value:
            raise ValueError('Invalid shortcut')
        with self._lock:
            others = [clip['shortcut'] for clip in self.store.list() if clip['id'] != clip_id]
            others.extend(self.control_shortcuts().values())
            others.extend(str(value or '').strip().casefold() for value in external_shortcuts)
            if value and any(other and (value.startswith(other) or other.startswith(value)) for other in others):
                raise ValueError('Shortcut conflicts with an existing shortcut')
            self.store.update_metadata(clip_id, shortcut=value)

    def edit_audio(self, clip_id, operation):
        from voice_edit import normalize, trim_silence
        with self._lock:
            if clip_id == self._loaded_id and self.audio.mixer.state != 'stopped':
                raise RuntimeError('Stop the clip before editing it')
            source = self.store.read(clip_id)
            if operation == 'trim': result = trim_silence(source)
            elif operation == 'normalize': result = normalize(source)
            else: raise ValueError('Unknown voice edit')
            if not result: raise ValueError('Clip contains only silence')
            self.store.replace(clip_id, result)
            if clip_id == self._loaded_id:
                self.audio.mixer.load([])
                self._loaded_id = None

    def delete(self, clip_id):
        with self._lock:
            if clip_id == self._loaded_id and self.audio.mixer.state != 'stopped':
                raise RuntimeError('Stop the clip before deleting it')
            self.store.delete(clip_id)
            if clip_id == self._loaded_id:
                self._loaded_id = None
                self.audio.mixer.load([])
