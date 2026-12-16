"""Offline Bluetooth Classic QR pairing payload encoder/parser and styled Qt renderer.

Encodes strictly Bluetooth Classic pairing metadata (radio MAC, PIN, PC display name) —
never opens sockets and never includes IP addresses or TCP/UDP endpoints.

URI contract (shared with Android `QrPairingParser.kt`):
    zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=4829&name=DESKTOP-XYZ
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit

QR_SCHEME = "zoltool"
QR_HOST = "pair"
QR_VERSION = 1
MAX_PAYLOAD_CHARS = 512
MAX_NAME_CHARS = 40

_PIN_RE = re.compile(r"^\d{4,6}$")
_HEX_12_RE = re.compile(r"^[0-9A-Fa-f]{12}$")


@dataclass(frozen=True)
class QrPairingInfo:
    mac: str
    pin: str
    name: str = ""
    version: int = QR_VERSION


def normalize_mac(raw: Optional[str]) -> Optional[str]:
    """Normalize a 6-byte Bluetooth MAC address to uppercase colon-separated form."""
    if not raw:
        return None
    text = str(raw).strip()
    if len(text) > 24:
        return None
    hex_only = re.sub(r"[:\-\s]", "", text)
    if not _HEX_12_RE.fullmatch(hex_only):
        return None
    upper = hex_only.upper()
    if upper == "000000000000":
        return None
    return ":".join(upper[i : i + 2] for i in range(0, 12, 2))


def sanitize_device_name(raw: Optional[str], max_chars: int = MAX_NAME_CHARS) -> str:
    """Strip control characters and bound PC display name so the QR stays compact."""
    if not raw:
        return ""
    cleaned = "".join(ch if (ord(ch) >= 32 and ch != "\x7f") else " " for ch in str(raw))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].strip()
    return cleaned


def is_valid_pin(pin: Optional[str]) -> bool:
    return bool(_PIN_RE.fullmatch(str(pin or "").strip()))


def format_pin_spaced(pin: Optional[str]) -> str:
    """Format PIN digits with clean visual spacing (e.g. '4829' -> '4  8  2  9')."""
    digits = str(pin or "").strip()
    return "  ".join(digits) if digits else ""


def build_pairing_payload(mac: str, pin: str, name: str = "") -> str:
    """Build the canonical offline Bluetooth QR pairing URI."""
    norm_mac = normalize_mac(mac)
    if not norm_mac:
        raise ValueError(f"Invalid Bluetooth MAC address: {mac!r}")
    clean_pin = str(pin or "").strip()
    if not _PIN_RE.fullmatch(clean_pin):
        raise ValueError("PIN must be 4 to 6 numeric digits.")
    clean_name = sanitize_device_name(name)
    params = [
        ("v", str(QR_VERSION)),
        ("mac", norm_mac),
        ("pin", clean_pin),
    ]
    if clean_name:
        params.append(("name", clean_name))
    query = urlencode(params, safe=":")
    return f"{QR_SCHEME}://{QR_HOST}?{query}"


def parse_pairing_payload(raw: Optional[str]) -> Optional[QrPairingInfo]:
    """Parse and strictly validate a scanned ZolTool QR pairing URI."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text or len(text) > MAX_PAYLOAD_CHARS:
        return None
    parts = urlsplit(text)
    if parts.scheme.lower() != QR_SCHEME or parts.netloc.lower() != QR_HOST:
        return None
    query_map = {k.lower(): v for k, v in parse_qsl(parts.query, keep_blank_values=False)}
    ver_str = query_map.get("v", "1").strip()
    try:
        version = int(ver_str)
    except ValueError:
        return None
    if not (1 <= version <= 99):
        return None
    norm_mac = normalize_mac(query_map.get("mac"))
    if not norm_mac:
        return None
    pin = query_map.get("pin", "").strip()
    if not _PIN_RE.fullmatch(pin):
        return None
    name = sanitize_device_name(query_map.get("name", ""), max_chars=48)
    return QrPairingInfo(mac=norm_mac, pin=pin, name=name, version=version)


def generate_qr_matrix(payload: str, error: str = "h") -> List[List[bool]]:
    """Generate a square boolean QR module matrix using pure-Python `segno` (no quiet zone)."""
    if not payload:
        raise ValueError("QR payload must not be empty.")
    err = str(error or "h").strip().lower()
    if err not in ("l", "m", "q", "h"):
        err = "h"
    try:
        import segno  # type: ignore

        qr = segno.make(payload, error=err, micro=False)
        return [[bool(cell) for cell in row] for row in qr.matrix]
    except ImportError as exc:
        raise RuntimeError("QR encoder library 'segno' is not installed.") from exc


def _in_finder_pattern(row: int, col: int, count: int) -> bool:
    if row < 7 and col < 7:
        return True
    if row < 7 and col >= count - 7:
        return True
    if row >= count - 7 and col < 7:
        return True
    return False


