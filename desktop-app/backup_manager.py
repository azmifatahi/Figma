"""Smart JSON backup, rotation, export, and import for ZolTool Desktop.

Uses the exact same unified JSON schema (schemaVersion = 1, format = "zoltool-backup")
as ZolTool Android so backups can be shared and restored seamlessly across devices and users.

Never mutates ``macros.json`` or ``config.json`` during backup, inspection, or failed import,
and always creates a pre-import safety backup before applying any restore/import.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import os
import sys
import threading
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from macro_storage import (
    CustomMacro,
    DesktopConfig,
    MacroStorage,
    _atomic_write_json,
    default_data_dir,
    merge_macro_lists,
    now_ms,
)

BACKUP_FORMAT = "zoltool-backup"
SCHEMA_VERSION = 1
MIN_SUPPORTED_SCHEMA_VERSION = 1
MAX_SUPPORTED_SCHEMA_VERSION = 1

CHANGE_BACKUP_INTERVAL_MS = 3 * 24 * 60 * 60 * 1000  # 3 days
MONTHLY_BACKUP_INTERVAL_MS = 30 * 24 * 60 * 60 * 1000  # 30 days
MAX_BACKUPS = 5

REASON_MANUAL = "manual"
REASON_AUTO_CHANGE_3D = "auto_change_3d"
REASON_AUTO_MONTHLY_30D = "auto_monthly_30d"
REASON_PRE_IMPORT_SAFETY = "pre_import_safety"
REASON_EXPORT = "export"

BACKUP_FILE_PREFIX = "zoltool-backup-"
SAFETY_FILE_PREFIX = "zoltool-safety-"
META_FILENAME = "backup_meta.json"
PRO_VAULT_FILENAME = "pro_vault.json"


class BackupValidationError(ValueError):
    """Raised when an imported backup JSON file fails schema or structural validation."""


@dataclass
class BackupMeta:
    last_backup_at_ms: int = 0
    last_backup_hash: str = ""
    last_backup_name: str = ""
    last_backup_reason: str = ""
    last_check_at_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "lastBackupAtMs": int(self.last_backup_at_ms),
            "lastBackupHash": str(self.last_backup_hash or ""),
            "lastBackupName": str(self.last_backup_name or ""),
            "lastBackupReason": str(self.last_backup_reason or ""),
            "lastCheckAtMs": int(self.last_check_at_ms),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "BackupMeta":
        if not isinstance(data, dict):
            return cls()
        return cls(
            last_backup_at_ms=max(0, int(data.get("lastBackupAtMs") or 0)),
            last_backup_hash=str(data.get("lastBackupHash") or ""),
            last_backup_name=str(data.get("lastBackupName") or ""),
            last_backup_reason=str(data.get("lastBackupReason") or ""),
            last_check_at_ms=max(0, int(data.get("lastCheckAtMs") or 0)),
        )


@dataclass
class BackupEntry:
    path: Path
    name: str
    size_bytes: int
    created_at_ms: int
    created_at_iso: str = ""
    reason: str = REASON_MANUAL
    platform: str = "desktop"
    app_version: str = ""
    is_safety: bool = False


@dataclass
class BackupPreview:
    schema_version: int
    app_version: str
    platform: str
    created_at: str
    reason: str
    desktop_macro_count: int
    phone_macro_count: int
    voice_command_count: int
    scheduled_task_count: int
    has_voice_scroll_config: bool
    has_desktop_settings: bool
    has_android_settings: bool
    checksum_valid: Optional[bool]
    warnings: List[str] = field(default_factory=list)


@dataclass
class ImportResult:
    mode: str
    safety_backup_path: Path
    desktop_macros: List[CustomMacro]
    config: DesktopConfig
    preview: BackupPreview
    settings_applied: bool = False


def default_documents_dir() -> Path:
    """Resolve the user's Documents directory (honoring Windows Known Folders when redirected)."""
    if sys.platform == "win32":
        try:
            import ctypes

            CSIDL_PERSONAL = 5
            SHGFP_TYPE_CURRENT = 0
            buf = ctypes.create_unicode_buffer(1024)
            rc = ctypes.windll.shell32.SHGetFolderPathW(
                None, CSIDL_PERSONAL, None, SHGFP_TYPE_CURRENT, buf
            )
            if rc == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def default_backup_dir() -> Path:
    """Return Documents/ZolTool/Backups (overridable via ZOLTOOL_BACKUP_DIR)."""
    override = os.environ.get("ZOLTOOL_BACKUP_DIR", "").strip()
    if override:
        return Path(override)
    return default_documents_dir() / "ZolTool" / "Backups"


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_data_hash(data: Dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash of backup ``data`` excluding volatile runtime fields."""
    cleaned = copy.deepcopy(data) if isinstance(data, dict) else {}
    tasks = cleaned.get("scheduledTasks")
    if isinstance(tasks, list):
        for task in tasks:
            if isinstance(task, dict):
                task.pop("lastRunAtMs", None)
                task.pop("nextTriggerAtMs", None)
                task.pop("status", None)
                task.pop("lastError", None)
    return hashlib.sha256(_canonical_json(cleaned).encode("utf-8")).hexdigest()


def compute_checksum(data: Dict[str, Any]) -> str:
    """Compute exact SHA-256 checksum of the serialized ``data`` block."""
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def evaluate_auto_backup(
    now_millis: int,
    current_hash: str,
    last_backup_at_ms: int,
    last_backup_hash: str,
    has_user_data: bool = True,
) -> Optional[str]:
    """Return the auto-backup reason if a scheduled backup is due, otherwise ``None``.

    Policy:
      - First backup (no prior timestamp): create immediately once the user has saved data.
      - >= 30 days since last backup: create monthly snapshot even if unchanged.
      - >= 3 days since last backup AND content hash changed: create change snapshot.
      - Otherwise: no backup needed.
    """
    if last_backup_at_ms <= 0:
        return REASON_AUTO_CHANGE_3D if has_user_data else None
    elapsed = max(0, int(now_millis) - int(last_backup_at_ms))
    if elapsed >= MONTHLY_BACKUP_INTERVAL_MS:
        return REASON_AUTO_MONTHLY_30D
    if elapsed >= CHANGE_BACKUP_INTERVAL_MS and current_hash != (last_backup_hash or ""):
        return REASON_AUTO_CHANGE_3D
    return None


def _iso_utc(ms: int) -> str:
    dt = datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_stamp(ms: int) -> str:
    dt = datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc)
    return dt.strftime("%Y%m%d-%H%M%S")


def _merge_dict_items_by_id(
    local_items: Iterable[Dict[str, Any]],
    incoming_items: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for item in local_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            continue
        by_id[item_id] = copy.deepcopy(item)
        if item_id not in order:
            order.append(item_id)
    for item in incoming_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            continue
        existing = by_id.get(item_id)
        if existing is None:
            by_id[item_id] = copy.deepcopy(item)
            order.append(item_id)
        else:
            inc_ts = int(item.get("updatedAt") or 0)
            cur_ts = int(existing.get("updatedAt") or 0)
            if inc_ts > cur_ts:
                by_id[item_id] = copy.deepcopy(item)
    return [by_id[k] for k in order]


def parse_and_validate_backup(raw_text: str) -> Tuple[Dict[str, Any], BackupPreview]:
    """Parse and validate a ZolTool backup JSON string.

    Raises ``BackupValidationError`` on malformed JSON, unsupported ``schemaVersion``,
    or invalid top-level/data structure.
    """
    try:
        payload = json.loads(raw_text)
    except (ValueError, TypeError) as exc:
        raise BackupValidationError(f"Invalid JSON syntax: {exc}") from exc

    if not isinstance(payload, dict):
        raise BackupValidationError("Backup root must be a JSON object.")

    fmt = payload.get("format")
    if fmt is not None and str(fmt) != BACKUP_FORMAT:
        raise BackupValidationError(f"Unsupported backup format: {fmt!r}")

    if "schemaVersion" not in payload:
        raise BackupValidationError("Missing required field: schemaVersion")

    raw_ver = payload.get("schemaVersion")
    if isinstance(raw_ver, bool) or not isinstance(raw_ver, int):
        raise BackupValidationError("schemaVersion must be an integer.")
    if raw_ver < MIN_SUPPORTED_SCHEMA_VERSION or raw_ver > MAX_SUPPORTED_SCHEMA_VERSION:
        raise BackupValidationError(
            f"Unsupported schemaVersion {raw_ver} (supported: {MIN_SUPPORTED_SCHEMA_VERSION}..{MAX_SUPPORTED_SCHEMA_VERSION})."
        )

    data = payload.get("data")
    if not isinstance(data, dict):
        raise BackupValidationError("Missing or invalid 'data' object.")

    list_fields = ("desktopMacros", "phoneMacros", "voiceCommands", "scheduledTasks")
    counts: Dict[str, int] = {}
    warnings: List[str] = []
    for key in list_fields:
        val = data.get(key, [])
        if val is None:
            val = []
        if not isinstance(val, list):
            raise BackupValidationError(f"Field 'data.{key}' must be a JSON array.")
        dict_entries = [x for x in val if isinstance(x, dict)]
        if len(dict_entries) != len(val):
            warnings.append(f"Ignored {len(val) - len(dict_entries)} invalid entries in {key}.")
        counts[key] = len(dict_entries)

    if "superButtons" in data:
        from super_sequences import SuperSequence
        raw = data["superButtons"]
        if not isinstance(raw, list) or len(raw) > 200 or not all(isinstance(x, dict) for x in raw):
            raise BackupValidationError("Invalid compound button list.")
        try:
            parsed = [SuperSequence.from_dict(x) for x in raw]
            if len({x.id for x in parsed}) != len(parsed):
                raise ValueError("Duplicate compound button ID")
        except (ValueError, TypeError, AttributeError) as exc:
            raise BackupValidationError(f"Invalid compound button: {exc}") from exc

    voice_scroll = data.get("voiceScrollConfig")
    if voice_scroll is not None and not isinstance(voice_scroll, dict):
        raise BackupValidationError("Field 'data.voiceScrollConfig' must be a JSON object.")

    settings = data.get("settings", {})
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise BackupValidationError("Field 'data.settings' must be a JSON object.")
    desktop_settings = settings.get("desktop")
    android_settings = settings.get("android")
    if desktop_settings is not None and not isinstance(desktop_settings, dict):
        raise BackupValidationError("Field 'data.settings.desktop' must be a JSON object.")
    if android_settings is not None and not isinstance(android_settings, dict):
        raise BackupValidationError("Field 'data.settings.android' must be a JSON object.")

    checksum_valid: Optional[bool] = None
    expected_sha = str(payload.get("checksumSha256") or "").strip().lower()
    if expected_sha:
        actual_sha = compute_checksum(data).lower()
        checksum_valid = actual_sha == expected_sha
        if not checksum_valid:
            warnings.append("Checksum mismatch (file may have been edited manually).")

    preview = BackupPreview(
        schema_version=raw_ver,
        app_version=str(payload.get("appVersion") or ""),
        platform=str(payload.get("platform") or "unknown"),
        created_at=str(payload.get("createdAt") or ""),
        reason=str(payload.get("reason") or REASON_MANUAL),
        desktop_macro_count=counts["desktopMacros"],
        phone_macro_count=counts["phoneMacros"],
        voice_command_count=counts["voiceCommands"],
        scheduled_task_count=counts["scheduledTasks"],
        has_voice_scroll_config=bool(voice_scroll),
        has_desktop_settings=bool(desktop_settings),
        has_android_settings=bool(android_settings),
        checksum_valid=checksum_valid,
        warnings=warnings,
    )
    return payload, preview


class BackupManager:
    """Manages smart automatic backups, retention rotation, and JSON export/import on Desktop."""

    def __init__(
        self,
        storage: MacroStorage,
        app_version: str = "2.8.3",
        backup_dir: Optional[Path | str] = None,
        data_dir: Optional[Path | str] = None,
        max_backups: int = MAX_BACKUPS,
    ) -> None:
        self.storage = storage
        self.app_version = app_version
        self.data_dir = Path(data_dir) if data_dir is not None else Path(storage.data_dir)
        self.backup_dir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
        self.max_backups = max(1, int(max_backups))
        self.meta_path = self.data_dir / META_FILENAME
        self.pro_vault_path = self.data_dir / PRO_VAULT_FILENAME
        self._lock = threading.Lock()

    def load_meta(self) -> BackupMeta:
        if not self.meta_path.exists():
            return BackupMeta()
        try:
            raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return BackupMeta.from_dict(raw)
        except (OSError, ValueError, TypeError):
            return BackupMeta()

    def save_meta(self, meta: BackupMeta) -> BackupMeta:
        _atomic_write_json(self.meta_path, meta.to_dict())
        return meta

    def load_pro_vault(self) -> Dict[str, Any]:
        """Load optional preserved Android Pro sections (stored separately from macros.json/config.json)."""
        if not self.pro_vault_path.exists():
            return {}
        try:
            raw = json.loads(self.pro_vault_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save_pro_vault(self, vault: Dict[str, Any]) -> None:
        if not vault:
            return
        _atomic_write_json(self.pro_vault_path, vault)

    def build_backup_data(self) -> Tuple[Dict[str, Any], bool]:
        """Build the canonical ``data`` dict and return ``(data, has_user_data)``.

        Strictly read-only with respect to ``macros.json`` and ``config.json``
        (never writes or creates missing config/macros files).
        """
        macros: List[CustomMacro] = []
        if self.storage.macros_path.exists():
            macros = self.storage.load_macros()

        cfg_dict: Dict[str, Any] = {}
        if self.storage.config_path.exists():
            try:
                raw_cfg = json.loads(self.storage.config_path.read_text(encoding="utf-8"))
                if isinstance(raw_cfg, dict):
                    cfg_dict = DesktopConfig.from_dict(raw_cfg).to_dict()
                    cfg_dict.pop("deviceId", None)
            except (OSError, ValueError, TypeError):
                cfg_dict = {}

        vault = self.load_pro_vault()
        phone_macros = vault.get("phoneMacros", []) if isinstance(vault.get("phoneMacros"), list) else []
        voice_commands = vault.get("voiceCommands", []) if isinstance(vault.get("voiceCommands"), list) else []
        scheduled_tasks = vault.get("scheduledTasks", []) if isinstance(vault.get("scheduledTasks"), list) else []
        voice_scroll = vault.get("voiceScrollConfig") if isinstance(vault.get("voiceScrollConfig"), dict) else None
        android_settings = vault.get("androidSettings") if isinstance(vault.get("androidSettings"), dict) else None

        settings_obj: Dict[str, Any] = {}
        if cfg_dict:
            settings_obj["desktop"] = cfg_dict
        if android_settings:
            settings_obj["android"] = android_settings

        data: Dict[str, Any] = {
            "desktopMacros": [m.to_dict() for m in macros],
            "phoneMacros": phone_macros,
            "voiceCommands": voice_commands,
            "scheduledTasks": scheduled_tasks,
            "settings": settings_obj,
        }
        from super_sequences import SuperStorage
        super_store = SuperStorage(self.data_dir / "super_buttons.json")
        super_buttons = super_store.load()
        if super_store.path.exists():
            data["superButtons"] = [item.to_dict() for item in super_buttons]
        if voice_scroll is not None:
            data["voiceScrollConfig"] = voice_scroll

        has_user_data = bool(macros or phone_macros or voice_commands or scheduled_tasks or super_buttons or
                             (android_settings and android_settings.get("keyboardShortcuts")))
        return data, has_user_data

    def build_envelope(self, reason: str = REASON_MANUAL, timestamp_ms: Optional[int] = None) -> Tuple[Dict[str, Any], str]:
        ts = int(timestamp_ms) if timestamp_ms is not None else now_ms()
        data, _ = self.build_backup_data()
        content_hash = compute_data_hash(data)
        envelope = {
            "schemaVersion": SCHEMA_VERSION,
            "format": BACKUP_FORMAT,
            "appVersion": self.app_version,
            "platform": "desktop",
            "createdAt": _iso_utc(ts),
            "createdAtMs": ts,
            "reason": str(reason or REASON_MANUAL),
            "checksumSha256": compute_checksum(data),
            "data": data,
        }
        return envelope, content_hash

    def _unique_backup_path(self, prefix: str, ts_ms: int) -> Path:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = _file_stamp(ts_ms)
        candidate = self.backup_dir / f"{prefix}{stamp}.json"
        if not candidate.exists():
            return candidate
        for suffix in range(1, 1000):
            alt = self.backup_dir / f"{prefix}{stamp}-{ts_ms % 1000:03d}-{suffix}.json"
            if not alt.exists():
                return alt
        return self.backup_dir / f"{prefix}{ts_ms}.json"

    def _is_managed_backup_file(self, path: Path) -> bool:
        return path.is_file() and path.suffix.lower() == ".json" and (
            path.name.startswith(BACKUP_FILE_PREFIX) or path.name.startswith(SAFETY_FILE_PREFIX)
        )

    def _read_entry(self, path: Path) -> BackupEntry:
        stat = path.stat()
        mtime_ms = int(stat.st_mtime * 1000)
        created_ms = mtime_ms
        created_iso = ""
        reason = REASON_PRE_IMPORT_SAFETY if path.name.startswith(SAFETY_FILE_PREFIX) else REASON_MANUAL
        platform = "desktop"
        app_version = ""
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("createdAtMs"), (int, float)) and raw["createdAtMs"] > 0:
                    created_ms = int(raw["createdAtMs"])
                created_iso = str(raw.get("createdAt") or "")
                reason = str(raw.get("reason") or reason)
                platform = str(raw.get("platform") or platform)
                app_version = str(raw.get("appVersion") or "")
        except (OSError, ValueError, TypeError):
            pass
        return BackupEntry(
            path=path,
            name=path.name,
            size_bytes=int(stat.st_size),
            created_at_ms=created_ms,
            created_at_iso=created_iso,
            reason=reason,
            platform=platform,
            app_version=app_version,
            is_safety=path.name.startswith(SAFETY_FILE_PREFIX) or reason == REASON_PRE_IMPORT_SAFETY,
        )

    def list_backups(self) -> List[BackupEntry]:
        """Return managed backup files sorted newest-first."""
        if not self.backup_dir.exists():
            return []
        entries: List[BackupEntry] = []
        try:
            for item in self.backup_dir.iterdir():
                if self._is_managed_backup_file(item):
                    try:
                        entries.append(self._read_entry(item))
                    except OSError:
                        continue
        except OSError:
            return []
        entries.sort(key=lambda e: (e.created_at_ms, e.name), reverse=True)
        return entries

    def enforce_retention(self, keep_paths: Optional[Iterable[Path]] = None) -> List[Path]:
        """Keep at most ``self.max_backups`` newest backups and delete older ones."""
        protected = {Path(p).resolve() for p in (keep_paths or [])}
        entries = self.list_backups()
        if len(entries) <= self.max_backups:
            return []
        deleted: List[Path] = []
        kept_count = 0
        for entry in entries:
            resolved = entry.path.resolve()
            if resolved in protected:
                kept_count += 1
                continue
            if kept_count < self.max_backups:
                kept_count += 1
                continue
            try:
                entry.path.unlink(missing_ok=True)
                deleted.append(entry.path)
            except OSError:
                continue
        return deleted

    def create_backup(
        self,
        reason: str = REASON_MANUAL,
        timestamp_ms: Optional[int] = None,
        update_meta: bool = True,
    ) -> Path:
        """Create an atomic backup JSON file in ``backup_dir`` and enforce the 5-file retention policy."""
        with self._lock:
            ts = int(timestamp_ms) if timestamp_ms is not None else now_ms()
            prefix = SAFETY_FILE_PREFIX if reason == REASON_PRE_IMPORT_SAFETY else BACKUP_FILE_PREFIX
            envelope, content_hash = self.build_envelope(reason=reason, timestamp_ms=ts)
            target = self._unique_backup_path(prefix, ts)
            _atomic_write_json(target, envelope)
            self.enforce_retention(keep_paths=[target])
            if update_meta and reason != REASON_PRE_IMPORT_SAFETY:
                self.save_meta(
                    BackupMeta(
                        last_backup_at_ms=ts,
                        last_backup_hash=content_hash,
                        last_backup_name=target.name,
                        last_backup_reason=reason,
                        last_check_at_ms=ts,
                    )
                )
            return target

    def run_auto_backup_if_due(self, timestamp_ms: Optional[int] = None) -> Optional[Path]:
        """Evaluate the 3-day-changed / 30-day-monthly rule and create a backup if due."""
        ts = int(timestamp_ms) if timestamp_ms is not None else now_ms()
        meta = self.load_meta()
        data, has_user_data = self.build_backup_data()
        current_hash = compute_data_hash(data)
        reason = evaluate_auto_backup(
            now_millis=ts,
            current_hash=current_hash,
            last_backup_at_ms=meta.last_backup_at_ms,
            last_backup_hash=meta.last_backup_hash,
            has_user_data=has_user_data,
        )
        if reason is None:
            meta.last_check_at_ms = ts
            if self.data_dir.exists() or self.meta_path.exists():
                try:
                    self.save_meta(meta)
                except OSError:
                    pass
            return None
        return self.create_backup(reason=reason, timestamp_ms=ts, update_meta=True)

    def export_to_file(self, destination: Path | str, timestamp_ms: Optional[int] = None) -> Path:
        """Export the full backup JSON envelope to a user-chosen path (does not rotate managed backups)."""
        dest = Path(destination)
        envelope, _ = self.build_envelope(reason=REASON_EXPORT, timestamp_ms=timestamp_ms)
        _atomic_write_json(dest, envelope)
        return dest

    def inspect_file(self, source: Path | str) -> Tuple[Dict[str, Any], BackupPreview]:
        """Read and validate a backup JSON file without modifying any local state."""
        src = Path(source)
        try:
            raw_text = src.read_text(encoding="utf-8")
        except OSError as exc:
            raise BackupValidationError(f"Could not read file: {exc}") from exc
        return parse_and_validate_backup(raw_text)

    def copy_saved_backup(self, source: Path | str, destination: Path | str) -> Path:
        """Copy a selected, validated managed backup to a user-chosen sharing location.

        Does not transmit data or change the source backup/retention metadata.
        """
        src, dest = Path(source), Path(destination)
        with self._lock:
            if src.parent.resolve() != self.backup_dir.resolve() or src.is_symlink() or not self._is_managed_backup_file(src):
                raise BackupValidationError("Select a saved backup from the backup manager.")
            if dest.resolve() == src.resolve() or dest.parent.resolve() == self.backup_dir.resolve():
                raise BackupValidationError("Choose a location outside the backup folder.")
            raw = src.read_bytes()
            parse_and_validate_backup(raw.decode("utf-8"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            temp_name = None
            try:
                with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".zoltool-share-", delete=False) as temp:
                    temp_name = temp.name
                    temp.write(raw)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp_name, dest)
            finally:
                if temp_name and os.path.exists(temp_name):
                    os.unlink(temp_name)
            return dest

    def import_from_file(
        self,
        source: Path | str,
        mode: str = "merge",
        apply_settings: bool = True,
        timestamp_ms: Optional[int] = None,
    ) -> ImportResult:
        """Validate, create a mandatory pre-import safety backup, and apply ``merge`` or ``replace``."""
        normalized_mode = str(mode or "merge").strip().lower()
        if normalized_mode not in ("merge", "replace"):
            raise BackupValidationError(f"Invalid import mode: {mode!r} (expected 'merge' or 'replace').")

        # Validate BEFORE creating a safety backup or touching user data.
        payload, preview = self.inspect_file(source)
        data = payload["data"]
        ts = int(timestamp_ms) if timestamp_ms is not None else now_ms()

        # Mandatory safety snapshot before applying changes.
        safety_path = self.create_backup(
            reason=REASON_PRE_IMPORT_SAFETY,
            timestamp_ms=ts,
            update_meta=False,
        )

        # Older backups do not contain this field and must not erase newer buttons.
        if "superButtons" in data:
            from super_sequences import SuperSequence, SuperStorage
            super_store = SuperStorage(self.data_dir / "super_buttons.json")
            incoming = [SuperSequence.from_dict(x) for x in data["superButtons"]]
            if normalized_mode == "merge":
                by_id = {x.id: x for x in super_store.load()}
                by_id.update({x.id: x for x in incoming})
                incoming = list(by_id.values())
            super_store.save(incoming)

        # 1. Desktop macros
        raw_macros = [m for m in (data.get("desktopMacros") or []) if isinstance(m, dict)]
        incoming_macros = [CustomMacro.from_dict(m) for m in raw_macros]
        current_macros = self.storage.load_macros()
        if normalized_mode == "merge":
            resulting_macros = merge_macro_lists(current_macros, incoming_macros)
        else:
            resulting_macros = incoming_macros
        saved_macros = self.storage.save_macros(resulting_macros)

        # 2. Desktop settings (preserve current PIN if incoming PIN is missing/invalid; in merge keep existing PIN)
        current_cfg = self.storage.load_config()
        resulting_cfg = copy.deepcopy(current_cfg)
        settings_applied = False
        settings_block = data.get("settings") or {}
        incoming_desktop_cfg = settings_block.get("desktop") if isinstance(settings_block, dict) else None
        if apply_settings and isinstance(incoming_desktop_cfg, dict) and incoming_desktop_cfg:
            if normalized_mode == "merge":
                merged_dict = current_cfg.to_dict()
                for k, v in incoming_desktop_cfg.items():
                    if k in ("pin", "deviceId", "device_id"):
                        continue  # Never silently overwrite active pairing PIN or machine-local deviceId.
                    if v is not None:
                        merged_dict[k] = v
                resulting_cfg = DesktopConfig.from_dict(merged_dict)
            else:
                merged_dict = copy.deepcopy(incoming_desktop_cfg)
                merged_dict.pop("device_id", None)
                merged_dict["deviceId"] = current_cfg.device_id
                if not str(merged_dict.get("pin") or "").strip():
                    merged_dict["pin"] = current_cfg.pin
                resulting_cfg = DesktopConfig.from_dict(merged_dict)
            self.storage.save_config(resulting_cfg)
            settings_applied = True

        # 3. Preserve Android Pro sections in isolated pro_vault.json (never polluting macros.json/config.json)
        vault = self.load_pro_vault()
        new_vault = copy.deepcopy(vault) if normalized_mode == "merge" else {}
        for section in ("phoneMacros", "voiceCommands", "scheduledTasks"):
            inc_list = [x for x in (data.get(section) or []) if isinstance(x, dict)]
            if normalized_mode == "merge":
                cur_list = vault.get(section, []) if isinstance(vault.get(section), list) else []
                combined = _merge_dict_items_by_id(cur_list, inc_list)
                if combined:
                    new_vault[section] = combined
            elif inc_list:
                new_vault[section] = inc_list
        if isinstance(data.get("voiceScrollConfig"), dict):
            new_vault["voiceScrollConfig"] = copy.deepcopy(data["voiceScrollConfig"])
        if isinstance(vault.get("androidSettings"), dict):
            # A desktop-only or older backup cannot remove phone-only settings.
            new_vault["androidSettings"] = copy.deepcopy(vault["androidSettings"])
        if isinstance(settings_block, dict) and isinstance(settings_block.get("android"), dict):
            incoming_android = copy.deepcopy(settings_block["android"])
            old_android = vault.get("androidSettings", {})
            if isinstance(old_android, dict):
                if normalized_mode == "merge":
                    merged_android = copy.deepcopy(old_android)
                    merged_android.update(incoming_android)
                    old_shortcuts = old_android.get("keyboardShortcuts")
                    new_shortcuts = incoming_android.get("keyboardShortcuts")
                    if isinstance(old_shortcuts, list) and isinstance(new_shortcuts, list):
                        by_label = {item["label"].strip(): copy.deepcopy(item)
                                    for item in old_shortcuts if isinstance(item, dict)
                                    and isinstance(item.get("label"), str) and item["label"].strip()}
                        for item in new_shortcuts:
                            if not isinstance(item, dict) or not isinstance(item.get("label"), str):
                                continue
                            label = item["label"].strip()
                            if label and (label in by_label or len(by_label) < 12):
                                by_label[label] = copy.deepcopy(item)
                        merged_android["keyboardShortcuts"] = list(by_label.values())[:12]
                    incoming_android = merged_android
                elif "keyboardShortcuts" not in incoming_android and "keyboardShortcuts" in old_android:
                    # Backups predating shortcuts must not silently erase them.
                    incoming_android["keyboardShortcuts"] = copy.deepcopy(old_android["keyboardShortcuts"])
            new_vault["androidSettings"] = incoming_android
        if new_vault:
            self.save_pro_vault(new_vault)

        return ImportResult(
            mode=normalized_mode,
            safety_backup_path=safety_path,
            desktop_macros=saved_macros,
            config=resulting_cfg,
            preview=preview,
            settings_applied=settings_applied,
        )
