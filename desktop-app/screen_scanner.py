"""Offline Windows screen scanner for automatically detecting visible phone numbers.

Combines fast Win32 window-text inspection (for native softphones/desktop apps) with
Windows 10/11 built-in WinRT OCR (``Windows.Media.Ocr.OcrEngine``) over DWM-composited
GDI ``BitBlt`` captures (for Chrome, Edge, Electron, WhatsApp, WebRTC dialers, PDFs,
and images). Opens ZERO network sockets and never touches the filesystem.

Always excludes windows owned by the current process (ZolTool Desktop itself) so prior
log entries or UI hints can never be recaptured.
"""

from __future__ import annotations

import asyncio
import ctypes
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
import re
import sys
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_ARABIC_INDIC_TRANS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹＋–—−\u00a0",
    "01234567890123456789+--- ",
)
_BIDI_CONTROL_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_SEP = r"[ \t.\-()]{0,3}"

# Sudan (+249) patterns:
# - Exact 9-digit subscriber starting with 9 (or 1 for Sudani/landline fallback),
#   total 12 digits (249 + 9 digits), optional single leading 0 after 249.
# - Supports optional "+" (including "+ 249" and "(+249)"), "00249", bare "249",
#   and RTL trailing "+" (e.g. "249 91 301 4126+").
_SUDAN_PHONE_RE = re.compile(
    rf"(?<!\d)(?<!:)"
    rf"(?P<lead_prefix>(?:\+\s*\(?|\(\s*\+\s*|00\s*|\(\s*)?)"
    rf"249"
    rf"{_SEP}(?P<opt_zero>0{_SEP})?"
    rf"(?P<first>[91])"
    rf"(?P<rest>(?:{_SEP}\d){{8}})"
    rf"(?P<trail_plus>[ \t]*\+(?![ \t]*\d))?"
    rf"(?!\d)(?!:)"
)

_OCR_EXECUTOR_LOCK = threading.Lock()
_OCR_EXECUTOR: Optional[ThreadPoolExecutor] = None
_OCR_TLS = threading.local()
_OCR_TIMEOUT_S = 4.0

# Win32 constants
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_SRCCOPY = 0x00CC0020
_HALFTONE = 4
_BI_RGB = 0
_DIB_RGB_COLORS = 0
_WM_GETTEXT = 0x000D
_WM_GETTEXTLENGTH = 0x000E
_SMTO_ABORTIFHUNG = 0x0002
_MONITOR_DEFAULTTONEAREST = 2
_MAX_WIN32_CONTROLS = 450


@dataclass(frozen=True)
class ScreenPhoneCandidate:
    """A normalized phone number detected on screen."""

    phone: str  # Subscriber digits without country code or '+' (e.g. "913014126")
    raw: str  # Original matched display snippet (e.g. "+249 91 301 4126")
    priority: int  # Lower is higher confidence (1 = +249 9xxxxxxxx)
    source: str  # "win32" | "ocr" | "text"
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


def _clean_scan_text(text: str | None) -> Tuple[str, List[int]]:
    """Normalize digits/punctuation and remove BiDi marks, returning (clean, index_map)."""
    raw = str(text or "").translate(_ARABIC_INDIC_TRANS)
    chars: List[str] = []
    idx_map: List[int] = []
    for i, ch in enumerate(raw):
        if _BIDI_CONTROL_RE.match(ch):
            continue
        chars.append(ch)
        idx_map.append(i)
    return "".join(chars), idx_map


def _build_generic_country_re(cc: str) -> re.Pattern[str]:
    escaped = re.escape(cc)
    return re.compile(
        rf"(?<!\d)(?<!:)"
        rf"(?P<lead_prefix>(?:\+\s*\(?|\(\s*\+\s*|00\s*|\(\s*)?)"
        rf"{escaped}"
        rf"{_SEP}(?P<opt_zero>0{_SEP})?"
        rf"(?P<sub>(?:[1-9])(?:{_SEP}\d){{7,9}})"
        rf"(?P<trail_plus>[ \t]*\+(?![ \t]*\d))?"
        rf"(?!\d)(?!:)"
    )