def build_qt_qr_pixmap(
    matrix: Sequence[Sequence[bool]],
    size_px: int = 240,
    quiet_modules: int = 3,
    show_badge: bool = True,
    corner_radius: float = 16.0,
) -> Any:
    """Render a crisp, HiDPI, high-contrast modern QR code `QPixmap` with PySide6.

    Always uses a pure white card background with deep dark modules so Android scanners
    decode reliably in both Dark and Light app themes and in dim lighting.
    """
    from PySide6.QtCore import QPointF, QRectF, Qt  # type: ignore
    from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap  # type: ignore

    count = len(matrix)
    if count <= 0:
        return QPixmap()

    dpr = 2.0
    logical = max(64, int(size_px))
    px = int(round(logical * dpr))
    pixmap = QPixmap(px, px)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    try:
        # Pure-white rounded quiet-zone card.
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(0.5, 0.5, logical - 1.0, logical - 1.0), corner_radius, corner_radius)
        painter.fillPath(bg_path, QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#E2E8F0"), 1.0))
        painter.drawPath(bg_path)

        total_mods = count + (quiet_modules * 2)
        mod = logical / float(total_mods)
        origin = quiet_modules * mod

        # Draw data modules as crisp slightly-rounded squares (high edge contrast for ZXing/ML Kit).
        dark_color = QColor("#0F172A")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(dark_color))
        inset = mod * 0.055
        dot_size = mod - (inset * 2.0)
        dot_radius = min(dot_size * 0.28, mod * 0.30)

        for r, row in enumerate(matrix):
            for c, is_dark in enumerate(row):
                if not is_dark or _in_finder_pattern(r, c, count):
                    continue
                x = origin + c * mod + inset
                y = origin + r * mod + inset
                painter.drawRoundedRect(QRectF(x, y, dot_size, dot_size), dot_radius, dot_radius)

        # Draw styled 7x7 finder eyes with deep rich indigo core (>9:1 contrast on white).
        eye_grad = QLinearGradient(0.0, 0.0, logical, logical)
        eye_grad.setColorAt(0.0, QColor("#1E1B4B"))
        eye_grad.setColorAt(1.0, QColor("#3730A3"))
        for fr, fc in ((0, 0), (0, count - 7), (count - 7, 0)):
            fx = origin + fc * mod
            fy = origin + fr * mod
            outer_rect = QRectF(fx, fy, 7.0 * mod, 7.0 * mod)
            mid_rect = QRectF(fx + mod, fy + mod, 5.0 * mod, 5.0 * mod)
            inner_rect = QRectF(fx + 2.0 * mod, fy + 2.0 * mod, 3.0 * mod, 3.0 * mod)
            painter.setBrush(QBrush(dark_color))
            painter.drawRoundedRect(outer_rect, mod * 1.45, mod * 1.45)
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.drawRoundedRect(mid_rect, mod * 1.0, mod * 1.0)
            painter.setBrush(QBrush(eye_grad))
            painter.drawRoundedRect(inner_rect, mod * 0.72, mod * 0.72)

        # Optional subtle centered Bluetooth badge (safe under error='H' 30% redundancy).
        if show_badge and logical >= 160:
            badge_d = logical * 0.165
            cx = logical * 0.5
            cy = logical * 0.5
            pad = max(3.5, badge_d * 0.14)
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(
                QRectF(cx - badge_d * 0.5 - pad, cy - badge_d * 0.5 - pad, badge_d + pad * 2.0, badge_d + pad * 2.0),
                (badge_d + pad * 2.0) * 0.30,
                (badge_d + pad * 2.0) * 0.30,
            )
            badge_grad = QLinearGradient(cx - badge_d * 0.5, cy - badge_d * 0.5, cx + badge_d * 0.5, cy + badge_d * 0.5)
            badge_grad.setColorAt(0.0, QColor("#4F46E5"))
            badge_grad.setColorAt(1.0, QColor("#06B6D4"))
            painter.setBrush(QBrush(badge_grad))
            painter.drawRoundedRect(
                QRectF(cx - badge_d * 0.5, cy - badge_d * 0.5, badge_d, badge_d),
                badge_d * 0.28,
                badge_d * 0.28,
            )

            # Crisp white Bluetooth rune inside the centered badge.
            s = badge_d * 0.27
            rune = QPainterPath()
            rune.moveTo(QPointF(cx - s * 0.58, cy - s * 0.52))
            rune.lineTo(QPointF(cx + s * 0.62, cy + s * 0.52))
            rune.lineTo(QPointF(cx, cy + s))
            rune.lineTo(QPointF(cx, cy - s))
            rune.lineTo(QPointF(cx + s * 0.62, cy - s * 0.52))
            rune.lineTo(QPointF(cx - s * 0.58, cy + s * 0.52))
            pen = QPen(QColor("#FFFFFF"), max(1.8, badge_d * 0.08))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(rune)
    finally:
        painter.end()
    return pixmap
