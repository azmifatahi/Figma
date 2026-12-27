"""JSON persistence for ZolTool Desktop macros & config, plus bidirectional sync helpers."""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

APP_DIR_NAME = "ZolTool"
PIN_REGEX = re.compile(r"^\d{4,6}$")
DEVICE_ID_REGEX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{3,127}$")
HEX_COLOR_REGEX = re.compile(r"^#[0-9A-Fa-f]{6}$")

MACRO_COLOR_PALETTE: Tuple[str, ...] = (
    "#4F46E5",
    "#0891B2",
    "#059669",
    "#D97706",
    "#DC2626",
    "#7C3AED",
    "#DB2777",
    "#334155",
)

ACTION_TYPES: Tuple[str, ...] = (
    "CLICK",
    "DOUBLE_CLICK",
    "RIGHT_CLICK",
    "DRAG",
    "WAIT",
    "COPY_SELECTION",
    "PASTE_TEXT",
    "TYPE_TEXT",
    "HOTKEY",
    "SCROLL",
)

_ACTION_ALIASES: Dict[str, str] = {
    "CLICK": "CLICK",
    "LEFT_CLICK": "CLICK",
    "DOUBLE_CLICK": "DOUBLE_CLICK",
    "RIGHT_CLICK": "RIGHT_CLICK",
    "DRAG": "DRAG",
    "WAIT": "WAIT",
    "DELAY": "WAIT",
    "SLEEP": "WAIT",
    "COPY_SELECTION": "COPY_SELECTION",
    "COPY_PHONE": "COPY_SELECTION",
    "COPY": "COPY_SELECTION",
    "PASTE_TEXT": "PASTE_TEXT",
    "PASTE_CLIPBOARD": "PASTE_TEXT",
    "PASTE_LAST_COPIED": "PASTE_TEXT",
    "PASTE": "PASTE_TEXT",
    "TYPE_TEXT": "TYPE_TEXT",
    "TYPE": "TYPE_TEXT",
    "HOTKEY": "HOTKEY",
    "KEY": "HOTKEY",
    "SCROLL": "SCROLL",
}

_LEGACY_HOTKEY_MAP: Dict[str, str] = {
    "OPEN_DETAILS": "ctrl+tab",
    "BACK_TO_CALL": "ctrl+shift+tab",
}


def now_ms() -> int:
    return int(time.time() * 1000)


def is_valid_pin(pin: str) -> bool:
    return bool(PIN_REGEX.fullmatch(str(pin or "").strip()))


def generate_device_id() -> str:
    return str(uuid.uuid4())


def normalize_device_id(value: Any) -> str:
    cleaned = str(value or "").strip()
    return cleaned if DEVICE_ID_REGEX.fullmatch(cleaned) else ""


def generate_pin(length: int = 4) -> str:
    digits = max(4, min(6, int(length)))
    return "".join(str(secrets.randbelow(10)) for _ in range(digits))


def normalize_action_type(raw: str | None) -> Tuple[str, Optional[str]]:
    """Return (canonical_action_type, optional_legacy_hotkey_text)."""
    key = str(raw or "CLICK").strip().upper()
    if key in _LEGACY_HOTKEY_MAP:
        return "HOTKEY", _LEGACY_HOTKEY_MAP[key]
    return _ACTION_ALIASES.get(key, "CLICK"), None


def normalize_color_hex(raw: str | None) -> str:
    val = str(raw or "").strip()
    if HEX_COLOR_REGEX.fullmatch(val):
        return val.upper()
    return MACRO_COLOR_PALETTE[0]


def default_data_dir() -> Path:
    """Return a persistent, writable user data directory that survives EXE updates."""
    env_override = os.environ.get("ZOLTOOL_DATA_DIR", "").strip()
    if env_override:
        return Path(env_override)
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.flag").exists():
            return exe_dir / "data"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / APP_DIR_NAME.lower()


