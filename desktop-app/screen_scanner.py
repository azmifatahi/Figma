"""Offline multi-tier Windows screen scanner for detecting visible phone numbers.

Combines three complementary offline mechanisms (zero TCP/UDP sockets, zero network I/O):
1. Fast Win32 window/control text inspection (``SendMessageTimeoutW`` + ``WM_GETTEXT``).
2. Windows UI Automation (``UIAutomationCore.dll`` via ``comtypes`` on a dedicated MTA
   worker thread using batched ``FindAllBuildCache``, ``GetFocusedElementBuildCache``,
   and ``ElementFromPointBuildCache``) — reads exact lossless text from Chrome, Edge,
   Brave, Firefox, WhatsApp Desktop, Telegram, Electron, search bars, address bars,
   tables, inputs, Notepad, Office, and native apps, even at tiny font sizes, in dark
   mode, or when no Windows OCR language pack is installed.
3. Windows 10/11 built-in WinRT OCR (``Windows.Media.Ocr.OcrEngine``) with:
   - Single-shot DWM-composited GDI capture (with ``PrintWindow`` fallback).
   - Overlapping 2.25×–2.5× upscaled tiling so small 10–14 px UI fonts on 1366×768,
     1920×1080, 2560×1440, and 4K screens enter OCR's optimal 22–40 px glyph range.
   - Automatic dark-mode inversion pass (via fast C-speed ``bytes.translate`` /
     ``NOTSRCCOPY``) when normal light-mode scanning finds no candidate.
   - Focused 3× top-bar and cursor-band rescue pass for ultra-small search-bar text.
   - Multi-monitor fallback.
   - Conservative OCR-only glyph confusion repair (``O→0``, ``I/l/|→1``, ``S→5``).

Always excludes windows owned by the current process (ZolTool Desktop itself) using DWM
cloaking and extended frame bounds so prior log entries are never recaptured.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import ctypes
from dataclasses import dataclass, field
import math
import os
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# Normalize Arabic-Indic, Extended Arabic-Indic (Persian), fullwidth symbols, Unicode
# dashes (including U+2011 non-breaking hyphen used by Chrome/libphonenumber), and
# Unicode horizontal spaces (including U+202F narrow NBSP and U+2009 thin space).
_UNICODE_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_UNICODE_SPACES = (
    "\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"
)
_DIGIT_AND_PUNCT_TRANS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹＋،" + _UNICODE_DASHES + _UNICODE_SPACES,
    "01234567890123456789+," + ("-" * len(_UNICODE_DASHES)) + (" " * len(_UNICODE_SPACES)),
)

# Invisible zero-width, soft-hyphen, BOM, and BiDi formatting characters commonly
# injected by WhatsApp Web, Chrome, Google Search, and ICU formatters.
_INVISIBLE_CONTROL_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")

# Allow compact horizontal separators between phone groups (never newlines or colons).
_SEP = r"[ \t.\-()/]{0,4}"
_CC_SEP = r"[ \t.\-()/]{0,6}"

# Sudan (+249) patterns:
# - Exact 9-digit subscriber starting with 9 (Zain/MTN) or 1 (Sudani/landline),
#   total 12 digits (249 + 9 digits), allowing an optional single leading 0 after 249.
# - Supports optional "+" (including "+ 249", "(+249)", and URL-decoded "%2B249"),
#   "00249", bare "249", and RTL trailing "+" (e.g. "249 91 301 4126+").
# - Permits label colons such as "tel:+249913014126", "Phone:+249...", "الهاتف:249..."
#   while rejecting digit-colon timestamps such as "02:49:10" in boundary validation.
_SUDAN_PHONE_RE = re.compile(
    rf"(?<!\d)"
    rf"(?P<lead_prefix>(?:\+[ \t]*\(?|\([ \t]*\+[ \t]*|00[ \t]*|\([ \t]*)?)"
    rf"249"
    rf"{_CC_SEP}(?P<opt_zero>0{_SEP})?"
    rf"(?P<first>[91])"
    rf"(?P<rest>(?:{_SEP}\d){{8}})"
    rf"(?P<trail_plus>[ \t]*\+(?![ \t]*\d))?"
    rf"(?!\d)(?!:)"
)

# Conservative OCR-only pattern allowing at most 2 lookalike glyph substitutions
# (O/o->0, I/l/|->1, S/s->5) inside an already clearly framed 249 phone number.
_OCR_G = r"[0-9OoIl|Ss]"
_OCR_SUDAN_FUZZY_RE = re.compile(
    rf"(?<!\d)"
    rf"(?P<lead_prefix>(?:[\+t†‡][ \t]*\(?|\([ \t]*[\+t†‡][ \t]*|00[ \t]*|\([ \t]*)?)"
    rf"24[9g]"
    rf"{_CC_SEP}(?P<opt_zero>[0Oo]{_SEP})?"
    rf"(?P<first>[91Il|])"
    rf"(?P<rest>(?:{_SEP}{_OCR_G}){{8}})"
    rf"(?P<trail_plus>[ \t]*\+(?![ \t]*\d))?"
    rf"(?![0-9A-Za-z:])"
)
_OCR_REPAIR_MAP = str.maketrans("OoIl|Ssgt†‡", "00111559+++")

# Precomputed C-speed 256-byte inversion lookup table for dark-mode BGRA8 images
# (alpha channel is ignored by BitmapAlphaMode.IGNORE).
_INVERT_BYTES_TABLE = bytes(255 - i for i in range(256))

_OCR_EXECUTOR_LOCK = threading.Lock()
_OCR_EXECUTOR: Optional[ThreadPoolExecutor] = None
_UIA_EXECUTOR_LOCK = threading.Lock()
_UIA_EXECUTOR: Optional[ThreadPoolExecutor] = None
_WORKER_TLS = threading.local()
_REPORT_LOCK = threading.Lock()

_OCR_COLD_TIMEOUT_S = 6.0
_OCR_OP_TIMEOUT_S = 3.2
_UIA_TIMEOUT_S = 1.6
_SCAN_TOTAL_BUDGET_S = 6.0
_OCR_EMPTY_RETRY_S = 15.0

# Win32 constants
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_SRCCOPY = 0x00CC0020
_NOTSRCCOPY = 0x00330008
_HALFTONE = 4
_BI_RGB = 0
_DIB_RGB_COLORS = 0
_WM_GETTEXT = 0x000D
_WM_GETTEXTLENGTH = 0x000E
_SMTO_ABORTIFHUNG = 0x0002
_MONITOR_DEFAULTTONEAREST = 2
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_LAYERED = 0x00080000
_WS_EX_TOOLWINDOW = 0x00000080
_LWA_ALPHA = 0x00000002
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_PW_RENDERFULLCONTENT = 0x00000002
_MAX_WIN32_CONTROLS = 550
_MAX_UIA_ELEMENTS = 2500

# UI Automation Property IDs
_UIA_BOUNDING_RECT_PROP = 30001
_UIA_PROCESS_ID_PROP = 30002
_UIA_CONTROL_TYPE_PROP = 30003
_UIA_NAME_PROP = 30005
_UIA_HELP_TEXT_PROP = 30013
_UIA_IS_OFFSCREEN_PROP = 30022
_UIA_VALUE_VALUE_PROP = 30045
_UIA_LEGACY_NAME_PROP = 30092
_UIA_LEGACY_VALUE_PROP = 30093


@dataclass(frozen=True)
class ScreenPhoneCandidate:
    """A normalized phone number detected on screen."""

    phone: str  # Subscriber digits without country code or '+' (e.g. "913014126")
    raw: str  # Original matched display snippet (e.g. "+249 91 301 4126")
    priority: int  # Lower is higher confidence (1 = +249 9xxxxxxxx)
    source: str  # "win32" | "uia" | "ocr" | "text"
    bbox: Optional[Tuple[int, int, int, int]] = None  # Physical (x, y, w, h)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "phone": self.phone,
            "raw": self.raw,
            "source": self.source,
        }
        if self.bbox is not None:
            payload["bbox"] = [int(v) for v in self.bbox]
        return payload


@dataclass
class ScreenScanReport:
    """Detailed outcome and diagnostics of the most recent screen scan."""

    candidates: List[ScreenPhoneCandidate] = field(default_factory=list)
    win32_hits: int = 0
    uia_nodes: int = 0
    uia_hits: int = 0
    uia_error: str = ""
    ocr_languages: List[str] = field(default_factory=list)
    ocr_tiles: int = 0
    ocr_inverted: bool = False
    ocr_lines: int = 0
    ocr_hits: int = 0
    ocr_error: str = ""
    capture_ok: bool = False
    used_print_window: bool = False
    target_title: str = ""
    elapsed_ms: int = 0

    def summary(self) -> str:
        langs = ",".join(self.ocr_languages) if self.ocr_languages else "none"
        parts = [
            f"found={len(self.candidates)}",
            f"win32={self.win32_hits}",
            f"uia={self.uia_hits}/{self.uia_nodes}",
            f"ocr={self.ocr_hits}(lines={self.ocr_lines},tiles={self.ocr_tiles},inv={int(self.ocr_inverted)},langs={langs})",
            f"cap={int(self.capture_ok)}",
            f"{self.elapsed_ms}ms",
        ]
        if self.uia_error:
            parts.append(f"uia_err={self.uia_error}")
        if self.ocr_error:
            parts.append(f"ocr_err={self.ocr_error}")
        return " ".join(parts)


_LAST_REPORT = ScreenScanReport()


def _set_last_report(report: ScreenScanReport) -> None:
    global _LAST_REPORT
    with _REPORT_LOCK:
        _LAST_REPORT = report


def get_last_scan_report() -> ScreenScanReport:
    """Return diagnostics for the most recent screen scan (thread-safe)."""
    with _REPORT_LOCK:
        return _LAST_REPORT


def invert_bgra_bytes(bgra: bytes) -> bytes:
    """Invert BGRA8 bytes in C speed so dark-mode text becomes dark-on-light for OCR."""
    if not bgra:
        return b""
    return bytes(bgra).translate(_INVERT_BYTES_TABLE)


def _clean_scan_text(text: str | None) -> Tuple[str, List[int]]:
    """Normalize digits/punctuation, decode %2B/%20 URL tokens, and strip invisible marks."""
    raw = str(text or "")
    chars: List[str] = []
    idx_map: List[int] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "%" and i + 2 < n:
            code = raw[i + 1 : i + 3]
            if code in ("2B", "2b"):
                chars.append("+")
                idx_map.append(i)
                i += 3
                continue
            if code == "20":
                chars.append(" ")
                idx_map.append(i)
                i += 3
                continue
        if _INVISIBLE_CONTROL_RE.match(ch):
            i += 1
            continue
        chars.append(ch.translate(_DIGIT_AND_PUNCT_TRANS))
        idx_map.append(i)
        i += 1
    return "".join(chars), idx_map


def _build_generic_country_re(cc: str) -> re.Pattern[str]:
    escaped = re.escape(cc)
    return re.compile(
        rf"(?<!\d)"
        rf"(?P<lead_prefix>(?:\+[ \t]*\(?|\([ \t]*\+[ \t]*|00[ \t]*|\([ \t]*)?)"
        rf"{escaped}"
        rf"{_CC_SEP}(?P<opt_zero>0{_SEP})?"
        rf"(?P<sub>(?:[1-9])(?:{_SEP}\d){{7,9}})"
        rf"(?P<trail_plus>[ \t]*\+(?![ \t]*\d))?"
        rf"(?!\d)(?!:)"
    )


def _is_blocked_boundary(clean: str, start: int, end: int, *, has_plus: bool) -> bool:
    """Reject matches glued to digits, decimal numbers, or digit-colon timestamps."""
    if start > 0 and clean[start - 1].isdigit():
        return True
    if end < len(clean) and (clean[end].isdigit() or clean[end] == ":"):
        return True
    # Allow label colons like "tel:+249...", "Phone:249...", "الهاتف:+249...",
    # but reject timestamps like "02:49:10" or "12:249...".
    if start > 0 and clean[start - 1] == ":":
        if not has_plus and start >= 2 and clean[start - 2].isdigit():
            return True
    # Reject bare numbers directly after a decimal point (e.g. "1.249913014126").
    if start > 0 and clean[start - 1] == ".":
        if start >= 2 and clean[start - 2].isdigit():
            return True
    return False


def _extract_spans(
    text: str | None,
    country_code: str = "249",
    *,
    source: str = "text",
    bbox: Optional[Tuple[int, int, int, int]] = None,
) -> List[Tuple[ScreenPhoneCandidate, int, int]]:
    """Return list of ``(candidate, orig_start, orig_end)`` for matching numbers in ``text``."""
    cc = re.sub(r"\D", "", str(country_code or "249")) or "249"
    clean, idx_map = _clean_scan_text(text)
    if not clean or len(clean) < len(cc) + 8:
        return []

    results: List[Tuple[ScreenPhoneCandidate, int, int]] = []
    matched_ranges: List[Tuple[int, int]] = []

    def _overlaps_existing(s: int, e: int) -> bool:
        return any(not (e <= ms or s >= me) for ms, me in matched_ranges)

    if cc == "249":
        for m in _SUDAN_PHONE_RE.finditer(clean):
            start, end = m.span()
            lead = m.group("lead_prefix") or ""
            trail = m.group("trail_plus") or ""
            has_plus = ("+" in lead) or ("+" in trail)
            has_plus_or_00 = has_plus or ("00" in lead)

            raw_end = end
            eff_start = start
            if not has_plus and eff_start > 0 and clean[eff_start - 1] == "+":
                has_plus = True
                has_plus_or_00 = True
                eff_start -= 1

            # Reject "249:913014126" or "02:49:10" or embedded digit runs.
            if _is_blocked_boundary(clean, eff_start, raw_end, has_plus=has_plus):
                continue

            # Avoid slicing a 13–14 digit single-space-grouped overflow like "+249 91 301 4126 7"
            # while allowing tab / multi-space table-column gaps ("+249 91 301 4126   5") and
            # trailing durations/timestamps ("+249 91 301 4126 02:15").
            tail_after = clean[raw_end:]
            if re.match(r"^ \d{1,2}(?!\s*:)(?![0-9])", tail_after):
                continue

            first = m.group("first")
            rest_digits = re.sub(r"\D", "", m.group("rest"))
            subscriber = f"{first}{rest_digits}"
            if len(subscriber) != 9:
                continue

            if first == "9":
                priority = 1 if has_plus_or_00 else 2
            else:
                priority = 3 if has_plus_or_00 else 4

            snippet = clean[eff_start:raw_end].strip()
            if snippet.endswith("+") and not snippet.startswith("+"):
                snippet = "+" + snippet[:-1].strip()
            orig_start = idx_map[eff_start] if (idx_map and eff_start < len(idx_map)) else eff_start
            orig_end = (idx_map[raw_end - 1] + 1) if (idx_map and 0 < raw_end <= len(idx_map)) else raw_end
            matched_ranges.append((eff_start, raw_end))
            results.append(
                (
                    ScreenPhoneCandidate(
                        phone=subscriber,
                        raw=snippet,
                        priority=priority,
                        source=source,
                        bbox=bbox,
                    ),
                    orig_start,
                    orig_end,
                )
            )

        # Conservative OCR-only glyph confusion rescue (never alters exact Win32/UIA text).
        if source == "ocr":
            for m in _OCR_SUDAN_FUZZY_RE.finditer(clean):
                start, end = m.span()
                if _overlaps_existing(start, end):
                    continue
                lead = m.group("lead_prefix") or ""
                trail = m.group("trail_plus") or ""
                # Only treat 't' as '+' if not preceded by an ASCII letter (avoid "at249...").
                if "t" in lead and start > 0 and clean[start - 1].isalpha():
                    continue
                has_plus = any(ch in lead for ch in "+†‡") or ("+" in trail)
                has_plus_or_00 = has_plus or ("00" in lead) or ("t" in lead)
                if _is_blocked_boundary(clean, start, end, has_plus=has_plus):
                    continue

                raw_sub_chars = re.sub(r"[ \t.\-()/]", "", m.group("first") + m.group("rest"))
                if len(raw_sub_chars) != 9:
                    continue
                repairs = sum(1 for ch in raw_sub_chars if not ch.isdigit())
                if "g" in clean[start : m.start("first")]:
                    repairs += 1
                if repairs == 0 or repairs > 2:
                    continue
                subscriber = raw_sub_chars.translate(_OCR_REPAIR_MAP)
                if len(subscriber) != 9 or not subscriber.isdigit() or subscriber[0] not in ("9", "1"):
                    continue
                base_prio = (1 if has_plus_or_00 else 2) if subscriber[0] == "9" else (3 if has_plus_or_00 else 4)
                snippet = f"+249{subscriber}" if has_plus_or_00 else f"249{subscriber}"
                orig_start = idx_map[start] if (idx_map and start < len(idx_map)) else start
                orig_end = (idx_map[end - 1] + 1) if (idx_map and 0 < end <= len(idx_map)) else end
                matched_ranges.append((start, end))
                results.append(
                    (
                        ScreenPhoneCandidate(
                            phone=subscriber,
                            raw=snippet,
                            priority=base_prio + 10,
                            source="ocr",
                            bbox=bbox,
                        ),
                        orig_start,
                        orig_end,
                    )
                )
    else:
        pattern = _build_generic_country_re(cc)
        for m in pattern.finditer(clean):
            start, end = m.span()
            lead = m.group("lead_prefix") or ""
            trail = m.group("trail_plus") or ""
            has_plus = ("+" in lead) or ("+" in trail)
            has_plus_or_00 = has_plus or ("00" in lead)
            if _is_blocked_boundary(clean, start, end, has_plus=has_plus):
                continue
            sub = re.sub(r"\D", "", m.group("sub"))
            if not (8 <= len(sub) <= 10):
                continue
            priority = 1 if has_plus_or_00 else 2
            snippet = clean[start:end].strip()
            if snippet.endswith("+") and not snippet.startswith("+"):
                snippet = "+" + snippet[:-1].strip()
            orig_start = idx_map[start] if (idx_map and start < len(idx_map)) else start
            orig_end = (idx_map[end - 1] + 1) if (idx_map and 0 < end <= len(idx_map)) else end
            results.append(
                (
                    ScreenPhoneCandidate(
                        phone=sub,
                        raw=snippet,
                        priority=priority,
                        source=source,
                        bbox=bbox,
                    ),
                    orig_start,
                    orig_end,
                )
            )
    return results


def extract_screen_phone_candidates(
    text: str | None,
    country_code: str = "249",
    *,
    source: str = "text",
    bbox: Optional[Tuple[int, int, int, int]] = None,
) -> List[ScreenPhoneCandidate]:
    """Extract all valid phone numbers matching ``country_code`` from visible screen text."""
    return [item[0] for item in _extract_spans(text, country_code=country_code, source=source, bbox=bbox)]


def extract_candidates_from_ocr_words(
    words: Sequence[Tuple[str, Tuple[float, float, float, float]]],
    country_code: str = "249",
    *,
    origin_x: int = 0,
    origin_y: int = 0,
    scale: float = 1.0,
) -> List[ScreenPhoneCandidate]:
    """Extract phone candidates from one OCR line's ``[(text, (x, y, w, h)), ...]`` words.

    Sorts words visually left-to-right (to handle Arabic RTL OCR word order), preserves
    wide horizontal table-column gaps, and computes the tight union bounding box in
    physical screen coordinates for each match.
    """
    if not words:
        return []
    safe_scale = scale if scale > 0 else 1.0
    ordered = sorted(words, key=lambda item: (float(item[1][0]), float(item[1][1])))

    parts: List[str] = []
    word_ranges: List[Tuple[int, int, Tuple[float, float, float, float]]] = []
    cursor = 0
    prev_rect: Optional[Tuple[float, float, float, float]] = None
    for idx, (w_text, w_rect) in enumerate(ordered):
        if idx > 0 and prev_rect is not None:
            gap = float(w_rect[0]) - (float(prev_rect[0]) + float(prev_rect[2]))
            ref_h = max(8.0, (float(prev_rect[3]) + float(w_rect[3])) * 0.5)
            sep = "   " if gap > max(12.0, ref_h * 1.35) else " "
            parts.append(sep)
            cursor += len(sep)
        token = str(w_text or "")
        start = cursor
        parts.append(token)
        cursor += len(token)
        word_ranges.append((start, cursor, w_rect))
        prev_rect = w_rect

    joined = "".join(parts)
    matched = _extract_spans(joined, country_code=country_code, source="ocr")
    out: List[ScreenPhoneCandidate] = []
    for cand, m_start, m_end in matched:
        xs1: List[float] = []
        ys1: List[float] = []
        xs2: List[float] = []
        ys2: List[float] = []
        for ws, we, (wx, wy, ww, wh) in word_ranges:
            if we <= m_start or ws >= m_end:
                continue
            if ww <= 0 or wh <= 0:
                continue
            xs1.append(wx)
            ys1.append(wy)
            xs2.append(wx + ww)
            ys2.append(wy + wh)
        bbox: Optional[Tuple[int, int, int, int]] = None
        if xs1:
            px = origin_x + int(round(min(xs1) / safe_scale))
            py = origin_y + int(round(min(ys1) / safe_scale))
            pw = max(12, int(round((max(xs2) - min(xs1)) / safe_scale)))
            ph = max(12, int(round((max(ys2) - min(ys1)) / safe_scale)))
            bbox = (px, py, pw, ph)
        out.append(
            ScreenPhoneCandidate(
                phone=cand.phone,
                raw=cand.raw,
                priority=cand.priority,
                source="ocr",
                bbox=bbox,
            )
        )
    return out


def _axis_slices(length: int, max_span: int, overlap: int) -> List[Tuple[int, int]]:
    if length <= max_span:
        return [(0, length)]
    step = max(64, max_span - max(0, min(overlap, max_span // 2)))
    count = int(math.ceil((length - max_span) / float(step))) + 1
    if count <= 1:
        return [(0, length)]
    stride = (length - max_span) / float(count - 1)
    slices: List[Tuple[int, int]] = []
    for i in range(count):
        start = int(round(i * stride))
        if i == count - 1:
            start = length - max_span
        slices.append((start, max_span))
    return slices


def compute_ocr_tiles(
    width: int,
    height: int,
    *,
    max_dim: int = 2600,
    target_scale: float = 2.25,
    overlap_px: int = 180,
    max_tiles: int = 6,
) -> List[Tuple[int, int, int, int, float]]:
    """Split a ``width x height`` capture into overlapping upscaled tiles fitting ``max_dim``.

    Returns ``[(x, y, w, h, scale), ...]`` in source-region coordinates.
    """
    if width < 8 or height < 8:
        return []
    safe_max = max(512, int(max_dim) - 32)
    longest = max(width, height)
    if longest * target_scale <= safe_max:
        return [(0, 0, int(width), int(height), float(target_scale))]

    for scale in (target_scale, 2.0, 1.75, 1.5, 1.25, 1.0):
        max_span = max(256, int(math.floor(safe_max / scale)))
        xs = _axis_slices(int(width), max_span, overlap_px)
        ys = _axis_slices(int(height), max_span, overlap_px)
        if len(xs) * len(ys) <= max(1, int(max_tiles)) or scale <= 1.0:
            tiles: List[Tuple[int, int, int, int, float]] = []
            for ty, th in ys:
                for tx, tw in xs:
                    tiles.append((tx, ty, tw, th, float(scale)))
            return tiles
    fit_scale = min(1.0, safe_max / float(longest))
    return [(0, 0, int(width), int(height), float(fit_scale))]


def _bbox_area(bbox: Optional[Tuple[int, int, int, int]]) -> int:
    if bbox is None:
        return 10**12
    return max(1, int(bbox[2])) * max(1, int(bbox[3]))


def _point_to_bbox_dist_sq(px: int, py: int, bbox: Optional[Tuple[int, int, int, int]]) -> int:
    if bbox is None:
        return 10**12
    x, y, w, h = bbox
    dx = 0 if x <= px <= x + w else min(abs(px - x), abs(px - (x + w)))
    dy = 0 if y <= py <= y + h else min(abs(py - y), abs(py - (y + h)))
    return dx * dx + dy * dy


def _prefer_bbox(
    a: ScreenPhoneCandidate,
    b: ScreenPhoneCandidate,
) -> Optional[Tuple[int, int, int, int]]:
    if a.bbox is None:
        return b.bbox
    if b.bbox is None:
        return a.bbox
    if a.source == "ocr" and b.source != "ocr":
        return a.bbox
    if b.source == "ocr" and a.source != "ocr":
        return b.bbox
    return a.bbox if _bbox_area(a.bbox) <= _bbox_area(b.bbox) else b.bbox


def _source_exact_rank(source: str) -> int:
    return {"uia": 0, "win32": 1, "text": 2, "ocr": 3}.get(source, 4)


def rank_and_dedupe_candidates(
    candidates: Iterable[ScreenPhoneCandidate],
    *,
    cursor_pos: Optional[Tuple[int, int]] = None,
    country_code: str = "249",
    max_results: int = 4,
    primary_rect: Optional[Tuple[int, int, int, int]] = None,
) -> List[ScreenPhoneCandidate]:
    """Deduplicate by normalized phone and rank cleanly (9x Sudan mobiles first, 1x right behind)."""
    _ = country_code
    merged: Dict[str, Tuple[ScreenPhoneCandidate, int]] = {}
    for order, cand in enumerate(candidates):
        if not cand.phone:
            continue
        existing_entry = merged.get(cand.phone)
        if existing_entry is None:
            merged[cand.phone] = (cand, order)
        else:
            prev, first_order = existing_entry
            best_priority = min(prev.priority, cand.priority)
            best_raw = prev.raw
            if cand.priority < prev.priority or (
                cand.priority == prev.priority
                and _source_exact_rank(cand.source) < _source_exact_rank(prev.source)
            ):
                best_raw = cand.raw
            best_source = (
                cand.source if _source_exact_rank(cand.source) < _source_exact_rank(prev.source) else prev.source
            )
            best_bbox = _prefer_bbox(prev, cand)
            merged[cand.phone] = (
                ScreenPhoneCandidate(
                    phone=cand.phone,
                    raw=best_raw,
                    priority=best_priority,
                    source=best_source,
                    bbox=best_bbox,
                ),
                first_order,
            )

    items = list(merged.values())
    cx, cy = cursor_pos if cursor_pos is not None else (None, None)
    near_threshold_sq = 110 * 110

    def _caller_zone_rank(bbox: Optional[Tuple[int, int, int, int]]) -> int:
        # Subtle tie-breaker matching Genesys Cloud caller-ID regions (top-center & mid-left).
        if bbox is None or primary_rect is None:
            return 1
        pw = max(1, primary_rect[2] - primary_rect[0])
        ph = max(1, primary_rect[3] - primary_rect[1])
        rx = ((bbox[0] + bbox[2] * 0.5) - primary_rect[0]) / pw
        ry = ((bbox[1] + bbox[3] * 0.5) - primary_rect[1]) / ph
        if 0.0 <= rx <= 1.0 and 0.0 <= ry <= 1.0:
            if ry <= 0.36 and 0.18 <= rx <= 0.82:
                return 0  # Top-center banner
            if 0.15 <= ry <= 0.70 and rx <= 0.52:
                return 0  # Mid-left active call panel
        return 1

    def _sort_key(entry: Tuple[ScreenPhoneCandidate, int]) -> Tuple[int, int, int, int, int, int, int, int]:
        c, order = entry
        near_bucket = 1
        dist_sq = 10**12
        if cx is not None and cy is not None and c.bbox is not None:
            dist_sq = _point_to_bbox_dist_sq(cx, cy, c.bbox)
            if dist_sq <= near_threshold_sq:
                near_bucket = 0
        # Exact sources (UIA/Win32/OCR exact) always precede fuzzy OCR repairs.
        y_band = (c.bbox[1] // 24) if c.bbox is not None else 10**6
        x_pos = c.bbox[0] if c.bbox is not None else 10**6
        return (
            c.priority,
            near_bucket,
            dist_sq if near_bucket == 0 else 0,
            _source_exact_rank(c.source),
            _caller_zone_rank(c.bbox),
            y_band,
            x_pos,
            order,
        )

    items.sort(key=_sort_key)
    return [entry[0] for entry in items[: max(1, int(max_results))]]


# ---------------------------------------------------------------------------
# Windows-only native screen text, UI Automation & WinRT OCR backends
# ---------------------------------------------------------------------------


class _SingleSlotWorker:
    """Single-threaded executor guard that never lets timed-out COM/WinRT calls pile up.

    If a previous call is still running when a new one arrives:
    - With ``skip_if_busy=True``, raises ``TimeoutError("worker_busy")`` immediately.
    - When a running call times out and ``recycle_on_timeout=True``, the stuck executor is
      detached (up to ``max_recycles`` times) and replaced so subsequent calls recover
      instead of waiting behind a wedged browser UIA/OCR IPC call forever.
    """

    def __init__(self, prefix: str, *, max_recycles: int = 8) -> None:
        self._prefix = prefix
        self._max_recycles = max(0, int(max_recycles))
        self._lock = threading.Lock()
        self._executor: Optional[ThreadPoolExecutor] = None
        self._active_future: Any = None
        self._recycles = 0

    def executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=self._prefix)
            return self._executor

    def is_busy(self) -> bool:
        with self._lock:
            fut = self._active_future
            return bool(fut is not None and not fut.done())

    def _recycle_locked(self) -> None:
        old = self._executor
        if old is None or self._recycles >= self._max_recycles:
            return
        self._recycles += 1
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{self._prefix}-r{self._recycles}")
        self._active_future = None
        try:
            old.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def run(
        self,
        fn: Callable[..., Any],
        *args: Any,
        timeout_s: float,
        skip_if_busy: bool = False,
        recycle_on_timeout: bool = True,
        **kwargs: Any,
    ) -> Any:
        wait_s = max(0.05, float(timeout_s))
        with self._lock:
            prev = self._active_future
            if prev is not None and not prev.done():
                if skip_if_busy:
                    raise TimeoutError(f"{self._prefix}_busy")
                if recycle_on_timeout and self._recycles < self._max_recycles:
                    self._recycle_locked()
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=self._prefix)
            ex = self._executor
            fut = ex.submit(fn, *args, **kwargs)
            self._active_future = fut

        try:
            return fut.result(timeout=wait_s)
        except TimeoutError:
            with self._lock:
                if self._active_future is fut and not fut.done():
                    fut.cancel()
                    if recycle_on_timeout:
                        self._recycle_locked()
            raise TimeoutError(f"{self._prefix}_timeout_{wait_s:.2f}s")
        finally:
            with self._lock:
                if self._active_future is fut and fut.done():
                    self._active_future = None


_OCR_WORKER = _SingleSlotWorker("zoltool-ocr", max_recycles=8)
_UIA_WORKER = _SingleSlotWorker("zoltool-uia", max_recycles=8)


def _get_ocr_executor() -> ThreadPoolExecutor:
    global _OCR_EXECUTOR
    with _OCR_EXECUTOR_LOCK:
        _OCR_EXECUTOR = _OCR_WORKER.executor()
        return _OCR_EXECUTOR


def _get_uia_executor() -> ThreadPoolExecutor:
    global _UIA_EXECUTOR
    with _UIA_EXECUTOR_LOCK:
        _UIA_EXECUTOR = _UIA_WORKER.executor()
        return _UIA_EXECUTOR


def run_ocr_task(
    fn: Callable[..., Any],
    *args: Any,
    timeout_s: float = _OCR_OP_TIMEOUT_S,
    skip_if_busy: bool = False,
    **kwargs: Any,
) -> Any:
    """Execute ``fn`` on the guarded WinRT OCR MTA worker without piling up timed-out jobs."""
    return _OCR_WORKER.run(fn, *args, timeout_s=timeout_s, skip_if_busy=skip_if_busy, **kwargs)


def run_uia_task(
    fn: Callable[..., Any],
    *args: Any,
    timeout_s: float = _UIA_TIMEOUT_S,
    skip_if_busy: bool = False,
    **kwargs: Any,
) -> Any:
    """Execute ``fn`` on the guarded UI Automation MTA worker without piling up timed-out jobs."""
    return _UIA_WORKER.run(fn, *args, timeout_s=timeout_s, skip_if_busy=skip_if_busy, **kwargs)


def _ensure_winrt_mta() -> None:
    if getattr(_WORKER_TLS, "winrt_mta_ready", False):
        return
    try:
        from winrt.runtime import ApartmentType, init_apartment  # type: ignore

        try:
            init_apartment(ApartmentType.MULTI_THREADED)
        except OSError:
            pass
    except Exception:
        pass
    _WORKER_TLS.winrt_mta_ready = True


def _get_ocr_engines() -> Tuple[List[Tuple[str, Any]], int, List[str], str]:
    """Return ``(engines, max_dim, available_tags, error)`` on the OCR worker thread.

    Never permanently caches an empty engine list so transient cold-start issues recover.
    """
    now = time.monotonic()
    cached = getattr(_WORKER_TLS, "ocr_engines", None)
    cached_at = float(getattr(_WORKER_TLS, "ocr_engines_at", 0.0) or 0.0)
    if cached is not None:
        if cached[0] or (now - cached_at) < _OCR_EMPTY_RETRY_S:
            return cached

    try:
        from winrt.windows.media.ocr import OcrEngine  # type: ignore

        max_dim = int(getattr(OcrEngine, "max_image_dimension", 2600) or 2600)
        available = list(OcrEngine.available_recognizer_languages or [])
        available_tags = [str(getattr(lang, "language_tag", "") or "") for lang in available]
        available_tags = [t for t in available_tags if t]

        def _lang_rank(lang: Any) -> Tuple[int, str]:
            tag = str(getattr(lang, "language_tag", "") or "").lower()
            if tag.startswith("en-"):
                return (0, tag)
            if tag == "en":
                return (1, tag)
            if tag.startswith("ar"):
                return (2, tag)
            return (3, tag)

        engines: List[Tuple[str, Any]] = []
        seen_tags: set[str] = set()
        for lang in sorted(available, key=_lang_rank):
            tag = str(getattr(lang, "language_tag", "") or "")
            key = tag.lower()
            if not key or key in seen_tags:
                continue
            eng = OcrEngine.try_create_from_language(lang)
            if eng is not None:
                engines.append((tag, eng))
                seen_tags.add(key)
                if len(engines) >= 3:
                    break

        if not engines:
            prof = OcrEngine.try_create_from_user_profile_languages()
            if prof is not None:
                ptag = str(getattr(getattr(prof, "recognizer_language", None), "language_tag", "profile") or "profile")
                engines.append((ptag, prof))
                if ptag not in available_tags:
                    available_tags.append(ptag)

        result = (engines, max(1024, min(max_dim, 4096)), available_tags, "")
    except Exception as exc:
        result = ([], 2600, [], f"{type(exc).__name__}:{exc}")

    _WORKER_TLS.ocr_engines = result
    _WORKER_TLS.ocr_engines_at = now
    return result


def _await_winrt_op(op: Any, timeout_s: float) -> Any:
    """Block for a WinRT IAsyncOperation without spawning a fresh asyncio event loop."""
    from winrt.windows.foundation import AsyncStatus  # type: ignore

    if op.status != AsyncStatus.STARTED:
        return op.get_results()

    done = threading.Event()
    try:
        def _on_completed(_finished: Any, _status: Any) -> None:
            done.set()

        op.completed = _on_completed
    except Exception:
        # Fallback to asyncio await if delegate assignment is unavailable.
        async def _run() -> Any:
            return await asyncio.wait_for(op, timeout=timeout_s)

        return asyncio.run(_run())

    if op.status != AsyncStatus.STARTED or done.wait(timeout=max(0.2, float(timeout_s))):
        return op.get_results()

    try:
        op.cancel()
    except Exception:
        pass
    raise TimeoutError(f"WinRT OCR timed out after {timeout_s:.1f}s")


def _create_software_bitmap(bgra: bytes, width: int, height: int) -> Any:
    """Create a WinRT ``SoftwareBitmap`` (BGRA8, alpha ignored) from raw top-down bytes."""
    from winrt.windows.graphics.imaging import (  # type: ignore
        BitmapAlphaMode,
        BitmapPixelFormat,
        SoftwareBitmap,
    )
    from winrt.windows.storage.streams import DataWriter  # type: ignore

    writer = DataWriter()
    try:
        writer.write_bytes(bgra)
        buf = writer.detach_buffer()
    finally:
        try:
            writer.close()
        except Exception:
            pass

    try:
        return SoftwareBitmap.create_copy_from_buffer(
            buf,
            BitmapPixelFormat.BGRA8,
            int(width),
            int(height),
            BitmapAlphaMode.IGNORE,
        )
    except TypeError:
        return SoftwareBitmap.create_copy_from_buffer(
            memoryview(bgra),
            BitmapPixelFormat.BGRA8,
            int(width),
            int(height),
            BitmapAlphaMode.IGNORE,
        )


def _ocr_bgra_on_worker(
    bgra: bytes,
    width: int,
    height: int,
    *,
    country_code: str = "249",
    origin_x: int = 0,
    origin_y: int = 0,
    scale: float = 1.0,
    max_engines: int = 2,
    timeout_s: float = _OCR_OP_TIMEOUT_S,
) -> Tuple[List[ScreenPhoneCandidate], int, List[str], str]:
    _ensure_winrt_mta()
    engines, _max_dim, avail_tags, eng_err = _get_ocr_engines()
    if not engines:
        return [], 0, avail_tags, eng_err
    bitmap = _create_software_bitmap(bgra, width, height)
    total_lines = 0
    last_err = ""
    try:
        for _tag, engine in engines[: max(1, int(max_engines))]:
            try:
                ocr_result = _await_winrt_op(engine.recognize_async(bitmap), timeout_s=timeout_s)
            except Exception as exc:
                last_err = f"{type(exc).__name__}:{exc}"
                continue
            lines = list(getattr(ocr_result, "lines", None) or [])
            total_lines += len(lines)
            found: List[ScreenPhoneCandidate] = []
            for line in lines:
                raw_words = list(getattr(line, "words", None) or [])
                word_tuples: List[Tuple[str, Tuple[float, float, float, float]]] = []
                for w in raw_words:
                    r = w.bounding_rect
                    word_tuples.append(
                        (
                            str(getattr(w, "text", "") or ""),
                            (float(r.x), float(r.y), float(r.width), float(r.height)),
                        )
                    )
                line_cands = extract_candidates_from_ocr_words(
                    word_tuples,
                    country_code=country_code,
                    origin_x=origin_x,
                    origin_y=origin_y,
                    scale=scale,
                )
                if not line_cands:
                    line_text = str(getattr(line, "text", "") or "")
                    if line_text:
                        line_cands = extract_screen_phone_candidates(
                            line_text,
                            country_code=country_code,
                            source="ocr",
                        )
                found.extend(line_cands)
            if found:
                return found, total_lines, avail_tags, ""
        return [], total_lines, avail_tags, last_err
    finally:
        try:
            bitmap.close()
        except Exception:
            pass


def ocr_available() -> bool:
    """Return True if Windows WinRT OCR is importable and has at least one recognizer language."""
    if sys.platform != "win32":
        return False

    def _probe() -> bool:
        _ensure_winrt_mta()
        engines, _, _, _ = _get_ocr_engines()
        return bool(engines)

    try:
        return bool(run_ocr_task(_probe, timeout_s=_OCR_COLD_TIMEOUT_S))
    except Exception:
        return False


def ocr_bgra_bytes(
    bgra: bytes,
    width: int,
    height: int,
    *,
    country_code: str = "249",
    origin_x: int = 0,
    origin_y: int = 0,
    scale: float = 1.0,
) -> List[ScreenPhoneCandidate]:
    """Run Windows WinRT OCR on a top-down BGRA8 byte buffer and extract phone candidates."""
    if sys.platform != "win32" or width <= 0 or height <= 0 or len(bgra) < width * height * 4:
        return []
    try:
        found, _lines, _tags, _err = run_ocr_task(
            lambda: _ocr_bgra_on_worker(
                bgra,
                width,
                height,
                country_code=country_code,
                origin_x=origin_x,
                origin_y=origin_y,
                scale=scale,
            ),
            timeout_s=_OCR_COLD_TIMEOUT_S,
        )
        return list(found)
    except Exception:
        return []


def _ocr_lines_on_worker(
    bgra: bytes,
    width: int,
    height: int,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
    scale: float = 1.0,
    timeout_s: float = 2.0,
) -> List[Tuple[str, Tuple[int, int, int, int]]]:
    _ensure_winrt_mta()
    engines, _max_dim, _tags, _err = _get_ocr_engines()
    if not engines:
        return []
    bitmap = _create_software_bitmap(bgra, width, height)
    inv_scale = 1.0 / max(0.05, float(scale))
    out: List[Tuple[str, Tuple[int, int, int, int]]] = []
    try:
        _tag, engine = engines[0]
        ocr_result = _await_winrt_op(engine.recognize_async(bitmap), timeout_s=max(0.2, float(timeout_s)))
        for line in list(getattr(ocr_result, "lines", None) or []):
            ltext = str(getattr(line, "text", "") or "").strip()
            if not ltext:
                continue
            words = list(getattr(line, "words", None) or [])
            if not words:
                continue
            xs0: List[float] = []
            ys0: List[float] = []
            xs1: List[float] = []
            ys1: List[float] = []
            for w in words:
                r = w.bounding_rect
                xs0.append(float(r.x))
                ys0.append(float(r.y))
                xs1.append(float(r.x) + float(r.width))
                ys1.append(float(r.y) + float(r.height))
            lx = int(round(origin_x + min(xs0) * inv_scale))
            ly = int(round(origin_y + min(ys0) * inv_scale))
            lw = max(1, int(round((max(xs1) - min(xs0)) * inv_scale)))
            lh = max(1, int(round((max(ys1) - min(ys0)) * inv_scale)))
            out.append((ltext, (lx, ly, lw, lh)))
    except Exception:
        return out
    finally:
        try:
            bitmap.close()
        except Exception:
            pass
    return out


def ocr_rect_lines(
    rect: Tuple[int, int, int, int],
    *,
    scale: float = 1.75,
    timeout_s: float = 2.0,
    invert: bool = False,
    mask_rects: Sequence[Tuple[int, int, int, int]] = (),
    max_dim: int = 2400,
) -> List[Tuple[str, Tuple[int, int, int, int]]]:
    """Capture ``rect`` ``(left, top, right, bottom)`` and return OCR ``(text, (x, y, w, h))`` lines."""
    if sys.platform != "win32":
        return []
    left, top, right, bottom = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    if right - left < 12 or bottom - top < 10:
        return []
    bgra, dw, dh, sc = _capture_rect_bgra(
        (left, top, right, bottom),
        mask_rects=mask_rects,
        max_dim=max_dim,
        scale_override=scale,
        invert=invert,
    )
    if not bgra or dw <= 0 or dh <= 0:
        return []
    try:
        inner_timeout = max(0.3, float(timeout_s) - 0.15)
        return list(
            run_ocr_task(
                lambda: _ocr_lines_on_worker(
                    bgra,
                    dw,
                    dh,
                    origin_x=left,
                    origin_y=top,
                    scale=sc,
                    timeout_s=inner_timeout,
                ),
                timeout_s=timeout_s,
            )
        )
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Windows UI Automation (UIAutomationCore.dll via comtypes, MTA worker)
# ---------------------------------------------------------------------------


def _get_uia_client() -> Tuple[Any, Any, str]:
    """Return ``(uia_module, automation_obj, error)`` on the dedicated UIA MTA thread."""
    cached = getattr(_WORKER_TLS, "uia_client", None)
    if cached is not None and cached[1] is not None:
        return cached
    try:
        # Ensure comtypes initializes this dedicated worker thread in MTA mode (0x0) rather
        # than STA (0x2); the main Qt GUI thread initializes its own STA before warmup runs.
        if not hasattr(sys, "coinit_flags"):
            try:
                ctypes.OleDLL("ole32").CoInitializeEx(None, 0)
            except OSError:
                pass
            setattr(sys, "coinit_flags", 0)

        import comtypes  # type: ignore
        import comtypes.client  # type: ignore

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass

        try:
            from comtypes.gen import UIAutomationClient as uia  # type: ignore
        except Exception:
            # Avoid failing on read-only installation folders when generating the typelib.
            try:
                comtypes.client.gen_dir = None
            except Exception:
                pass
            uia = comtypes.client.GetModule("UIAutomationCore.dll")

        automation = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}",
            interface=uia.IUIAutomation,
        )
        try:
            i2 = getattr(uia, "IUIAutomation2", None)
            if i2 is not None:
                auto2 = automation.QueryInterface(i2)
                auto2.ConnectionTimeout = 1000
                auto2.TransactionTimeout = 1400
                automation = auto2
        except Exception:
            pass
        result = (uia, automation, "")
    except Exception as exc:
        result = (None, None, f"{type(exc).__name__}:{exc}")
    _WORKER_TLS.uia_client = result
    return result


def _uia_extract_from_element(
    elem: Any,
    *,
    country_code: str,
    own_pid: int,
    bounds_rect: Optional[Tuple[int, int, int, int]],
    allow_offscreen: bool,
) -> List[ScreenPhoneCandidate]:
    try:
        if int(elem.CachedProcessId or 0) == own_pid:
            return []
    except Exception:
        pass

    if not allow_offscreen:
        try:
            if bool(elem.CachedIsOffscreen):
                return []
        except Exception:
            pass

    bbox: Optional[Tuple[int, int, int, int]] = None
    try:
        rc = elem.CachedBoundingRectangle
        el_l, el_t, el_r, el_b = int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
        if el_r > el_l and el_b > el_t:
            if bounds_rect is not None and not allow_offscreen:
                if el_r < bounds_rect[0] or el_l > bounds_rect[2] or el_b < bounds_rect[1] or el_t > bounds_rect[3]:
                    return []
            bbox = (el_l, el_t, el_r - el_l, el_b - el_t)
    except Exception:
        pass

    texts: List[str] = []
    seen_texts: set[str] = set()

    def _add_val(v: Any) -> None:
        if isinstance(v, str):
            s = v.strip()
            if len(s) >= 9 and s not in seen_texts:
                seen_texts.add(s)
                texts.append(s)

    for attr in ("CachedName", "CachedHelpText"):
        try:
            _add_val(getattr(elem, attr))
        except Exception:
            pass

    for prop_id in (_UIA_VALUE_VALUE_PROP, _UIA_LEGACY_VALUE_PROP, _UIA_LEGACY_NAME_PROP):
        try:
            _add_val(elem.GetCachedPropertyValue(prop_id))
        except Exception:
            pass

    out: List[ScreenPhoneCandidate] = []
    for txt in texts:
        out.extend(extract_screen_phone_candidates(txt, country_code=country_code, source="uia", bbox=bbox))
    return out


def _scan_uia_on_worker(
    hwnds: Sequence[int],
    country_code: str,
    own_pid: int,
    cursor_pos: Optional[Tuple[int, int]],
    bounds_rect: Optional[Tuple[int, int, int, int]],
) -> Tuple[List[ScreenPhoneCandidate], int, str]:
    from ctypes import wintypes

    uia, automation, err = _get_uia_client()
    if automation is None or uia is None:
        return [], 0, err

    found: List[ScreenPhoneCandidate] = []
    nodes_inspected = 0
    try:
        cache_req = automation.CreateCacheRequest()
        for prop_id in (
            _UIA_BOUNDING_RECT_PROP,
            _UIA_PROCESS_ID_PROP,
            _UIA_CONTROL_TYPE_PROP,
            _UIA_NAME_PROP,
            _UIA_HELP_TEXT_PROP,
            _UIA_IS_OFFSCREEN_PROP,
            _UIA_VALUE_VALUE_PROP,
            _UIA_LEGACY_NAME_PROP,
            _UIA_LEGACY_VALUE_PROP,
        ):
            cache_req.AddProperty(prop_id)

        # 1. Focused element (instantly reads Chrome/Edge search box, address bar, or active input).
        try:
            focused = automation.GetFocusedElementBuildCache(cache_req)
            if focused is not None:
                nodes_inspected += 1
                for cand in _uia_extract_from_element(
                    focused,
                    country_code=country_code,
                    own_pid=own_pid,
                    bounds_rect=None,
                    allow_offscreen=True,
                ):
                    # Focused input box gets a slight edge within its priority tier via exact UIA source.
                    found.append(cand)
        except Exception:
            pass

        # 2. Element directly under the mouse cursor.
        if cursor_pos is not None:
            try:
                pt = wintypes.POINT(int(cursor_pos[0]), int(cursor_pos[1]))
                under = automation.ElementFromPointBuildCache(pt, cache_req)
                if under is not None:
                    nodes_inspected += 1
                    found.extend(
                        _uia_extract_from_element(
                            under,
                            country_code=country_code,
                            own_pid=own_pid,
                            bounds_rect=bounds_rect,
                            allow_offscreen=True,
                        )
                    )
            except Exception:
                pass

        # 3. Batched subtree query per candidate window: prioritize leaf text/interactive
        #    controls first so thousands of empty browser wrapper <div>s (Group/Custom) do not
        #    exhaust _MAX_UIA_ELEMENTS before reaching the visible caller ID number.
        primary_types = (
            getattr(uia, "UIA_EditControlTypeId", 50004),
            getattr(uia, "UIA_TextControlTypeId", 50020),
            getattr(uia, "UIA_HyperlinkControlTypeId", 50005),
            getattr(uia, "UIA_DataItemControlTypeId", 50029),
            getattr(uia, "UIA_ListItemControlTypeId", 50007),
            getattr(uia, "UIA_ButtonControlTypeId", 50000),
            getattr(uia, "UIA_ComboBoxControlTypeId", 50003),
            getattr(uia, "UIA_TabItemControlTypeId", 50019),
            getattr(uia, "UIA_HeaderItemControlTypeId", 50035),
            getattr(uia, "UIA_TreeItemControlTypeId", 50024),
        )
        fallback_types = (
            getattr(uia, "UIA_CustomControlTypeId", 50025),
            getattr(uia, "UIA_GroupControlTypeId", 50026),
        )

        def _or_types(cts: Sequence[int]) -> Any:
            c = automation.CreatePropertyCondition(_UIA_CONTROL_TYPE_PROP, cts[0])
            for extra_ct in cts[1:]:
                c = automation.CreateOrCondition(c, automation.CreatePropertyCondition(_UIA_CONTROL_TYPE_PROP, extra_ct))
            return c

        primary_cond = _or_types(primary_types)
        fallback_cond = _or_types(fallback_types)
        subtree_scope = getattr(uia, "TreeScope_Subtree", 7)

        deadline = time.monotonic() + 1.25
        for hwnd in hwnds:
            if time.monotonic() > deadline or nodes_inspected >= _MAX_UIA_ELEMENTS:
                break
            before_hits = len(found)
            try:
                root = automation.ElementFromHandle(int(hwnd))
                if root is None:
                    continue
                for pass_idx, cond in enumerate((primary_cond, fallback_cond)):
                    if pass_idx == 1 and (len(found) > before_hits or deadline - time.monotonic() < 0.35):
                        break
                    arr = root.FindAllBuildCache(subtree_scope, cond, cache_req)
                    if arr is None:
                        continue
                    total = min(int(arr.Length or 0), _MAX_UIA_ELEMENTS - nodes_inspected)
                    for i in range(total):
                        if (i & 63) == 63 and time.monotonic() > deadline:
                            break
                        elem = arr.GetElement(i)
                        nodes_inspected += 1
                        found.extend(
                            _uia_extract_from_element(
                                elem,
                                country_code=country_code,
                                own_pid=own_pid,
                                bounds_rect=bounds_rect,
                                allow_offscreen=False,
                            )
                        )
            except Exception as exc:
                err = f"{type(exc).__name__}:{exc}"
            if len(found) > before_hits:
                break
        return found, nodes_inspected, err
    except Exception as exc:
        return found, nodes_inspected, f"{type(exc).__name__}:{exc}"


def warmup_scanner_async() -> None:
    """Pre-initialize WinRT OCR & UI Automation on background threads after app startup."""
    if sys.platform != "win32":
        return

    def _warm_ocr() -> None:
        try:
            _ensure_winrt_mta()
            _get_ocr_engines()
        except Exception:
            pass

    def _warm_uia() -> None:
        try:
            _get_uia_client()
        except Exception:
            pass

    try:
        _get_ocr_executor().submit(_warm_ocr)
    except Exception:
        pass
    try:
        _get_uia_executor().submit(_warm_uia)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Win32 window enumeration, DWM bounds, GDI & PrintWindow screen capture
# ---------------------------------------------------------------------------


def _win32_libs() -> Tuple[Any, Any, Any]:
    """Return private 64-bit-safe ``(user32, gdi32, dwmapi)`` without mutating ``ctypes.windll``."""
    cached = getattr(_WORKER_TLS, "win32_libs", None)
    if cached is not None:
        return cached
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    dwmapi: Any = None
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        dwmapi = None

    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetLayeredWindowAttributes.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    user32.FillRect.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_size_t,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    gdi32.SetBrushOrgEx.restype = wintypes.BOOL
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.StretchBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.StretchBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int

    _WORKER_TLS.win32_libs = (user32, gdi32, dwmapi)
    return user32, gdi32, dwmapi


def _is_window_cloaked(dwmapi: Any, hwnd: int) -> bool:
    if dwmapi is None:
        return False
    try:
        cloaked = ctypes.c_uint32(0)
        hr = dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _get_visible_window_rect(user32: Any, dwmapi: Any, hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    from ctypes import wintypes

    rc = wintypes.RECT()
    if dwmapi is not None:
        try:
            hr = dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc))
            if hr == 0 and rc.right > rc.left and rc.bottom > rc.top:
                return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
        except Exception:
            pass
    if user32.GetWindowRect(hwnd, ctypes.byref(rc)) and rc.right > rc.left and rc.bottom > rc.top:
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    return None


def _win32_rects_for_own_pid(user32: Any, dwmapi: Any, own_pid: int) -> List[Tuple[int, int, int, int]]:
    from ctypes import wintypes

    rects: List[Tuple[int, int, int, int]] = []
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) != own_pid:
                return True
            ex_style = int(user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            if ex_style & _WS_EX_TRANSPARENT:
                return True
            if ex_style & _WS_EX_LAYERED:
                alpha = ctypes.c_ubyte(255)
                flags = wintypes.DWORD(0)
                if user32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), ctypes.byref(flags)):
                    if (flags.value & _LWA_ALPHA) and alpha.value < 20:
                        return True
            if _is_window_cloaked(dwmapi, hwnd):
                return True
            rect = _get_visible_window_rect(user32, dwmapi, hwnd)
            if rect is not None and (rect[2] - rect[0]) >= 32 and (rect[3] - rect[1]) >= 24:
                rects.append(rect)
        except Exception:
            pass
        return True

    cb = enum_proc_t(_cb)
    user32.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), 0)
    return rects


def _top_non_own_windows(
    user32: Any,
    dwmapi: Any,
    own_pid: int,
    limit: int = 2,
) -> List[Tuple[int, Tuple[int, int, int, int]]]:
    from ctypes import wintypes

    windows: List[Tuple[int, Tuple[int, int, int, int]]] = []
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == own_pid:
                return True
            ex_style = int(user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            if ex_style & _WS_EX_TOOLWINDOW:
                return True
            if _is_window_cloaked(dwmapi, hwnd):
                return True
            rect = _get_visible_window_rect(user32, dwmapi, hwnd)
            if rect is None or (rect[2] - rect[0]) < 160 or (rect[3] - rect[1]) < 120:
                return True
            windows.append((int(hwnd), rect))
            if len(windows) >= limit:
                return False
        except Exception:
            pass
        return True

    cb = enum_proc_t(_cb)
    user32.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), 0)
    return windows


def _win32_read_window_title_fast(user32: Any, hwnd: int, *, max_chars: int = 256) -> str:
    """Read a top-level window caption from the kernel cache without cross-process WM_GETTEXT."""
    try:
        length = int(user32.GetWindowTextLengthW(int(hwnd)) or 0)
        if length <= 0:
            return ""
        n = min(length + 1, max(16, int(max_chars)))
        buf = ctypes.create_unicode_buffer(n)
        copied = int(user32.GetWindowTextW(int(hwnd), buf, n) or 0)
        return buf.value[:copied] if copied > 0 else ""
    except Exception:
        return ""


def get_process_basename(hwnd: int) -> str:
    """Return lowercased executable basename (e.g. ``'chrome.exe'``) for ``hwnd``, or ``''``."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        from ctypes import wintypes

        user32, _, _ = _win32_libs()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        kernel32 = getattr(_WORKER_TLS, "kernel32_lib", None)
        if kernel32 is None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            _WORKER_TLS.kernel32_lib = kernel32
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(0x1000, False, int(pid.value))
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(520)
            buf = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value[: int(size.value)]).lower()
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


