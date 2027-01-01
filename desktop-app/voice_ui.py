"""Optional, isolated Voice Beta setup and clip controls."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QMessageBox, QProgressBar, QPushButton, QVBoxLayout)


class VoiceDialog(QDialog):
    def __init__(self, service, parent=None, on_clips_changed=lambda: None):
        super().__init__(parent)
        self.service = service
        self.on_clips_changed = on_clips_changed
        self.setWindowTitle('Voice — Beta')
        self.resize(590, 550)
        root = QVBoxLayout(self)
        hint = QLabel('اختر المايك الحقيقي ومخرج جهاز الصوت الافتراضي، ثم اختر مدخل الجهاز الافتراضي في منصة المكالمات. عند تشغيل المسار يصل المايك إلى منصة المكالمة.\nSelect your physical microphone and virtual cable playback device. Select the cable recording device as the call microphone. Starting the route sends your microphone to the call.')
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.inputs, self.outputs = QComboBox(), QComboBox()
        root.addWidget(QLabel('الميكروفون / Microphone'))
        root.addWidget(self.inputs)
        root.addWidget(QLabel('المخرج الافتراضي / Virtual cable output'))
        root.addWidget(self.outputs)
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
        for item in (self.play_button, self.pause_button, self.resume_button, self.stop_button): row.addWidget(item)
        root.addLayout(row)
        self.refresh_devices.clicked.connect(self._devices)
        self.route_button.clicked.connect(self._route)
        self.record_button.clicked.connect(lambda: self._run(self.service.start_recording))
        self.finish_button.clicked.connect(self._finish)
        self.delete_button.clicked.connect(self._delete)
        self.play_button.clicked.connect(self._play)
        self.pause_button.clicked.connect(lambda: self._run(self.service.pause))
        self.resume_button.clicked.connect(lambda: self._run(self.service.resume))
        self.stop_button.clicked.connect(lambda: self._run(self.service.stop))
        self.timer = QTimer(self); self.timer.timeout.connect(self._status); self.timer.start(150)
        self._refresh_clips()

    def _run(self, action):
        try:
            action()
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc))

    def _devices(self):
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            self.inputs.clear(); self.outputs.clear()
            for index, device in enumerate(devices):
                text = f"{device['name']} ({index})"
                if device['max_input_channels'] > 0: self.inputs.addItem(text, index)
                if device['max_output_channels'] > 0: self.outputs.addItem(text, index)
            self.inputs.setCurrentIndex(-1); self.outputs.setCurrentIndex(-1)
        except Exception as exc:
            QMessageBox.warning(self, 'Voice Beta', str(exc))

    def _route(self):
        def action():
            if self.service._route_active:
                self.service.close_route()
            else:
                self.service.start_route(self.inputs.currentData(), self.outputs.currentData())
        self._run(action)
        self._status()

    def _status(self):
        active = self.service._route_active
        recording, peak, rms, overflow = self.service.audio.status()
        self.meter.setValue(round(peak * 100))
        status = '● تسجيل / Recording' if recording else ('المسار نشط / Routing active' if active else 'المسار متوقف / Routing off')
        if overflow: status += ' — Audio error / خطأ صوت'
        status += f'  Peak {peak:.0%} · RMS {rms:.0%}'
        self.status_label.setText(status)
        self.route_button.setText('إيقاف المسار / Stop routing' if active else 'تشغيل المسار / Start routing')
        self.record_button.setEnabled(active and not recording)
        self.finish_button.setEnabled(active)

    def _refresh_clips(self):
        self.listbox.clear()
        from PySide6.QtWidgets import QListWidgetItem
        for clip in self.service.list_clips():
            item = QListWidgetItem(clip['name'])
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
        if self.service.audio.status()[0]:
            answer = QMessageBox.question(self, 'Voice Beta',
                'إيقاف التسجيل وحذفه؟ / Stop and discard this recording?')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.service.audio.finish_recording()
        super().closeEvent(event)

    def _play(self): self._run(lambda: self.service.play(self._id()))
    def _delete(self):
        def delete():
            self.service.delete(self._id())
            self._refresh_clips()
            self.on_clips_changed()
        self._run(delete)
