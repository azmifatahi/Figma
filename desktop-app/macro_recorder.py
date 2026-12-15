"""Interactive Manual Point Picker (crosshair overlay) and Live Click & Timing Recorder.

Core recording state machines (ManualPickSession, LiveRecordingSession) have zero GUI
dependencies so they run cleanly in headless unit tests. PySide6 overlay widgets are
imported lazily via build_qt_recorder_classes().
"""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple

from i18n import combine_delay_ms, tr
from macro_storage import MacroStep


class MacroHudController:
    """Lazily manages the optional on-screen MacroRunHud widget.

    Defaults to disabled (silent execution) so no overlay widget is created or shown
    while macros run unless the user explicitly enables `show_macro_hud`.
    """

    def __init__(self, factory: Callable[[], Any], enabled: bool = False) -> None:
        self._factory = factory
        self._enabled = bool(enabled)
        self._widget: Optional[Any] = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def widget(self) -> Optional[Any]:
        return self._widget

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.hide()

    def show_status(self, message: str, hint: str) -> bool:
        """Display status if enabled, instantiating the HUD lazily. Returns True if shown."""
        if not self._enabled:
            return False
        if self._widget is None:
            self._widget = self._factory()
        self._widget.show_status(message, hint)
        return True

    def hide(self) -> None:
        if self._widget is not None:
            self._widget.hide()


@dataclass
class PickedPoint:
    x: int
    y: int
    click_type: str = "CLICK"  # CLICK | DOUBLE_CLICK | RIGHT_CLICK
    delay_ms: int = 0
    display_x: int = 0
    display_y: int = 0
    step_id: str = field(default_factory=lambda: str(uuid.uuid4()))


class ManualPickSession:
    """Stores ordered screen points placed in the Manual Point-by-Point Picker."""

    def __init__(self, default_next_delay_ms: int = 1000) -> None:
        self.default_next_delay_ms = max(0, int(default_next_delay_ms))
        self.points: List[PickedPoint] = []

    def add_point(
        self,
        x: int,
        y: int,
        click_type: str = "CLICK",
        delay_ms: Optional[int] = None,
        display_x: int = 0,
        display_y: int = 0,
    ) -> PickedPoint:
        if delay_ms is None:
            computed_delay = 0 if not self.points else self.default_next_delay_ms
        else:
            computed_delay = max(0, int(delay_ms))
        point = PickedPoint(
            x=int(x),
            y=int(y),
            click_type=click_type if click_type in ("CLICK", "DOUBLE_CLICK", "RIGHT_CLICK") else "CLICK",
            delay_ms=computed_delay,
            display_x=int(display_x),
            display_y=int(display_y),
        )
        self.points.append(point)
        return point

    def set_delay(self, index: int, minutes: int | float = 0, seconds: int | float = 0.0) -> None:
        if 0 <= index < len(self.points):
            self.points[index].delay_ms = combine_delay_ms(minutes, seconds)

    def undo(self) -> Optional[PickedPoint]:
        if not self.points:
            return None
        return self.points.pop()

    def clear(self) -> None:
        self.points.clear()

    def to_macro_steps(self) -> List[MacroStep]:
        return [
            MacroStep(
                id=pt.step_id,
                type=pt.click_type,
                x=pt.x,
                y=pt.y,
                delay_ms=max(0, int(pt.delay_ms)),
            )
            for pt in self.points
        ]


