"""ZolTool Desktop — Standalone Windows Bluetooth Classic SPP & Visual Macro Hub."""

from __future__ import annotations

import argparse
import copy
import datetime
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# Ensure sibling modules resolve cleanly regardless of working directory.
_APP_DIR = Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from bluetooth_server import BluetoothServer, BluetoothSession, ServerStatus, list_bluetooth_com_ports
from i18n import combine_delay_ms, format_duration, is_rtl, split_delay_ms, tr
from macro_recorder import (
    GlobalInputRecorder,
    LiveRecordingSession,
    MacroHudController,
    build_qt_recorder_classes,
)
from macro_storage import (
    ACTION_TYPES,
    MACRO_COLOR_PALETTE,
    CustomMacro,
    DesktopConfig,
    MacroStep,
    MacroStorage,
    generate_pin,
    is_valid_pin,
)
from screen_automator import MacroRunStatus, ScreenAutomator, enable_dpi_awareness
from updater import (
    APP_VERSION,
    UpdateCancelledError,
    UpdateInfo,
    apply_update_and_restart,
    can_write_target_exe,
    check_for_updates,
    cleanup_stale_updates,
    consume_last_update_error,
    consume_last_update_success,
    download_update,
    is_frozen_exe,
    update_log_path,
)


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", _APP_DIR))
    return base / relative


def build_stylesheet(theme: str) -> str:
    dark = theme != "light"
    if dark:
        bg = "#090E1A"
        surface = "#111827"
        surface_alt = "#182235"
        surface_hover = "#1F2C44"
        border = "#1E2B40"
        border_strong = "#334155"
        text = "#F8FAFC"
        text_sec = "#CBD5E1"
        text_muted = "#94A3B8"
        primary = "#6366F1"
        primary_hover = "#4F46E5"
        accent = "#06B6D4"
        accent_hover = "#0891B2"
        danger = "#EF4444"
        danger_hover = "#DC2626"
        danger_bg = "rgba(239, 68, 68, 0.14)"
        badge_bg = "rgba(6, 182, 212, 0.14)"
        badge_text = "#67E8F9"
        pill_bg = "#0F172A"
        pin_bg = "#0D1526"
        log_bg = "#0B1220"
        disabled_bg = "#131C2E"
        disabled_text = "#64748B"
        scroll_handle = "#334155"
    else:
        bg = "#EEF2F7"
        surface = "#FFFFFF"
        surface_alt = "#F4F6FA"
        surface_hover = "#E9EEF5"
        border = "#DCE3EE"
        border_strong = "#C5D0E0"
        text = "#0F172A"
        text_sec = "#334155"
        text_muted = "#64748B"
        primary = "#4F46E5"
        primary_hover = "#4338CA"
        accent = "#0891B2"
        accent_hover = "#0E7490"
        danger = "#DC2626"
        danger_hover = "#B91C1C"
        danger_bg = "rgba(220, 38, 38, 0.10)"
        badge_bg = "rgba(8, 145, 178, 0.11)"
        badge_text = "#0E7490"
        pill_bg = "#EEF2F6"
        pin_bg = "#EEF2FF"
        log_bg = "#F8FAFC"
        disabled_bg = "#E8EDF3"
        disabled_text = "#94A3B8"
        scroll_handle = "#CBD5E1"

    return f"""
    QMainWindow, QDialog {{
        background-color: {bg};
        color: {text};
        font-family: "Segoe UI", "Cairo", "Tahoma", sans-serif;
        font-size: 13px;
    }}
    QWidget {{
        color: {text};
        font-family: "Segoe UI", "Cairo", "Tahoma", sans-serif;
    }}
    QFrame#HeaderBar {{
        background-color: {surface};
        border: 1px solid {border};
        border-radius: 14px;
    }}
    QFrame#Card {{
        background-color: {surface};
        border: 1px solid {border};
        border-radius: 14px;
    }}
    QFrame#StatusPill {{
        background-color: {pill_bg};
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QFrame#Divider {{
        background-color: {border};
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}
    QFrame#MacroCard {{
        background-color: {surface_alt};
        border: 1px solid {border};
        border-radius: 11px;
    }}
    QFrame#MacroCard:hover {{
        border-color: {border_strong};
        background-color: {surface_hover};
    }}
    QFrame#DangerBanner {{
        background-color: {danger_bg};
        border: 1px solid {danger};
        border-radius: 10px;
    }}
    QFrame#UpdateBanner {{
        background-color: {badge_bg};
        border: 1px solid {accent};
        border-radius: 10px;
    }}
    QProgressBar {{
        background-color: {surface_alt};
        border: 1px solid {border_strong};
        border-radius: 6px;
        height: 10px;
        text-align: center;
        color: {text};
        font-size: 11px;
    }}
    QProgressBar::chunk {{
        background-color: {primary};
        border-radius: 5px;
    }}
    QFrame#PinBox {{
        background-color: {pin_bg};
        border: 1.5px solid {primary};
        border-radius: 12px;
    }}
    QLabel {{
        background: transparent;
        border: none;
    }}
    QLabel#Title {{
        font-size: 18px;
        font-weight: 700;
        color: {text};
    }}
    QLabel#Subtitle {{
        font-size: 11.5px;
        color: {text_muted};
    }}
    QLabel#SectionTitle {{
        font-size: 13.5px;
        font-weight: 700;
        color: {text};
    }}
    QLabel#Muted {{
        font-size: 11.5px;
        color: {text_muted};
    }}
    QLabel#Hint {{
        font-size: 11px;
        color: {text_muted};
        padding-left: 4px;
        padding-right: 4px;
    }}
    QLabel#Secondary {{
        font-size: 12.5px;
        color: {text_sec};
    }}
    QLabel#Badge {{
        background-color: {badge_bg};
        color: {badge_text};
        border: 1px solid {accent};
        border-radius: 10px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#CountBadge {{
        background-color: {pill_bg};
        color: {text_sec};
        border: 1px solid {border_strong};
        border-radius: 9px;
        padding: 1px 8px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#PillBadge {{
        background-color: {pill_bg};
        color: {text_muted};
        border: 1px solid {border};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 10.5px;
        font-weight: 600;
    }}
    QLabel#PinDigits {{
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 30px;
        font-weight: 800;
        letter-spacing: 8px;
        color: {primary};
        padding-top: 2px;
        padding-bottom: 2px;
    }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
        background-color: {surface_alt};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 5px 10px;
        font-size: 12.5px;
        selection-background-color: {primary};
    }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border-color: {primary};
    }}
    QPlainTextEdit#LogBox {{
        background-color: {log_bg};
        border: 1px solid {border};
        border-radius: 9px;
        padding: 6px 10px;
        font-family: "Consolas", "Cascadia Mono", monospace;
        font-size: 11.5px;
        color: {text_sec};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        border: none;
        width: 24px;
    }}
    QComboBox::down-arrow {{
        width: 0px;
        height: 0px;
        border-left: 5px solid transparent;
        border-right: 5px solid transparent;
        border-top: 5px solid {text_muted};
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {surface};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 4px;
        selection-background-color: {primary};
        selection-color: #FFFFFF;
        outline: 0;
    }}
    QCheckBox {{
        spacing: 8px;
        color: {text_sec};
        font-size: 12.5px;
    }}
    QCheckBox::indicator {{
        width: 17px;
        height: 17px;
        border-radius: 5px;
        border: 1.5px solid {border_strong};
        background-color: {surface_alt};
    }}
    QCheckBox::indicator:hover {{
        border-color: {primary};
    }}
    QCheckBox::indicator:checked {{
        border-color: {primary};
        background-color: qradialgradient(
            cx: 0.5, cy: 0.5, radius: 0.5,
            fx: 0.5, fy: 0.5,
            stop: 0.0 #FFFFFF,
            stop: 0.42 #FFFFFF,
            stop: 0.48 {primary},
            stop: 1.0 {primary}
        );
    }}
    QPushButton {{
        background-color: {surface_alt};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 9px;
        padding: 6px 13px;
        font-size: 12.5px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        border-color: {primary};
        background-color: {surface_hover};
    }}
    QPushButton:pressed {{
        background-color: {pill_bg};
    }}
    QPushButton:disabled {{
        background-color: {disabled_bg};
        border-color: {border};
        color: {disabled_text};
    }}
    QPushButton#PrimaryBtn {{
        background-color: {primary};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#PrimaryBtn:hover {{
        background-color: {primary_hover};
    }}
    QPushButton#PrimaryBtn:disabled {{
        background-color: {disabled_bg};
        color: {disabled_text};
    }}
    QPushButton#AccentBtn {{
        background-color: {accent};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#AccentBtn:hover {{
        background-color: {accent_hover};
    }}
    QPushButton#DangerBtn {{
        background-color: {danger};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#DangerBtn:hover {{
        background-color: {danger_hover};
    }}
    QPushButton#DangerOutlineBtn {{
        background-color: transparent;
        color: {danger};
        border: 1px solid {danger};
        border-radius: 9px;
        padding: 6px 13px;
        font-size: 12.5px;
        font-weight: 600;
    }}
    QPushButton#DangerOutlineBtn:hover {{
        background-color: {danger_bg};
    }}
    QPushButton#SmallBtn {{
        padding: 4px 10px;
        font-size: 11.5px;
        border-radius: 7px;
    }}
    QPushButton#SmallDangerBtn {{
        padding: 4px 10px;
        font-size: 11.5px;
        border-radius: 7px;
        color: {danger};
        border-color: {border_strong};
    }}
    QPushButton#SmallDangerBtn:hover {{
        border-color: {danger};
        background-color: {danger_bg};
    }}
    QSplitter::handle {{
        background: transparent;
        width: 12px;
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QScrollBar:vertical {{
        width: 7px;
        background: transparent;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {scroll_handle};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0px;
        background: transparent;
    }}
    QMenu {{
        background-color: {surface};
        color: {text};
        border: 1px solid {border_strong};
        border-radius: 8px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 18px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {primary};
        color: #FFFFFF;
    }}
    """