def _win32_read_window_text(user32: Any, hwnd: int) -> str:
    length_res = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(
        hwnd,
        _WM_GETTEXTLENGTH,
        0,
        0,
        _SMTO_ABORTIFHUNG,
        60,
        ctypes.byref(length_res),
    )
    if not ok:
        return ""
    length = min(int(length_res.value), 16384)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 2)
    copied = ctypes.c_size_t(0)
    ok2 = user32.SendMessageTimeoutW(
        hwnd,
        _WM_GETTEXT,
        length + 1,
        ctypes.addressof(buf),
        _SMTO_ABORTIFHUNG,
        60,
        ctypes.byref(copied),
    )
    if not ok2:
        return ""
    return str(buf.value or "")


def _scan_win32_window(hwnd: int, country_code: str) -> List[ScreenPhoneCandidate]:
    from ctypes import wintypes

    user32, _, _ = _win32_libs()
    found: List[ScreenPhoneCandidate] = []
    visited = [0]

    def _inspect(handle: int) -> None:
        if not handle or not user32.IsWindowVisible(handle):
            return
        text = _win32_read_window_text(user32, handle)
        if not text:
            return
        rc = wintypes.RECT()
        bbox: Optional[Tuple[int, int, int, int]] = None
        if user32.GetWindowRect(handle, ctypes.byref(rc)):
            w = int(rc.right - rc.left)
            h = int(rc.bottom - rc.top)
            if w > 0 and h > 0:
                bbox = (int(rc.left), int(rc.top), w, h)
        found.extend(extract_screen_phone_candidates(text, country_code=country_code, source="win32", bbox=bbox))

    _inspect(hwnd)
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _child_cb(child: int, _lparam: int) -> bool:
        visited[0] += 1
        if visited[0] > _MAX_WIN32_CONTROLS:
            return False
        try:
            _inspect(child)
        except Exception:
            pass
        return True

    cb = enum_proc_t(_child_cb)
    user32.EnumChildWindows(hwnd, ctypes.cast(cb, ctypes.c_void_p), 0)
    return found


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", ctypes.c_uint32 * 3),
    ]


