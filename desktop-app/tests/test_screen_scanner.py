"""Unit tests for offline screen phone-number extraction, ranking, and auto-copy/paste."""

from __future__ import annotations

from pathlib import Path
import sys

DESKTOP_DIR = Path(__file__).resolve().parents[1]
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

from screen_automator import ScreenAutomator, normalize_phone_number
from screen_scanner import (
    ScreenPhoneCandidate,
    extract_candidates_from_ocr_words,
    extract_screen_phone_candidates,
    rank_and_dedupe_candidates,
)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, dt: float) -> None:
        self.now += max(0.0, float(dt))


class _FakeBackend:
    def __init__(self, initial_clipboard: str = "", use_seq: bool = True) -> None:
        self.clipboard = initial_clipboard
        self.seq = 10
        self.use_seq = use_seq
        self.cursor = (400, 300)
        self.hotkeys: list[list[str]] = []
        self.next_copy_text: str | None = None

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def get_screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def get_clipboard_sequence(self) -> int | None:
        return self.seq if self.use_seq else None

    def get_clipboard(self) -> str:
        return self.clipboard

    def set_clipboard(self, text: str) -> None:
        self.clipboard = text
        self.seq += 1

    def hotkey(self, keys: list[str]) -> None:
        self.hotkeys.append(list(keys))
        if list(keys) == ["ctrl", "c"] and self.next_copy_text is not None:
            self.clipboard = self.next_copy_text
            self.seq += 1
            self.next_copy_text = None


def test_extract_sudan_variants() -> None:
    samples = [
        "+249913014126",
        "+249 91 301 4126",
        "+249-913-014-126",
        "(+249) 91 301 4126",
        "+ 249 91 301 4126",
        "＋249\u00a091–301—4126",
        "00249913014126",
        "+249 0913014126",
        "249913014126",
        "249 91 301 4126+",
        "\u200f+\u202a٢٤٩ ٩١ ٣٠١ ٤١٢٦\u202c",
    ]
    for sample in samples:
        found = extract_screen_phone_candidates(sample, country_code="249")
        assert [c.phone for c in found] == ["913014126"], f"Failed on {sample!r}: {found}"


def test_extract_two_numbers_and_ignore_duration() -> None:
    text_same_line = "+249 91 301 4126 +249 92 888 7777  02:35"
    found = extract_screen_phone_candidates(text_same_line, country_code="249")
    assert [(c.phone, c.priority) for c in found] == [("913014126", 1), ("928887777", 1)]

    text_multiline = (
        "Incoming Call  04:18\n"
        "Caller: +249 91 301 4126 02:15\n"
        "Alt: +249 99 111 2233\n"
        "Ext: 104  Date: 2026-12-17\n"
    )
    found_multi = extract_screen_phone_candidates(text_multiline, country_code="249")
    assert [c.phone for c in found_multi] == ["913014126", "991112233"]


def test_reject_short_durations_dates_and_embedded_runs() -> None:
    bad_samples = [
        "",
        "02:35",
        "12:49:30",
        "2026-12-17 09:15:30",
        "123",
        "1045",
        "913014126",
        "0913014126",
        "+24991301412",  # Only 8 subscriber digits
        "+2499130141269",  # 10 subscriber digits
        "1249913014126",  # Embedded inside longer digit run
        "1.249913014126",  # Decimal number
        "+249 91 301 4126 7",  # Trailing overflow digit
        "249:913014126",  # Adjacent to colon
        "+249 51 301 4126",  # Invalid Sudan prefix
    ]
    for sample in bad_samples:
        found = extract_screen_phone_candidates(sample, country_code="249")
        assert found == [], f"Should have rejected {sample!r}, got {found}"


def test_sudan_9x_preferred_over_1x_landline() -> None:
    mixed = [
        ScreenPhoneCandidate("183123456", "+249 18 312 3456", priority=3, source="ocr", bbox=(10, 10, 120, 20)),
        ScreenPhoneCandidate("913014126", "+249 91 301 4126", priority=1, source="ocr", bbox=(10, 60, 120, 20)),
    ]
    ranked = rank_and_dedupe_candidates(mixed, country_code="249")
    assert [c.phone for c in ranked] == ["913014126"]

    only_1x = [ScreenPhoneCandidate("123456789", "+249 12 345 6789", priority=3, source="ocr")]
    assert [c.phone for c in rank_and_dedupe_candidates(only_1x, country_code="249")] == ["123456789"]


def test_rank_dedupe_prefers_ocr_bbox_and_cursor_proximity() -> None:
    cands = [
        ScreenPhoneCandidate("913014126", "+249913014126", priority=1, source="win32", bbox=(0, 0, 800, 600)),
        ScreenPhoneCandidate("913014126", "+249 91 301 4126", priority=1, source="ocr", bbox=(100, 100, 150, 22)),
        ScreenPhoneCandidate("928887777", "+249 92 888 7777", priority=1, source="ocr", bbox=(100, 420, 150, 22)),
        ScreenPhoneCandidate("990001122", "249 99 000 1122", priority=2, source="ocr", bbox=(100, 420, 150, 22)),
    ]
    # Hovering near the second +249 number puts it first, while bare 249 stays behind priority-1 +249.
    ranked = rank_and_dedupe_candidates(cands, cursor_pos=(140, 430), country_code="249")
    assert [c.phone for c in ranked] == ["928887777", "913014126", "990001122"]
    merged_first = next(c for c in ranked if c.phone == "913014126")
    assert merged_first.bbox == (100, 100, 150, 22)
    assert merged_first.source == "win32"