def run_gui() -> int:
    from PySide6.QtCore import QObject, QSize, QTimer, Qt, Signal  # type: ignore
    from PySide6.QtGui import QAction, QCloseEvent, QIcon, QPixmap  # type: ignore
    from PySide6.QtWidgets import (  # type: ignore
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDoubleSpinBox,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )

    ManualPointPickerOverlay, LiveRecordingToolbar, MacroRunHud = build_qt_recorder_classes()

    class MainBridge(QObject):
        bt_status = Signal(object)  # ServerStatus
        bt_auth_failed = Signal(str, str)
        bt_ui_message = Signal(dict)
        macro_status = Signal(object)  # MacroRunStatus
        record_count = Signal(int)
        record_stop_hotkey = Signal()
        update_checked = Signal(bool, object, str)  # silent, UpdateInfo|None, error
        update_progress = Signal(object, object)  # Python ints (bytes done, total)
        update_stage = Signal(str)  # downloading | verifying
        update_downloaded = Signal(object, str, bool)  # Path|None, error, cancelled
        log_line = Signal(str)

    class UpdateProgressDialog(QDialog):
        """Non-blocking, themed update progress dialog with working Cancel support."""

        def __init__(self, version: str, lang: str, on_cancel: Callable[[], None], parent=None) -> None:
            super().__init__(parent)
            self._version = version
            self._lang = lang
            self._on_cancel = on_cancel
            self._allow_close = False
            self._cancel_requested = False

            self.setWindowTitle(tr("section_updates", lang))
            self.setWindowModality(Qt.WindowModality.WindowModal)
            self.setMinimumWidth(420)
            self.setMaximumWidth(520)

            lay = QVBoxLayout(self)
            lay.setContentsMargins(20, 18, 20, 16)
            lay.setSpacing(10)

            self.lbl_title = QLabel(tr("update_downloading", lang, version=version, percent=0))
            self.lbl_title.setObjectName("SectionTitle")
            self.lbl_title.setWordWrap(True)
            lay.addWidget(self.lbl_title)

            self.bar = QProgressBar()
            self.bar.setRange(0, 0)  # indeterminate until first byte/total
            self.bar.setTextVisible(False)
            lay.addWidget(self.bar)

            self.lbl_detail = QLabel(tr("update_connecting", lang))
            self.lbl_detail.setObjectName("Muted")
            self.lbl_detail.setWordWrap(True)
            lay.addWidget(self.lbl_detail)

            btn_row = QHBoxLayout()
            btn_row.addStretch(1)
            self.btn_cancel = QPushButton(tr("update_btn_cancel", lang))
            self.btn_cancel.clicked.connect(self._request_cancel)
            btn_row.addWidget(self.btn_cancel)
            lay.addLayout(btn_row)

        def set_progress(self, done: int, total: int) -> None:
            if self._cancel_requested:
                return
            done_mb = max(0, done) / (1024.0 * 1024.0)
            if total > 0:
                pct = max(0, min(100, int((done * 100) / total)))
                total_mb = total / (1024.0 * 1024.0)
                if self.bar.maximum() != 100:
                    self.bar.setRange(0, 100)
                self.bar.setValue(pct)
                self.lbl_title.setText(tr("update_downloading", self._lang, version=self._version, percent=pct))
                self.lbl_detail.setText(
                    tr("update_downloading_bytes", self._lang, done_mb=done_mb, total_mb=total_mb, percent=pct)
                )
            else:
                if self.bar.maximum() != 0:
                    self.bar.setRange(0, 0)
                self.lbl_detail.setText(tr("update_downloading_indeterminate", self._lang, done_mb=done_mb))

        def set_stage(self, stage: str) -> None:
            if stage == "verifying":
                self.bar.setRange(0, 0)
                self.lbl_title.setText(tr("update_verifying", self._lang))
                self.lbl_detail.setText("")
                self.btn_cancel.setEnabled(False)
            elif stage == "restarting":
                self.bar.setRange(0, 100)
                self.bar.setValue(100)
                self.lbl_title.setText(tr("update_restarting", self._lang))
                self.btn_cancel.setEnabled(False)

        def _request_cancel(self) -> None:
            if self._cancel_requested or not self.btn_cancel.isEnabled():
                return
            self._cancel_requested = True
            self.btn_cancel.setEnabled(False)
            self.lbl_detail.setText(tr("update_cancelling", self._lang))
            self._on_cancel()

        def finish_and_close(self) -> None:
            self._allow_close = True
            self.hide()
            self.deleteLater()

        def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
            if self._allow_close:
                super().closeEvent(event)
                return
            if self.btn_cancel.isEnabled():
                self._request_cancel()
            event.ignore()

    class StepRowWidget(QFrame):
        changed = Signal()
        move_up = Signal(object)
        move_down = Signal(object)
        duplicate_req = Signal(object)
        delete_req = Signal(object)
        pick_single_req = Signal(object)

        def __init__(self, step: MacroStep, index: int, lang: str, show_controls: bool, parent=None) -> None:
            super().__init__(parent)
            self.setObjectName("MacroCard")
            self.step = copy.deepcopy(step)
            self._lang = lang

            root = QVBoxLayout(self)
            root.setContentsMargins(12, 10, 12, 10)
            root.setSpacing(8)

            header = QHBoxLayout()
            self.lbl_title = QLabel(tr("step_title", lang, index=index + 1))
            self.lbl_title.setStyleSheet("font-weight: 700; color: #6366F1;")
            header.addWidget(self.lbl_title)
            header.addStretch(1)

            self.controls_widget = QWidget()
            ctrl_layout = QHBoxLayout(self.controls_widget)
            ctrl_layout.setContentsMargins(0, 0, 0, 0)
            ctrl_layout.setSpacing(4)
            self.btn_up = QPushButton("↑")
            self.btn_down = QPushButton("↓")
            self.btn_dup = QPushButton(tr("btn_duplicate", lang))
            self.btn_del = QPushButton(tr("btn_delete", lang))
            for b in (self.btn_up, self.btn_down, self.btn_dup):
                b.setObjectName("SmallBtn")
            self.btn_del.setObjectName("SmallDangerBtn")
            self.btn_up.clicked.connect(lambda: self.move_up.emit(self))
            self.btn_down.clicked.connect(lambda: self.move_down.emit(self))
            self.btn_dup.clicked.connect(lambda: self.duplicate_req.emit(self))
            self.btn_del.clicked.connect(lambda: self.delete_req.emit(self))
            ctrl_layout.addWidget(self.btn_up)
            ctrl_layout.addWidget(self.btn_down)
            ctrl_layout.addWidget(self.btn_dup)
            ctrl_layout.addWidget(self.btn_del)
            self.controls_widget.setVisible(show_controls)
            header.addWidget(self.controls_widget)
            root.addLayout(header)

            grid = QGridLayout()
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(6)

            grid.addWidget(QLabel(tr("label_action", lang)), 0, 0)
            self.cmb_action = QComboBox()
            for act in ACTION_TYPES:
                self.cmb_action.addItem(tr(f"act_{act}", lang), act)
            cur_idx = self.cmb_action.findData(self.step.type)
            self.cmb_action.setCurrentIndex(cur_idx if cur_idx >= 0 else 0)
            self.cmb_action.currentIndexChanged.connect(self._on_action_changed)
            grid.addWidget(self.cmb_action, 0, 1, 1, 4)

            # Coordinates row
            self.coords_row = QWidget()
            c_lay = QHBoxLayout(self.coords_row)
            c_lay.setContentsMargins(0, 0, 0, 0)
            c_lay.setSpacing(6)
            c_lay.addWidget(QLabel(tr("label_x", lang)))
            self.spin_x = QSpinBox()
            self.spin_x.setRange(-10000, 10000)
            self.spin_x.setValue(int(self.step.x))
            self.spin_x.valueChanged.connect(self._sync_model)
            c_lay.addWidget(self.spin_x)
            c_lay.addWidget(QLabel(tr("label_y", lang)))
            self.spin_y = QSpinBox()
            self.spin_y.setRange(-10000, 10000)
            self.spin_y.setValue(int(self.step.y))
            self.spin_y.valueChanged.connect(self._sync_model)
            c_lay.addWidget(self.spin_y)
            self.btn_pick = QPushButton(tr("btn_pick_one", lang))
            self.btn_pick.setObjectName("AccentBtn")
            self.btn_pick.clicked.connect(lambda: self.pick_single_req.emit(self))
            c_lay.addWidget(self.btn_pick)
            c_lay.addStretch(1)
            grid.addWidget(self.coords_row, 1, 0, 1, 5)

            # Text / Hotkey row
            self.text_row = QWidget()
            t_lay = QHBoxLayout(self.text_row)
            t_lay.setContentsMargins(0, 0, 0, 0)
            t_lay.setSpacing(6)
            self.lbl_text = QLabel(tr("label_text", lang))
            self.edit_text = QLineEdit(self.step.text or ("+".join(self.step.keys) if self.step.keys else ""))
            self.edit_text.textChanged.connect(self._sync_model)
            t_lay.addWidget(self.lbl_text)
            t_lay.addWidget(self.edit_text, 1)
            grid.addWidget(self.text_row, 2, 0, 1, 5)

            # Scroll row
            self.scroll_row = QWidget()
            s_lay = QHBoxLayout(self.scroll_row)
            s_lay.setContentsMargins(0, 0, 0, 0)
            s_lay.setSpacing(6)
            s_lay.addWidget(QLabel(tr("label_scroll_dx", lang)))
            self.spin_dx = QSpinBox()
            self.spin_dx.setRange(-5000, 5000)
            self.spin_dx.setValue(int(self.step.scroll_dx))
            self.spin_dx.valueChanged.connect(self._sync_model)
            s_lay.addWidget(self.spin_dx)
            s_lay.addWidget(QLabel(tr("label_scroll_dy", lang)))
            self.spin_dy = QSpinBox()
            self.spin_dy.setRange(-5000, 5000)
            self.spin_dy.setValue(int(self.step.scroll_dy))
            self.spin_dy.valueChanged.connect(self._sync_model)
            s_lay.addWidget(self.spin_dy)
            s_lay.addStretch(1)
            grid.addWidget(self.scroll_row, 3, 0, 1, 5)

            # Delay (Minutes + Seconds)
            mins, secs = split_delay_ms(self.step.delay_ms)
            delay_row = QWidget()
            d_lay = QHBoxLayout(delay_row)
            d_lay.setContentsMargins(0, 0, 0, 0)
            d_lay.setSpacing(6)
            d_lbl = QLabel(tr("label_delay_before", lang))
            d_lbl.setObjectName("Secondary")
            d_lay.addWidget(d_lbl)
            self.spin_min = QSpinBox()
            self.spin_min.setRange(0, 120)
            self.spin_min.setValue(mins)
            self.spin_min.setSuffix(f" {tr('label_delay_min', lang)}")
            self.spin_min.valueChanged.connect(self._sync_model)
            self.spin_sec = QDoubleSpinBox()
            self.spin_sec.setRange(0.0, 59.9)
            self.spin_sec.setDecimals(1)
            self.spin_sec.setSingleStep(0.5)
            self.spin_sec.setValue(min(59.9, secs))
            self.spin_sec.setSuffix(f" {tr('label_delay_sec', lang)}")
            self.spin_sec.valueChanged.connect(self._sync_model)
            d_lay.addWidget(self.spin_min)
            d_lay.addWidget(self.spin_sec)
            d_lay.addStretch(1)
            grid.addWidget(delay_row, 4, 0, 1, 5)

            root.addLayout(grid)
            self._apply_field_visibility()

        def set_index_info(self, index: int, total: int, show_controls: bool) -> None:
            self.lbl_title.setText(tr("step_title", self._lang, index=index + 1))
            self.controls_widget.setVisible(show_controls)
            self.btn_up.setEnabled(index > 0)
            self.btn_down.setEnabled(index < total - 1)
            self.btn_del.setEnabled(total > 1)

        def set_coordinates(self, x: int, y: int) -> None:
            self.spin_x.setValue(int(x))
            self.spin_y.setValue(int(y))
            self._sync_model()

        def _on_action_changed(self) -> None:
            self._apply_field_visibility()
            self._sync_model()

        def _apply_field_visibility(self) -> None:
            act = str(self.cmb_action.currentData() or "CLICK")
            self.coords_row.setVisible(act not in ("WAIT",))
            if act == "HOTKEY":
                self.lbl_text.setText(tr("label_hotkey", self._lang))
                self.text_row.setVisible(True)
            elif act in ("TYPE_TEXT", "PASTE_TEXT"):
                self.lbl_text.setText(tr("label_text", self._lang))
                self.text_row.setVisible(True)
            else:
                self.text_row.setVisible(False)
            self.scroll_row.setVisible(act == "SCROLL")

        def _sync_model(self) -> None:
            act = str(self.cmb_action.currentData() or "CLICK")
            self.step.type = act
            self.step.x = self.spin_x.value()
            self.step.y = self.spin_y.value()
            self.step.text = self.edit_text.text()
            self.step.keys = []
            self.step.scroll_dx = self.spin_dx.value()
            self.step.scroll_dy = self.spin_dy.value()
            self.step.delay_ms = combine_delay_ms(self.spin_min.value(), self.spin_sec.value())
            self.changed.emit()

        def build_step(self) -> MacroStep:
            self._sync_model()
            return copy.deepcopy(self.step)

    class MacroEditorDialog(QDialog):
        def __init__(
            self,
            lang: str,
            macro: Optional[CustomMacro],
            on_pick_single: Callable[[Callable[[int, int], None]], None],
            on_pick_multi: Callable[[Callable[[List[MacroStep]], None]], None],
            on_test_run: Callable[[CustomMacro], None],
            parent=None,
        ) -> None:
            super().__init__(parent)
            self._lang = lang
            self._on_pick_single = on_pick_single
            self._on_pick_multi = on_pick_multi
            self._on_test_run = on_test_run
            self._editing_id = macro.id if macro is not None else str(uuid.uuid4())
            self._selected_color = macro.color_hex if macro is not None else MACRO_COLOR_PALETTE[0]
            self._mode = macro.mode if macro is not None else "macro"
            self._rows: List[StepRowWidget] = []
            self.result_macro: Optional[CustomMacro] = None

            self.setWindowTitle(tr("editor_title_edit" if macro is not None else "editor_title_new", lang))
            self.resize(640, 680)
            self.setMinimumWidth(540)

            root = QVBoxLayout(self)
            root.setContentsMargins(18, 16, 18, 16)
            root.setSpacing(12)

            # Metadata card
            meta_card = QFrame()
            meta_card.setObjectName("Card")
            m_lay = QVBoxLayout(meta_card)
            m_lay.setContentsMargins(14, 12, 14, 12)
            m_lay.setSpacing(10)

            m_lay.addWidget(QLabel(tr("label_macro_name", lang)))
            self.edit_name = QLineEdit(macro.name if macro is not None else "")
            self.edit_name.setPlaceholderText(tr("placeholder_macro_name", lang))
            self.edit_name.setMaxLength(48)
            m_lay.addWidget(self.edit_name)

            self.chk_overlay = QCheckBox(tr("label_show_overlay", lang))
            self.chk_overlay.setChecked(macro.show_on_overlay if macro is not None else True)
            m_lay.addWidget(self.chk_overlay)

            color_row = QHBoxLayout()
            color_row.addWidget(QLabel(tr("label_color", lang)))
            self._swatch_buttons: List[tuple[str, QPushButton]] = []
            for hex_col in MACRO_COLOR_PALETTE:
                btn = QPushButton("")
                btn.setFixedSize(26, 26)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, c=hex_col: self._select_color(c))
                color_row.addWidget(btn)
                self._swatch_buttons.append((hex_col, btn))
            color_row.addStretch(1)
            m_lay.addLayout(color_row)
            self._refresh_swatches()

            mode_row = QHBoxLayout()
            mode_row.addWidget(QLabel(tr("label_mode", lang)))
            self.btn_mode_single = QPushButton(tr("mode_single", lang))
            self.btn_mode_multi = QPushButton(tr("mode_multi", lang))
            self.btn_mode_single.setCheckable(True)
            self.btn_mode_multi.setCheckable(True)
            self.btn_mode_single.clicked.connect(lambda: self._set_mode("single"))
            self.btn_mode_multi.clicked.connect(lambda: self._set_mode("macro"))
            mode_row.addWidget(self.btn_mode_single)
            mode_row.addWidget(self.btn_mode_multi)
            mode_row.addStretch(1)
            m_lay.addLayout(mode_row)
            root.addWidget(meta_card)

            # Steps header
            steps_hdr = QHBoxLayout()
            lbl_steps = QLabel(tr("label_steps", lang))
            lbl_steps.setObjectName("SectionTitle")
            steps_hdr.addWidget(lbl_steps)
            self.lbl_total_delay = QLabel("")
            self.lbl_total_delay.setObjectName("Muted")
            steps_hdr.addWidget(self.lbl_total_delay)
            steps_hdr.addStretch(1)

            self.btn_pick_add = QPushButton(tr("btn_pick_add", lang))
            self.btn_pick_add.setObjectName("AccentBtn")
            self.btn_pick_add.clicked.connect(self._pick_multi_points)
            steps_hdr.addWidget(self.btn_pick_add)

            self.btn_add_step = QPushButton(f"+ {tr('btn_add_step', lang)}")
            self.btn_add_step.setObjectName("PrimaryBtn")
            self.btn_add_step.clicked.connect(lambda: self._append_step(MacroStep(type="CLICK", delay_ms=1000)))
            steps_hdr.addWidget(self.btn_add_step)
            root.addLayout(steps_hdr)

            # Scrollable steps area
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            self._steps_container = QWidget()
            self._steps_layout = QVBoxLayout(self._steps_container)
            self._steps_layout.setContentsMargins(0, 0, 4, 0)
            self._steps_layout.setSpacing(8)
            self._steps_layout.addStretch(1)
            scroll.setWidget(self._steps_container)
            root.addWidget(scroll, 1)

            # Footer buttons
            footer = QHBoxLayout()
            btn_test = QPushButton(tr("btn_test", lang))
            btn_test.clicked.connect(self._test_macro)
            footer.addWidget(btn_test)
            footer.addStretch(1)
            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.clicked.connect(self.reject)
            btn_save = QPushButton(tr("btn_save", lang))
            btn_save.setObjectName("PrimaryBtn")
            btn_save.setMinimumWidth(120)
            btn_save.clicked.connect(self._save_macro)
            footer.addWidget(btn_cancel)
            footer.addWidget(btn_save)
            root.addLayout(footer)

            initial_steps = copy.deepcopy(macro.steps) if (macro and macro.steps) else [MacroStep()]
            for step in initial_steps:
                self._append_step(step)
            self._set_mode("macro" if (self._mode == "macro" or len(initial_steps) > 1) else "single")

        def _select_color(self, hex_col: str) -> None:
            self._selected_color = hex_col
            self._refresh_swatches()

        def _refresh_swatches(self) -> None:
            for hex_col, btn in self._swatch_buttons:
                selected = hex_col.upper() == self._selected_color.upper()
                ring = "3px solid #F8FAFC" if selected else "1px solid rgba(148,163,184,0.4)"
                btn.setStyleSheet(
                    f"background-color: {hex_col}; border-radius: 13px; border: {ring}; padding: 0;"
                )

        def _set_mode(self, mode: str) -> None:
            self._mode = "macro" if mode == "macro" else "single"
            self.btn_mode_single.setChecked(self._mode == "single")
            self.btn_mode_multi.setChecked(self._mode == "macro")
            self.btn_add_step.setVisible(self._mode == "macro")
            self.btn_pick_add.setVisible(self._mode == "macro")
            if self._mode == "single" and len(self._rows) > 1:
                for row in self._rows[1:]:
                    self._steps_layout.removeWidget(row)
                    row.deleteLater()
                self._rows = self._rows[:1]
            self._reindex_rows()

        def _append_step(self, step: MacroStep) -> None:
            row = StepRowWidget(step, len(self._rows), self._lang, self._mode == "macro")
            row.changed.connect(self._update_total_delay)
            row.move_up.connect(self._move_row_up)
            row.move_down.connect(self._move_row_down)
            row.duplicate_req.connect(self._duplicate_row)
            row.delete_req.connect(self._delete_row)
            row.pick_single_req.connect(self._pick_for_row)
            self._steps_layout.insertWidget(len(self._rows), row)
            self._rows.append(row)
            self._reindex_rows()

        def _reindex_rows(self) -> None:
            total = len(self._rows)
            show_ctrl = self._mode == "macro"
            for idx, row in enumerate(self._rows):
                row.set_index_info(idx, total, show_ctrl)
            self._update_total_delay()

        def _update_total_delay(self) -> None:
            total_ms = sum(max(0, row.step.delay_ms) for row in self._rows)
            self.lbl_total_delay.setText(tr("total_delay", self._lang, delay=format_duration(total_ms, self._lang)))

        def _move_row_up(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            if idx <= 0:
                return
            self._rows.pop(idx)
            self._rows.insert(idx - 1, row)
            self._steps_layout.removeWidget(row)
            self._steps_layout.insertWidget(idx - 1, row)
            self._reindex_rows()

        def _move_row_down(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            if idx >= len(self._rows) - 1:
                return
            self._rows.pop(idx)
            self._rows.insert(idx + 1, row)
            self._steps_layout.removeWidget(row)
            self._steps_layout.insertWidget(idx + 1, row)
            self._reindex_rows()

        def _duplicate_row(self, row: StepRowWidget) -> None:
            idx = self._rows.index(row)
            cloned = row.build_step()
            cloned.id = str(uuid.uuid4())
            new_row = StepRowWidget(cloned, idx + 1, self._lang, self._mode == "macro")
            new_row.changed.connect(self._update_total_delay)
            new_row.move_up.connect(self._move_row_up)
            new_row.move_down.connect(self._move_row_down)
            new_row.duplicate_req.connect(self._duplicate_row)
            new_row.delete_req.connect(self._delete_row)
            new_row.pick_single_req.connect(self._pick_for_row)
            self._rows.insert(idx + 1, new_row)
            self._steps_layout.insertWidget(idx + 1, new_row)
            self._reindex_rows()

        def _delete_row(self, row: StepRowWidget) -> None:
            if len(self._rows) <= 1:
                return
            self._rows.remove(row)
            self._steps_layout.removeWidget(row)
            row.deleteLater()
            self._reindex_rows()

        def _pick_for_row(self, row: StepRowWidget) -> None:
            self.hide()

            def _done(x: int, y: int) -> None:
                if x is not None and y is not None and row in self._rows:
                    row.set_coordinates(x, y)
                self.show()
                self.raise_()
                self.activateWindow()

            self._on_pick_single(_done)

        def _pick_multi_points(self) -> None:
            self.hide()

            def _done(picked: List[MacroStep]) -> None:
                if picked:
                    # Replace a single untouched default (0,0) step if present.
                    if (
                        len(self._rows) == 1
                        and self._rows[0].step.x == 0
                        and self._rows[0].step.y == 0
                        and self._rows[0].step.delay_ms == 0
                        and self._rows[0].step.type == "CLICK"
                    ):
                        old = self._rows.pop()
                        self._steps_layout.removeWidget(old)
                        old.deleteLater()
                    self._set_mode("macro")
                    for st in picked:
                        self._append_step(st)
                self.show()
                self.raise_()
                self.activateWindow()

            self._on_pick_multi(_done)

        def _build_draft(self, require_name: bool) -> Optional[CustomMacro]:
            name = self.edit_name.text().strip()
            if require_name and not name:
                QMessageBox.warning(self, tr("app_title", self._lang), tr("err_name_required", self._lang))
                self.edit_name.setFocus()
                return None
            built_steps = [r.build_step() for r in self._rows]
            if not built_steps:
                QMessageBox.warning(self, tr("app_title", self._lang), tr("err_steps_required", self._lang))
                return None
            return CustomMacro(
                id=self._editing_id,
                name=name or "Test Macro",
                color_hex=self._selected_color,
                show_on_overlay=self.chk_overlay.isChecked(),
                mode="macro" if (self._mode == "macro" or len(built_steps) > 1) else "single",
                steps=built_steps,
            )

        def _test_macro(self) -> None:
            draft = self._build_draft(require_name=False)
            if draft is not None:
                self._on_test_run(draft)

        def _save_macro(self) -> None:
            draft = self._build_draft(require_name=True)
            if draft is not None:
                self.result_macro = draft
                self.accept()

    class MainWindow(QMainWindow):
        def __init__(self, app: QApplication) -> None:
            super().__init__()
            self._app = app
            self._storage = MacroStorage()
            self._config: DesktopConfig = self._storage.load_config()
            self._macros: List[CustomMacro] = self._storage.load_macros()
            self._bridge = MainBridge()
            self._force_quit = False
            self._is_quitting = False
            self._notified_tray = False
            self._last_bt_status = ServerStatus(state="stopped")

            self._picker_overlay: Optional[ManualPointPickerOverlay] = None
            self._rec_toolbar: Optional[LiveRecordingToolbar] = None
            self._rec_runner: Optional[GlobalInputRecorder] = None
            self._remote_pick_req: Optional[tuple[Optional[str], int]] = None
            self._remote_rec_req: Optional[tuple[Optional[str], str]] = None
            self._local_rec_callback: Optional[Callable[[List[MacroStep]], None]] = None
            self._progress_dialog: Optional[UpdateProgressDialog] = None
            self._is_checking_updates = False
            self._is_downloading_update = False
            self._available_update: Optional[UpdateInfo] = None
            self._pending_update_info: Optional[UpdateInfo] = None
            self._update_cancel_event: Optional[threading.Event] = None
            self._hud_ctrl = MacroHudController(factory=MacroRunHud, enabled=self._config.show_macro_hud)

            self._automator = ScreenAutomator(
                country_code=self._config.country_code,
                normalize_phone=self._config.normalize_phone,
            )

            self._bt_server = BluetoothServer(
                pin_provider=lambda: self._config.pin,
                on_message=self._handle_bt_message_thread,
                on_status=lambda st: self._bridge.bt_status.emit(st),
                on_auth_failed=lambda code, reason: self._bridge.bt_auth_failed.emit(code, reason),
                desktop_info_provider=self._desktop_info,
                mode=self._config.bluetooth_mode,
                com_port=self._config.com_port,
            )

            icon_file = resource_path("assets/icon.png")
            if not icon_file.exists():
                icon_file = resource_path("assets/icon.ico")
            self._app_icon = QIcon(str(icon_file)) if icon_file.exists() else QIcon()
            self.setWindowIcon(self._app_icon)
            self._app.setWindowIcon(self._app_icon)

            self._connect_signals()
            self._build_ui()
            self._setup_tray()
            self._apply_theme_and_locale()
            self._refresh_com_ports()
            self._render_macros()
            self._append_log(tr("log_ready", self._lang))

            self._bt_server.start()

            # Defer post-startup update hooks so the main window paints cleanly first.
            QTimer.singleShot(500, self._check_previous_update_result)
            if self._config.check_updates_on_start:
                QTimer.singleShot(1400, lambda: self._start_update_check(silent=True))

        @property
        def _lang(self) -> str:
            return self._config.language

        def _desktop_info(self) -> Dict[str, Any]:
            w, h = self._automator.get_screen_size()
            return {
                "desktopName": socket.gethostname(),
                "version": APP_VERSION,
                "screenWidth": w,
                "screenHeight": h,
            }

        def _connect_signals(self) -> None:
            self._bridge.bt_status.connect(self._on_bt_status)
            self._bridge.bt_auth_failed.connect(self._on_bt_auth_failed)
            self._bridge.bt_ui_message.connect(self._on_bt_ui_message)
            self._bridge.macro_status.connect(self._on_macro_status)
            self._bridge.record_count.connect(self._on_record_count)
            self._bridge.record_stop_hotkey.connect(lambda: self._finish_live_recording(cancelled=False))
            self._bridge.update_checked.connect(self._on_update_checked)
            self._bridge.update_progress.connect(self._on_update_progress)
            self._bridge.update_stage.connect(self._on_update_stage)
            self._bridge.update_downloaded.connect(self._on_update_downloaded)
            self._bridge.log_line.connect(self._append_log)

        def _build_ui(self) -> None:
            self.resize(1140, 740)
            self.setMinimumSize(920, 620)
            hand = Qt.CursorShape.PointingHandCursor

            def _make_divider() -> QFrame:
                div = QFrame()
                div.setObjectName("Divider")
                return div

            central = QWidget()
            self.setCentralWidget(central)
            outer = QVBoxLayout(central)
            outer.setContentsMargins(16, 14, 16, 14)
            outer.setSpacing(12)

            # Top Header Bar
            header_frame = QFrame()
            header_frame.setObjectName("HeaderBar")
            header = QHBoxLayout(header_frame)
            header.setContentsMargins(16, 10, 14, 10)
            header.setSpacing(12)

            self.lbl_logo = QLabel()
            self.lbl_logo.setFixedSize(40, 40)
            png_path = resource_path("assets/icon.png")
            if png_path.exists():
                pix = QPixmap(str(png_path)).scaled(
                    40, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                self.lbl_logo.setPixmap(pix)
            header.addWidget(self.lbl_logo, 0, Qt.AlignmentFlag.AlignVCenter)

            title_col = QVBoxLayout()
            title_col.setSpacing(1)
            title_row = QHBoxLayout()
            title_row.setSpacing(8)
            self.lbl_title = QLabel()
            self.lbl_title.setObjectName("Title")
            self.lbl_enterprise = QLabel()
            self.lbl_enterprise.setObjectName("Badge")
            title_row.addWidget(self.lbl_title)
            title_row.addWidget(self.lbl_enterprise, 0, Qt.AlignmentFlag.AlignVCenter)
            title_row.addStretch(1)
            self.lbl_subtitle = QLabel()
            self.lbl_subtitle.setObjectName("Subtitle")
            title_col.addLayout(title_row)
            title_col.addWidget(self.lbl_subtitle)
            header.addLayout(title_col, 1)

            self.btn_lang = QPushButton()
            self.btn_lang.setFixedHeight(34)
            self.btn_lang.setCursor(hand)
            self.btn_lang.clicked.connect(self._toggle_language)
            self.btn_theme = QPushButton()
            self.btn_theme.setFixedHeight(34)
            self.btn_theme.setCursor(hand)
            self.btn_theme.clicked.connect(self._toggle_theme)
            self.btn_quit = QPushButton()
            self.btn_quit.setObjectName("DangerOutlineBtn")
            self.btn_quit.setFixedHeight(34)
            self.btn_quit.setCursor(hand)
            self.btn_quit.clicked.connect(lambda _checked=False: self._quit_app(fast_for_update=False))
            header.addWidget(self.btn_lang, 0, Qt.AlignmentFlag.AlignVCenter)
            header.addWidget(self.btn_theme, 0, Qt.AlignmentFlag.AlignVCenter)
            header.addWidget(self.btn_quit, 0, Qt.AlignmentFlag.AlignVCenter)
            outer.addWidget(header_frame)

            # Active Macro Banner (hidden when idle)
            self.banner_macro = QFrame()
            self.banner_macro.setObjectName("DangerBanner")
            self.banner_macro.setVisible(False)
            b_lay = QHBoxLayout(self.banner_macro)
            b_lay.setContentsMargins(14, 8, 12, 8)
            self.lbl_banner_macro = QLabel()
            self.lbl_banner_macro.setStyleSheet("font-weight: 700;")
            self.btn_banner_stop = QPushButton()
            self.btn_banner_stop.setObjectName("DangerBtn")
            self.btn_banner_stop.setCursor(hand)
            self.btn_banner_stop.clicked.connect(self._automator.stop_macro)
            b_lay.addWidget(self.lbl_banner_macro, 1)
            b_lay.addWidget(self.btn_banner_stop)
            outer.addWidget(self.banner_macro)

            # Update Available Banner (hidden when up to date)
            self.banner_update = QFrame()
            self.banner_update.setObjectName("UpdateBanner")
            self.banner_update.setVisible(False)
            ub_lay = QHBoxLayout(self.banner_update)
            ub_lay.setContentsMargins(14, 8, 12, 8)
            self.lbl_banner_update = QLabel()
            self.lbl_banner_update.setWordWrap(True)
            self.lbl_banner_update.setStyleSheet("font-weight: 600;")
            self.btn_banner_update = QPushButton()
            self.btn_banner_update.setObjectName("PrimaryBtn")
            self.btn_banner_update.setCursor(hand)
            self.btn_banner_update.clicked.connect(self._install_available_update)
            ub_lay.addWidget(self.lbl_banner_update, 1)
            ub_lay.addWidget(self.btn_banner_update)
            outer.addWidget(self.banner_update)

            # Main Two-Column Splitter
            splitter = QSplitter(Qt.Orientation.Horizontal)
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(12)

            # Sidebar: Bluetooth Pairing, Settings, Updates
            left_scroll = QScrollArea()
            left_scroll.setWidgetResizable(True)
            left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            left_scroll.setMinimumWidth(350)
            left_scroll.setMaximumWidth(420)
            left_widget = QWidget()
            left_col = QVBoxLayout(left_widget)
            left_col.setContentsMargins(2, 2, 2, 2)
            left_col.setSpacing(12)

            # Bluetooth Card
            bt_card = QFrame()
            bt_card.setObjectName("Card")
            bt_lay = QVBoxLayout(bt_card)
            bt_lay.setContentsMargins(16, 14, 16, 14)
            bt_lay.setSpacing(10)

            self.lbl_sec_bt = QLabel()
            self.lbl_sec_bt.setObjectName("SectionTitle")
            bt_lay.addWidget(self.lbl_sec_bt)

            status_pill = QFrame()
            status_pill.setObjectName("StatusPill")
            status_row = QHBoxLayout(status_pill)
            status_row.setContentsMargins(10, 7, 10, 7)
            status_row.setSpacing(8)
            self.lbl_status_dot = QLabel("●")
            self.lbl_status_dot.setStyleSheet("color: #94A3B8; font-size: 13px;")
            self.lbl_status_text = QLabel()
            self.lbl_status_text.setWordWrap(True)
            self.lbl_status_text.setStyleSheet("font-size: 12px; font-weight: 600;")
            status_row.addWidget(self.lbl_status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
            status_row.addWidget(self.lbl_status_text, 1)
            bt_lay.addWidget(status_pill)

            pin_box = QFrame()
            pin_box.setObjectName("PinBox")
            pb_lay = QVBoxLayout(pin_box)
            pb_lay.setContentsMargins(12, 10, 12, 10)
            pb_lay.setSpacing(6)
            self.lbl_pin_title = QLabel()
            self.lbl_pin_title.setObjectName("Muted")
            self.lbl_pin_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_digits = QLabel(self._config.pin)
            self.lbl_pin_digits.setObjectName("PinDigits")
            self.lbl_pin_digits.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_pin_digits.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            pb_lay.addWidget(self.lbl_pin_title)
            pb_lay.addWidget(self.lbl_pin_digits)

            pin_btns = QHBoxLayout()
            pin_btns.setSpacing(8)
            self.btn_copy_pin = QPushButton()
            self.btn_copy_pin.setObjectName("SmallBtn")
            self.btn_copy_pin.setFixedHeight(30)
            self.btn_copy_pin.setCursor(hand)
            self.btn_copy_pin.clicked.connect(self._copy_pin)
            self.btn_regen_pin = QPushButton()
            self.btn_regen_pin.setObjectName("SmallBtn")
            self.btn_regen_pin.setFixedHeight(30)
            self.btn_regen_pin.setCursor(hand)
            self.btn_regen_pin.clicked.connect(self._regenerate_pin)
            pin_btns.addWidget(self.btn_copy_pin, 1)
            pin_btns.addWidget(self.btn_regen_pin, 1)
            pb_lay.addLayout(pin_btns)
            bt_lay.addWidget(pin_box)

            custom_pin_row = QHBoxLayout()
            custom_pin_row.setSpacing(8)
            self.edit_pin = QLineEdit(self._config.pin)
            self.edit_pin.setFixedHeight(34)
            self.edit_pin.setMaxLength(6)
            self.edit_pin.setPlaceholderText("4–6 digits")
            self.edit_pin.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.btn_apply_pin = QPushButton()
            self.btn_apply_pin.setObjectName("SmallBtn")
            self.btn_apply_pin.setFixedHeight(34)
            self.btn_apply_pin.setCursor(hand)
            self.btn_apply_pin.clicked.connect(self._apply_custom_pin)
            custom_pin_row.addWidget(self.edit_pin, 1)
            custom_pin_row.addWidget(self.btn_apply_pin)
            bt_lay.addLayout(custom_pin_row)

            bt_lay.addWidget(_make_divider())

            self.lbl_transport = QLabel()
            self.lbl_transport.setObjectName("Muted")
            self.cmb_transport = QComboBox()
            self.cmb_transport.setFixedHeight(34)
            self.cmb_transport.addItem("", "auto")
            self.cmb_transport.addItem("", "rfcomm")
            self.cmb_transport.addItem("", "com")
            self.cmb_transport.setCurrentIndex(max(0, self.cmb_transport.findData(self._config.bluetooth_mode)))
            self.cmb_transport.currentIndexChanged.connect(self._on_transport_changed)
            bt_lay.addWidget(self.lbl_transport)
            bt_lay.addWidget(self.cmb_transport)

            self.lbl_com_port = QLabel()
            self.lbl_com_port.setObjectName("Muted")
            com_row = QHBoxLayout()
            com_row.setSpacing(8)
            self.cmb_com_port = QComboBox()
            self.cmb_com_port.setFixedHeight(34)
            self.cmb_com_port.currentIndexChanged.connect(self._on_com_changed)
            self.btn_refresh_com = QPushButton()
            self.btn_refresh_com.setObjectName("SmallBtn")
            self.btn_refresh_com.setFixedHeight(34)
            self.btn_refresh_com.setCursor(hand)
            self.btn_refresh_com.clicked.connect(self._refresh_com_ports)
            com_row.addWidget(self.cmb_com_port, 1)
            com_row.addWidget(self.btn_refresh_com)
            bt_lay.addWidget(self.lbl_com_port)
            bt_lay.addLayout(com_row)

            self.btn_restart_bt = QPushButton()
            self.btn_restart_bt.setFixedHeight(36)
            self.btn_restart_bt.setCursor(hand)
            self.btn_restart_bt.clicked.connect(self._restart_bt)
            bt_lay.addWidget(self.btn_restart_bt)

            self.lbl_bt_tip = QLabel()
            self.lbl_bt_tip.setObjectName("Muted")
            self.lbl_bt_tip.setWordWrap(True)
            bt_lay.addWidget(self.lbl_bt_tip)
            left_col.addWidget(bt_card)

            # Settings Card
            set_card = QFrame()
            set_card.setObjectName("Card")
            set_lay = QVBoxLayout(set_card)
            set_lay.setContentsMargins(16, 14, 16, 14)
            set_lay.setSpacing(9)
            self.lbl_sec_settings = QLabel()
            self.lbl_sec_settings.setObjectName("SectionTitle")
            set_lay.addWidget(self.lbl_sec_settings)

            cc_row = QHBoxLayout()
            cc_row.setSpacing(8)
            self.lbl_cc = QLabel()
            self.lbl_cc.setObjectName("Secondary")
            self.lbl_cc.setWordWrap(True)
            self.edit_cc = QLineEdit(self._config.country_code)
            self.edit_cc.setFixedSize(78, 32)
            self.edit_cc.setMaxLength(5)
            self.edit_cc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.edit_cc.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.edit_cc.editingFinished.connect(self._save_preferences)
            cc_row.addWidget(self.lbl_cc, 1)
            cc_row.addWidget(self.edit_cc)
            set_lay.addLayout(cc_row)

            self.chk_normalize = QCheckBox()
            self.chk_normalize.setChecked(self._config.normalize_phone)
            self.chk_normalize.setCursor(hand)
            self.chk_normalize.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_normalize)

            self.lbl_normalize_hint = QLabel()
            self.lbl_normalize_hint.setObjectName("Hint")
            self.lbl_normalize_hint.setWordWrap(True)
            set_lay.addWidget(self.lbl_normalize_hint)

            set_lay.addWidget(_make_divider())

            self.chk_tray = QCheckBox()
            self.chk_tray.setChecked(self._config.minimize_to_tray)
            self.chk_tray.setCursor(hand)
            self.chk_tray.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_tray)

            self.chk_show_hud = QCheckBox()
            self.chk_show_hud.setChecked(self._config.show_macro_hud)
            self.chk_show_hud.setCursor(hand)
            self.chk_show_hud.stateChanged.connect(self._save_preferences)
            set_lay.addWidget(self.chk_show_hud)
            left_col.addWidget(set_card)

            # Updates Card
            upd_card = QFrame()
            upd_card.setObjectName("Card")
            upd_lay = QVBoxLayout(upd_card)
            upd_lay.setContentsMargins(16, 14, 16, 14)
            upd_lay.setSpacing(8)
            upd_hdr = QHBoxLayout()
            upd_hdr.setSpacing(8)
            self.lbl_sec_updates = QLabel()
            self.lbl_sec_updates.setObjectName("SectionTitle")
            self.lbl_version = QLabel()
            self.lbl_version.setObjectName("CountBadge")
            upd_hdr.addWidget(self.lbl_sec_updates, 1)
            upd_hdr.addWidget(self.lbl_version, 0, Qt.AlignmentFlag.AlignVCenter)
            upd_lay.addLayout(upd_hdr)

            self.lbl_update_status = QLabel("")
            self.lbl_update_status.setObjectName("Muted")
            self.lbl_update_status.setWordWrap(True)
            self.lbl_update_status.setVisible(False)
            self.btn_install_update = QPushButton()
            self.btn_install_update.setObjectName("PrimaryBtn")
            self.btn_install_update.setFixedHeight(36)
            self.btn_install_update.setCursor(hand)
            self.btn_install_update.setVisible(False)
            self.btn_install_update.clicked.connect(self._install_available_update)
            self.btn_check_updates = QPushButton()
            self.btn_check_updates.setFixedHeight(36)
            self.btn_check_updates.setCursor(hand)
            self.btn_check_updates.clicked.connect(lambda: self._start_update_check(silent=False))
            upd_lay.addWidget(self.lbl_update_status)
            upd_lay.addWidget(self.btn_install_update)
            upd_lay.addWidget(self.btn_check_updates)
            left_col.addWidget(upd_card)
            left_col.addStretch(1)

            left_scroll.setWidget(left_widget)
            splitter.addWidget(left_scroll)

            # Main Column: Visual Macros + Activity Log
            right_widget = QWidget()
            right_col = QVBoxLayout(right_widget)
            right_col.setContentsMargins(0, 2, 0, 2)
            right_col.setSpacing(12)

            macro_card = QFrame()
            macro_card.setObjectName("Card")
            mc_lay = QVBoxLayout(macro_card)
            mc_lay.setContentsMargins(16, 14, 16, 14)
            mc_lay.setSpacing(10)

            mc_hdr = QHBoxLayout()
            mc_hdr.setSpacing(8)
            self.lbl_sec_macros = QLabel()
            self.lbl_sec_macros.setObjectName("SectionTitle")
            self.lbl_macro_count = QLabel("0")
            self.lbl_macro_count.setObjectName("CountBadge")
            self.btn_sync_phone = QPushButton()
            self.btn_sync_phone.setObjectName("SmallBtn")
            self.btn_sync_phone.setFixedHeight(32)
            self.btn_sync_phone.setCursor(hand)
            self.btn_sync_phone.clicked.connect(self._manual_sync_to_phone)
            mc_hdr.addWidget(self.lbl_sec_macros)
            mc_hdr.addWidget(self.lbl_macro_count, 0, Qt.AlignmentFlag.AlignVCenter)
            mc_hdr.addStretch(1)
            mc_hdr.addWidget(self.btn_sync_phone)
            mc_lay.addLayout(mc_hdr)

            self.lbl_macros_hint = QLabel()
            self.lbl_macros_hint.setObjectName("Muted")
            self.lbl_macros_hint.setWordWrap(True)
            mc_lay.addWidget(self.lbl_macros_hint)

            action_bar = QHBoxLayout()
            action_bar.setSpacing(8)
            self.btn_pick_points = QPushButton()
            self.btn_pick_points.setObjectName("PrimaryBtn")
            self.btn_pick_points.setFixedHeight(38)
            self.btn_pick_points.setCursor(hand)
            self.btn_pick_points.clicked.connect(self._start_local_point_picker)

            self.btn_record_live = QPushButton()
            self.btn_record_live.setObjectName("AccentBtn")
            self.btn_record_live.setFixedHeight(38)
            self.btn_record_live.setCursor(hand)
            self.btn_record_live.clicked.connect(self._start_local_live_recording)

            self.btn_new_macro = QPushButton()
            self.btn_new_macro.setFixedHeight(38)
            self.btn_new_macro.setCursor(hand)
            self.btn_new_macro.clicked.connect(lambda: self._open_editor(None))

            action_bar.addWidget(self.btn_pick_points, 1)
            action_bar.addWidget(self.btn_record_live, 1)
            action_bar.addWidget(self.btn_new_macro, 1)
            mc_lay.addLayout(action_bar)

            # Empty state
            self.empty_box = QFrame()
            self.empty_box.setObjectName("MacroCard")
            eb_lay = QVBoxLayout(self.empty_box)
            eb_lay.setContentsMargins(24, 34, 24, 34)
            eb_lay.setSpacing(6)
            self.lbl_empty_title = QLabel()
            self.lbl_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_empty_title.setStyleSheet("font-size: 14.5px; font-weight: 700;")
            self.lbl_empty_desc = QLabel()
            self.lbl_empty_desc.setObjectName("Muted")
            self.lbl_empty_desc.setWordWrap(True)
            self.lbl_empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            eb_lay.addWidget(self.lbl_empty_title)
            eb_lay.addWidget(self.lbl_empty_desc)
            mc_lay.addWidget(self.empty_box)

            self.macros_scroll = QScrollArea()
            self.macros_scroll.setWidgetResizable(True)
            self.macros_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.macros_container = QWidget()
            self.macros_layout = QVBoxLayout(self.macros_container)
            self.macros_layout.setContentsMargins(0, 2, 2, 2)
            self.macros_layout.setSpacing(8)
            self.macros_layout.addStretch(1)
            self.macros_scroll.setWidget(self.macros_container)
            mc_lay.addWidget(self.macros_scroll, 1)
            right_col.addWidget(macro_card, 4)

            # Activity Log Card
            log_card = QFrame()
            log_card.setObjectName("Card")
            log_lay = QVBoxLayout(log_card)
            log_lay.setContentsMargins(16, 10, 16, 12)
            log_lay.setSpacing(6)
            log_hdr = QHBoxLayout()
            log_hdr.setSpacing(8)
            self.lbl_sec_log = QLabel()
            self.lbl_sec_log.setObjectName("SectionTitle")
            self.btn_clear_log = QPushButton()
            self.btn_clear_log.setObjectName("SmallBtn")
            self.btn_clear_log.setFixedHeight(26)
            self.btn_clear_log.setCursor(hand)
            log_hdr.addWidget(self.lbl_sec_log)
            log_hdr.addStretch(1)
            log_hdr.addWidget(self.btn_clear_log)
            log_lay.addLayout(log_hdr)

            self.txt_log = QPlainTextEdit()
            self.txt_log.setObjectName("LogBox")
            self.txt_log.setReadOnly(True)
            self.txt_log.setMaximumBlockCount(150)
            self.txt_log.setMaximumHeight(120)
            self.btn_clear_log.clicked.connect(self.txt_log.clear)
            log_lay.addWidget(self.txt_log)
            right_col.addWidget(log_card, 1)

            splitter.addWidget(right_widget)
            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([370, 770])
            outer.addWidget(splitter, 1)

        def _setup_tray(self) -> None:
            self._tray: Optional[QSystemTrayIcon] = None
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(self._app_icon, self)
            menu = QMenu()
            self.act_tray_show = QAction(self)
            self.act_tray_show.triggered.connect(self._show_from_tray)
            self.act_tray_pick = QAction(self)
            self.act_tray_pick.triggered.connect(self._start_local_point_picker)
            self.act_tray_record = QAction(self)
            self.act_tray_record.triggered.connect(self._start_local_live_recording)
            self.act_tray_stop = QAction(self)
            self.act_tray_stop.triggered.connect(self._automator.stop_macro)
            self.act_tray_updates = QAction(self)
            self.act_tray_updates.triggered.connect(lambda: self._start_update_check(silent=False))
            self.act_tray_quit = QAction(self)
            self.act_tray_quit.triggered.connect(lambda _checked=False: self._quit_app(fast_for_update=False))

            menu.addAction(self.act_tray_show)
            menu.addSeparator()
            menu.addAction(self.act_tray_pick)
            menu.addAction(self.act_tray_record)
            menu.addAction(self.act_tray_stop)
            menu.addSeparator()
            menu.addAction(self.act_tray_updates)
            menu.addSeparator()
            menu.addAction(self.act_tray_quit)
            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self._tray = tray

        def _on_tray_activated(self, reason) -> None:
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
                if self.isVisible():
                    self.hide()
                else:
                    self._show_from_tray()

        def _show_from_tray(self) -> None:
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def _quit_app(self, fast_for_update: bool = False) -> None:
            if self._is_quitting:
                return
            self._is_quitting = True
            self._force_quit = True
            if self._update_cancel_event is not None:
                self._update_cancel_event.set()
            self._automator.stop_macro()
            self._cleanup_recorders()
            self._hud_ctrl.hide()
            if self._tray is not None:
                self._tray.hide()
            if fast_for_update:
                # Hide immediately so the user never sees a frozen white/black frame while stopping.
                self.hide()
                self._app.processEvents()
                # Bound Bluetooth teardown and arm a daemon safety net so the child Python process
                # always exits promptly and the PyInstaller bootloader releases the EXE file lock.
                self._bt_server.stop(timeout=0.4)
                watchdog = threading.Timer(2.5, os._exit, args=(0,))
                watchdog.daemon = True
                watchdog.start()
            else:
                self._bt_server.stop(timeout=2.0)
            self.close()
            self._app.quit()

        def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
            if not self._force_quit and self._config.minimize_to_tray and self._tray is not None:
                event.ignore()
                self.hide()
                if not self._notified_tray:
                    self._notified_tray = True
                    self._tray.showMessage(
                        tr("tray_minimized_title", self._lang),
                        tr("tray_minimized_msg", self._lang),
                        self._app_icon,
                        3000,
                    )
                return
            if not self._is_quitting:
                self._is_quitting = True
                self._automator.stop_macro()
                self._cleanup_recorders()
                self._bt_server.stop(timeout=2.0)
            super().closeEvent(event)

        def _apply_theme_and_locale(self) -> None:
            direction = Qt.LayoutDirection.RightToLeft if is_rtl(self._lang) else Qt.LayoutDirection.LeftToRight
            self._app.setLayoutDirection(direction)
            self.setLayoutDirection(direction)
            self._app.setStyleSheet(build_stylesheet(self._config.theme))
            self._retranslate()

        def _retranslate(self) -> None:
            lang = self._lang
            self.setWindowTitle(f"{tr('app_title', lang)} v{APP_VERSION}")
            self.lbl_title.setText(tr("app_title", lang))
            self.lbl_subtitle.setText(tr("app_subtitle", lang))
            self.lbl_enterprise.setText(tr("enterprise_badge", lang))
            self.btn_lang.setText(tr("lang_switch", lang))
            self.btn_lang.setToolTip(tr("lang_tooltip", lang))
            self.btn_theme.setText(tr("theme_light" if self._config.theme == "dark" else "theme_dark", lang))
            self.btn_theme.setToolTip(tr("theme_tooltip", lang))
            self.btn_quit.setText(tr("btn_exit_app", lang))
            self.btn_quit.setToolTip(tr("btn_exit_tooltip", lang))

            self.btn_banner_stop.setText(tr("btn_stop_esc", lang))
            self.lbl_sec_bt.setText(tr("section_bluetooth", lang))
            self.lbl_pin_title.setText(tr("label_pin", lang))
            self.btn_copy_pin.setText(tr("btn_copy", lang))
            self.btn_regen_pin.setText(tr("btn_regenerate", lang))
            self.btn_apply_pin.setText(tr("btn_save_pin", lang))
            self.lbl_transport.setText(tr("label_transport", lang))
            self.cmb_transport.setItemText(0, tr("mode_auto", lang))
            self.cmb_transport.setItemText(1, tr("mode_rfcomm", lang))
            self.cmb_transport.setItemText(2, tr("mode_com", lang))
            self.lbl_com_port.setText(tr("label_com_port", lang))
            if self.cmb_com_port.count() > 0:
                self.cmb_com_port.setItemText(0, tr("com_auto", lang))
            self.btn_refresh_com.setText(tr("btn_refresh", lang))
            self.btn_restart_bt.setText(tr("btn_restart_bt", lang))
            self.lbl_bt_tip.setText(tr("bt_pair_tip", lang))

            self.lbl_sec_settings.setText(tr("section_settings", lang))
            self.lbl_cc.setText(tr("label_country_code", lang))
            self.chk_normalize.setText(tr("chk_normalize_phone", lang))
            self.lbl_normalize_hint.setText(tr("chk_normalize_hint", lang, cc=self._config.country_code or "249"))
            self.chk_tray.setText(tr("chk_minimize_tray", lang))
            self.chk_show_hud.setText(tr("chk_show_macro_hud", lang))

            self.lbl_sec_updates.setText(tr("section_updates", lang))
            self.lbl_version.setText(tr("version_label", lang, version=APP_VERSION))
            self.btn_check_updates.setText(tr("btn_check_updates", lang))
            self._render_update_banner()

            self.lbl_sec_macros.setText(tr("section_macros", lang))
            self.lbl_macros_hint.setText(tr("macros_hint", lang))
            self.btn_pick_points.setText(tr("btn_pick_points", lang))
            self.btn_record_live.setText(tr("btn_record_live", lang))
            self.btn_new_macro.setText(tr("btn_new_macro", lang))
            self.btn_sync_phone.setText(tr("btn_sync_phone", lang))
            self.lbl_empty_title.setText(tr("macros_empty_title", lang))
            self.lbl_empty_desc.setText(tr("macros_empty_desc", lang))
            self.lbl_sec_log.setText(tr("section_log", lang))
            self.btn_clear_log.setText(tr("btn_clear_log", lang))

            if self._tray is not None:
                self.act_tray_show.setText(tr("tray_show", lang))
                self.act_tray_pick.setText(tr("tray_pick", lang))
                self.act_tray_record.setText(tr("tray_record", lang))
                self.act_tray_stop.setText(tr("tray_stop_macro", lang))
                self.act_tray_updates.setText(tr("tray_updates", lang))
                self.act_tray_quit.setText(tr("tray_quit", lang))

            self._render_bt_status(self._last_bt_status)
            self._render_macros()

        def _toggle_language(self) -> None:
            self._config.language = "en" if self._config.language == "ar" else "ar"
            self._storage.save_config(self._config)
            self._apply_theme_and_locale()

        def _toggle_theme(self) -> None:
            self._config.theme = "light" if self._config.theme == "dark" else "dark"
            self._storage.save_config(self._config)
            self._apply_theme_and_locale()

        def _append_log(self, message: str) -> None:
            stamp = datetime.datetime.now().strftime("%H:%M:%S")
            self.txt_log.appendPlainText(f"[{stamp}] {message}")

        def _copy_pin(self) -> None:
            self._app.clipboard().setText(self._config.pin)
            self._append_log(tr("toast_pin_copied", self._lang))

        def _regenerate_pin(self) -> None:
            self._config.pin = generate_pin(4)
            self._storage.save_config(self._config)
            self.lbl_pin_digits.setText(self._config.pin)
            self.edit_pin.setText(self._config.pin)
            self._append_log(tr("toast_pin_updated", self._lang))

        def _apply_custom_pin(self) -> None:
            candidate = self.edit_pin.text().strip()
            if not is_valid_pin(candidate):
                QMessageBox.warning(self, tr("app_title", self._lang), tr("toast_pin_invalid", self._lang))
                return
            self._config.pin = candidate
            self._storage.save_config(self._config)
            self.lbl_pin_digits.setText(self._config.pin)
            self._append_log(tr("toast_pin_updated", self._lang))

        def _refresh_com_ports(self) -> None:
            self.cmb_com_port.blockSignals(True)
            self.cmb_com_port.clear()
            self.cmb_com_port.addItem(tr("com_auto", self._lang), "")
            for dev, label in list_bluetooth_com_ports():
                self.cmb_com_port.addItem(label, dev)
            idx = self.cmb_com_port.findData(self._config.com_port)
            if idx >= 0:
                self.cmb_com_port.setCurrentIndex(idx)
            elif self._config.com_port:
                self.cmb_com_port.addItem(self._config.com_port, self._config.com_port)
                self.cmb_com_port.setCurrentIndex(self.cmb_com_port.count() - 1)
            self.cmb_com_port.blockSignals(False)

        def _on_transport_changed(self) -> None:
            self._config.bluetooth_mode = str(self.cmb_transport.currentData() or "auto")
            self._storage.save_config(self._config)
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)
            self._restart_bt()

        def _on_com_changed(self) -> None:
            self._config.com_port = str(self.cmb_com_port.currentData() or "")
            self._storage.save_config(self._config)
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)

        def _restart_bt(self) -> None:
            self._bt_server.configure(self._config.bluetooth_mode, self._config.com_port)
            threading.Thread(target=self._bt_server.restart, daemon=True).start()

        def _save_preferences(self) -> None:
            cc = "".join(ch for ch in self.edit_cc.text() if ch.isdigit()) or "249"
            self.edit_cc.setText(cc)
            self._config.country_code = cc
            self._config.normalize_phone = self.chk_normalize.isChecked()
            self._config.minimize_to_tray = self.chk_tray.isChecked()
            self._config.show_macro_hud = self.chk_show_hud.isChecked()
            self._hud_ctrl.set_enabled(self._config.show_macro_hud)
            if not self._config.show_macro_hud:
                self.banner_macro.setVisible(False)
            self._automator.country_code = cc
            self._automator.normalize_phone = self._config.normalize_phone
            self.lbl_normalize_hint.setText(tr("chk_normalize_hint", self._lang, cc=cc))
            self._storage.save_config(self._config)

        def _render_bt_status(self, status: ServerStatus) -> None:
            lang = self._lang
            color_map = {
                "connected": "#22C55E",
                "listening_rfcomm": "#38BDF8",
                "listening_com": "#38BDF8",
                "unavailable": "#F59E0B",
                "error": "#EF4444",
                "stopped": "#94A3B8",
            }
            dot_color = color_map.get(status.state, "#94A3B8")
            self.lbl_status_dot.setStyleSheet(f"color: {dot_color}; font-size: 16px;")

            if status.state == "connected":
                text = tr("status_connected", lang, device=status.device_name or "Phone")
            elif status.state == "listening_rfcomm":
                text = tr("status_listening_rfcomm", lang, channel=status.channel)
            elif status.state == "listening_com":
                text = tr("status_listening_com", lang, port=status.port)
            elif status.state == "unavailable":
                text = tr("status_unavailable", lang)
            elif status.state == "error":
                text = tr("status_error", lang, detail=status.detail)
            else:
                text = tr("status_stopped", lang)
            self.lbl_status_text.setText(text)
            if self._tray is not None:
                self._tray.setToolTip(f"ZolTool Desktop — {text}")

        def _on_bt_status(self, status: ServerStatus) -> None:
            prev_state = self._last_bt_status.state
            self._last_bt_status = status
            self._render_bt_status(status)
            if status.state == prev_state:
                return
            if status.state == "connected":
                self._append_log(tr("log_bt_connected", self._lang, device=status.device_name or "Phone"))
            elif status.state in ("listening_rfcomm", "listening_com"):
                if prev_state == "connected":
                    self._append_log(tr("log_bt_disconnected", self._lang))
                else:
                    self._append_log(tr("log_bt_listening", self._lang, detail=status.detail))
            elif status.state == "unavailable":
                self._append_log(tr("log_bt_unavailable", self._lang, detail=status.detail))

        def _on_bt_auth_failed(self, code: str, _reason: str) -> None:
            self._append_log(tr("log_bt_auth_fail", self._lang, code=code))

        # --- Bluetooth incoming commands ---
        def _handle_bt_message_thread(self, msg: Dict[str, Any], session: BluetoothSession) -> None:
            """Called from the Bluetooth worker thread. Low-latency input runs immediately."""
            mtype = str(msg.get("type") or "").strip().upper()
            req_id = msg.get("requestId")

            if mtype == "MOUSE_MOVE":
                self._automator.move_mouse(
                    float(msg.get("dx") or 0),
                    float(msg.get("dy") or 0),
                    sensitivity=self._config.mouse_sensitivity,
                )
                return

            if mtype in ("MOUSE_CLICK", "LEFT_CLICK", "RIGHT_CLICK", "DOUBLE_CLICK"):
                if mtype == "RIGHT_CLICK":
                    btn, dbl = "right", False
                elif mtype == "DOUBLE_CLICK":
                    btn, dbl = "left", True
                elif mtype == "LEFT_CLICK":
                    btn, dbl = "left", False
                else:
                    btn = str(msg.get("button") or "left").lower()
                    dbl = bool(msg.get("doubleClick", False))
                self._automator.click(button=btn, double=dbl)
                return

            if mtype == "SCROLL":
                self._automator.scroll(dx=int(msg.get("dx") or 0), dy=int(msg.get("dy") or 0))
                return

            if mtype == "STOP_MACRO":
                self._automator.stop_macro()
                return

            if mtype in ("COPY_SELECTION", "COPY_PHONE"):
                result = self._automator.copy_selection()
                if result["ok"]:
                    session.send_json({
                        "type": "COPY_SUCCESS",
                        "requestId": req_id,
                        "text": result["text"],
                        "phone": result["phone"] or result["text"],
                        "raw": result["raw"],
                        "normalized": result["normalized"],
                    })
                    self._bridge.log_line.emit(tr("log_copied", self._lang, text=result["text"]))
                else:
                    session.send_json({
                        "type": "COMMAND_RESULT",
                        "command": "COPY_SELECTION",
                        "requestId": req_id,
                        "ok": False,
                        "error": "Clipboard empty",
                    })
                    self._bridge.log_line.emit(tr("log_copied_empty", self._lang))
                return

            if mtype in ("PASTE_TEXT", "PASTE_CLIPBOARD"):
                text = msg.get("text")
                self._automator.paste_text(str(text) if text is not None and str(text) != "" else None)
                session.send_json({"type": "COMMAND_RESULT", "command": "PASTE_TEXT", "requestId": req_id, "ok": True})
                return

            if mtype == "TYPE_TEXT":
                self._automator.type_text(str(msg.get("text") or ""))
                session.send_json({"type": "COMMAND_RESULT", "command": "TYPE_TEXT", "requestId": req_id, "ok": True})
                return

            if mtype == "HOTKEY":
                keys = msg.get("keys") if isinstance(msg.get("keys"), list) else str(msg.get("text") or "")
                self._automator.hotkey(keys)
                session.send_json({"type": "COMMAND_RESULT", "command": "HOTKEY", "requestId": req_id, "ok": True})
                return

            # Route UI-affecting commands safely to the Qt main thread.
            self._bridge.bt_ui_message.emit(msg)

        def _on_bt_ui_message(self, msg: Dict[str, Any]) -> None:
            mtype = str(msg.get("type") or "").strip().upper()
            req_id = msg.get("requestId")

            if mtype == "RUN_MACRO":
                raw_macro = msg.get("macro")
                macro = None
                if isinstance(raw_macro, dict):
                    macro = CustomMacro.from_dict(raw_macro)
                else:
                    macro_id = str(msg.get("macroId") or "")
                    macro = self._storage.get_macro(macro_id)
                if macro is not None:
                    self._run_macro(macro)
                else:
                    self._bt_server.send({
                        "type": "COMMAND_RESULT",
                        "command": "RUN_MACRO",
                        "requestId": req_id,
                        "ok": False,
                        "error": "Macro not found",
                    })
                return

            if mtype == "SYNC_MACROS":
                mode = str(msg.get("mode") or "replace").lower()
                raw_list = msg.get("macros")
                merged, should_reply = self._storage.apply_remote_sync(raw_list, mode=mode)
                self._macros = merged
                self._render_macros()
                self._append_log(tr("log_synced_from_phone", self._lang, count=len(merged)))
                if should_reply:
                    self._bt_server.send(MacroStorage.build_sync_payload(self._macros, mode="replace"))
                return

            if mtype == "GET_MACROS":
                self._bt_server.send(MacroStorage.build_sync_payload(self._macros, mode="replace"))
                return

            if mtype == "PICK_COORDINATE":
                step_index = int(msg.get("stepIndex") or 0)
                self._append_log(tr("log_remote_pick", self._lang, step=step_index + 1))
                self._start_remote_single_pick(str(req_id) if req_id is not None else None, step_index)
                return

            if mtype == "CANCEL_PICK_COORDINATE":
                if self._picker_overlay is not None:
                    self._picker_overlay.hide()
                    self._picker_overlay = None
                self._remote_pick_req = None
                return

            if mtype == "START_RECORDING":
                rec_mode = str(msg.get("mode") or "live").lower()
                if rec_mode not in ("live", "pick"):
                    rec_mode = "live"
                self._append_log(tr("log_remote_record", self._lang, mode=rec_mode))
                self._start_remote_recording(str(req_id) if req_id is not None else None, rec_mode)
                return

            if mtype == "STOP_RECORDING":
                cancel = bool(msg.get("cancel", False))
                if self._rec_runner is not None:
                    self._finish_live_recording(cancelled=cancel)
                elif self._picker_overlay is not None and self._remote_rec_req is not None:
                    if cancel:
                        self._picker_overlay._cancel()
                    else:
                        self._picker_overlay._finish()
                return

        # --- Macros CRUD & Rendering ---
        def _push_macros_to_phone(self, mode: str = "replace") -> bool:
            if not self._bt_server.is_connected:
                return False
            sent = self._bt_server.send(MacroStorage.build_sync_payload(self._macros, mode=mode))
            if sent:
                self._append_log(tr("log_synced_to_phone", self._lang, count=len(self._macros)))
            return sent

        def _manual_sync_to_phone(self) -> None:
            if not self._push_macros_to_phone(mode="merge"):
                QMessageBox.information(self, tr("app_title", self._lang), tr("err_not_connected", self._lang))

        def _render_macros(self) -> None:
            while self.macros_layout.count() > 1:
                item = self.macros_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()

            self.lbl_macro_count.setText(str(len(self._macros)))
            empty = len(self._macros) == 0
            self.empty_box.setVisible(empty)
            self.macros_scroll.setVisible(not empty)
            if empty:
                return

            lang = self._lang
            for idx, macro in enumerate(self._macros):
                card = QFrame()
                card.setObjectName("MacroCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(10, 10, 10, 10)
                row.setSpacing(10)

                bar = QFrame()
                bar.setFixedSize(6, 40)
                bar.setStyleSheet(f"background-color: {macro.color_hex}; border-radius: 3px; border: none;")
                row.addWidget(bar)

                info = QVBoxLayout()
                info.setSpacing(2)
                lbl_name = QLabel(macro.name)
                lbl_name.setStyleSheet("font-size: 13.5px; font-weight: 700;")
                if len(macro.steps) <= 1 and macro.steps:
                    act_label = tr(f"act_{macro.steps[0].type}", lang)
                    meta = tr("macro_meta_single", lang, action=act_label)
                else:
                    meta = tr(
                        "macro_meta_steps",
                        lang,
                        count=len(macro.steps),
                        delay=format_duration(macro.total_delay_ms(), lang),
                    )
                lbl_meta = QLabel(meta)
                lbl_meta.setObjectName("Muted")
                info.addWidget(lbl_name)
                info.addWidget(lbl_meta)
                row.addLayout(info, 1)

                badge = QLabel(tr("badge_overlay" if macro.show_on_overlay else "badge_hidden", lang))
                badge.setObjectName("PillBadge")
                row.addWidget(badge)

                btn_run = QPushButton(tr("btn_run", lang))
                btn_run.setObjectName("SmallBtn")
                btn_run.clicked.connect(lambda _=False, m=macro: self._run_macro(m))

                btn_up = QPushButton("↑")
                btn_up.setObjectName("SmallBtn")
                btn_up.setFixedWidth(28)
                btn_up.setEnabled(idx > 0)
                btn_up.clicked.connect(lambda _=False, i=idx: self._move_macro(i, i - 1))

                btn_down = QPushButton("↓")
                btn_down.setObjectName("SmallBtn")
                btn_down.setFixedWidth(28)
                btn_down.setEnabled(idx < len(self._macros) - 1)
                btn_down.clicked.connect(lambda _=False, i=idx: self._move_macro(i, i + 1))

                btn_edit = QPushButton(tr("btn_edit", lang))
                btn_edit.setObjectName("SmallBtn")
                btn_edit.clicked.connect(lambda _=False, m=macro: self._open_editor(m))

                btn_dup = QPushButton(tr("btn_duplicate", lang))
                btn_dup.setObjectName("SmallBtn")
                btn_dup.clicked.connect(lambda _=False, mid=macro.id: self._duplicate_macro(mid))

                btn_del = QPushButton(tr("btn_delete", lang))
                btn_del.setObjectName("SmallDangerBtn")
                btn_del.clicked.connect(lambda _=False, m=macro: self._delete_macro(m))

                for b in (btn_run, btn_up, btn_down, btn_edit, btn_dup, btn_del):
                    b.setFixedHeight(28)
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    row.addWidget(b)

                self.macros_layout.insertWidget(idx, card)

        def _open_editor(self, macro: Optional[CustomMacro], prefilled: Optional[CustomMacro] = None) -> None:
            initial = prefilled if prefilled is not None else macro
            dlg = MacroEditorDialog(
                lang=self._lang,
                macro=initial,
                on_pick_single=self._run_single_picker_callback,
                on_pick_multi=self._run_multi_picker_callback,
                on_test_run=self._run_macro,
                parent=self,
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_macro is not None:
                self._macros = self._storage.upsert_macro(dlg.result_macro)
                self._render_macros()
                self._push_macros_to_phone(mode="replace")

        def _move_macro(self, src: int, dst: int) -> None:
            self._macros = self._storage.move_macro(src, dst)
            self._render_macros()
            self._push_macros_to_phone(mode="replace")

        def _duplicate_macro(self, macro_id: str) -> None:
            self._macros = self._storage.duplicate_macro(macro_id)
            self._render_macros()
            self._push_macros_to_phone(mode="replace")

        def _delete_macro(self, macro: CustomMacro) -> None:
            reply = QMessageBox.question(
                self,
                tr("delete_confirm_title", self._lang),
                tr("delete_confirm_msg", self._lang, name=macro.name),
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._macros = self._storage.delete_macro(macro.id)
                self._render_macros()
                self._push_macros_to_phone(mode="replace")

        # --- Macro Execution & HUD ---
        def _run_macro(self, macro: CustomMacro) -> None:
            self._append_log(tr("log_macro_started", self._lang, name=macro.name, total=len(macro.steps)))
            self._automator.run_macro(macro, on_status=lambda st: self._bridge.macro_status.emit(st), blocking=False)

        def _on_macro_status(self, status: MacroRunStatus) -> None:
            self._bt_server.send(status.to_wire_dict())
            if status.status == "running":
                if self._config.show_macro_hud:
                    if status.next_delay_ms >= 500:
                        msg = tr(
                            "hud_waiting",
                            self._lang,
                            name=status.name,
                            step=status.step_index,
                            total=status.total_steps,
                            remaining=format_duration(status.next_delay_ms, self._lang),
                        )
                    else:
                        msg = tr(
                            "hud_running",
                            self._lang,
                            name=status.name,
                            step=status.step_index,
                            total=status.total_steps,
                        )
                    self.lbl_banner_macro.setText(msg)
                    self.banner_macro.setVisible(True)
                    self._hud_ctrl.show_status(msg, tr("hud_esc_hint", self._lang))
                else:
                    self.banner_macro.setVisible(False)
                    self._hud_ctrl.hide()
            else:
                self.banner_macro.setVisible(False)
                self._hud_ctrl.hide()
                if status.status == "completed":
                    self._bt_server.send({
                        "type": "MACRO_DONE",
                        "macroId": status.macro_id,
                        "name": status.name,
                        "totalSteps": status.total_steps,
                    })
                    self._append_log(tr("log_macro_done", self._lang, name=status.name))
                elif status.status == "stopped":
                    self._append_log(tr("log_macro_stopped", self._lang, name=status.name))
                elif status.status == "error":
                    self._append_log(tr("log_macro_error", self._lang, name=status.name, error=status.message))

        # --- Visual Picker & Live Recorder ---
        def _cleanup_recorders(self) -> None:
            if self._picker_overlay is not None:
                self._picker_overlay.hide()
                self._picker_overlay = None
            if self._rec_runner is not None:
                self._rec_runner.stop()
                self._rec_runner = None
            if self._rec_toolbar is not None:
                self._rec_toolbar.stop_timer()
                self._rec_toolbar = None
            self._remote_pick_req = None
            self._remote_rec_req = None
            self._local_rec_callback = None

        def _run_single_picker_callback(self, callback: Callable[[Optional[int], Optional[int]], None]) -> None:
            self._cleanup_recorders()
            was_visible = self.isVisible()
            if was_visible:
                self.hide()
            overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=True)

            def _ok(steps: List[MacroStep]) -> None:
                self._picker_overlay = None
                if was_visible:
                    self.show()
                if steps:
                    callback(steps[0].x, steps[0].y)
                else:
                    callback(None, None)

            def _cancel() -> None:
                self._picker_overlay = None
                if was_visible:
                    self.show()
                callback(None, None)

            overlay.completed.connect(_ok)
            overlay.cancelled.connect(_cancel)
            self._picker_overlay = overlay
            overlay.start()

        def _run_multi_picker_callback(self, callback: Callable[[List[MacroStep]], None]) -> None:
            self._cleanup_recorders()
            was_visible = self.isVisible()
            if was_visible:
                self.hide()
            overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=False)

            def _ok(steps: List[MacroStep]) -> None:
                self._picker_overlay = None
                if was_visible:
                    self._show_from_tray()
                callback(steps)

            def _cancel() -> None:
                self._picker_overlay = None
                if was_visible:
                    self._show_from_tray()
                callback([])

            overlay.completed.connect(_ok)
            overlay.cancelled.connect(_cancel)
            self._picker_overlay = overlay
            overlay.start()

        def _start_local_point_picker(self) -> None:
            def _on_done(steps: List[MacroStep]) -> None:
                if not steps:
                    return
                draft = CustomMacro(
                    name=tr("default_picked_name", self._lang),
                    mode="macro" if len(steps) > 1 else "single",
                    steps=steps,
                )
                self._open_editor(None, prefilled=draft)

            self._run_multi_picker_callback(_on_done)

        def _start_local_live_recording(self) -> None:
            def _on_done(steps: List[MacroStep]) -> None:
                self._show_from_tray()
                if not steps:
                    return
                draft = CustomMacro(
                    name=tr("default_recorded_name", self._lang),
                    mode="macro" if len(steps) > 1 else "single",
                    steps=steps,
                )
                self._open_editor(None, prefilled=draft)

            self._start_live_recording(remote_req=None, local_callback=_on_done)

        def _start_remote_single_pick(self, req_id: Optional[str], step_index: int) -> None:
            self._cleanup_recorders()
            self._remote_pick_req = (req_id, step_index)
            overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=True)

            def _ok(steps: List[MacroStep]) -> None:
                self._picker_overlay = None
                self._remote_pick_req = None
                if steps:
                    self._bt_server.send({
                        "type": "COORDINATE_PICKED",
                        "requestId": req_id,
                        "stepIndex": step_index,
                        "x": steps[0].x,
                        "y": steps[0].y,
                    })
                else:
                    self._bt_server.send({"type": "PICKER_CANCELLED", "requestId": req_id, "reason": "EMPTY"})

            def _cancel() -> None:
                self._picker_overlay = None
                self._remote_pick_req = None
                self._bt_server.send({"type": "PICKER_CANCELLED", "requestId": req_id, "reason": "CANCELLED"})

            overlay.completed.connect(_ok)
            overlay.cancelled.connect(_cancel)
            self._picker_overlay = overlay
            overlay.start()

        def _start_remote_recording(self, req_id: Optional[str], mode: str) -> None:
            if mode == "pick":
                self._cleanup_recorders()
                self._remote_rec_req = (req_id, "pick")
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": req_id,
                    "state": "picking",
                    "stepCount": 0,
                    "mode": "pick",
                })
                overlay = ManualPointPickerOverlay(self._automator.get_cursor_pos, lang=self._lang, single_point=False)

                def _count(n: int) -> None:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": req_id,
                        "state": "picking",
                        "stepCount": n,
                        "mode": "pick",
                    })

                def _ok(steps: List[MacroStep]) -> None:
                    self._picker_overlay = None
                    self._remote_rec_req = None
                    self._bt_server.send({
                        "type": "RECORDING_COMPLETED",
                        "requestId": req_id,
                        "mode": "pick",
                        "steps": [s.to_dict() for s in steps],
                    })

                def _cancel() -> None:
                    self._picker_overlay = None
                    self._remote_rec_req = None
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": req_id,
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "pick",
                    })

                overlay.count_changed.connect(_count)
                overlay.completed.connect(_ok)
                overlay.cancelled.connect(_cancel)
                self._picker_overlay = overlay
                overlay.start()
                return

            self._start_live_recording(remote_req=(req_id, "live"), local_callback=None)

        def _start_live_recording(
            self,
            remote_req: Optional[tuple[Optional[str], str]],
            local_callback: Optional[Callable[[List[MacroStep]], None]],
        ) -> None:
            self._cleanup_recorders()
            toolbar = LiveRecordingToolbar(lang=self._lang)
            session = LiveRecordingSession(ignore_point_fn=toolbar.contains_physical_point)
            runner = GlobalInputRecorder(
                session=session,
                on_step_recorded=lambda count: self._bridge.record_count.emit(count),
                on_stop_hotkey=lambda: self._bridge.record_stop_hotkey.emit(),
            )
            try:
                runner.start()
            except Exception as exc:
                msg = f"{tr('err_pynput_missing', self._lang)} ({exc})"
                self._append_log(msg)
                if remote_req is not None:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": remote_req[0],
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "live",
                        "message": msg,
                    })
                else:
                    QMessageBox.warning(self, tr("app_title", self._lang), msg)
                return

            self._rec_toolbar = toolbar
            self._rec_runner = runner
            self._remote_rec_req = remote_req
            self._local_rec_callback = local_callback
            toolbar.stop_requested.connect(lambda: self._finish_live_recording(cancelled=False))
            toolbar.cancel_requested.connect(lambda: self._finish_live_recording(cancelled=True))
            if remote_req is None:
                self.showMinimized()
            else:
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": remote_req[0],
                    "state": "recording",
                    "stepCount": 0,
                    "mode": "live",
                })
            toolbar.start()

        def _on_record_count(self, count: int) -> None:
            if self._rec_toolbar is not None:
                self._rec_toolbar.set_count(count)
            if self._remote_rec_req is not None:
                self._bt_server.send({
                    "type": "RECORDING_STATUS",
                    "requestId": self._remote_rec_req[0],
                    "state": "recording",
                    "stepCount": count,
                    "mode": self._remote_rec_req[1],
                })

        def _finish_live_recording(self, cancelled: bool) -> None:
            runner = self._rec_runner
            toolbar = self._rec_toolbar
            remote_req = self._remote_rec_req
            local_cb = self._local_rec_callback
            if runner is None:
                return
            self._rec_runner = None
            self._rec_toolbar = None
            self._remote_rec_req = None
            self._local_rec_callback = None

            steps = runner.stop()
            if toolbar is not None:
                toolbar.stop_timer()

            if remote_req is not None:
                if cancelled:
                    self._bt_server.send({
                        "type": "RECORDING_STATUS",
                        "requestId": remote_req[0],
                        "state": "cancelled",
                        "stepCount": 0,
                        "mode": "live",
                    })
                else:
                    self._bt_server.send({
                        "type": "RECORDING_COMPLETED",
                        "requestId": remote_req[0],
                        "mode": "live",
                        "steps": [s.to_dict() for s in steps],
                    })
                return

            if local_cb is not None:
                local_cb([] if cancelled else steps)

        # --- Updates ---
        def _render_update_banner(self) -> None:
            info = self._available_update
            has_update = info is not None and info.is_update_available
            self.banner_update.setVisible(has_update)
            self.btn_install_update.setVisible(has_update)
            if has_update and info is not None:
                self.lbl_banner_update.setText(tr("update_banner_text", self._lang, version=info.version))
                btn_label = tr("update_btn_now", self._lang, version=info.version)
                self.btn_banner_update.setText(btn_label)
                self.btn_install_update.setText(btn_label)

        def _check_previous_update_result(self) -> None:
            prev_err = consume_last_update_error()
            prev_ok = consume_last_update_success()
            cleanup_stale_updates()
            if prev_err:
                self.lbl_update_status.setText(prev_err)
                self.lbl_update_status.setVisible(True)
                self._append_log(f"Update rollback: {prev_err}")
                QMessageBox.warning(
                    self,
                    tr("update_rollback_title", self._lang),
                    tr("update_rollback_body", self._lang, error=prev_err, log_path=str(update_log_path())),
                )
            elif prev_ok:
                msg = tr("update_success_banner", self._lang, version=prev_ok)
                self.lbl_update_status.setText(msg)
                self.lbl_update_status.setVisible(True)
                self._append_log(msg)

        def _install_available_update(self) -> None:
            info = self._available_update
            if info is not None and info.is_update_available:
                self._show_update_dialog(info)

        def _show_update_dialog(self, info: UpdateInfo) -> None:
            if self._is_downloading_update:
                return
            box = QMessageBox(self)
            box.setWindowTitle(tr("update_dialog_title", self._lang, version=info.version))
            box.setText(
                tr(
                    "update_dialog_body",
                    self._lang,
                    current=APP_VERSION,
                    version=info.version,
                    notes=info.changelog_for(self._lang),
                )
            )
            btn_install = box.addButton(tr("update_btn_install", self._lang), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("update_btn_later", self._lang), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == btn_install:
                self._start_update_download(info)

        def _start_update_check(self, silent: bool) -> None:
            if self._is_checking_updates or self._is_downloading_update:
                return
            self._is_checking_updates = True
            self.btn_check_updates.setEnabled(False)
            if not silent:
                self.lbl_update_status.setText(tr("update_checking", self._lang))
                self.lbl_update_status.setVisible(True)

            def _worker() -> None:
                try:
                    info = check_for_updates(current_version=APP_VERSION)
                    self._bridge.update_checked.emit(silent, info, "")
                except Exception as exc:
                    self._bridge.update_checked.emit(silent, None, str(exc))

            threading.Thread(target=_worker, name="zoltool-updater", daemon=True).start()

        def _on_update_checked(self, silent: bool, info: Optional[UpdateInfo], error: str) -> None:
            self._is_checking_updates = False
            self.btn_check_updates.setEnabled(not self._is_downloading_update)
            if error:
                if not silent:
                    self.lbl_update_status.setText(tr("update_failed", self._lang, error=error))
                    self.lbl_update_status.setVisible(True)
                return
            if info is None:
                return
            if info.is_update_available:
                self._available_update = info
                self._render_update_banner()
                self.lbl_update_status.setText(tr("update_available", self._lang, version=info.version))
                self.lbl_update_status.setVisible(True)
                if not silent:
                    self._show_update_dialog(info)
                elif self.isVisible() and not self._is_downloading_update:
                    QTimer.singleShot(150, lambda i=info: self._show_update_dialog(i))
            else:
                self._available_update = None
                self._render_update_banner()
                if not silent:
                    self.lbl_update_status.setText(tr("update_up_to_date", self._lang, version=APP_VERSION))
                    self.lbl_update_status.setVisible(True)

        def _start_update_download(self, info: UpdateInfo) -> None:
            if self._is_downloading_update:
                return
            if is_frozen_exe():
                writable, reason = can_write_target_exe(sys.executable)
                if not writable:
                    QMessageBox.warning(
                        self,
                        tr("section_updates", self._lang),
                        tr("update_readonly_error", self._lang, error=reason),
                    )
                    return

            self._is_downloading_update = True
            self._pending_update_info = info
            self.btn_check_updates.setEnabled(False)
            self.btn_install_update.setEnabled(False)
            self.btn_banner_update.setEnabled(False)
            cancel_event = threading.Event()
            self._update_cancel_event = cancel_event

            dlg = UpdateProgressDialog(
                version=info.version,
                lang=self._lang,
                on_cancel=cancel_event.set,
                parent=self,
            )
            self._progress_dialog = dlg
            dlg.show()

            def _worker() -> None:
                last_emit_ts = 0.0
                last_pct = -1

                def _throttled_progress(done: int, total: int) -> None:
                    nonlocal last_emit_ts, last_pct
                    now = time.monotonic()
                    pct = int((done * 100) / total) if total > 0 else -1
                    should_emit = (
                        done == 0
                        or (total > 0 and done >= total)
                        or (now - last_emit_ts >= 0.10)
                        or (pct != last_pct and now - last_emit_ts >= 0.04)
                    )
                    if should_emit:
                        last_emit_ts = now
                        last_pct = pct
                        self._bridge.update_progress.emit(done, total)

                try:
                    path = download_update(
                        info,
                        on_progress=_throttled_progress,
                        cancel_event=cancel_event,
                        on_stage=lambda st: self._bridge.update_stage.emit(st),
                    )
                    self._bridge.update_downloaded.emit(path, "", False)
                except UpdateCancelledError:
                    self._bridge.update_downloaded.emit(None, "", True)
                except Exception as exc:
                    self._bridge.update_downloaded.emit(None, str(exc), False)

            threading.Thread(target=_worker, name="zoltool-update-dl", daemon=True).start()

        def _on_update_progress(self, done: int, total: int) -> None:
            dlg = self._progress_dialog
            if dlg is None:
                return
            dlg.set_progress(int(done), int(total))

        def _on_update_stage(self, stage: str) -> None:
            dlg = self._progress_dialog
            if dlg is None:
                return
            dlg.set_stage(stage)

        def _on_update_downloaded(self, path: Optional[Path], error: str, cancelled: bool) -> None:
            self._is_downloading_update = False
            self._update_cancel_event = None
            info = self._pending_update_info
            self._pending_update_info = None
            self.btn_check_updates.setEnabled(True)
            self.btn_install_update.setEnabled(True)
            self.btn_banner_update.setEnabled(True)

            dlg = self._progress_dialog
            self._progress_dialog = None
            if dlg is not None:
                dlg.finish_and_close()

            if cancelled:
                msg = tr("update_cancelled", self._lang)
                self.lbl_update_status.setText(msg)
                self.lbl_update_status.setVisible(True)
                self._append_log(msg)
                return

            if error or path is None:
                err_text = error or "download failed"
                self.lbl_update_status.setText(tr("update_download_failed", self._lang, error=err_text))
                self.lbl_update_status.setVisible(True)
                self._append_log(f"Update download failed: {err_text}")
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_download_failed", self._lang, error=err_text),
                )
                return

            try:
                launched = apply_update_and_restart(path, version=info.version if info else "")
            except PermissionError as exc:
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_readonly_error", self._lang, error=str(exc)),
                )
                return
            except Exception as exc:
                self._append_log(f"Update launch failed: {exc}")
                QMessageBox.warning(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_apply_failed", self._lang, error=str(exc)),
                )
                return

            if launched:
                self.lbl_update_status.setText(tr("update_restarting", self._lang))
                self.lbl_update_status.setVisible(True)
                self._append_log(tr("update_restarting", self._lang))
                # Flush config before exiting so zero user settings are lost.
                try:
                    self._storage.save_config(self._config)
                except OSError:
                    pass
                self._quit_app(fast_for_update=True)
            else:
                QMessageBox.information(
                    self,
                    tr("section_updates", self._lang),
                    tr("update_source_mode", self._lang, path=str(path)),
                )

    enable_dpi_awareness()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("ZolTool Desktop")
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)

    window = MainWindow(app)
    window.show()
    return app.exec()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ZolTool Desktop — Bluetooth Macro & Control Hub")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--version-out", type=str, default="", help="Write version string to a file and exit")
    parser.add_argument("--check-imports", action="store_true", help="Verify bundled runtime imports and exit")
    args, _unknown = parser.parse_known_args(argv)

    if args.check_imports:
        try:
            import PySide6.QtCore  # type: ignore  # noqa: F401
            import PySide6.QtGui  # type: ignore  # noqa: F401
            import PySide6.QtWidgets  # type: ignore  # noqa: F401
            import pynput  # type: ignore  # noqa: F401
            import pynput.keyboard  # type: ignore  # noqa: F401
            import pynput.mouse  # type: ignore  # noqa: F401
            import pyperclip  # type: ignore  # noqa: F401
            import serial  # type: ignore  # noqa: F401
            import serial.tools.list_ports  # type: ignore  # noqa: F401
            from macro_recorder import build_qt_recorder_classes  # noqa: F401
            build_qt_recorder_classes()
            if not resource_path("assets/icon.ico").exists():
                raise FileNotFoundError("Bundled assets/icon.ico is missing")
        except Exception as exc:
            err_msg = f"ERROR: {type(exc).__name__}: {exc}\n"
            if args.version_out:
                Path(args.version_out).write_text(err_msg, encoding="utf-8")
            if sys.stderr is not None:
                sys.stderr.write(err_msg)
            return 1

    if args.version_out:
        Path(args.version_out).write_text(f"ZolTool Desktop {APP_VERSION}\n", encoding="utf-8")

    if args.version or args.version_out or args.check_imports:
        if sys.stdout is not None:
            sys.stdout.write(f"ZolTool Desktop {APP_VERSION}\n")
        return 0

    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
