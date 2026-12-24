"""Tests for ZolTool Desktop smart backup, retention policy, and JSON export/import."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DESKTOP_DIR = Path(__file__).resolve().parent.parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

from backup_manager import (
    BACKUP_FORMAT,
    CHANGE_BACKUP_INTERVAL_MS,
    MAX_BACKUPS,
    MONTHLY_BACKUP_INTERVAL_MS,
    REASON_AUTO_CHANGE_3D,
    REASON_AUTO_MONTHLY_30D,
    REASON_MANUAL,
    REASON_PRE_IMPORT_SAFETY,
    SCHEMA_VERSION,
    BackupManager,
    BackupValidationError,
    compute_data_hash,
    evaluate_auto_backup,
    parse_and_validate_backup,
)
from macro_storage import CustomMacro, DesktopConfig, MacroStep, MacroStorage

DAY_MS = 24 * 60 * 60 * 1000
BASE_TS = 1_765_000_000_000


def _make_env(tmp_path: Path):
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "Documents" / "ZolTool" / "Backups"
    storage = MacroStorage(data_dir=data_dir)
    mgr = BackupManager(storage=storage, app_version="2.4.0", backup_dir=backup_dir, data_dir=data_dir)
    return storage, mgr, data_dir, backup_dir


def test_evaluate_auto_backup_policy():
    h1 = "aaa"
    h2 = "bbb"
    # No prior backup: wait if empty, trigger once user has data.
    assert evaluate_auto_backup(BASE_TS, h1, 0, "", has_user_data=False) is None
    assert evaluate_auto_backup(BASE_TS, h1, 0, "", has_user_data=True) == REASON_AUTO_CHANGE_3D

    # < 3 days: never trigger even if changed.
    assert evaluate_auto_backup(BASE_TS + 2 * DAY_MS, h2, BASE_TS, h1) is None

    # >= 3 days and unchanged (< 30 days): no backup.
    assert evaluate_auto_backup(BASE_TS + 3 * DAY_MS, h1, BASE_TS, h1) is None
    assert evaluate_auto_backup(BASE_TS + 29 * DAY_MS, h1, BASE_TS, h1) is None

    # >= 3 days and changed: trigger 3-day change backup.
    assert evaluate_auto_backup(BASE_TS + 3 * DAY_MS, h2, BASE_TS, h1) == REASON_AUTO_CHANGE_3D

    # >= 30 days and unchanged: trigger monthly backup.
    assert evaluate_auto_backup(BASE_TS + 30 * DAY_MS, h1, BASE_TS, h1) == REASON_AUTO_MONTHLY_30D
    assert evaluate_auto_backup(BASE_TS + 45 * DAY_MS, h1, BASE_TS, h1) == REASON_AUTO_MONTHLY_30D


def test_auto_backup_does_not_mutate_missing_user_files(tmp_path: Path):
    storage, mgr, _, _ = _make_env(tmp_path)
    assert mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS) is None
    assert not storage.macros_path.exists()
    assert not storage.config_path.exists()


def test_auto_backup_3day_change_and_30day_monthly_cycle(tmp_path: Path):
    storage, mgr, _, _ = _make_env(tmp_path)
    cfg = DesktopConfig(pin="4321", country_code="249", language="ar")
    storage.save_config(cfg)
    storage.save_macros([CustomMacro(id="m1", name="Dial", steps=[MacroStep(x=10, y=20)], updated_at=BASE_TS)])

    raw_macros_before = storage.macros_path.read_bytes()
    raw_cfg_before = storage.config_path.read_bytes()

    # Initial snapshot
    p1 = mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS)
    assert p1 is not None and p1.exists()
    # Backup must never modify macros.json or config.json
    assert storage.macros_path.read_bytes() == raw_macros_before
    assert storage.config_path.read_bytes() == raw_cfg_before

    # Day 2 with change -> skipped
    storage.upsert_macro(CustomMacro(id="m2", name="Save", steps=[MacroStep(x=30, y=40)]))
    assert mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS + 2 * DAY_MS) is None

    # Day 3 with change -> created
    p2 = mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS + CHANGE_BACKUP_INTERVAL_MS)
    assert p2 is not None
    payload2 = json.loads(p2.read_text(encoding="utf-8"))
    assert payload2["reason"] == REASON_AUTO_CHANGE_3D
    assert payload2["schemaVersion"] == SCHEMA_VERSION
    assert payload2["format"] == BACKUP_FORMAT
    assert len(payload2["data"]["desktopMacros"]) == 2

    # Day 10 without change -> skipped
    assert mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS + 10 * DAY_MS) is None

    # Day 33 without change (30 days after p2) -> monthly backup created
    p3 = mgr.run_auto_backup_if_due(timestamp_ms=BASE_TS + CHANGE_BACKUP_INTERVAL_MS + MONTHLY_BACKUP_INTERVAL_MS)
    assert p3 is not None
    payload3 = json.loads(p3.read_text(encoding="utf-8"))
    assert payload3["reason"] == REASON_AUTO_MONTHLY_30D


def test_retention_keeps_latest_five_backups(tmp_path: Path):
    storage, mgr, _, _ = _make_env(tmp_path)
    storage.save_macros([CustomMacro(id="m1", name="One")])

    created_names = []
    for i in range(8):
        p = mgr.create_backup(reason=REASON_MANUAL, timestamp_ms=BASE_TS + i * 60_000)
        created_names.append(p.name)

    remaining = mgr.list_backups()
    assert len(remaining) == MAX_BACKUPS == 5
    remaining_names = [e.name for e in remaining]
    # Newest 5 retained, oldest 3 removed
    assert set(remaining_names) == set(created_names[-5:])


def test_export_validate_and_reject_bad_schema(tmp_path: Path):
    storage, mgr, _, _ = _make_env(tmp_path)
    storage.save_config(DesktopConfig(pin="9876", language="en", theme="light"))
    storage.save_macros([CustomMacro(id="m1", name="Copy", steps=[MacroStep(type="COPY_SELECTION")])])

    exported = tmp_path / "share.json"
    mgr.export_to_file(exported, timestamp_ms=BASE_TS)
    payload, preview = mgr.inspect_file(exported)
    assert payload["schemaVersion"] == 1
    assert preview.desktop_macro_count == 1
    assert preview.has_desktop_settings is True
    assert preview.checksum_valid is True
    assert preview.warnings == []

    # Future unsupported schema version rejected
    bad_ver = dict(payload, schemaVersion=99)
    with pytest.raises(BackupValidationError):
        parse_and_validate_backup(json.dumps(bad_ver))

    # Missing schemaVersion rejected
    no_ver = {k: v for k, v in payload.items() if k != "schemaVersion"}
    with pytest.raises(BackupValidationError):
        parse_and_validate_backup(json.dumps(no_ver))

    # Malformed JSON rejected
    with pytest.raises(BackupValidationError):
        parse_and_validate_backup("{not-json")

    # Wrong format rejected
    bad_fmt = dict(payload, format="other-app")
    with pytest.raises(BackupValidationError):
        parse_and_validate_backup(json.dumps(bad_fmt))

    # Edited file reports checksum mismatch warning but still parses structurally
    edited = json.loads(exported.read_text(encoding="utf-8"))
    edited["data"]["desktopMacros"][0]["name"] = "Edited"
    _, edited_preview = parse_and_validate_backup(json.dumps(edited))
    assert edited_preview.checksum_valid is False
    assert edited_preview.warnings


def test_import_merge_and_replace_create_safety_backup_and_preserve_pro_vault(tmp_path: Path):
    storage, mgr, _, _ = _make_env(tmp_path)
    storage.save_config(DesktopConfig(pin="1111", country_code="249", theme="dark"))
    storage.save_macros(
        [
            CustomMacro(id="keep", name="KeepMe", updated_at=100),
            CustomMacro(id="shared", name="OldShared", updated_at=100),
        ]
    )

    incoming = {
        "schemaVersion": 1,
        "format": BACKUP_FORMAT,
        "appVersion": "2.4.0",
        "platform": "android",
        "createdAt": "2026-12-16T03:00:00Z",
        "createdAtMs": BASE_TS,
        "reason": "export",
        "data": {
            "desktopMacros": [
                CustomMacro(id="shared", name="NewShared", updated_at=200).to_dict(),
                CustomMacro(id="added", name="FromFriend", updated_at=150).to_dict(),
            ],
            "phoneMacros": [{"id": "pm1", "name": "Swipe", "updatedAt": 100, "steps": []}],
            "voiceCommands": [{"id": "vc1", "name": "Hi", "updatedAt": 100, "triggerPhrases": ["سلام"]}],
            "scheduledTasks": [{"id": "st1", "name": "4AM", "updatedAt": 100, "messageText": "صباح الخير"}],
            "voiceScrollConfig": {"enabled": True, "targetPackages": ["com.ss.android.ugc.trill"]},
            "settings": {
                "desktop": {"pin": "9999", "countryCode": "20", "theme": "light"},
                "android": {"sensitivity": 2.4},
            },
        },
    }
    incoming_path = tmp_path / "friend.json"
    incoming_path.write_text(json.dumps(incoming), encoding="utf-8")

    # MERGE: keeps 'keep', updates 'shared', adds 'added', preserves active PIN '1111', writes safety backup
    res_merge = mgr.import_from_file(incoming_path, mode="merge", apply_settings=True, timestamp_ms=BASE_TS + 1000)
    assert res_merge.safety_backup_path.exists()
    safety_payload = json.loads(res_merge.safety_backup_path.read_text(encoding="utf-8"))
    assert safety_payload["reason"] == REASON_PRE_IMPORT_SAFETY
    assert {m["id"] for m in safety_payload["data"]["desktopMacros"]} == {"keep", "shared"}

    merged_by_id = {m.id: m.name for m in storage.load_macros()}
    assert merged_by_id == {"keep": "KeepMe", "shared": "NewShared", "added": "FromFriend"}
    assert storage.load_config().pin == "1111"  # PIN protected during merge
    assert storage.load_config().country_code == "20"

    # Pro vault preserved in companion file without polluting macros.json
    vault = mgr.load_pro_vault()
    assert len(vault["phoneMacros"]) == 1
    assert len(vault["voiceCommands"]) == 1
    assert vault["scheduledTasks"][0]["messageText"] == "صباح الخير"
    assert "phoneMacros" not in json.loads(storage.macros_path.read_text(encoding="utf-8"))

    # Round-trip export includes preserved Pro vault sections
    reexport = tmp_path / "reexport.json"
    mgr.export_to_file(reexport, timestamp_ms=BASE_TS + 2000)
    _, re_prev = mgr.inspect_file(reexport)
    assert re_prev.phone_macro_count == 1
    assert re_prev.voice_command_count == 1
    assert re_prev.scheduled_task_count == 1

    # REPLACE: replaces desktop macros completely
    res_rep = mgr.import_from_file(incoming_path, mode="replace", apply_settings=False, timestamp_ms=BASE_TS + 3000)
    assert res_rep.safety_backup_path.exists()
    assert {m.id for m in storage.load_macros()} == {"shared", "added"}


def test_compute_data_hash_ignores_volatile_schedule_runtime_fields():
    d1 = {"desktopMacros": [], "scheduledTasks": [{"id": "1", "messageText": "Hi", "status": "UPCOMING", "lastRunAtMs": 0}]}
    d2 = {"desktopMacros": [], "scheduledTasks": [{"id": "1", "messageText": "Hi", "status": "COMPLETED", "lastRunAtMs": 999}]}
    assert compute_data_hash(d1) == compute_data_hash(d2)


def test_backup_export_omits_and_import_preserves_machine_device_id(tmp_path: Path):
    storage_a = MacroStorage(tmp_path / "a_data")
    storage_a.save_config(DesktopConfig(pin="1111", language="ar"))
    id_a = storage_a.load_config().device_id
    mgr_a = BackupManager(storage_a, backup_dir=tmp_path / "a_bk")
    exported = tmp_path / "from_a.json"
    mgr_a.export_to_file(exported, timestamp_ms=BASE_TS)

    raw_exported = json.loads(exported.read_text(encoding="utf-8"))
    assert "deviceId" not in raw_exported["data"]["settings"]["desktop"]

    # Even if a backup JSON explicitly injects a foreign deviceId, importing onto Laptop B preserves B's device_id.
    raw_exported["data"]["settings"]["desktop"]["deviceId"] = id_a
    raw_exported["data"]["settings"]["desktop"]["device_id"] = id_a
    from backup_manager import compute_checksum
    raw_exported["checksumSha256"] = compute_checksum(raw_exported["data"])
    forged_path = tmp_path / "forged.json"
    forged_path.write_text(json.dumps(raw_exported), encoding="utf-8")

    storage_b = MacroStorage(tmp_path / "b_data")
    storage_b.save_config(DesktopConfig(pin="2222", language="en"))
    id_b = storage_b.load_config().device_id
    assert id_b != id_a
    mgr_b = BackupManager(storage_b, backup_dir=tmp_path / "b_bk")

    mgr_b.import_from_file(forged_path, mode="merge", apply_settings=True, timestamp_ms=BASE_TS + 1000)
    assert storage_b.load_config().device_id == id_b
    assert storage_b.load_config().pin == "2222"

    mgr_b.import_from_file(forged_path, mode="replace", apply_settings=True, timestamp_ms=BASE_TS + 2000)
    assert storage_b.load_config().device_id == id_b


def test_copy_saved_backup_for_sharing_preserves_original_and_validation(tmp_path: Path):
    storage, mgr, _, backup_dir = _make_env(tmp_path)
    storage.save_config(DesktopConfig())
    original = mgr.create_backup(reason=REASON_MANUAL)
    before = original.read_bytes()
    dest = tmp_path / "share" / "copy.json"
    assert mgr.copy_saved_backup(original, dest) == dest
    assert dest.read_bytes() == before == original.read_bytes()
    assert len(mgr.list_backups()) == 1
    with pytest.raises(BackupValidationError):
        mgr.copy_saved_backup(original, original)
    with pytest.raises(BackupValidationError):
        mgr.copy_saved_backup(dest, tmp_path / "other.json")
    broken = backup_dir / "zoltool-backup-broken.json"
    broken.write_text("not json", encoding="utf-8")
    with pytest.raises(BackupValidationError):
        mgr.copy_saved_backup(broken, tmp_path / "bad.json")
    assert not (tmp_path / "bad.json").exists()


def test_phone_shortcuts_round_trip_and_older_backup(tmp_path: Path):
    _, mgr, _, _ = _make_env(tmp_path)
    path = tmp_path / 'phone.json'
    def import_android(settings, mode='merge'):
        path.write_text(json.dumps({'schemaVersion': 1, 'format': BACKUP_FORMAT,
            'data': {'settings': {'android': settings}}}), encoding='utf-8')
        mgr.import_from_file(path, mode=mode, timestamp_ms=BASE_TS)
    import_android({'keyboardShortcuts': [{'label': 'A', 'text': 'one'}, {'label': 'B', 'text': 'two'}]})
    import_android({'keyboardShortcuts': [{'label': 'A', 'text': 'changed'}, {'label': 'C', 'text': 'three'}]})
    data, has_data = mgr.build_backup_data()
    assert has_data
    assert data['settings']['android']['keyboardShortcuts'] == [
        {'label': 'A', 'text': 'changed'}, {'label': 'B', 'text': 'two'}, {'label': 'C', 'text': 'three'}]
    import_android({'theme': 'light'}, 'replace')
    assert mgr.build_backup_data()[0]['settings']['android']['keyboardShortcuts'] == data['settings']['android']['keyboardShortcuts']


def test_background_file_survives_replace_restore(tmp_path: Path):
    storage, mgr, data_dir, _ = _make_env(tmp_path)
    storage.save_config(DesktopConfig(language="ar"))
    saved = tmp_path / "settings.json"
    mgr.export_to_file(saved, timestamp_ms=BASE_TS)
    image = data_dir / "appearance-background.png"
    image.write_bytes(b"local appearance stays independent")
    mgr.import_from_file(saved, mode="replace", apply_settings=True, timestamp_ms=BASE_TS + 1)
    assert image.read_bytes() == b"local appearance stays independent"
    assert "appearance-background" not in saved.read_text(encoding="utf-8")


def test_compound_buttons_backup_restore_and_old_backup_preserves_them(tmp_path):
    from super_sequences import SuperStorage, SuperSequence, SuperStep
    storage, mgr, data_dir, _ = _make_env(tmp_path)
    super_store = SuperStorage(data_dir / 'super_buttons.json')
    one = SuperSequence.create('First', [SuperStep('copy'), SuperStep('paste')])
    two = SuperSequence.create('Second', [SuperStep('tab_next', count=2)])
    super_store.save([one])
    backup = mgr.export_to_file(tmp_path / 'backup.json', timestamp_ms=BASE_TS)
    assert json.loads(backup.read_text(encoding='utf-8'))['data']['superButtons'][0]['id'] == one.id
    super_store.save([two])
    mgr.import_from_file(backup, mode='merge', apply_settings=False, timestamp_ms=BASE_TS+1)
    assert {x.id for x in super_store.load()} == {one.id, two.id}
    mgr.import_from_file(backup, mode='replace', apply_settings=False, timestamp_ms=BASE_TS+2)
    assert super_store.load() == [one]
    old = json.loads(backup.read_text(encoding='utf-8'))
    del old['data']['superButtons']
    old.pop('checksumSha256', None)
    old_path = tmp_path / 'old.json'; old_path.write_text(json.dumps(old), encoding='utf-8')
    mgr.import_from_file(old_path, mode='replace', apply_settings=False, timestamp_ms=BASE_TS+3)
    assert super_store.load() == [one]
