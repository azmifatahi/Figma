"""Optional, isolated Voice Beta setup and clip controls."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget, QCheckBox)


class Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.values = []
        self.setMinimumHeight(48)

    def update_samples(self, samples):
        self.values = samples
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#101a32'))
        painter.setPen(QPen(QColor('#53d3c9'), 2))
        n = max(1, len(self.values))
        for i, level in enumerate(self.values):
            x = round((i + .5) * self.width() / n)
            radius = max(1, round(min(1.0, level) * (self.height() - 8) / 2))
            painter.drawLine(x, self.height() // 2 - radius, x, self.height() // 2 + radius)
        painter.end()


class VoiceDialog(QDialog):
    def __init__(self, service, parent=None, on_clips_changed=lambda: None,
                 other_shortcuts=lambda: (), on_shortcuts_changed=lambda: None):
        super().__init__(parent)
        self.service = service
        self.on_clips_changed = on_clips_changed
        self.other_shortcuts = other_shortcuts
        self.on_shortcuts_changed = on_shortcuts_changed
        self.setWindowTitle('Voice — Beta')
        self.resize(590, 550)
        root = QVBoxLayout(self)
        hint = QLabel('اختر المايك الحقيقي ومخرج جهاز الصوت الافتراضي، ثم اختر مدخل الجهاز الافتراضي في منصة المكالمات. عند تشغيل المسار يصل المايك إلى منصة المكالمة.\nSelect your physical microphone and virtual cable playback device. Select the cable recording device as the call microphone. Starting the route sends your microphone to the call.')
        hint.setWordWrap(True)
        root.addWidget(hint)
        warning = QLabel('وضع السماعة قد يلتقط صوت العميل؛ التوهين لا يزيل الصدى الصوتي. الأفضل استخدام سماعة، أو معالجة صدى في منصة المكالمة. / Speakers can feed remote audio into the microphone; attenuation is not echo cancellation. A headset is recommended.')
        warning.setWordWrap(True); root.addWidget(warning)
        self.duck = QComboBox()
        self.duck.addItem('كتم المايك أثناء المقطع / Mute mic during clip', 0.0)
        self.duck.addItem('خفض المايك أثناء المقطع / Duck mic during clip', 0.25)
        self.duck.addItem('المايك مستمر / Keep mic live', 1.0)
        root.addWidget(self.duck)
        self.speaker_mode = QCheckBox('وضع أمان السماعة: خفض المايك / Speaker safety: attenuate microphone')
        root.addWidget(self.speaker_mode)
        self.duck.currentIndexChanged.connect(lambda: self.service.audio.set_duck_gain(self.duck.currentData()))
        self.speaker_mode.toggled.connect(self.service.audio.set_speaker_mode)
        self.inputs, self.outputs, self.preview_device = QComboBox(), QComboBox(), QComboBox()
        self._preview_stream = None
        root.addWidget(QLabel('الميكروفون / Microphone'))
        root.addWidget(self.inputs)
        root.addWidget(QLabel('المخرج الافتراضي / Virtual cable output'))
        root.addWidget(self.outputs)
        root.addWidget(QLabel('سماعة المعاينة المحلية / Local preview speaker'))
        root.addWidget(self.preview_device)
        row = QHBoxLayout()
        self.refresh_devices = QPushButton('تحديث الأجهزة / Refresh devices')
        self.route_button = QPushButton('تشغيل المسار / Start routing')
        row.addWidget(self.refresh_devices); row.addWidget(self.route_button)
        root.addLayout(row)
        self.status_label = QLabel('المسار متوقف / Routing off')
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.meter = QProgressBar(); self.meter.setRange(0, 100)
        root.addWidget(self.meter)
        self.waveform = Waveform(); root.addWidget(self.waveform)
        self.listbox = QListWidget(); root.addWidget(self.listbox, 1)
        row = QHBoxLayout()
        self.record_button = QPushButton('تسجيل / Record')
        self.finish_button = QPushButton('إنهاء التسجيل / Save recording')
        self.delete_button = QPushButton('حذف / Delete')
        for item in (self.record_button, self.finish_button, self.delete_button): row.addWidget(item)
        root.addLayout(row)
        row = QHBoxLayout()
        self.play_button = QPushButton('▶ Play')
        self.pause_button = QPushButton('Ⅱ Pause')
        self.resume_button = QPushButton('▷ Resume')
        self.stop_button = QPushButton('■ Stop')
        self.preview_button = QPushButton('اختبار محلي / Test')
        for item in (self.play_button, self.pause_button, self.resume_button, self.stop_button, self.preview_button): row.addWidget(item)
        root.addLayout(row)
        row = QHBoxLayout()
        self.rename_button = QPushButton('إعادة تسمية / Rename')
        self.trim_button = QPushButton('قص الصمت / Trim')
        self.normalize_button = QPushButton('موازنة / Normalize')
        self.shortcut_button = QPushButton('اختصار / Shortcut')
        for item in (self.rename_button, self.trim_button, self.normalize_button, self.shortcut_button): row.addWidget(item)
        root.addLayout(row)
        self.control_shortcut_button = QPushButton('اختصارات التحكم / Pause, Resume, Stop shortcuts')
        root.addWidget(self.control_shortcut_button)
        self.control_shortcut_button.clicked.connect(self._control_shortcut)
        self.rename_button.clicked.connect(self._rename)
        self.trim_button.clicked.connect(lambda: self._edit('trim'))
        self.normalize_button.clicked.connect(lambda: self._edit('normalize'))
        self.shortcut_button.clicked.connect(self._shortcut)
        self.refresh_devices.clicked.connect(lambda: self._devices())
        self.route_button.clicked.connect(self._route)
        self.record_button.clicked.connect(self._record)
        self.finish_button.clicked.connect(self._finish)
        self.delete_button.clicked.connect(self._delete)
        self.play_button.clicked.connect(self._play)
        self.preview_button.clicked.connect(self._preview)
        self.pause_button.clicked.connect(lambda: self._run(self.service.pause))
        self.resume_button.clicked.connect(lambda: self._run(self.service.resume))
        self.stop_button.clicked.connect(lambda: self._run(self.service.stop))
        self.timer = QTimer(self); self.timer.timeout.connect(self._status); self.timer.start(150)
        self._refresh_clips()
        self._devices(silent=True)

    def _run(self, action):
        try:
            action()
            return True
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc))
            return False

    def _devices(self, silent=False):
        try:
            import sounddevice as sd
            devices, hosts = sd.query_devices(), sd.query_hostapis()
            self.inputs.clear(); self.outputs.clear(); self.preview_device.clear()
            prefs = self.service.device_preferences()
            for index, device in enumerate(devices):
                host = hosts[device['hostapi']]['name']
                stable_name = f"{host} :: {device['name']}"
                label = f"{stable_name} ({index})"
                if device['max_input_channels'] > 0:
                    self.inputs.addItem(label, (index, stable_name))
                if device['max_output_channels'] > 0:
                    self.outputs.addItem(label, (index, stable_name))
                    self.preview_device.addItem(label, (index, stable_name))
            for box, key in ((self.inputs, 'input'), (self.outputs, 'output'), (self.preview_device, 'preview')):
                # Never silently select the wrong device if it disappeared or is ambiguous.
                matches = [i for i in range(box.count()) if box.itemData(i)[1] == prefs.get(key)]
                box.setCurrentIndex(matches[0] if len(matches) == 1 else -1)
        except Exception as exc:
            if not silent:
                QMessageBox.warning(self, 'Voice Beta', str(exc))

    def _record(self):
        def start():
            selected = self.inputs.currentData()
            self.service.start_recording(selected[0] if selected else None)
        self._run(start)

    def _route(self):
        def action():
            if self.service._route_active:
                if self.service.audio.recording_pending():
                    answer = QMessageBox.question(self, 'Voice Beta', 'إيقاف وحذف التسجيل؟ / Stop and discard the recording?')
                    if answer != QMessageBox.StandardButton.Yes: return
                self.service.close_route()
            else:
                inp, out = self.inputs.currentData(), self.outputs.currentData()
                if inp is None or out is None: raise ValueError('Choose the microphone and virtual output / اختر المايك والمخرج الافتراضي')
                in_name, out_name = inp[1].lower(), out[1].lower()
                virtual_tags = ('vb-audio', 'virtual cable', 'cable output', 'cable input')
                if any(tag in in_name for tag in virtual_tags) and any(tag in out_name for tag in virtual_tags):
                    raise ValueError('Virtual input and output may form a loop; select a physical microphone.')
                self.service.start_route(inp[0], out[0])
                preview = self.preview_device.currentData()
                self.service.save_device_preferences(input=inp[1], output=out[1], preview=preview[1] if preview else '')
        self._run(action)
        self._status()

    def _status(self):
        active = self.service._route_active
        recording, peak, rms, overflow = self.service.audio.status()
        self.meter.setValue(round(peak * 100))
        waveform, seconds, clipped, quiet_seconds = self.service.audio.visual_status()
        self.waveform.update_samples(waveform)
        status = '● تسجيل / Recording' if recording else ('المسار نشط / Routing active' if active else 'المسار متوقف / Routing off')
        route_state, route_error = self.service.routing_state()
        if route_state == 'error': status += ' — خطأ جهاز / Device error: ' + route_error[:180]
        if overflow: status += ' — Audio error / خطأ صوت'
        if clipped: status += ' — تشبع / Clipping'
        if recording and quiet_seconds >= 2: status += ' — صمت / Silence'
        if recording: status += f'  {seconds:.1f}s'
        status += f'  Peak {peak:.0%} · RMS {rms:.0%}'
        self.status_label.setText(status)
        self.route_button.setText('إيقاف المسار / Stop routing' if active else 'تشغيل المسار / Start routing')
        self.inputs.setEnabled(not active and not recording)
        self.outputs.setEnabled(not active and not recording)
        self.refresh_devices.setEnabled(not active and not recording)
        self.record_button.setEnabled(not self.service.audio.recording_pending())
        self.finish_button.setEnabled(self.service.audio.recording_pending())

    def _refresh_clips(self):
        self.listbox.clear()
        from PySide6.QtWidgets import QListWidgetItem
        for clip in self.service.list_clips():
            item = QListWidgetItem(clip['name'] + (f" — F8 {clip['shortcut']}" if clip['shortcut'] else ''))
            item.setData(Qt.ItemDataRole.UserRole, clip['id'])
            self.listbox.addItem(item)

    def _id(self):
        item = self.listbox.currentItem()
        if item is None: raise ValueError('اختر مقطعاً / Select a clip')
        return item.data(Qt.ItemDataRole.UserRole)

    def _finish(self):
        try:
            # Stop capture before opening a name prompt, including when cancelled.
            samples = self.service.take_recording()
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc))
            return
        name, ok = QInputDialog.getText(self, 'Voice Beta', 'اسم المقطع / Clip name')
        if not ok or not name.strip(): return
        def save():
            self.service.store.save(name, samples)
            self._refresh_clips()
            self.on_clips_changed()
        self._run(save)

    def closeEvent(self, event):
        if self.service.audio.recording_pending():
            answer = QMessageBox.question(self, 'Voice Beta',
                'إيقاف التسجيل وحذفه؟ / Stop and discard this recording?')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.service.audio.finish_recording()
        if self._preview_stream is not None:
            self._preview_stream.stop(); self._preview_stream.close(); self._preview_stream = None
        super().closeEvent(event)

    def _rename(self):
        try: clip_id = self._id()
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc)); return
        value, ok = QInputDialog.getText(self, 'Voice Beta', 'الاسم الجديد / New name')
        if ok:
            def save():
                self.service.rename(clip_id, value)
                self._refresh_clips(); self.on_clips_changed()
            self._run(save)

    def _shortcut(self):
        try: clip_id = self._id()
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc)); return
        value, ok = QInputDialog.getText(self, 'Voice Beta', 'F8 ثم الاختصار / F8 then shortcut (empty removes)')
        if ok:
            def save():
                self.service.set_shortcut(clip_id, value, self.other_shortcuts())
                self._refresh_clips(); self.on_shortcuts_changed()
            self._run(save)

    def _control_shortcut(self):
        action, ok = QInputDialog.getItem(self, 'Voice Beta', 'التحكم / Action', ['pause', 'resume', 'stop'], 0, False)
        if not ok: return
        value, ok = QInputDialog.getText(self, 'Voice Beta', 'F8 ثم الاختصار / F8 then shortcut (empty removes)')
        if ok:
            def save():
                self.service.set_control_shortcut(action, value, self.other_shortcuts())
                self.on_shortcuts_changed()
            self._run(save)

    def _edit(self, operation):
        def edit():
            self.service.edit_audio(self._id(), operation)
            self._refresh_clips()
        self._run(edit)

    def _preview(self):
        def play():
            import sounddevice as sd
            from voice_audio import SAMPLE_RATE, _pcm_encode
            from voice_engine import VoiceMixer
            selected = self.preview_device.currentData()
            if selected is None: raise ValueError('Choose a local speaker / اختر سماعة للمعاينة')
            output = self.outputs.currentData()
            if output and selected[1] == output[1]:
                raise ValueError('Choose a different speaker from the virtual call output')
            samples = self.service.store.read(self._id())
            if self._preview_stream is not None:
                self._preview_stream.stop(); self._preview_stream.close(); self._preview_stream = None
            mixer = VoiceMixer(SAMPLE_RATE)
            mixer.load(samples); mixer.play()
            def callback(outdata, frames, time_info, status):
                outdata[:] = _pcm_encode(mixer.mix([0] * frames))
                if mixer.state == 'stopped': raise sd.CallbackStop()
            stream = sd.RawOutputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                                        device=selected[0], callback=callback)
            try: stream.start()
            except Exception:
                stream.close()
                raise
            self._preview_stream = stream
        self._run(play)

    def _play(self):
        if self._run(lambda: self.service.play(self._id())):
            self.hide()
    def _delete(self):
        def delete():
            self.service.delete(self._id())
            self._refresh_clips()
            self.on_clips_changed()
            self.on_shortcuts_changed()
        self._run(delete)