class LiveRecordingSession:
    """Captures live mouse clicks and exact elapsed timing between consecutive steps."""

    def __init__(
        self,
        double_click_ms: int = 450,
        double_click_px: int = 6,
        monotonic_fn: Callable[[], float] = time.monotonic,
        ignore_point_fn: Optional[Callable[[int, int], bool]] = None,
    ) -> None:
        self.double_click_ms = max(0, int(double_click_ms))
        self.double_click_px = max(0, int(double_click_px))
        self._monotonic = monotonic_fn
        self._ignore_point_fn = ignore_point_fn

        self.active = False
        self.started_at: float = 0.0
        self._last_click_at: Optional[float] = None
        self._steps: List[MacroStep] = []

    @property
    def steps(self) -> List[MacroStep]:
        return list(self._steps)

    @property
    def step_count(self) -> int:
        return len(self._steps)

    def start(self) -> None:
        self._steps.clear()
        self.started_at = self._monotonic()
        self._last_click_at = None
        self.active = True

    def record_click(
        self,
        x: int,
        y: int,
        button: str = "left",
        timestamp: Optional[float] = None,
    ) -> Optional[MacroStep]:
        """Record a mouse button press. Collapses rapid left clicks into DOUBLE_CLICK."""
        if not self.active:
            return None

        px = int(round(x))
        py = int(round(y))
        if self._ignore_point_fn is not None:
            try:
                if self._ignore_point_fn(px, py):
                    return None
            except Exception:
                pass

        btn = str(button or "left").lower()
        if btn == "right":
            action = "RIGHT_CLICK"
        elif btn == "left":
            action = "CLICK"
        else:
            # Ignore unsupported auxiliary buttons to avoid stray steps.
            return None

        now = self._monotonic() if timestamp is None else float(timestamp)
        if self._last_click_at is None:
            elapsed_ms = 0
        else:
            elapsed_ms = max(0, int(round((now - self._last_click_at) * 1000.0)))

        # Collapse two rapid consecutive left clicks at the same spot into DOUBLE_CLICK,
        # preserving the first click's delay before it occurred.
        if (
            action == "CLICK"
            and self._steps
            and self._steps[-1].type == "CLICK"
            and self._last_click_at is not None
            and elapsed_ms <= self.double_click_ms
            and math.hypot(px - self._steps[-1].x, py - self._steps[-1].y) <= self.double_click_px
        ):
            self._steps[-1].type = "DOUBLE_CLICK"
            self._last_click_at = now
            return self._steps[-1]

        step = MacroStep(
            id=str(uuid.uuid4()),
            type=action,
            x=px,
            y=py,
            delay_ms=elapsed_ms,
        )
        self._steps.append(step)
        self._last_click_at = now
        return step

    def stop(self) -> List[MacroStep]:
        self.active = False
        return list(self._steps)

    def cancel(self) -> None:
        self.active = False
        self._steps.clear()
        self._last_click_at = None


class GlobalInputRecorder:
    """Hooks global mouse clicks and Esc/F9 stop keys using pynput."""

    def __init__(
        self,
        session: LiveRecordingSession,
        on_step_recorded: Optional[Callable[[int], None]] = None,
        on_stop_hotkey: Optional[Callable[[], None]] = None,
    ) -> None:
        self.session = session
        self._on_step_recorded = on_step_recorded
        self._on_stop_hotkey = on_stop_hotkey
        self._mouse_listener = None
        self._key_listener = None

    def start(self) -> None:
        from pynput import keyboard, mouse  # type: ignore

        self.stop()
        self.session.start()

        def _on_click(x: float, y: float, button: object, pressed: bool) -> None:
            if not pressed or not self.session.active:
                return
            btn_name = "left" if button == mouse.Button.left else ("right" if button == mouse.Button.right else "other")
            recorded = self.session.record_click(int(round(x)), int(round(y)), button=btn_name)
            if recorded is not None and self._on_step_recorded is not None:
                self._on_step_recorded(self.session.step_count)

        def _on_press(key: object) -> None:
            if not self.session.active:
                return
            if key in (keyboard.Key.esc, keyboard.Key.f9):
                if self._on_stop_hotkey is not None:
                    self._on_stop_hotkey()

        self._mouse_listener = mouse.Listener(on_click=_on_click)
        self._key_listener = keyboard.Listener(on_press=_on_press)
        self._mouse_listener.daemon = True
        self._key_listener.daemon = True
        self._mouse_listener.start()
        self._key_listener.start()

    def stop(self) -> List[MacroStep]:
        steps = self.session.stop()
        for attr in ("_mouse_listener", "_key_listener"):
            listener = getattr(self, attr, None)
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
                setattr(self, attr, None)
        return steps