def _is_adjacent_to_timestamp_or_extra_digits(clean: str, start: int, end: int) -> bool:
    """Reject matches glued to digits or timestamps like '02:49:10'."""
    if start > 0 and (clean[start - 1].isdigit() or clean[start - 1] == ":"):
        return True
    if end < len(clean) and (clean[end].isdigit() or clean[end] == ":"):
        return True
    # Reject bare leading '249' when directly preceded by a colon or decimal point (e.g. '1.249913014126').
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
    """Return list of (candidate, orig_start, orig_end) for all matching numbers in ``text``."""
    cc = re.sub(r"\D", "", str(country_code or "249")) or "249"
    clean, idx_map = _clean_scan_text(text)
    if not clean or len(clean) < len(cc) + 8:
        return []

    results: List[Tuple[ScreenPhoneCandidate, int, int]] = []
    if cc == "249":
        pattern = _SUDAN_PHONE_RE
        for m in pattern.finditer(clean):
            start, end = m.span()
            lead = m.group("lead_prefix") or ""
            trail = m.group("trail_plus") or ""
            has_plus_or_00 = ("+" in lead) or ("+" in trail) or ("00" in lead)

            # Trim trailing whitespace/plus only if a trailing '+' belongs to the NEXT number (e.g. "249913014126 +249...").
            raw_end = end
            if trail:
                rest_after = clean[end:].lstrip(" \t")
                if rest_after.startswith("249") or (rest_after and rest_after[0].isdigit()):
                    trail = ""
                    raw_end = m.start("trail_plus")
                    has_plus_or_00 = ("+" in lead) or ("00" in lead)

            # Avoid starting bare match inside "00249" or longer digits.
            eff_start = start
            if not has_plus_or_00 and eff_start > 0 and clean[eff_start - 1] == "+":
                has_plus_or_00 = True
                eff_start -= 1

            # Reject if a digit immediately follows an optional trailing space? Only reject if NOT a timestamp (e.g. "02:15").
            if _is_adjacent_to_timestamp_or_extra_digits(clean, eff_start, raw_end):
                continue

            # Reject single-digit-group overflow like "+249 91 301 4126 7" (13th digit attached without timestamp/new '+'),
            # while allowing "+249 91 301 4126 02:15" (duration), "+249 91 301 4126 +249..." (second number), or "+249 91 301 4126  249...".
            tail_after = clean[raw_end:]
            if re.match(r"^[ \t]\d{1,2}(?!\s*:)(?![0-9])", tail_after):
                # Allow short trailing call-count / seconds when separated by 2+ spaces, handled above by single-space check.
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
            # Normalize RTL trailing '+' into clean display form "+249..."
            if snippet.endswith("+") and not snippet.startswith("+"):
                snippet = "+" + snippet[:-1].strip()
            orig_start = idx_map[eff_start] if idx_map else eff_start
            orig_end = (idx_map[raw_end - 1] + 1) if (idx_map and raw_end > 0) else raw_end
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
    else:
        pattern = _build_generic_country_re(cc)
        for m in pattern.finditer(clean):
            start, end = m.span()
            lead = m.group("lead_prefix") or ""
            trail = m.group("trail_plus") or ""
            has_plus_or_00 = ("+" in lead) or ("+" in trail) or ("00" in lead)
            if _is_adjacent_to_timestamp_or_extra_digits(clean, start, end):
                continue
            sub = re.sub(r"\D", "", m.group("sub"))
            if not (8 <= len(sub) <= 10):
                continue
            priority = 1 if has_plus_or_00 else 2
            snippet = clean[start:end].strip()
            if snippet.endswith("+") and not snippet.startswith("+"):
                snippet = "+" + snippet[:-1].strip()
            orig_start = idx_map[start] if idx_map else start
            orig_end = (idx_map[end - 1] + 1) if (idx_map and end > 0) else end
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

    Computes the tight union bounding box in physical screen coordinates for each match.
    """
    if not words:
        return []
    safe_scale = scale if scale > 0 else 1.0
    parts: List[str] = []
    word_ranges: List[Tuple[int, int, Tuple[float, float, float, float]]] = []
    cursor = 0
    for idx, (w_text, w_rect) in enumerate(words):
        if idx > 0:
            parts.append(" ")
            cursor += 1
        token = str(w_text or "")
        start = cursor
        parts.append(token)
        cursor += len(token)
        word_ranges.append((start, cursor, w_rect))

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
    # OCR produces tight text-level rectangles; Win32 often returns whole parent control boxes.
    if a.source == "ocr" and b.source != "ocr":
        return a.bbox
    if b.source == "ocr" and a.source != "ocr":
        return b.bbox
    return a.bbox if _bbox_area(a.bbox) <= _bbox_area(b.bbox) else b.bbox


def rank_and_dedupe_candidates(
    candidates: Iterable[ScreenPhoneCandidate],
    *,
    cursor_pos: Optional[Tuple[int, int]] = None,
    country_code: str = "249",
    max_results: int = 4,
) -> List[ScreenPhoneCandidate]:
    """Deduplicate by normalized phone, prefer 9x Sudan mobiles, and rank cleanly."""
    cc = re.sub(r"\D", "", str(country_code or "249")) or "249"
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
            if cand.priority < prev.priority or (cand.priority == prev.priority and cand.source == "win32"):
                best_raw = cand.raw
            best_source = "win32" if ("win32" in (prev.source, cand.source)) else prev.source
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
    if cc == "249":
        mobile_9 = [entry for entry in items if entry[0].phone.startswith("9")]
        if mobile_9:
            items = mobile_9

    cx, cy = cursor_pos if cursor_pos is not None else (None, None)
    near_threshold_sq = 95 * 95

    def _sort_key(entry: Tuple[ScreenPhoneCandidate, int]) -> Tuple[int, int, int, int, int, int]:
        c, order = entry
        near_bucket = 1
        dist_sq = 10**12
        if cx is not None and cy is not None and c.bbox is not None:
            dist_sq = _point_to_bbox_dist_sq(cx, cy, c.bbox)
            if dist_sq <= near_threshold_sq:
                near_bucket = 0
        y_band = (c.bbox[1] // 24) if c.bbox is not None else 10**6
        x_pos = c.bbox[0] if c.bbox is not None else 10**6
        return (c.priority, near_bucket, dist_sq if near_bucket == 0 else 0, y_band, x_pos, order)

    items.sort(key=_sort_key)
    return [entry[0] for entry in items[: max(1, int(max_results))]]


# ---------------------------------------------------------------------------
# Windows-only native screen text & WinRT OCR backend
# ---------------------------------------------------------------------------


def _get_ocr_executor() -> ThreadPoolExecutor:
    global _OCR_EXECUTOR
    with _OCR_EXECUTOR_LOCK:
        if _OCR_EXECUTOR is None:
            _OCR_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zoltool-ocr")
        return _OCR_EXECUTOR


def _ensure_winrt_mta() -> None:
    if getattr(_OCR_TLS, "mta_ready", False):
        return
    try:
        from winrt.runtime import ApartmentType, init_apartment  # type: ignore

        try:
            init_apartment(ApartmentType.MULTI_THREADED)
        except OSError:
            # Already initialized on this worker thread (e.g. RPC_E_CHANGED_MODE).
            pass
    except Exception:
        pass
    _OCR_TLS.mta_ready = True


def _get_ocr_engines() -> Tuple[List[Any], int]:
    """Return ordered WinRT OcrEngine instances (English first, then Arabic/fallback) and max_dim."""
    cached = getattr(_OCR_TLS, "engines", None)
    if cached is not None:
        return cached
    try:
        from winrt.windows.media.ocr import OcrEngine  # type: ignore

        max_dim = int(getattr(OcrEngine, "max_image_dimension", 2600) or 2600)
        engines: List[Any] = []
        seen_tags: set[str] = set()
        available = list(OcrEngine.available_recognizer_languages or [])

        # Prefer English first for crisp LTR '+249' digit recognition, then Arabic for Arabic-Indic digits.
        def _lang_rank(lang: Any) -> Tuple[int, str]:
            tag = str(getattr(lang, "language_tag", "") or "").lower()
            if tag.startswith("en-"):
                return (0, tag)
            if tag == "en":
                return (1, tag)
            if tag.startswith("ar"):
                return (2, tag)
            return (3, tag)

        for lang in sorted(available, key=_lang_rank):
            tag = str(getattr(lang, "language_tag", "") or "").lower()
            if not tag or tag in seen_tags:
                continue
            eng = OcrEngine.try_create_from_language(lang)
            if eng is not None:
                engines.append(eng)
                seen_tags.add(tag)
                if len(engines) >= 2:
                    break

        if not engines:
            prof = OcrEngine.try_create_from_user_profile_languages()
            if prof is not None:
                engines.append(prof)

        result = (engines, max(1024, min(max_dim, 4096)))
    except Exception:
        result = ([], 2600)
    _OCR_TLS.engines = result
    return result


def ocr_available() -> bool:
    """Return True if Windows WinRT OCR is importable and has at least one recognizer language."""
    if sys.platform != "win32":
        return False

    def _probe() -> bool:
        _ensure_winrt_mta()
        engines, _ = _get_ocr_engines()
        return bool(engines)

    try:
        return bool(_get_ocr_executor().submit(_probe).result(timeout=_OCR_TIMEOUT_S))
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

    def _worker() -> List[ScreenPhoneCandidate]:
        _ensure_winrt_mta()
        engines, _ = _get_ocr_engines()
        if not engines:
            return []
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

        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf,
            BitmapPixelFormat.BGRA8,
            int(width),
            int(height),
            BitmapAlphaMode.IGNORE,
        )
        try:
            for engine in engines:
                async def _run(eng: Any = engine) -> Any:
                    return await eng.recognize_async(bitmap)

                ocr_result = asyncio.run(_run())
                found: List[ScreenPhoneCandidate] = []
                for line in list(getattr(ocr_result, "lines", None) or []):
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
                    return found
            return []
        finally:
            try:
                bitmap.close()
            except Exception:
                pass

    try:
        return list(_get_ocr_executor().submit(_worker).result(timeout=_OCR_TIMEOUT_S))
    except Exception:
        return []


def _win32_libs() -> Tuple[Any, Any]:
    """Return private 64-bit-safe (user32, gdi32) WinDLL instances without mutating ctypes.windll."""
    cached = getattr(_OCR_TLS, "win32_libs", None)
    if cached is not None:
        return cached
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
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
    user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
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

    _OCR_TLS.win32_libs = (user32, gdi32)
    return user32, gdi32


def _win32_rects_for_own_pid(user32: Any, own_pid: int) -> List[Tuple[int, int, int, int]]:
    from ctypes import wintypes

    rects: List[Tuple[int, int, int, int]] = []
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) != own_pid:
                return True
            # Skip click-through translucent highlight overlays so rapid repeat scans still read underneath.
            ex_style = int(user32.GetWindowLongW(hwnd, -20))
            if ex_style & 0x00000020:
                return True
            rc = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                if rc.right > rc.left and rc.bottom > rc.top:
                    rects.append((int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)))
        except Exception:
            pass
        return True

    cb = enum_proc_t(_cb)
    user32.EnumWindows(ctypes.cast(cb, ctypes.c_void_p), 0)
    return rects


def _win32_read_window_text(user32: Any, hwnd: int) -> str:
    from ctypes import wintypes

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
    length = min(int(length_res.value), 8192)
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

    user32, _ = _win32_libs()
    found: List[ScreenPhoneCandidate] = []
    visited = [0]

    def _inspect(handle: int) -> None:
        if not user32.IsWindowVisible(handle):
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


def _capture_rect_bgra(
    rect: Tuple[int, int, int, int],
    *,
    mask_rects: Sequence[Tuple[int, int, int, int]] = (),
    max_dim: int = 2600,
) -> Tuple[bytes, int, int, float]:
    """Capture physical desktop rect ``(left, top, right, bottom)`` as top-down BGRA8 bytes."""
    from ctypes import wintypes

    left, top, right, bottom = rect
    src_w = int(right - left)
    src_h = int(bottom - top)
    if src_w < 8 or src_h < 8:
        return b"", 0, 0, 1.0

    longest = max(src_w, src_h)
    if longest * 2 <= max_dim and longest <= 1300:
        scale = 2.0
    elif longest > max_dim:
        scale = max_dim / float(longest)
    else:
        scale = 1.0
    dst_w = max(8, int(round(src_w * scale)))
    dst_h = max(8, int(round(src_h * scale)))

    user32, gdi32 = _win32_libs()
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        return b"", 0, 0, 1.0
    mem_dc = 0
    bmp = 0
    old_bmp = 0
    white_brush = 0
    try:
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmp = gdi32.CreateCompatibleBitmap(screen_dc, dst_w, dst_h)
        if not mem_dc or not bmp:
            return b"", 0, 0, 1.0
        old_bmp = gdi32.SelectObject(mem_dc, bmp)
        if dst_w == src_w and dst_h == src_h:
            ok = gdi32.BitBlt(mem_dc, 0, 0, dst_w, dst_h, screen_dc, left, top, _SRCCOPY)
        else:
            gdi32.SetStretchBltMode(mem_dc, _HALFTONE)
            gdi32.SetBrushOrgEx(mem_dc, 0, 0, None)
            ok = gdi32.StretchBlt(mem_dc, 0, 0, dst_w, dst_h, screen_dc, left, top, src_w, src_h, _SRCCOPY)
        if not ok:
            return b"", 0, 0, 1.0

        # Mask out ZolTool Desktop's own windows so prior logs/hints are invisible to OCR.
        if mask_rects:
            white_brush = gdi32.CreateSolidBrush(0x00FFFFFF)
            if white_brush:
                for ml, mt, mr, mb in mask_rects:
                    il = max(left, ml)
                    it = max(top, mt)
                    ir = min(right, mr)
                    ib = min(bottom, mb)
                    if ir > il and ib > it:
                        fill_rc = wintypes.RECT(
                            int(round((il - left) * scale)),
                            int(round((it - top) * scale)),
                            int(round((ir - left) * scale)),
                            int(round((ib - top) * scale)),
                        )
                        user32.FillRect(mem_dc, ctypes.byref(fill_rc), white_brush)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dst_w
        bmi.bmiHeader.biHeight = -dst_h  # Top-down DIB matching BitmapPixelFormat.BGRA8
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = _BI_RGB

        buf = ctypes.create_string_buffer(dst_w * dst_h * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, dst_h, buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
        if not lines:
            return b"", 0, 0, 1.0
        return buf.raw, dst_w, dst_h, scale
    finally:
        if white_brush:
            gdi32.DeleteObject(white_brush)
        if old_bmp and mem_dc:
            gdi32.SelectObject(mem_dc, old_bmp)
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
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


def _monitor_rect_for_point(user32: Any, px: int, py: int, fallback: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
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


def scan_screen_for_phones(
    country_code: str = "249",
    cursor_pos: Optional[Tuple[int, int]] = None,
) -> List[ScreenPhoneCandidate]:
    """Scan the active Windows window (and cursor monitor if needed) for visible phone numbers."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes

    user32, _ = _win32_libs()
    own_pid = os.getpid()
    vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
    vh = int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
    vrect = (vx, vy, vx + max(1, vw), vy + max(1, vh))

    own_rects = _win32_rects_for_own_pid(user32, own_pid)
    if cursor_pos is None:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            cursor_pos = (int(pt.x), int(pt.y))

    fg = int(user32.GetForegroundWindow() or 0)
    fg_is_own = False
    fg_rect: Optional[Tuple[int, int, int, int]] = None
    if fg:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        fg_is_own = int(pid.value) == own_pid
        if not fg_is_own:
            rc = wintypes.RECT()
            if user32.GetWindowRect(fg, ctypes.byref(rc)):
                fg_rect = _clamp_rect((int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)), vrect)

    found: List[ScreenPhoneCandidate] = []

    # 1. Fast Win32 child-control text scan on foreground non-ZolTool window.
    if fg and not fg_is_own:
        try:
            found.extend(_scan_win32_window(fg, country_code=country_code))
        except Exception:
            pass

    # Query OCR max dimension once.
    def _max_dim_probe() -> int:
        _ensure_winrt_mta()
        _, md = _get_ocr_engines()
        return md

    try:
        max_dim = int(_get_ocr_executor().submit(_max_dim_probe).result(timeout=_OCR_TIMEOUT_S))
    except Exception:
        max_dim = 2600

    # 2. WinRT OCR on foreground non-ZolTool window (covers Chrome/Edge/Electron/WhatsApp/WebRTC).
    if fg_rect is not None:
        bgra, dw, dh, scale = _capture_rect_bgra(fg_rect, mask_rects=own_rects, max_dim=max_dim)
        if bgra:
            found.extend(
                ocr_bgra_bytes(
                    bgra,
                    dw,
                    dh,
                    country_code=country_code,
                    origin_x=fg_rect[0],
                    origin_y=fg_rect[1],
                    scale=scale,
                )
            )

    # 3. Fallback to full cursor monitor (or virtual screen) if nothing matched yet.
    if not found:
        px, py = cursor_pos if cursor_pos is not None else (vx + vw // 2, vy + vh // 2)
        mon_rect = _clamp_rect(_monitor_rect_for_point(user32, px, py, vrect), vrect)
        if mon_rect is not None and mon_rect != fg_rect:
            bgra, dw, dh, scale = _capture_rect_bgra(mon_rect, mask_rects=own_rects, max_dim=max_dim)
            if bgra:
                found.extend(
                    ocr_bgra_bytes(
                        bgra,
                        dw,
                        dh,
                        country_code=country_code,
                        origin_x=mon_rect[0],
                        origin_y=mon_rect[1],
                        scale=scale,
                    )
                )

    return rank_and_dedupe_candidates(found, cursor_pos=cursor_pos, country_code=country_code, max_results=4)