@dataclass
class MacroStep:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    type: str = "CLICK"
    x: int = 0
    y: int = 0
    text: str = ""
    scroll_dx: int = 0
    scroll_dy: int = 0
    delay_ms: int = 0
    keys: List[str] = field(default_factory=list)
    label: str = ""
    end_x: int = 0
    end_y: int = 0

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "id": self.id or str(uuid.uuid4()),
            "type": self.type,
            "x": int(self.x),
            "y": int(self.y),
            "text": str(self.text or ""),
            "scrollDx": int(self.scroll_dx),
            "scrollDy": int(self.scroll_dy),
            "delayMs": max(0, int(self.delay_ms)),
        }
        if self.type == "DRAG":
            payload["endX"] = int(self.end_x)
            payload["endY"] = int(self.end_y)
        if self.keys:
            payload["keys"] = [str(k) for k in self.keys if str(k).strip()]
        if self.label:
            payload["label"] = str(self.label)
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MacroStep":
        raw_type = str(data.get("type") or "CLICK").strip().upper()
        action, legacy_hotkey = normalize_action_type(raw_type)
        if "delayMs" in data:
            raw_delay = int(round(float(data.get("delayMs") or 0)))
        elif "delay_ms" in data:
            raw_delay = int(round(float(data.get("delay_ms") or 0)))
        elif "delaySeconds" in data:
            raw_delay = int(round(float(data.get("delaySeconds") or 0) * 1000))
        elif "delay_seconds" in data:
            raw_delay = int(round(float(data.get("delay_seconds") or 0) * 1000))
        else:
            raw_delay = 0

        text = str(data.get("text") or "")
        if raw_type in ("PASTE_CLIPBOARD", "PASTE_LAST_COPIED"):
            text = ""
        raw_keys = data.get("keys")
        keys = [str(k).strip() for k in raw_keys if str(k).strip()] if isinstance(raw_keys, list) else []
        if legacy_hotkey and not text and not keys:
            text = legacy_hotkey
        if action == "HOTKEY" and not text and keys:
            text = "+".join(keys)

        return cls(
            id=str(data.get("id") or "").strip() or str(uuid.uuid4()),
            type=action,
            x=int(round(float(data.get("x") or 0))),
            y=int(round(float(data.get("y") or 0))),
            text=text,
            scroll_dx=int(round(float(data.get("scrollDx", data.get("scroll_dx", data.get("dx", 0))) or 0))),
            scroll_dy=int(round(float(data.get("scrollDy", data.get("scroll_dy", data.get("dy", 0))) or 0))),
            delay_ms=max(0, raw_delay),
            keys=keys,
            label=str(data.get("label") or ""),
            end_x=int(round(float(data.get("endX", data.get("end_x", 0)) or 0))),
            end_y=int(round(float(data.get("endY", data.get("end_y", 0)) or 0))),
        )


@dataclass
class CustomMacro:
    name: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    color_hex: str = MACRO_COLOR_PALETTE[0]
    show_on_overlay: bool = True
    mode: str = "single"
    steps: List[MacroStep] = field(default_factory=lambda: [MacroStep()])
    updated_at: int = field(default_factory=now_ms)
    start_scroll: str = "none"  # none | top | bottom

    def total_delay_ms(self) -> int:
        return sum(max(0, int(s.delay_ms)) for s in self.steps)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id or str(uuid.uuid4()),
            "name": str(self.name or "Macro").strip() or "Macro",
            "colorHex": normalize_color_hex(self.color_hex),
            "showOnOverlay": bool(self.show_on_overlay),
            "startScroll": self.start_scroll if self.start_scroll in ("top", "bottom") else "none",
            "mode": "macro" if (self.mode == "macro" or len(self.steps) > 1) else "single",
            "updatedAt": int(self.updated_at or now_ms()),
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CustomMacro":
        raw_steps = data.get("steps")
        steps: List[MacroStep] = []
        if isinstance(raw_steps, list):
            for item in raw_steps:
                if isinstance(item, dict):
                    steps.append(MacroStep.from_dict(item))
        if not steps:
            steps = [MacroStep()]
        raw_mode = str(data.get("mode") or "").strip().lower()
        mode = "macro" if (raw_mode == "macro" or (not raw_mode and len(steps) > 1)) else "single"
        return cls(
            id=str(data.get("id") or "").strip() or str(uuid.uuid4()),
            name=str(data.get("name") or "Macro").strip() or "Macro",
            color_hex=normalize_color_hex(data.get("colorHex", data.get("color_hex"))),
            show_on_overlay=bool(data.get("showOnOverlay", data.get("show_on_overlay", True))),
            start_scroll=data.get("startScroll", "none") if data.get("startScroll") in ("top", "bottom") else "none",
            mode=mode,
            steps=steps,
            updated_at=int(data.get("updatedAt", data.get("updated_at", now_ms())) or 0),
        )