def _extract_scaled_bgra(
    gdi32: Any,
    src_dc: Any,
    screen_dc: Any,
    sx: int,
    sy: int,
    sw: int,
    sh: int,
    scale: float,
    *,
    invert: bool = False,
) -> Tuple[bytes, int, int]:
    dst_w = max(8, int(round(sw * scale)))
    dst_h = max(8, int(round(sh * scale)))
    rop = _NOTSRCCOPY if invert else _SRCCOPY
    tmp_dc = gdi32.CreateCompatibleDC(screen_dc)
    tmp_bmp = gdi32.CreateCompatibleBitmap(screen_dc, dst_w, dst_h)
    old_bmp = 0
    try:
        if not tmp_dc or not tmp_bmp:
            return b"", 0, 0
        old_bmp = gdi32.SelectObject(tmp_dc, tmp_bmp)
        if dst_w == sw and dst_h == sh:
            ok = gdi32.BitBlt(tmp_dc, 0, 0, dst_w, dst_h, src_dc, sx, sy, rop)
        else:
            gdi32.SetStretchBltMode(tmp_dc, _HALFTONE)
            gdi32.SetBrushOrgEx(tmp_dc, 0, 0, None)
            ok = gdi32.StretchBlt(tmp_dc, 0, 0, dst_w, dst_h, src_dc, sx, sy, sw, sh, rop)
        if not ok:
            return b"", 0, 0
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dst_w
        bmi.bmiHeader.biHeight = -dst_h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = _BI_RGB
        buf = ctypes.create_string_buffer(dst_w * dst_h * 4)
        lines = gdi32.GetDIBits(tmp_dc, tmp_bmp, 0, dst_h, buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
        if not lines:
            return b"", 0, 0
        return buf.raw, dst_w, dst_h
    finally:
        if old_bmp and tmp_dc:
            gdi32.SelectObject(tmp_dc, old_bmp)
        if tmp_bmp:
            gdi32.DeleteObject(tmp_bmp)
        if tmp_dc:
            gdi32.DeleteDC(tmp_dc)


def _is_buffer_all_zero(bgra: bytes) -> bool:
    if not bgra:
        return True
    # Sample sparsely across the buffer for microsecond blank-frame detection.
    step = max(4, len(bgra) // 1024)
    sample = bgra[::step]
    return sample == (b"\x00" * len(sample))


def _capture_rect_bgra(
    rect: Tuple[int, int, int, int],
    *,
    mask_rects: Sequence[Tuple[int, int, int, int]] = (),
    max_dim: int = 2600,
    scale_override: Optional[float] = None,
    invert: bool = False,
) -> Tuple[bytes, int, int, float]:
    """Capture physical desktop rect ``(left, top, right, bottom)`` as top-down BGRA8 bytes."""
    from ctypes import wintypes

    left, top, right, bottom = rect
    src_w = int(right - left)
    src_h = int(bottom - top)
    if src_w < 8 or src_h < 8:
        return b"", 0, 0, 1.0

    longest = max(src_w, src_h)
    safe_max = max(512, int(max_dim) - 32)
    if scale_override is not None:
        scale = min(float(scale_override), safe_max / float(longest))
    elif longest > safe_max:
        scale = safe_max / float(longest)
    else:
        scale = 1.0

    user32, gdi32, _ = _win32_libs()
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        return b"", 0, 0, 1.0
    src_dc = 0
    src_bmp = 0
    old_src = 0
    brush = 0
    try:
        src_dc = gdi32.CreateCompatibleDC(screen_dc)
        src_bmp = gdi32.CreateCompatibleBitmap(screen_dc, src_w, src_h)
        if not src_dc or not src_bmp:
            return b"", 0, 0, 1.0
        old_src = gdi32.SelectObject(src_dc, src_bmp)
        if not gdi32.BitBlt(src_dc, 0, 0, src_w, src_h, screen_dc, left, top, _SRCCOPY):
            return b"", 0, 0, 1.0
        if mask_rects:
            brush = gdi32.CreateSolidBrush(0x00808080)
            if brush:
                for ml, mt, mr, mb in mask_rects:
                    il, it, ir, ib = max(left, ml), max(top, mt), min(right, mr), min(bottom, mb)
                    if ir > il and ib > it:
                        fill_rc = wintypes.RECT(il - left, it - top, ir - left, ib - top)
                        user32.FillRect(src_dc, ctypes.byref(fill_rc), brush)
        bgra, dw, dh = _extract_scaled_bgra(gdi32, src_dc, screen_dc, 0, 0, src_w, src_h, scale, invert=invert)
        return bgra, dw, dh, scale
    finally:
        if brush:
            gdi32.DeleteObject(brush)
        if old_src and src_dc:
            gdi32.SelectObject(src_dc, old_src)
        if src_bmp:
            gdi32.DeleteObject(src_bmp)
        if src_dc:
            gdi32.DeleteDC(src_dc)
        user32.ReleaseDC(None, screen_dc)


def _ocr_tiled_region(
    rect: Tuple[int, int, int, int],
    *,
    mask_rects: Sequence[Tuple[int, int, int, int]],
    country_code: str,
    max_dim: int,
    fallback_hwnd: int,
    cursor_pos: Optional[Tuple[int, int]],
    report: ScreenScanReport,
    deadline: Optional[float] = None,
) -> List[ScreenPhoneCandidate]:
    """Capture ``rect`` once, then run overlapping upscaled tiled OCR (+ dark-mode rescue)."""
    from ctypes import wintypes

    left, top, right, bottom = rect
    src_w = int(right - left)
    src_h = int(bottom - top)
    if src_w < 8 or src_h < 8:
        return []

    user32, gdi32, _ = _win32_libs()
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        return []
    src_dc = 0
    src_bmp = 0
    old_src = 0
    brush = 0
    try:
        src_dc = gdi32.CreateCompatibleDC(screen_dc)
        src_bmp = gdi32.CreateCompatibleBitmap(screen_dc, src_w, src_h)
        if not src_dc or not src_bmp:
            return []
        old_src = gdi32.SelectObject(src_dc, src_bmp)
        ok = bool(gdi32.BitBlt(src_dc, 0, 0, src_w, src_h, screen_dc, left, top, _SRCCOPY))

        # Verify capture isn't completely blank; if it is, retry with PrintWindow on fallback_hwnd.
        if ok:
            probe_bgra, _, _ = _extract_scaled_bgra(
                gdi32, src_dc, screen_dc, 0, 0, src_w, src_h, min(1.0, 256.0 / max(src_w, src_h))
            )
            if _is_buffer_all_zero(probe_bgra) and fallback_hwnd:
                if user32.PrintWindow(fallback_hwnd, src_dc, _PW_RENDERFULLCONTENT):
                    report.used_print_window = True
        elif fallback_hwnd:
            ok = bool(user32.PrintWindow(fallback_hwnd, src_dc, _PW_RENDERFULLCONTENT))
            report.used_print_window = ok

        if not ok:
            return []
        report.capture_ok = True

        # Mask ZolTool Desktop's own visible windows with neutral mid-gray so prior logs
        # stay invisible in both normal and inverted passes.
        if mask_rects:
            brush = gdi32.CreateSolidBrush(0x00808080)
            if brush:
                for ml, mt, mr, mb in mask_rects:
                    il, it, ir, ib = max(left, ml), max(top, mt), min(right, mr), min(bottom, mb)
                    if ir > il and ib > it:
                        fill_rc = wintypes.RECT(il - left, it - top, ir - left, ib - top)
                        user32.FillRect(src_dc, ctypes.byref(fill_rc), brush)

        tiles = compute_ocr_tiles(src_w, src_h, max_dim=max_dim, target_scale=2.25, overlap_px=180, max_tiles=6)
        # Prioritize cursor-adjacent tile first for fastest match when user hovers near a number.
        if cursor_pos is not None and len(tiles) > 1:
            rcx = cursor_pos[0] - left
            rcy = cursor_pos[1] - top
            tiles.sort(
                key=lambda t: _point_to_bbox_dist_sq(rcx, rcy, (t[0], t[1], t[2], t[3]))
            )

        def _run_tile_batch(
            batch: Sequence[Tuple[int, int, int, int, float]],
            *,
            invert: bool,
            max_engines: int,
        ) -> List[ScreenPhoneCandidate]:
            collected: List[ScreenPhoneCandidate] = []
            for tx, ty, tw, th, sc in batch:
                if deadline is not None:
                    rem = deadline - time.monotonic()
                    if rem < 0.35:
                        break
                    tile_timeout = min(_OCR_OP_TIMEOUT_S, max(0.35, rem))
                else:
                    tile_timeout = _OCR_OP_TIMEOUT_S
                bgra, dw, dh = _extract_scaled_bgra(gdi32, src_dc, screen_dc, tx, ty, tw, th, sc, invert=invert)
                if not bgra:
                    continue
                report.ocr_tiles += 1
                try:
                    inner_t = max(0.25, tile_timeout - 0.15)
                    cands, lines_n, tags, err = run_ocr_task(
                        lambda b=bgra, w=dw, h=dh, ox=left + tx, oy=top + ty, s=sc, me=max_engines, it=inner_t: _ocr_bgra_on_worker(
                            b,
                            w,
                            h,
                            country_code=country_code,
                            origin_x=ox,
                            origin_y=oy,
                            scale=s,
                            max_engines=me,
                            timeout_s=it,
                        ),
                        timeout_s=tile_timeout,
                    )
                    if tags and not report.ocr_languages:
                        report.ocr_languages = tags
                    report.ocr_lines += lines_n
                    if err:
                        report.ocr_error = err
                    collected.extend(cands)
                except Exception as exc:
                    report.ocr_error = f"{type(exc).__name__}:{exc}"
            return collected

        # Pass A: Normal (light-mode & high-contrast dark-mode) across all overlapping 2.25x tiles.
        found = _run_tile_batch(tiles, invert=False, max_engines=2)

        # Pass B: Dark-mode automatic inversion across all tiles if Pass A found nothing.
        if not found and (deadline is None or deadline - time.monotonic() >= 0.45):
            report.ocr_inverted = True
            found = _run_tile_batch(tiles, invert=True, max_engines=1)

        # Pass C: Ultra-sharp 3.0x focused rescue on top bar (search/address bar) + cursor band.
        if not found and (deadline is None or deadline - time.monotonic() >= 0.45):
            rescue: List[Tuple[int, int, int, int, float]] = []
            safe_max = max(512, int(max_dim) - 32)
            bar_h = min(src_h, 170)
            bar_max_w = max(256, int(safe_max / 3.0))
            for bx, bw in _axis_slices(src_w, bar_max_w, 160):
                rescue.append((bx, 0, bw, bar_h, 3.0))
            if cursor_pos is not None:
                rcx = max(0, min(src_w, cursor_pos[0] - left))
                rcy = max(0, min(src_h, cursor_pos[1] - top))
                cw = min(src_w, bar_max_w)
                ch = min(src_h, 280)
                cx0 = max(0, min(src_w - cw, rcx - cw // 2))
                cy0 = max(0, min(src_h - ch, rcy - ch // 2))
                rescue.append((cx0, cy0, cw, ch, 3.0))
            rescue = rescue[:4]
            found = _run_tile_batch(rescue, invert=False, max_engines=2)
            if not found and (deadline is None or deadline - time.monotonic() >= 0.40):
                report.ocr_inverted = True
                found = _run_tile_batch(rescue, invert=True, max_engines=1)

        return found
    finally:
        if brush:
            gdi32.DeleteObject(brush)
        if old_src and src_dc:
            gdi32.SelectObject(src_dc, old_src)
        if src_bmp:
            gdi32.DeleteObject(src_bmp)
        if src_dc:
            gdi32.DeleteDC(src_dc)
        user32.ReleaseDC(None, screen_dc)


def _clamp_rect(
    rect: Tuple[int, int, int, int],
    bounds: Tuple[int, int, int, int],
) -> Optional[Tuple[int, int, int, int]]:
    l = max(rect[0], bounds[0])
    t = max(rect[1], bounds[1])
    r = min(rect[2], bounds[2])
    b = min(rect[3], bounds[3])
    if r - l < 40 or b - t < 40:
        return None
    return (l, t, r, b)


def _monitor_rect_for_point(
    user32: Any,
    px: int,
    py: int,
    fallback: Tuple[int, int, int, int],
) -> Tuple[int, int, int, int]:
    from ctypes import wintypes

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    try:
        pt = wintypes.POINT(int(px), int(py))
        hmon = user32.MonitorFromPoint(pt, _MONITOR_DEFAULTTONEAREST)
        if hmon:
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                rc = info.rcMonitor
                if rc.right > rc.left and rc.bottom > rc.top:
                    return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        pass
    return fallback


def _all_monitor_rects(user32: Any, fallback: Tuple[int, int, int, int]) -> List[Tuple[int, int, int, int]]:
    from ctypes import wintypes

    rects: List[Tuple[int, int, int, int]] = []
    mon_cb_t = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def _cb(_hmon: int, _hdc: int, lprc: Any, _lparam: int) -> bool:
        try:
            rc = lprc.contents
            if rc.right > rc.left and rc.bottom > rc.top:
                rects.append((int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)))
        except Exception:
            pass
        return True

    cb = mon_cb_t(_cb)
    user32.EnumDisplayMonitors(None, None, ctypes.cast(cb, ctypes.c_void_p), 0)
    return rects if rects else [fallback]


def scan_screen_detailed(
    country_code: str = "249",
    cursor_pos: Optional[Tuple[int, int]] = None,
    max_total_s: float = _SCAN_TOTAL_BUDGET_S,
) -> ScreenScanReport:
    """Run the full multi-tier screen scan within ``max_total_s`` and return diagnostic stats."""
    t0 = time.monotonic()
    deadline = t0 + max(1.5, float(max_total_s))
    report = ScreenScanReport()
    if sys.platform != "win32":
        _set_last_report(report)
        return report

    from ctypes import wintypes

    user32, _, dwmapi = _win32_libs()
    own_pid = os.getpid()
    vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
    vh = int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
    vrect = (vx, vy, vx + max(1, vw), vy + max(1, vh))

    own_rects = _win32_rects_for_own_pid(user32, dwmapi, own_pid)
    if cursor_pos is None:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            cursor_pos = (int(pt.x), int(pt.y))

    fg = int(user32.GetForegroundWindow() or 0)
    target_hwnds: List[int] = []
    fg_rect: Optional[Tuple[int, int, int, int]] = None
    if fg:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if int(pid.value) != own_pid and user32.IsWindowVisible(fg) and not user32.IsIconic(fg):
            raw_fg_rect = _get_visible_window_rect(user32, dwmapi, fg)
            if raw_fg_rect is not None:
                fg_rect = _clamp_rect(raw_fg_rect, vrect)
                if fg_rect is not None:
                    target_hwnds.append(fg)

    # If ZolTool itself is foreground (or foreground is tiny/desktop), include the topmost
    # visible non-ZolTool windows so Win32 & UIA still read the browser right behind ZolTool.
    for hwnd, rect in _top_non_own_windows(user32, dwmapi, own_pid, limit=2):
        if hwnd not in target_hwnds:
            target_hwnds.append(hwnd)
            if fg_rect is None:
                fg_rect = _clamp_rect(rect, vrect)
        if len(target_hwnds) >= 2:
            break

    if target_hwnds:
        try:
            report.target_title = _win32_read_window_text(user32, target_hwnds[0])[:64]
        except Exception:
            pass

    px, py = cursor_pos if cursor_pos is not None else (vx + vw // 2, vy + vh // 2)
    mon_rect = _clamp_rect(_monitor_rect_for_point(user32, px, py, vrect), vrect) or vrect

    found: List[ScreenPhoneCandidate] = []

    # Tier 1: Fast Win32 child-control text scan.
    for hwnd in target_hwnds[:2]:
        try:
            w_hits = _scan_win32_window(hwnd, country_code=country_code)
            report.win32_hits += len(w_hits)
            found.extend(w_hits)
        except Exception:
            pass

    # Tier 2: Windows UI Automation (exact text for Chrome/Edge/Electron/WhatsApp/search bars).
    # Run via the guarded single-slot worker so a wedged browser IPC call can never accumulate.
    uia_wait = min(_UIA_TIMEOUT_S, max(0.5, deadline - time.monotonic()))
    try:
        uia_hits, uia_nodes, uia_err = run_uia_task(
            _scan_uia_on_worker,
            tuple(target_hwnds[:2]),
            country_code,
            own_pid,
            cursor_pos,
            mon_rect,
            timeout_s=uia_wait,
        )
        report.uia_nodes = uia_nodes
        report.uia_hits = len(uia_hits)
        if uia_err:
            report.uia_error = uia_err
        found.extend(uia_hits)
    except Exception as exc:
        report.uia_error = f"{type(exc).__name__}:{exc}"

    # Probe OCR availability & max dimension within remaining budget.
    def _probe_ocr() -> Tuple[bool, int, List[str], str]:
        _ensure_winrt_mta()
        engines, md, tags, err = _get_ocr_engines()
        return bool(engines), md, tags, err

    ocr_ready = False
    max_dim = 2600
    probe_rem = deadline - time.monotonic()
    if probe_rem >= 0.45:
        try:
            ocr_ready, max_dim, tags, err = run_ocr_task(
                _probe_ocr,
                timeout_s=min(_OCR_COLD_TIMEOUT_S, probe_rem),
                skip_if_busy=bool(found),
            )
            report.ocr_languages = tags
            if err:
                report.ocr_error = err
        except Exception as exc:
            report.ocr_error = f"{type(exc).__name__}:{exc}"

    # Tier 3–5: WinRT OCR.
    # - When Tier 1+2 found 0 candidates: full overlapping 2.25x tiled OCR + dark-mode + 3x rescue.
    # - When Tier 1+2 already found exact candidate(s): run 1 fast full-monitor 1x OCR sweep so a
    #   second number rendered inside an image/canvas/iframe is still surfaced in the quick-picker.
    if ocr_ready:
        primary_rect = fg_rect or mon_rect
        primary_hwnd = target_hwnds[0] if target_hwnds else 0
        if not found:
            o_hits = _ocr_tiled_region(
                primary_rect,
                mask_rects=own_rects,
                country_code=country_code,
                max_dim=max_dim,
                fallback_hwnd=primary_hwnd,
                cursor_pos=cursor_pos,
                report=report,
                deadline=deadline,
            )
            report.ocr_hits += len(o_hits)
            found.extend(o_hits)

            # If primary window was smaller than the full cursor monitor and nothing matched, scan full monitor.
            if not found and primary_rect != mon_rect and deadline - time.monotonic() >= 0.6:
                o_hits2 = _ocr_tiled_region(
                    mon_rect,
                    mask_rects=own_rects,
                    country_code=country_code,
                    max_dim=max_dim,
                    fallback_hwnd=0,
                    cursor_pos=cursor_pos,
                    report=report,
                    deadline=deadline,
                )
                report.ocr_hits += len(o_hits2)
                found.extend(o_hits2)

            # Tier 6: Scan any additional connected monitors if still nothing found.
            if not found and deadline - time.monotonic() >= 0.6:
                for extra_mon in _all_monitor_rects(user32, vrect):
                    if deadline - time.monotonic() < 0.6:
                        break
                    clamped = _clamp_rect(extra_mon, vrect)
                    if clamped is None or clamped in (primary_rect, mon_rect):
                        continue
                    o_hits_m = _ocr_tiled_region(
                        clamped,
                        mask_rects=own_rects,
                        country_code=country_code,
                        max_dim=max_dim,
                        fallback_hwnd=0,
                        cursor_pos=cursor_pos,
                        report=report,
                        deadline=deadline,
                    )
                    report.ocr_hits += len(o_hits_m)
                    found.extend(o_hits_m)
                    if found:
                        break
        elif deadline - time.monotonic() >= 0.7 and not _OCR_WORKER.is_busy():
            bgra, dw, dh, sc = _capture_rect_bgra(mon_rect, mask_rects=own_rects, max_dim=max_dim, scale_override=1.0)
            if bgra:
                report.capture_ok = True
                report.ocr_tiles += 1
                try:
                    q_budget = min(1.5, max(0.5, deadline - time.monotonic()))
                    quick_hits, lines_n, tags, err = run_ocr_task(
                        lambda b=bgra, w=dw, h=dh, ox=mon_rect[0], oy=mon_rect[1], s=sc, it=max(0.3, q_budget - 0.15): _ocr_bgra_on_worker(
                            b,
                            w,
                            h,
                            country_code=country_code,
                            origin_x=ox,
                            origin_y=oy,
                            scale=s,
                            max_engines=1,
                            timeout_s=it,
                        ),
                        timeout_s=q_budget,
                        skip_if_busy=True,
                    )
                    if tags and not report.ocr_languages:
                        report.ocr_languages = tags
                    report.ocr_lines += lines_n
                    report.ocr_hits += len(quick_hits)
                    if err:
                        report.ocr_error = err
                    found.extend(quick_hits)
                except Exception:
                    pass

    report.candidates = rank_and_dedupe_candidates(
        found,
        cursor_pos=cursor_pos,
        country_code=country_code,
        max_results=4,
        primary_rect=fg_rect or mon_rect,
    )
    report.elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
    _set_last_report(report)
    return report


def scan_screen_for_phones(
    country_code: str = "249",
    cursor_pos: Optional[Tuple[int, int]] = None,
) -> List[ScreenPhoneCandidate]:
    """Scan the active Windows window and screen(s) for visible phone numbers."""
    return scan_screen_detailed(country_code=country_code, cursor_pos=cursor_pos).candidates


def run_windows_self_test() -> str:
    """Exercise UIA, GDI capture, SoftwareBitmap, and WinRT OCR (used in CI on Windows)."""
    if sys.platform != "win32":
        return "skipped (non-Windows)"

    # 1. Verify comtypes UI Automation initializes cleanly.
    def _check_uia() -> str:
        _uia, auto, err = _get_uia_client()
        if auto is None:
            raise RuntimeError(f"IUIAutomation init failed: {err}")
        return "uia=ok"

    uia_status = _get_uia_executor().submit(_check_uia).result(timeout=10.0)

    # 2. Verify GDI screen capture returns a non-empty buffer.
    bgra_cap, cw, ch, _ = _capture_rect_bgra((0, 0, 160, 80), max_dim=2600, scale_override=1.0)
    if not bgra_cap or cw <= 0 or ch <= 0:
        raise RuntimeError("GDI _capture_rect_bgra returned empty buffer")

    # 3. Verify WinRT SoftwareBitmap creation and OCR engine probe.
    def _check_winrt() -> Tuple[List[str], int]:
        _ensure_winrt_mta()
        bmp = _create_software_bitmap(b"\xff" * (64 * 32 * 4), 64, 32)
        bmp.close()
        engines, md, tags, err = _get_ocr_engines()
        if err:
            raise RuntimeError(f"OcrEngine probe error: {err}")
        return tags if engines else [], md

    langs, max_dim = _get_ocr_executor().submit(_check_winrt).result(timeout=12.0)

    # 4. If an OCR language pack is installed, render light & dark phone-number images via PySide6
    #    and strictly verify end-to-end recognition.
    ocr_verified = "no-lang-pack"
    if langs:
        from PySide6.QtCore import Qt  # type: ignore
        from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # type: ignore

        app = QGuiApplication.instance() or QGuiApplication([])
        _ = app

        def _render(text: str, bg: str, fg: str, w: int = 560, h: int = 96, pt: int = 22) -> bytes:
            img = QImage(w, h, QImage.Format.Format_ARGB32)
            img.fill(QColor(bg))
            p = QPainter(img)
            try:
                p.setPen(QColor(fg))
                p.setFont(QFont("Arial", pt, QFont.Weight.DemiBold))
                p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, text)
            finally:
                p.end()
            return bytes(img.constBits())

        light_bytes = _render("Search: +249 91 301 4126   02:35", "#FFFFFF", "#111827")
        light_phones = [c.phone for c in ocr_bgra_bytes(light_bytes, 560, 96, country_code="249")]
        if "913014126" not in light_phones:
            raise RuntimeError(f"Light-mode WinRT OCR missed +249 91 301 4126; got {light_phones}")

        dark_bytes = _render("Phone:+249 92 888 7777", "#18181B", "#E4E4E7")
        dark_phones = [c.phone for c in ocr_bgra_bytes(invert_bgra_bytes(dark_bytes), 560, 96, country_code="249")]
        if "928887777" not in dark_phones:
            raise RuntimeError(f"Dark-mode inverted WinRT OCR missed +249 92 888 7777; got {dark_phones}")
        ocr_verified = f"ok({','.join(langs)})"

    # 5. Run full scan_screen_detailed smoke pass (must not crash).
    rep = scan_screen_detailed(country_code="249")
    return f"{uia_status} cap={cw}x{ch} max_dim={max_dim} ocr={ocr_verified} scan=[{rep.summary()}]"