def build_qt_recorder_classes():
    """Lazily define PySide6 visual overlay widgets for point picking, recording, and HUD."""
    from PySide6.QtCore import QPoint, QRect, QTimer, Qt, Signal  # type: ignore
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen  # type: ignore
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget  # type: ignore

    class ManualPointPickerOverlay(QWidget):
        """Full virtual-desktop crosshair overlay with numbered badges (#1, #2, #3)."""

        completed = Signal(list)  # list[MacroStep]
        cancelled = Signal()
        count_changed = Signal(int)

        def __init__(
            self,
            get_physical_cursor: Callable[[], Tuple[int, int]],
            lang: str = "en",
            single_point: bool = False,
            parent: Optional[QWidget] = None,
        ) -> None:
            super().__init__(parent)
            self._get_physical_cursor = get_physical_cursor
            self._lang = lang
            self._single_point = single_point
            self._session = ManualPickSession(default_next_delay_ms=1000)
            self._cursor_local = QPoint(-100, -100)
            self._cursor_phys = (0, 0)

            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            self.setMouseTracking(True)
            self.setCursor(Qt.CursorShape.CrossCursor)

            # Span all connected monitors.
            virtual = QRect()
            for screen in QGuiApplication.screens():
                virtual = virtual.united(screen.geometry())
            if virtual.isNull():
                virtual = QRect(0, 0, 1920, 1080)
            self.setGeometry(virtual)

            # Floating top control toolbar.
            self._toolbar = QFrame(self)
            self._toolbar.setCursor(Qt.CursorShape.ArrowCursor)
            self._toolbar.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 238);
                    border: 1.5px solid #6366F1;
                    border-radius: 14px;
                }
                QLabel {
                    color: #F8FAFC;
                    border: none;
                    background: transparent;
                    font-size: 13px;
                    font-weight: 600;
                }
                QPushButton {
                    background-color: #1E293B;
                    color: #F8FAFC;
                    border: 1px solid #334155;
                    border-radius: 8px;
                    padding: 6px 14px;
                    font-size: 12.5px;
                    font-weight: 600;
                }
                QPushButton:hover { background-color: #334155; }
                QPushButton#btnDone { background-color: #4F46E5; border-color: #6366F1; }
                QPushButton#btnDone:hover { background-color: #4338CA; }
                QPushButton#btnCancel { background-color: #7F1D1D; border-color: #DC2626; }
                QPushButton#btnCancel:hover { background-color: #991B1B; }
                """
            )
            bar_layout = QHBoxLayout(self._toolbar)
            bar_layout.setContentsMargins(16, 10, 16, 10)
            bar_layout.setSpacing(10)

            title_key = "picker_title_single" if single_point else "picker_title_multi"
            self._lbl_title = QLabel(tr(title_key, lang))
            self._lbl_count = QLabel(tr("picker_count", lang, count=0))
            self._lbl_count.setStyleSheet("color: #22D3EE; font-weight: 700; border: none; background: transparent;")

            bar_layout.addWidget(self._lbl_title)
            if not single_point:
                bar_layout.addWidget(self._lbl_count)
                self._btn_undo = QPushButton(tr("btn_undo", lang))
                self._btn_undo.clicked.connect(self._undo)
                self._btn_clear = QPushButton(tr("btn_clear", lang))
                self._btn_clear.clicked.connect(self._clear)
                self._btn_done = QPushButton(tr("btn_done", lang))
                self._btn_done.setObjectName("btnDone")
                self._btn_done.clicked.connect(self._finish)
                bar_layout.addWidget(self._btn_undo)
                bar_layout.addWidget(self._btn_clear)
                bar_layout.addWidget(self._btn_done)

            self._btn_cancel = QPushButton(tr("btn_cancel", lang))
            self._btn_cancel.setObjectName("btnCancel")
            self._btn_cancel.clicked.connect(self._cancel)
            bar_layout.addWidget(self._btn_cancel)

            self._position_toolbar()

        def _position_toolbar(self) -> None:
            self._toolbar.adjustSize()
            primary = QGuiApplication.primaryScreen()
            p_rect = primary.geometry() if primary is not None else self.geometry()
            top_left = self.mapFromGlobal(p_rect.topLeft())
            x = top_left.x() + max(16, (p_rect.width() - self._toolbar.width()) // 2)
            y = top_left.y() + 20
            self._toolbar.move(x, y)

        def start(self) -> None:
            self.show()
            self.raise_()
            self.activateWindow()
            self._position_toolbar()

        def _update_count(self) -> None:
            count = len(self._session.points)
            self._lbl_count.setText(tr("picker_count", self._lang, count=count))
            self.count_changed.emit(count)
            self._position_toolbar()
            self.update()

        def _undo(self) -> None:
            self._session.undo()
            self._update_count()

        def _clear(self) -> None:
            self._session.clear()
            self._update_count()

        def _finish(self) -> None:
            steps = self._session.to_macro_steps()
            self.hide()
            self.completed.emit(steps)

        def _cancel(self) -> None:
            self._session.clear()
            self.hide()
            self.cancelled.emit()

        def keyPressEvent(self, event) -> None:  # noqa: N802
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self._cancel()
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self._single_point:
                self._finish()
            elif key == Qt.Key.Key_Z and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self._undo()

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            self._cursor_local = event.position().toPoint()
            phys = self._get_physical_cursor()
            if phys == (0, 0) and (self._cursor_local.x() > 0 or self._cursor_local.y() > 0):
                gp = event.globalPosition().toPoint()
                self._cursor_phys = (gp.x(), gp.y())
            else:
                self._cursor_phys = phys
            self.update()

        def mousePressEvent(self, event) -> None:  # noqa: N802
            pos = event.position().toPoint()
            if self._toolbar.geometry().contains(pos):
                return
            btn = event.button()
            if btn == Qt.MouseButton.RightButton and not self._single_point:
                click_type = "RIGHT_CLICK"
            elif btn == Qt.MouseButton.LeftButton:
                click_type = "CLICK"
            else:
                return

            phys_x, phys_y = self._get_physical_cursor()
            if phys_x == 0 and phys_y == 0 and (pos.x() > 0 or pos.y() > 0):
                gp = event.globalPosition().toPoint()
                phys_x, phys_y = gp.x(), gp.y()

            self._session.add_point(
                x=phys_x,
                y=phys_y,
                click_type=click_type,
                display_x=pos.x(),
                display_y=pos.y(),
            )
            if self._single_point:
                self._finish()
            else:
                self._update_count()

        def paintEvent(self, _event) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            # Subtle tinted veil across the screen.
            painter.fillRect(self.rect(), QColor(15, 23, 42, 68))

            # Dashed connector line linking placed points in order.
            if len(self._session.points) >= 2:
                pen = QPen(QColor(6, 182, 212, 210), 2.0, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                for a, b in zip(self._session.points, self._session.points[1:]):
                    painter.drawLine(a.display_x, a.display_y, b.display_x, b.display_y)

            # Draw numbered badges (#1, #2, #3...)
            badge_font = QFont("Segoe UI", 10, QFont.Weight.Bold)
            coord_font = QFont("Consolas", 8)
            for idx, pt in enumerate(self._session.points, start=1):
                color = QColor("#D97706") if pt.click_type == "RIGHT_CLICK" else QColor("#4F46E5")
                painter.setPen(QPen(QColor("#FFFFFF"), 2.5))
                painter.setBrush(color)
                painter.drawEllipse(QPoint(pt.display_x, pt.display_y), 15, 15)

                painter.setFont(badge_font)
                painter.setPen(QColor("#FFFFFF"))
                rect = QRect(pt.display_x - 16, pt.display_y - 16, 32, 32)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"#{idx}")

                tag = f"({pt.x}, {pt.y})"
                painter.setFont(coord_font)
                tw = painter.fontMetrics().horizontalAdvance(tag) + 12
                pill = QRect(pt.display_x - tw // 2, pt.display_y + 18, tw, 18)
                path = QPainterPath()
                path.addRoundedRect(pill, 6, 6)
                painter.fillPath(path, QColor(15, 23, 42, 220))
                painter.setPen(QColor("#E2E8F0"))
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

            # Live crosshair at current pointer position.
            cx, cy = self._cursor_local.x(), self._cursor_local.y()
            if cx >= 0 and cy >= 0 and not self._toolbar.geometry().contains(self._cursor_local):
                guide_pen = QPen(QColor(99, 102, 241, 185), 1.2, Qt.PenStyle.DashLine)
                painter.setPen(guide_pen)
                painter.drawLine(0, cy, self.width(), cy)
                painter.drawLine(cx, 0, cx, self.height())

                painter.setPen(QPen(QColor("#22D3EE"), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QPoint(cx, cy), 10, 10)

                label = f"#{len(self._session.points) + 1}  ({self._cursor_phys[0]}, {self._cursor_phys[1]})"
                painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
                lw = painter.fontMetrics().horizontalAdvance(label) + 16
                bx = cx + 16 if cx + lw + 24 < self.width() else cx - lw - 16
                by = cy + 16 if cy + 38 < self.height() else cy - 34
                box = QRect(bx, by, lw, 24)
                p = QPainterPath()
                p.addRoundedRect(box, 7, 7)
                painter.fillPath(p, QColor(15, 23, 42, 235))
                painter.setPen(QPen(QColor("#22D3EE"), 1.0))
                painter.drawPath(p)
                painter.setPen(QColor("#F8FAFC"))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    class LiveRecordingToolbar(QWidget):
        """Compact always-on-top pill bar shown while capturing live mouse clicks."""

        stop_requested = Signal()
        cancel_requested = Signal()

        def __init__(self, lang: str = "en", parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self._lang = lang
            self._started_at = time.monotonic()
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

            frame = QFrame(self)
            frame.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 242);
                    border: 2px solid #EF4444;
                    border-radius: 14px;
                }
                QLabel { color: #F8FAFC; border: none; background: transparent; font-size: 13px; font-weight: 600; }
                QPushButton {
                    border-radius: 8px; padding: 6px 14px; font-size: 12.5px; font-weight: 700;
                }
                QPushButton#btnStop { background-color: #DC2626; color: #FFFFFF; border: none; }
                QPushButton#btnStop:hover { background-color: #B91C1C; }
                QPushButton#btnCancel { background-color: #1E293B; color: #E2E8F0; border: 1px solid #475569; }
                QPushButton#btnCancel:hover { background-color: #334155; }
                """
            )
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(frame)

            layout = QHBoxLayout(frame)
            layout.setContentsMargins(16, 9, 16, 9)
            layout.setSpacing(12)

            self._dot = QLabel("●")
            self._dot.setStyleSheet("color: #EF4444; font-size: 15px; border: none; background: transparent;")
            self._lbl_title = QLabel(tr("rec_title", lang))
            self._lbl_timer = QLabel("00:00")
            self._lbl_timer.setStyleSheet("color: #FCA5A5; font-family: Consolas, monospace; font-size: 13px;")
            self._lbl_count = QLabel(tr("rec_count", lang, count=0))
            self._lbl_count.setStyleSheet("color: #22D3EE; font-weight: 700;")

            btn_stop = QPushButton(tr("rec_stop_save", lang))
            btn_stop.setObjectName("btnStop")
            btn_stop.clicked.connect(self.stop_requested.emit)

            btn_cancel = QPushButton(tr("btn_cancel", lang))
            btn_cancel.setObjectName("btnCancel")
            btn_cancel.clicked.connect(self.cancel_requested.emit)

            layout.addWidget(self._dot)
            layout.addWidget(self._lbl_title)
            layout.addWidget(self._lbl_timer)
            layout.addWidget(self._lbl_count)
            layout.addWidget(btn_stop)
            layout.addWidget(btn_cancel)

            self._pulse = False
            self._phys_rect: Optional[Tuple[float, float, float, float]] = None
            self._timer = QTimer(self)
            self._timer.setInterval(500)
            self._timer.timeout.connect(self._tick)

        def _refresh_phys_rect(self) -> None:
            screen = self.screen() or QGuiApplication.primaryScreen()
            dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
            origin = screen.geometry().topLeft() if screen is not None else QPoint(0, 0)
            geo = self.frameGeometry()
            left = origin.x() + (geo.left() - origin.x()) * dpr - 8
            top = origin.y() + (geo.top() - origin.y()) * dpr - 8
            self._phys_rect = (left, top, left + geo.width() * dpr + 16, top + geo.height() * dpr + 16)

        def moveEvent(self, event) -> None:  # noqa: N802
            super().moveEvent(event)
            self._refresh_phys_rect()

        def resizeEvent(self, event) -> None:  # noqa: N802
            super().resizeEvent(event)
            self._refresh_phys_rect()

        def start(self) -> None:
            self._started_at = time.monotonic()
            self._lbl_timer.setText("00:00")
            self._lbl_count.setText(tr("rec_count", self._lang, count=0))
            self.adjustSize()
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                geo = primary.availableGeometry()
                self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 18)
            self.show()
            self.raise_()
            self._refresh_phys_rect()
            self._timer.start()

        def set_count(self, count: int) -> None:
            self._lbl_count.setText(tr("rec_count", self._lang, count=count))
            self.adjustSize()
            self._refresh_phys_rect()

        def stop_timer(self) -> None:
            self._timer.stop()
            self._phys_rect = None
            self.hide()

        def contains_physical_point(self, px: int, py: int) -> bool:
            rect = self._phys_rect
            if rect is None:
                return False
            return rect[0] <= px <= rect[2] and rect[1] <= py <= rect[3]

        def _tick(self) -> None:
            elapsed = max(0, int(time.monotonic() - self._started_at))
            mm, ss = divmod(elapsed, 60)
            self._lbl_timer.setText(f"{mm:02d}:{ss:02d}")
            self._pulse = not self._pulse
            color = "#EF4444" if self._pulse else "#7F1D1D"
            self._dot.setStyleSheet(f"color: {color}; font-size: 15px; border: none; background: transparent;")

    class MacroRunHud(QWidget):
        """Subtle non-blocking floating HUD shown on laptop while executing a macro."""

        def __init__(self, parent: Optional[QWidget] = None) -> None:
            super().__init__(parent)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.WindowTransparentForInput
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            frame = QFrame(self)
            frame.setStyleSheet(
                """
                QFrame {
                    background-color: rgba(15, 23, 42, 224);
                    border: 1.5px solid #06B6D4;
                    border-radius: 12px;
                }
                QLabel { color: #F8FAFC; border: none; background: transparent; font-size: 12.5px; font-weight: 600; }
                """
            )
            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.addWidget(frame)

            layout = QHBoxLayout(frame)
            layout.setContentsMargins(14, 8, 14, 8)
            layout.setSpacing(10)

            self._lbl_text = QLabel("")
            self._lbl_hint = QLabel("")
            self._lbl_hint.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 500;")
            layout.addWidget(self._lbl_text)
            layout.addWidget(self._lbl_hint)

        def show_status(self, message: str, hint: str) -> None:
            self._lbl_text.setText(message)
            self._lbl_hint.setText(hint)
            self.adjustSize()
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                geo = primary.availableGeometry()
                self.move(geo.x() + geo.width() - self.width() - 22, geo.y() + geo.height() - self.height() - 22)
            if not self.isVisible():
                self.show()

    return ManualPointPickerOverlay, LiveRecordingToolbar, MacroRunHud