@dataclass
class DesktopConfig:
    device_id: str = field(default_factory=generate_device_id)
    pin: str = field(default_factory=lambda: generate_pin(4))
    language: str = "en"
    theme: str = "dark"
    country_code: str = "249"
    normalize_phone: bool = True
    bluetooth_mode: str = "auto"  # auto | rfcomm | com
    com_port: str = ""
    minimize_to_tray: bool = True
    show_macro_hud: bool = False
    show_scan_highlight: bool = False
    check_updates_on_start: bool = True
    mouse_sensitivity: float = 1.0
    auto_rotate_pin: bool = True
    genesys: Dict[str, Any] = field(default_factory=dict)
    super_recovery_beta: bool = False
    text_snippets: Dict[str, str] = field(default_factory=dict)
    text_snippet_clicks: Dict[str, Any] = field(default_factory=dict)
    macro_shortcut_mode: str = "off"
    macro_shortcut_mode_configured: bool = False
    macro_shortcuts: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "deviceId": normalize_device_id(self.device_id) or generate_device_id(),
            "pin": self.pin if is_valid_pin(self.pin) else generate_pin(4),
            "language": "ar" if str(self.language).lower().startswith("ar") else "en",
            "theme": "light" if str(self.theme).lower() == "light" else "dark",
            "countryCode": re.sub(r"\D", "", str(self.country_code or "249")) or "249",
            "normalizePhone": bool(self.normalize_phone),
            "bluetoothMode": self.bluetooth_mode if self.bluetooth_mode in ("auto", "rfcomm", "com") else "auto",
            "comPort": str(self.com_port or "").strip(),
            "minimizeToTray": bool(self.minimize_to_tray),
            "showMacroHud": bool(self.show_macro_hud),
            "showScanHighlight": bool(self.show_scan_highlight),
            "checkUpdatesOnStart": bool(self.check_updates_on_start),
            "mouseSensitivity": max(0.25, min(4.0, float(self.mouse_sensitivity or 1.0))),
            "autoRotatePin": bool(self.auto_rotate_pin),
            "genesys": dict(self.genesys) if isinstance(self.genesys, dict) else {},
            "superRecoveryBeta": bool(self.super_recovery_beta),
            "textSnippets": dict(self.text_snippets),
            "textSnippetClicks": copy.deepcopy(self.text_snippet_clicks),
            "macroShortcutModeConfigured": bool(self.macro_shortcut_mode_configured),
            "macroShortcutMode": self.macro_shortcut_mode if self.macro_shortcut_mode in ("off", "f8", "outside", "anywhere") else "off",
            "macroShortcuts": {str(k): str(v)[:24] for k, v in self.macro_shortcuts.items() if str(k) and str(v).strip()} if isinstance(self.macro_shortcuts, dict) else {},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DesktopConfig":
        raw_device_id = data.get("deviceId", data.get("device_id", ""))
        device_id = normalize_device_id(raw_device_id) or generate_device_id()
        raw_pin = str(data.get("pin") or "").strip()
        pin = raw_pin if is_valid_pin(raw_pin) else generate_pin(4)
        bt_mode = str(data.get("bluetoothMode", data.get("bluetooth_mode", "auto")) or "auto").lower()
        if bt_mode not in ("auto", "rfcomm", "com"):
            bt_mode = "auto"
        return cls(
            device_id=device_id,
            pin=pin,
            language="ar" if str(data.get("language", "en")).lower().startswith("ar") else "en",
            theme="light" if str(data.get("theme", "dark")).lower() == "light" else "dark",
            country_code=re.sub(r"\D", "", str(data.get("countryCode", data.get("country_code", "249")))) or "249",
            normalize_phone=bool(data.get("normalizePhone", data.get("normalize_phone", True))),
            bluetooth_mode=bt_mode,
            com_port=str(data.get("comPort", data.get("com_port", "")) or "").strip(),
            minimize_to_tray=bool(data.get("minimizeToTray", data.get("minimize_to_tray", True))),
            show_macro_hud=bool(data.get("showMacroHud", data.get("show_macro_hud", False))),
            show_scan_highlight=bool(data.get("showScanHighlight", data.get("show_scan_highlight", False))),
            check_updates_on_start=bool(data.get("checkUpdatesOnStart", data.get("check_updates_on_start", True))),
            mouse_sensitivity=max(
                0.25,
                min(4.0, float(data.get("mouseSensitivity", data.get("mouse_sensitivity", 1.0)) or 1.0)),
            ),
            auto_rotate_pin=bool(data.get("autoRotatePin", data.get("auto_rotate_pin", True))),
            genesys=dict(data["genesys"]) if isinstance(data.get("genesys"), dict) else {},
            super_recovery_beta=data.get("superRecoveryBeta") is True,
            text_snippets={str(k): v for k, v in data.get("textSnippets", {}).items()
                           if str(k).startswith("__text__:") and isinstance(v, str)}
                           if isinstance(data.get("textSnippets"), dict) else {},
            text_snippet_clicks=copy.deepcopy(data.get("textSnippetClicks", {})) if isinstance(data.get("textSnippetClicks"), dict) else {},
            macro_shortcut_mode_configured=bool(data.get("macroShortcutModeConfigured", data.get("macroShortcutMode") in ("f8", "outside", "anywhere"))),
            macro_shortcut_mode=str(data.get("macroShortcutMode", "off")) if data.get("macroShortcutMode") in ("off", "f8", "outside", "anywhere") else "off",
            macro_shortcuts={str(k): str(v)[:24] for k, v in data.get("macroShortcuts", {}).items() if str(k) and isinstance(v, str) and v.strip()} if isinstance(data.get("macroShortcuts"), dict) else {},
        )


