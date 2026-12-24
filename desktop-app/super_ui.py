"""Qt editor for desktop-owned compound buttons."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QComboBox, QDoubleSpinBox, QSpinBox,
                               QPushButton, QMessageBox)
from macro_shortcuts import normalize_shortcut, shortcut_conflict
from super_sequences import SuperSequence, SuperStep


class SuperEditor(QDialog):
    def __init__(self, *, sequence, macros, shortcut, shortcut_map, language, parent=None):
        super().__init__(parent)
        self.ar = language == 'ar'
        self.original = sequence
        self.result_sequence = None
        self.result_shortcut = ''
        self.shortcut_map = shortcut_map
        self.steps = list(sequence.steps) if sequence else []
        self.setWindowTitle(self.t('Compound button', 'زر مركّب'))
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.t('Name', 'الاسم')))
        self.name = QLineEdit(sequence.name if sequence else '')
        self.name.setMaxLength(80)
        layout.addWidget(self.name)
        layout.addWidget(QLabel(self.t('Shortcut (optional; uses the selected shortcut mode)', 'الاختصار (اختياري؛ يستخدم وضع الاختصارات المختار)')))
        self.shortcut = QLineEdit(shortcut)
        self.shortcut.setMaxLength(24)
        layout.addWidget(self.shortcut)
        layout.addWidget(QLabel(self.t('Steps in execution order', 'الخطوات بالترتيب')))
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        for label, cb in [(self.t('Up', 'أعلى'), lambda: self.move(-1)),
                          (self.t('Down', 'أسفل'), lambda: self.move(1)),
                          (self.t('Remove', 'حذف الخطوة'), self.remove)]:
            btn = QPushButton(label); btn.clicked.connect(cb); row.addWidget(btn)
        layout.addLayout(row)
        self.kind = QComboBox()
        for en, ar, value in [('Copy selection / scan number', 'نسخ التحديد / البحث عن رقم', 'copy'),
                               ('Paste', 'لصق', 'paste'), ('Run macro', 'تشغيل ماكرو', 'macro'),
                               ('Next browser tab', 'التبويب التالي', 'tab_next'),
                               ('Previous browser tab', 'التبويب السابق', 'tab_previous'),
                               ('Wait', 'انتظار', 'wait')]:
            self.kind.addItem(self.t(en, ar), value)
        layout.addWidget(self.kind)
        options = QHBoxLayout()
        self.macro = QComboBox()
        for m in macros: self.macro.addItem(m.name, m.id)
        self.count = QSpinBox(); self.count.setRange(1, 50); self.count.setValue(1)
        self.delay = QDoubleSpinBox(); self.delay.setRange(0, 600); self.delay.setDecimals(1); self.delay.setSingleStep(0.5)
        options.addWidget(QLabel(self.t('Macro:', 'الماكرو:'))); options.addWidget(self.macro, 1)
        options.addWidget(QLabel(self.t('Tabs:', 'عدد التبويبات:'))); options.addWidget(self.count)
        options.addWidget(QLabel(self.t('Wait before (sec):', 'انتظار قبلها (ثانية):'))); options.addWidget(self.delay)
        layout.addLayout(options)
        add = QPushButton(self.t('Add step', 'إضافة خطوة')); add.clicked.connect(self.add_step); layout.addWidget(add)
        footer = QHBoxLayout()
        cancel = QPushButton(self.t('Cancel', 'إلغاء')); cancel.clicked.connect(self.reject)
        save = QPushButton(self.t('Save', 'حفظ')); save.clicked.connect(self.save)
        footer.addStretch(); footer.addWidget(cancel); footer.addWidget(save); layout.addLayout(footer)
        self.refresh()

    def t(self, en, ar): return ar if self.ar else en

    def refresh(self):
        self.list.clear()
        for i, s in enumerate(self.steps, 1):
            label = self.kind.itemText(self.kind.findData(s.kind))
            if s.kind == 'macro':
                n = self.macro.findData(s.macro_id)
                label += ': ' + (self.macro.itemText(n) if n >= 0 else self.t('Missing macro', 'ماكرو محذوف'))
            if s.kind.startswith('tab_'): label += f' × {s.count}'
            if s.delay_ms: label += f' ({s.delay_ms / 1000:g} s)'
            self.list.addItem(f'{i}. {label}')

    def add_step(self):
        kind = self.kind.currentData()
        mid = str(self.macro.currentData() or '') if kind == 'macro' else ''
        try:
            self.steps.append(SuperStep(kind, round(self.delay.value() * 1000), mid, self.count.value()))
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e)); return
        self.refresh(); self.list.setCurrentRow(len(self.steps) - 1)

    def remove(self):
        n = self.list.currentRow()
        if 0 <= n < len(self.steps): del self.steps[n]; self.refresh(); self.list.setCurrentRow(min(n, len(self.steps)-1))

    def move(self, delta):
        n = self.list.currentRow(); target = n + delta
        if n >= 0 and 0 <= target < len(self.steps):
            self.steps[n], self.steps[target] = self.steps[target], self.steps[n]
            self.refresh(); self.list.setCurrentRow(target)

    def save(self):
        import uuid
        sid = self.original.id if self.original else 'super:' + str(uuid.uuid4())
        value = self.shortcut.text().strip()
        if value and (not normalize_shortcut(value) or shortcut_conflict(self.shortcut_map, sid, value)):
            QMessageBox.warning(self, self.windowTitle(), self.t('Invalid or conflicting shortcut.', 'الاختصار غير صالح أو متعارض.')); return
        try:
            result = SuperSequence(sid, self.name.text().strip(), tuple(self.steps))
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc)); return
        self.result_sequence = result; self.result_shortcut = value; self.accept()
