"""Unit tests for offline Bluetooth Classic QR pairing encoder/parser and matrix generation."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import bluetooth_server as bs  # noqa: E402
import qr_pairing as qp  # noqa: E402


def test_normalize_mac_accepts_common_formats_and_rejects_invalid() -> None:
    assert qp.normalize_mac("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"
    assert qp.normalize_mac("AA-BB-CC-DD-EE-FF") == "AA:BB:CC:DD:EE:FF"
    assert qp.normalize_mac("112233445566") == "11:22:33:44:55:66"
    assert qp.normalize_mac(" 0a:1b:2c:3d:4e:5f ") == "0A:1B:2C:3D:4E:5F"

    assert qp.normalize_mac("") is None
    assert qp.normalize_mac(None) is None
    assert qp.normalize_mac("00:00:00:00:00:00") is None
    assert qp.normalize_mac("AA:BB:CC:DD:EE") is None
    assert qp.normalize_mac("GG:BB:CC:DD:EE:FF") is None
    assert qp.normalize_mac("AA:BB:CC:DD:EE:FF:00") is None


def test_build_and_parse_pairing_payload_round_trip() -> None:
    uri = qp.build_pairing_payload("a4:c3:f0:11:22:33", "4829", "Azmi Laptop")
    assert uri.startswith("zoltool://pair?")
    assert "mac=A4:C3:F0:11:22:33" in uri
    assert "pin=4829" in uri

    parsed = qp.parse_pairing_payload(uri)
    assert parsed == qp.QrPairingInfo(mac="A4:C3:F0:11:22:33", pin="4829", name="Azmi Laptop", version=1)

    # Arabic / Unicode PC name with 6-digit PIN and control characters stripped.
    ar_uri = qp.build_pairing_payload("11-22-33-44-55-66", "123456", "لابتوب\tعزمي\n")
    ar_parsed = qp.parse_pairing_payload(ar_uri)
    assert ar_parsed == qp.QrPairingInfo(mac="11:22:33:44:55:66", pin="123456", name="لابتوب عزمي", version=1)

    # Very long name gets cleanly truncated to keep QR compact.
    long_uri = qp.build_pairing_payload("11:22:33:44:55:66", "9999", "X" * 120)
    long_parsed = qp.parse_pairing_payload(long_uri)
    assert long_parsed is not None
    assert len(long_parsed.name) <= qp.MAX_NAME_CHARS


def test_build_and_parse_reject_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        qp.build_pairing_payload("00:00:00:00:00:00", "1234", "PC")
    with pytest.raises(ValueError):
        qp.build_pairing_payload("AA:BB:CC:DD:EE:FF", "12", "PC")
    with pytest.raises(ValueError):
        qp.build_pairing_payload("AA:BB:CC:DD:EE:FF", "1234567", "PC")

    assert qp.parse_pairing_payload("") is None
    assert qp.parse_pairing_payload("https://example.com?mac=AA:BB:CC:DD:EE:FF&pin=1234") is None
    assert qp.parse_pairing_payload("WIFI:T:WPA;S:Home;P:1234;;") is None
    assert qp.parse_pairing_payload("zoltool://pair?v=1&mac=00:00:00:00:00:00&pin=1234") is None
    assert qp.parse_pairing_payload("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=abc1") is None
    assert qp.parse_pairing_payload("zoltool://pair?v=0&mac=AA:BB:CC:DD:EE:FF&pin=1234") is None
    assert qp.parse_pairing_payload("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF") is None
    assert qp.parse_pairing_payload("zoltool://pair?v=1&mac=AA:BB:CC:DD:EE:FF&pin=1234&name=" + "A" * 600) is None


def test_format_pin_spaced() -> None:
    assert qp.format_pin_spaced("4829") == "4  8  2  9"
    assert qp.format_pin_spaced("123456") == "1  2  3  4  5  6"
    assert qp.format_pin_spaced("") == ""


def test_generate_qr_matrix_produces_square_boolean_matrix() -> None:
    payload = qp.build_pairing_payload("AA:BB:CC:DD:EE:FF", "4829", "DESKTOP-ZOL")
    matrix = qp.generate_qr_matrix(payload, error="h")
    assert len(matrix) >= 25
    assert all(len(row) == len(matrix) for row in matrix)
    assert all(isinstance(cell, bool) for row in matrix for cell in row)
    # Top-left finder pattern corner must be dark.
    assert matrix[0][0] is True
    assert matrix[0][-1] is True
    assert matrix[-1][0] is True


def test_qr_pairing_module_uses_no_network_sockets() -> None:
    source = (APP_DIR / "qr_pairing.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "socket" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "socket"
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("AF_INET", "AF_INET6", "SOCK_DGRAM", "SOCK_STREAM")


def test_list_local_bluetooth_radios_non_windows_safe() -> None:
    if sys.platform != "win32":
        assert bs.list_local_bluetooth_radios() == []