def test_extract_candidates_from_ocr_words_bbox_unscaling() -> None:
    words = [
        ("Caller:", (20.0, 40.0, 80.0, 24.0)),
        ("+249", (110.0, 40.0, 60.0, 24.0)),
        ("91", (180.0, 40.0, 30.0, 24.0)),
        ("301", (220.0, 40.0, 44.0, 24.0)),
        ("4126", (274.0, 42.0, 56.0, 22.0)),
        ("02:15", (360.0, 40.0, 60.0, 24.0)),
    ]
    found = extract_candidates_from_ocr_words(
        words,
        country_code="249",
        origin_x=50,
        origin_y=100,
        scale=2.0,
    )
    assert len(found) == 1
    assert found[0].phone == "913014126"
    # x: 50 + 110/2 = 105, y: 100 + 40/2 = 120, w: (330-110)/2 = 110, h: (64-40)/2 = 12
    assert found[0].bbox == (105, 120, 110, 12)


def test_custom_country_code_extraction() -> None:
    found = extract_screen_phone_candidates("Contact: +20 10 1234 5678", country_code="20")
    assert [c.phone for c in found] == ["1012345678"]


def test_normalize_phone_number_unicode_and_parens() -> None:
    assert normalize_phone_number("(+249) 91 301 4126", "249") == "913014126"
    assert normalize_phone_number("＋249–913–014–126", "249") == "913014126"
    assert normalize_phone_number("249 91 301 4126+", "249") == "913014126"


def test_automator_copy_selection_auto_detect_and_paste_normalize() -> None:
    clock = _FakeClock()
    backend = _FakeBackend(initial_clipboard="old")
    scanner_calls: list[tuple[str, tuple[int, int]]] = []

    def _scanner(cc: str, pos: tuple[int, int]) -> list[ScreenPhoneCandidate]:
        scanner_calls.append((cc, pos))
        return [
            ScreenPhoneCandidate("913014126", "+249 91 301 4126", priority=1, source="ocr", bbox=(10, 20, 120, 20)),
            ScreenPhoneCandidate("928887777", "+249 92 888 7777", priority=1, source="ocr", bbox=(10, 60, 120, 20)),
        ]

    auto = ScreenAutomator(
        backend=backend,
        country_code="249",
        normalize_phone=True,
        sleep_fn=clock.sleep,
        monotonic_fn=clock,
        screen_scanner=_scanner,
    )

    # 1. Nothing selected + auto_detect=True -> scans screen, copies top candidate without +249, returns 2 candidates.
    res = auto.copy_selection(auto_detect=True)
    assert res["ok"] is True
    assert res["text"] == "913014126"
    assert res["source"] == "screen"
    assert res["bbox"] == [10, 20, 120, 20]
    assert len(res["candidates"]) == 2
    assert backend.clipboard == "913014126"
    assert len(scanner_calls) == 1
    assert backend.hotkeys == [["ctrl", "c"]]  # Single brisk Ctrl+C attempt before falling back

    # 2. Active selection present -> uses selection and does NOT call scanner.
    backend.next_copy_text = "Tel: +249 99 444 5555"
    res_sel = auto.copy_selection(auto_detect=True)
    assert res_sel["ok"] is True
    assert res_sel["text"] == "994445555"
    assert res_sel["source"] == "selection"
    assert backend.clipboard == "994445555"
    assert len(scanner_calls) == 1

    # 3. Empty screen scan -> NO_PHONE_ON_SCREEN, clipboard untouched.
    auto_empty = ScreenAutomator(
        backend=backend,
        country_code="249",
        normalize_phone=True,
        sleep_fn=clock.sleep,
        monotonic_fn=clock,
        screen_scanner=lambda _cc, _pos: [],
    )
    res_empty = auto_empty.copy_selection(auto_detect=True)
    assert res_empty["ok"] is False
    assert res_empty["error_code"] == "NO_PHONE_ON_SCREEN"
    assert backend.clipboard == "994445555"

    # 4. Paste with normalize_phone_clipboard=True strips +249 from clipboard phone; leaves plain text alone.
    backend.set_clipboard("+249 91 301 4126")
    auto.paste_text(None, normalize_phone_clipboard=True)
    assert backend.clipboard == "913014126"
    assert backend.hotkeys[-1] == ["ctrl", "v"]

    backend.set_clipboard("Hello world")
    auto.paste_text(None, normalize_phone_clipboard=True)
    assert backend.clipboard == "Hello world"


def test_screen_scanner_has_zero_tcp_udp_sockets() -> None:
    src = (DESKTOP_DIR / "screen_scanner.py").read_text(encoding="utf-8")
    for forbidden in ("import socket", "from socket", "AF_INET", "AF_INET6", "SOCK_STREAM", "SOCK_DGRAM", "127.0.0.1", "0.0.0.0"):
        assert forbidden not in src