def _atomic_write_json(path: Path, payload: Any, retries: int = 5) -> None:
    """Atomically write JSON using a unique temp file and brief retries for Windows AV/OneDrive locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(serialized)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        last_err: Optional[OSError] = None
        for attempt in range(max(1, int(retries))):
            try:
                os.replace(tmp_path, path)
                last_err = None
                break
            except (PermissionError, OSError) as exc:
                last_err = exc
                if attempt + 1 < max(1, int(retries)):
                    time.sleep(0.03 * (2 ** attempt))
        if last_err is not None:
            raise last_err
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _read_text_with_retry(path: Path, retries: int = 3) -> str:
    last_err: Optional[OSError] = None
    for attempt in range(max(1, int(retries))):
        try:
            return path.read_text(encoding="utf-8")
        except (PermissionError, OSError) as exc:
            last_err = exc
            if attempt + 1 < max(1, int(retries)):
                time.sleep(0.03 * (2 ** attempt))
    assert last_err is not None
    raise last_err


def merge_macro_lists(local: Iterable[CustomMacro], remote: Iterable[CustomMacro]) -> List[CustomMacro]:
    """Merge local and remote macros by ID using Last-Write-Wins on updated_at."""
    by_id: Dict[str, CustomMacro] = {}
    order: List[str] = []

    for item in local:
        cloned = copy.deepcopy(item)
        by_id[cloned.id] = cloned
        if cloned.id not in order:
            order.append(cloned.id)

    for item in remote:
        cloned = copy.deepcopy(item)
        existing = by_id.get(cloned.id)
        if existing is None:
            by_id[cloned.id] = cloned
            order.append(cloned.id)
        elif cloned.updated_at > existing.updated_at:
            by_id[cloned.id] = cloned

    return [by_id[mid] for mid in order]


class MacroStorage:
    """Thread-safe-friendly JSON persistence for macros.json and config.json."""

    def __init__(self, data_dir: Optional[Path | str] = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else default_data_dir()
        self.macros_path = self.data_dir / "macros.json"
        self.config_path = self.data_dir / "config.json"
        self._lock = threading.RLock()

    def _quarantine_corrupt_file(self, path: Path) -> None:
        try:
            if path.exists():
                backup = path.with_name(f"{path.name}.corrupt-{now_ms()}.bak")
                shutil.copy2(path, backup)
        except OSError:
            pass

    def load_config(self) -> DesktopConfig:
        with self._lock:
            if not self.config_path.exists():
                cfg = DesktopConfig()
                self.save_config(cfg)
                return cfg
            try:
                raw_text = _read_text_with_retry(self.config_path)
            except OSError:
                # Never overwrite config.json on a transient OS/antivirus lock; return in-memory defaults.
                return DesktopConfig()
            try:
                raw = json.loads(raw_text)
                if not isinstance(raw, dict):
                    raise ValueError("config.json must contain a JSON object")
                cfg = DesktopConfig.from_dict(raw)
                raw_device_id = raw.get("deviceId", raw.get("device_id", ""))
                if not is_valid_pin(str(raw.get("pin", ""))) or not normalize_device_id(raw_device_id):
                    try:
                        self.save_config(cfg)
                    except OSError:
                        pass
                return cfg
            except (ValueError, TypeError):
                self._quarantine_corrupt_file(self.config_path)
                cfg = DesktopConfig()
                try:
                    self.save_config(cfg)
                except OSError:
                    pass
                return cfg

    def save_config(self, config: DesktopConfig) -> DesktopConfig:
        with self._lock:
            _atomic_write_json(self.config_path, config.to_dict())
            return config

    def load_macros(self) -> List[CustomMacro]:
        with self._lock:
            if not self.macros_path.exists():
                return []
            try:
                raw_text = _read_text_with_retry(self.macros_path)
            except OSError:
                return []
            try:
                raw = json.loads(raw_text)
                items = raw.get("macros", []) if isinstance(raw, dict) else raw
                if not isinstance(items, list):
                    return []
                return [CustomMacro.from_dict(entry) for entry in items if isinstance(entry, dict)]
            except (ValueError, TypeError):
                return []

    def save_macros(self, macros: Iterable[CustomMacro]) -> List[CustomMacro]:
        with self._lock:
            items = [copy.deepcopy(m) for m in macros]
            _atomic_write_json(
                self.macros_path,
                {"version": 2, "updatedAt": now_ms(), "macros": [m.to_dict() for m in items]},
            )
            return items

    def get_macro(self, macro_id: str) -> Optional[CustomMacro]:
        for macro in self.load_macros():
            if macro.id == macro_id:
                return macro
        return None

    def upsert_macro(self, macro: CustomMacro) -> List[CustomMacro]:
        with self._lock:
            macros = self.load_macros()
            updated = copy.deepcopy(macro)
            updated.updated_at = now_ms()
            for idx, existing in enumerate(macros):
                if existing.id == updated.id:
                    macros[idx] = updated
                    return self.save_macros(macros)
            macros.append(updated)
            return self.save_macros(macros)

    def delete_macro(self, macro_id: str) -> List[CustomMacro]:
        with self._lock:
            macros = [m for m in self.load_macros() if m.id != macro_id]
            return self.save_macros(macros)

    def duplicate_macro(self, macro_id: str) -> List[CustomMacro]:
        with self._lock:
            macros = self.load_macros()
            for idx, orig in enumerate(macros):
                if orig.id == macro_id:
                    clone = copy.deepcopy(orig)
                    clone.id = str(uuid.uuid4())
                    clone.name = f"{orig.name} (2)"
                    clone.updated_at = now_ms()
                    for step in clone.steps:
                        step.id = str(uuid.uuid4())
                    macros.insert(idx + 1, clone)
                    break
            return self.save_macros(macros)

    def move_macro(self, from_index: int, to_index: int) -> List[CustomMacro]:
        with self._lock:
            macros = self.load_macros()
            if 0 <= from_index < len(macros) and 0 <= to_index < len(macros) and from_index != to_index:
                item = macros.pop(from_index)
                macros.insert(to_index, item)
                return self.save_macros(macros)
            return macros

    def apply_remote_sync(
        self,
        raw_macros: Any,
        mode: str = "replace",
    ) -> Tuple[List[CustomMacro], bool]:
        """Apply an incoming SYNC_MACROS list. Returns (resulting_macros, should_reply_replace)."""
        with self._lock:
            if not isinstance(raw_macros, list):
                return self.load_macros(), False
            incoming = [CustomMacro.from_dict(item) for item in raw_macros if isinstance(item, dict)]
            if str(mode).lower() == "merge":
                merged = merge_macro_lists(self.load_macros(), incoming)
                saved = self.save_macros(merged)
                return saved, True
            saved = self.save_macros(incoming)
            return saved, False

    def resolve_phone_sync(
        self,
        raw_macros: Any,
        *,
        mode: str,
        expected_device_id: str,
        incoming_device_id: str = "",
    ) -> Tuple[List[CustomMacro], bool, bool]:
        """Enforce laptop-authoritative macro sync for incoming phone SYNC_MACROS frames.

        Returns ``(macros, accepted, should_push_authoritative)``. Only explicit
        ``replace`` updates stamped with this laptop's exact ``deviceId`` (edits made
        by the user during the active session) are persisted. Legacy ``merge`` requests
        and missing/mismatched ``deviceId`` payloads are ignored without mutating
        ``macros.json`` so deleted or other-laptop macros can never be resurrected.
        """
        with self._lock:
            expected = normalize_device_id(expected_device_id)
            incoming_id = normalize_device_id(incoming_device_id)
            norm_mode = str(mode or "").strip().lower()
            if not expected or not incoming_id or incoming_id != expected:
                return self.load_macros(), False, True
            if norm_mode != "replace":
                return self.load_macros(), False, True
            if not isinstance(raw_macros, list):
                return self.load_macros(), False, True
            incoming = [CustomMacro.from_dict(item) for item in raw_macros if isinstance(item, dict)]
            saved = self.save_macros(incoming)
            return saved, True, False

    @staticmethod
    def build_sync_payload(
        macros: Iterable[CustomMacro],
        mode: str = "replace",
        device_id: str = "",
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "type": "SYNC_MACROS",
            "mode": "merge" if mode == "merge" else "replace",
            "macros": [m.to_dict() for m in macros],
            "updatedAt": now_ms(),
        }
        clean_id = normalize_device_id(device_id)
        if clean_id:
            payload["deviceId"] = clean_id
        return payload
