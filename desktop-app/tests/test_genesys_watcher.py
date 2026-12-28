"""Unit tests for v2.8.0 Genesys Cloud watcher, config fields, and caller-zone ranking."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import genesys_watcher as gw
from macro_storage import DesktopConfig, MacroStorage
from screen_scanner import ScreenPhoneCandidate, rank_and_dedupe_candidates


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _obs(**kwargs) -> gw.GenesysObservation:
    base = dict(window_visible=True, window_foreground=True)
    base.update(kwargs)
    return gw.GenesysObservation(**base)


def test_genesys_config_defaults_and_roundtrip() -> None:
    cfg = gw.GenesysConfig()
    assert cfg.enabled is False
    assert cfg.dry_run is False
    assert cfg.min_drop_seconds == 1.0
    assert cfg.max_drop_seconds == 14.0
    assert cfg.disconnected_code == "Call Center Service-Disconnected Call"
    assert cfg.silent_code == "Call Center Service-Silent Call"
    assert cfg.auto_click_done is False
    assert cfg.calibrated_count() == 0

    cfg.enabled = True
    cfg.dry_run = True
    cfg.disconnect_pt = (120, 340)
    cfg.search_box_pt = (1450, 520)
    assert cfg.calibrated_count() == 2

    restored = gw.GenesysConfig.from_dict(cfg.to_dict())
    assert restored.enabled is True
    assert restored.dry_run is True
    assert restored.disconnect_pt == (120, 340)
    assert restored.search_box_pt == (1450, 520)
    assert restored.wrapup_btn_pt is None

    # Invalid / inverted bounds clamp safely.
    weird = gw.GenesysConfig.from_dict({"minDropSeconds": 9, "maxDropSeconds": 2, "disconnectPt": [999999, 0]})
    assert weird.max_drop_seconds >= weird.min_drop_seconds + 0.5
    assert weird.disconnect_pt is None


def test_desktop_config_v280_fields(tmp_path: Path) -> None:
    cfg = DesktopConfig()
    assert cfg.show_scan_highlight is False
    assert cfg.genesys == {}

    cfg.show_scan_highlight = True
    cfg.genesys = gw.GenesysConfig(enabled=True, dry_run=True, max_drop_seconds=12.0).to_dict()
    data = cfg.to_dict()
    assert data["showScanHighlight"] is True
    assert data["genesys"]["enabled"] is True

    storage = MacroStorage(tmp_path)
    storage.save_config(cfg)
    loaded = storage.load_config()
    assert loaded.show_scan_highlight is True
    assert loaded.genesys["dryRun"] is True
    assert loaded.genesys["maxDropSeconds"] == 12.0


def test_window_title_and_forbidden_call_control_guards() -> None:
    assert gw.window_title_matches("Genesys Cloud - Google Chrome", gw.DEFAULT_WINDOW_FILTER)
    assert gw.window_title_matches("Agent Workspace | Edge", gw.DEFAULT_WINDOW_FILTER)
    assert not gw.window_title_matches("YouTube - Google Chrome", gw.DEFAULT_WINDOW_FILTER)

    for forbidden in (
        "Disconnect",
        "Disconnect (Alt+D)",
        "Call: Disconnect",
        "Active Disconnect Now",
        "End Call",
        "Hang up",
        "Hold",
        "Mute",
        "Unmute",
        "Conference",
        "Transfer",
        "Consult",
        "إنهاء المكالمة",
    ):
        assert gw.is_forbidden_call_control(forbidden), f"Expected forbidden: {forbidden}"

    for allowed in (
        "Call Center Service-Disconnected Call",
        "Call Center Service-Silent Call",
        "Wrap-up",
        "Wrap-up Codes",
        "Find wrap-up code",
        "Done",
    ):
        assert not gw.is_forbidden_call_control(allowed), f"Expected allowed: {allowed}"

    assert gw.is_point_near_forbidden((105, 210), [(100, 200, 40, 30)])
    assert gw.is_point_near_forbidden((85, 200), [(100, 200, 40, 30)], margin_px=24)
    assert gw.is_point_near_forbidden((510, 300), [], disconnect_pt=(500, 300), margin_px=24)
    assert not gw.is_point_near_forbidden((900, 600), [(100, 200, 40, 30)], disconnect_pt=(500, 300))


def test_red_button_bgra_detector() -> None:
    # Solid Genesys-style red (BGRA: B=45, G=55, R=220, A=255)
    red_patch = bytes([45, 55, 220, 255]) * (28 * 28)
    assert gw.is_red_button_bgra(red_patch, 28, 28) > 0.99

    # Dark slate / gray / green should be 0.0
    gray_patch = bytes([60, 60, 60, 255]) * (28 * 28)
    green_patch = bytes([80, 190, 40, 255]) * (28 * 28)
    assert gw.is_red_button_bgra(gray_patch, 28, 28) == 0.0
    assert gw.is_red_button_bgra(green_patch, 28, 28) == 0.0
    assert gw.is_red_button_bgra(b"", 0, 0) == 0.0


def test_find_best_matching_suggestion_skips_input_and_prefers_right_item() -> None:
    wrect = (0, 0, 1920, 1080)
    search_rect = (1400, 420, 360, 34)
    nodes = [
        # The search input itself containing the typed string must never be chosen
        gw.UiNode("Call Center Service-Silent Call", "edit", search_rect),
        # Overlapping text node at same center
        gw.UiNode("Call Center Service-Silent Call", "text", (1410, 424, 300, 26)),
        # Unrelated code
        gw.UiNode("Call Center Service-Inquiry", "item", (1400, 466, 360, 30)),
        # Actual dropdown suggestion below on right
        gw.UiNode("Call Center Service-Silent Call", "item", (1400, 500, 360, 30)),
        # Left-side echo should lose to right-side drawer item
        gw.UiNode("Call Center Service-Silent Call", "item", (120, 500, 360, 30)),
    ]
    hit = gw.find_best_matching_suggestion(
        nodes,
        "Call Center Service-Silent Call",
        search_rect=search_rect,
        window_rect=wrect,
    )
    assert hit is not None
    assert hit.rect == (1400, 500, 360, 30)


def test_state_machine_short_drop_1_to_14s_triggers_disconnected() -> None:
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, min_drop_seconds=1.0, max_drop_seconds=14.0, grace_delay_seconds=1.0)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)

    # Initial idle poll (On Queue)
    assert sm.step(_obs(on_queue=True, has_disconnect=False)) == (gw.ACTION_NONE, "")
    assert sm.state == gw.STATE_IDLE

    # Two consecutive polls with disconnect arm the watcher
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_IDLE
    clock.advance(0.15)
    act, note = sm.step(_obs(has_disconnect=True))
    assert act == gw.ACTION_NONE and note == "call_entered_armed"
    assert sm.state == gw.STATE_ARMED

    # Still connected at 5s
    clock.advance(5.0)
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_ARMED

    # Disconnect vanishes at 8s (2 consecutive misses) -> GRACE_WAIT
    clock.advance(3.0)
    sm.step(_obs(has_disconnect=False))
    assert sm.state == gw.STATE_ARMED
    clock.advance(0.12)
    act, _ = sm.step(_obs(has_disconnect=False))
    assert act == gw.ACTION_NONE
    assert sm.state == gw.STATE_GRACE_WAIT

    # After 1.0s grace with no user input -> TRIGGER_DISCONNECTED
    clock.advance(1.05)
    act, _ = sm.step(_obs(has_disconnect=False))
    assert act == gw.ACTION_TRIGGER_DISCONNECTED
    assert sm.state == gw.STATE_WRAPPING_UP

    sm.finish_wrap_up()
    assert sm.state == gw.STATE_COOLDOWN
    clock.advance(4.1)
    sm.step(_obs(on_queue=True, has_disconnect=False))
    assert sm.state == gw.STATE_IDLE


def test_state_machine_15s_plus_stays_agent_owned() -> None:
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, min_drop_seconds=1.0, max_drop_seconds=14.0)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)

    sm.step(_obs(on_queue=True, has_disconnect=False))
    sm.step(_obs(has_disconnect=True))
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_ARMED

    clock.advance(15.0)
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_AGENT_OWNED

    # Call ends at 40s -> must NOT trigger wrap-up, returns to IDLE once On Queue / cleared
    clock.advance(25.0)
    act, _ = sm.step(_obs(has_disconnect=False))
    assert act == gw.ACTION_NONE
    assert sm.state == gw.STATE_AGENT_OWNED
    act, _ = sm.step(_obs(on_queue=True, has_disconnect=False))
    assert act == gw.ACTION_NONE
    assert sm.state == gw.STATE_IDLE


def test_state_machine_ignores_flash_midcall_tabswitch_and_user_cancel() -> None:
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, min_drop_seconds=1.0, max_drop_seconds=14.0, grace_delay_seconds=1.0)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)

    # 1) Enabled mid-call -> AGENT_OWNED immediately
    _, note = sm.step(_obs(has_disconnect=True))
    assert note == "enabled_mid_call"
    assert sm.state == gw.STATE_AGENT_OWNED
    sm.step(_obs(on_queue=True, has_disconnect=False))
    assert sm.state == gw.STATE_IDLE

    # 2) Brief <1s flash -> returns to IDLE, no grace wait
    sm.step(_obs(has_disconnect=True))
    sm.step(_obs(has_disconnect=True))
    clock.advance(0.4)
    sm.step(_obs(has_disconnect=False))
    _, note = sm.step(_obs(has_disconnect=False))
    assert note.startswith("ignored_flash_")
    assert sm.state == gw.STATE_IDLE

    # 3) Tab switch away while armed never triggers disconnect
    sm.step(_obs(has_disconnect=True))
    sm.step(_obs(has_disconnect=True))
    clock.advance(4.0)
    for _ in range(5):
        sm.step(_obs(window_foreground=False, has_disconnect=False))
    assert sm.state == gw.STATE_ARMED

    # 4) User input or Esc during GRACE_WAIT cancels into COOLDOWN
    clock.advance(1.0)
    sm.step(_obs(has_disconnect=False))
    sm.step(_obs(has_disconnect=False))
    assert sm.state == gw.STATE_GRACE_WAIT
    clock.advance(0.3)
    act, note = sm.step(_obs(has_disconnect=False, user_interacted=True))
    assert act == gw.ACTION_NONE and note == "grace_cancelled_user"
    assert sm.state == gw.STATE_COOLDOWN

    # 5) Manual Silent Call marks agent-handled
    clock.advance(5.0)
    sm.step(_obs(on_queue=True, has_disconnect=False))
    sm.step(_obs(has_disconnect=True))
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_ARMED
    sm.mark_agent_handled()
    assert sm.state == gw.STATE_AGENT_OWNED


def test_caller_zone_tie_breaker_prefers_top_center_and_mid_left() -> None:
    wrect = (0, 0, 1920, 1080)
    bottom_right = ScreenPhoneCandidate(
        phone="0911111111",
        raw="+249911111111",
        source="uia",
        bbox=(1600, 900, 160, 24),
        priority=10,
    )
    top_center = ScreenPhoneCandidate(
        phone="0922222222",
        raw="+249922222222",
        source="uia",
        bbox=(860, 120, 160, 24),
        priority=10,
    )
    mid_left = ScreenPhoneCandidate(
        phone="0933333333",
        raw="+249933333333",
        source="uia",
        bbox=(140, 420, 160, 24),
        priority=10,
    )
    ranked = rank_and_dedupe_candidates([bottom_right, mid_left, top_center], primary_rect=wrect)
    assert [c.phone for c in ranked] == ["0922222222", "0933333333", "0911111111"]


def test_desktop_ui_uses_nowheel_inputs_and_unclipped_splitter() -> None:
    main_src = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert "class _NoWheelDoubleSpinBox(QDoubleSpinBox):" in main_src
    assert "class _NoWheelSpinBox(QSpinBox):" in main_src
    assert "class _NoWheelComboBox(QComboBox):" in main_src
    for raw_ctor in ("QDoubleSpinBox()", "QSpinBox()", "QComboBox()"):
        assert raw_ctor not in main_src, f"Use _NoWheel* subclass instead of {raw_ctor}"
    assert "left_scroll.setMaximumWidth(420)" not in main_src
    assert "left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)" in main_src
    assert "self.macros_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)" in main_src


def test_zoltools_branding_and_android_tab_switch_buttons() -> None:
    repo = Path(__file__).resolve().parents[2]
    desktop = repo / "desktop-app"
    # User-facing branding updated to ZolTools while storage/OTA IDs stay compatible.
    assert 'APP_DIR_NAME = "ZolTool"' in (desktop / "macro_storage.py").read_text(encoding="utf-8")
    assert 'QR_SCHEME = "zoltool"' in (desktop / "qr_pairing.py").read_text(encoding="utf-8")
    assert 'BACKUP_FORMAT = "zoltool-backup"' in (desktop / "backup_manager.py").read_text(encoding="utf-8")
    assert 'name="ZolTools-Desktop"' in (desktop / "build_exe.spec").read_text(encoding="utf-8")
    gradle = (repo / "android-app" / "app" / "build.gradle").read_text(encoding="utf-8")
    assert 'applicationId "com.zoltool.app"' in gradle
    for lang_dir in ("values", "values-ar"):
        strings = (repo / "android-app" / "app" / "src" / "main" / "res" / lang_dir / "strings.xml").read_text(encoding="utf-8")
        assert '<string name="app_name">ZolTools</string>' in strings
        assert "Documents/ZolTool/Backups/" in strings
        for key in ("action_tab_prev", "action_tab_next", "cd_tab_prev", "cd_tab_next"):
            assert f'name="{key}"' in strings
    overlay_xml = (repo / "android-app" / "app" / "src" / "main" / "res" / "layout" / "overlay_control_pad.xml").read_text(encoding="utf-8")
    assert 'android:id="@+id/layoutTabSwitchRow"' in overlay_xml
    assert 'android:layoutDirection="ltr"' in overlay_xml
    assert 'android:id="@+id/btnCoreTabPrev"' in overlay_xml
    assert 'android:id="@+id/btnCoreTabNext"' in overlay_xml
    overlay_kt = (repo / "android-app" / "app" / "src" / "main" / "java" / "com" / "zoltool" / "app" / "FloatingOverlayService.kt").read_text(encoding="utf-8")
    assert 'BluetoothBridgeClient.sendHotkey(listOf("ctrl", "shift", "tab"))' in overlay_kt
    assert 'BluetoothBridgeClient.sendHotkey(listOf("ctrl", "tab"))' in overlay_kt


def test_browser_first_window_selection_and_legacy_filter_upgrade() -> None:
    cfg = gw.GenesysConfig.from_dict({"windowFilter": "Genesys, PureCloud, Workspace"})
    assert "Pure.Cloud" in cfg.window_filter
    assert "MyPureCloud" in cfg.window_filter
    custom = gw.GenesysConfig.from_dict({"windowFilter": "My Custom Portal"})
    assert custom.window_filter == "My Custom Portal"

    assert gw.window_title_matches("apps.mypurecloud.ie - Google Chrome", gw.DEFAULT_WINDOW_FILTER)
    assert gw.window_title_matches("apps.euw2.pure.cloud - Microsoft Edge", gw.DEFAULT_WINDOW_FILTER)
    assert not gw.window_title_matches("YouTube - Google Chrome", gw.DEFAULT_WINDOW_FILTER)

    cands = [
        (1, (0, 0, 1920, 1080), False, "Genesys Cloud", "GenesysCloud.exe"),
        (2, (0, 0, 1920, 1080), False, "Genesys Cloud - Google Chrome", "chrome.exe"),
    ]
    chosen = gw.select_best_genesys_window_candidate(cands, gw.DEFAULT_WINDOW_FILTER)
    assert chosen is not None and chosen[0] == 2 and chosen[4] is True

    # Foreground standalone app wins over background browser when matching.
    cands_fg_app = [
        (1, (0, 0, 1920, 1080), True, "Genesys Cloud", "GenesysCloud.exe"),
        (2, (0, 0, 1920, 1080), False, "Genesys Cloud - Google Chrome", "chrome.exe"),
    ]
    chosen_fg = gw.select_best_genesys_window_candidate(cands_fg_app, gw.DEFAULT_WINDOW_FILTER)
    assert chosen_fg is not None and chosen_fg[0] == 1

    # Non-matching browser is ignored for auto-wrap, but accepted for explicit manual fallback.
    cands_other = [
        (3, (0, 0, 1920, 1080), True, "CRM Portal - Microsoft Edge", "msedge.exe"),
    ]
    assert gw.select_best_genesys_window_candidate(cands_other, gw.DEFAULT_WINDOW_FILTER, allow_browser_fallback=False) is None
    fb = gw.select_best_genesys_window_candidate(cands_other, gw.DEFAULT_WINDOW_FILTER, allow_browser_fallback=True)
    assert fb is not None and fb[0] == 3


def test_state_machine_ignores_uia_timeout_and_truncated_suggestions_match() -> None:
    now = [0.0]
    cfg = gw.GenesysConfig(enabled=True, min_drop_seconds=1.0, max_drop_seconds=14.0, grace_delay_seconds=1.0)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=lambda: now[0])
    sm.step(gw.GenesysObservation(window_visible=True, window_foreground=True, has_disconnect=False))
    sm.step(gw.GenesysObservation(window_visible=True, window_foreground=True, has_disconnect=True))
    now[0] = 0.5
    sm.step(gw.GenesysObservation(window_visible=True, window_foreground=True, has_disconnect=True))
    assert sm.state == gw.STATE_ARMED

    # Multiple timed-out UIA polls must NOT drop ARMED into GRACE_WAIT.
    for t in (2.0, 3.0, 4.0, 5.0):
        now[0] = t
        action, _ = sm.step(gw.GenesysObservation(window_visible=True, window_foreground=True, uia_timed_out=True))
        assert action == gw.ACTION_NONE
        assert sm.state == gw.STATE_ARMED

    # Ellipsis-truncated narrow right-drawer option should match exact target code.
    nodes = [
        gw.UiNode(label="Find wrap-up code", control_type="edit", rect=(1400, 300, 260, 34)),
        gw.UiNode(label="Call Center Service-Disconnect...", control_type="item", rect=(1400, 344, 260, 32)),
        gw.UiNode(label="Disconnect", control_type="button", rect=(800, 120, 44, 44)),
        gw.UiNode(label="", control_type="edit", rect=(1400, 410, 220, 32)),
        # Giant container mislabeled "hold" must not pollute forbidden call controls.
        gw.UiNode(label="Hold", control_type="button", rect=(0, 0, 1600, 900)),
    ]
    hit = gw.find_best_matching_suggestion(
        nodes,
        gw.DEFAULT_DISCONNECTED_CODE,
        search_rect=(1400, 300, 260, 34),
        window_rect=(0, 0, 1920, 1080),
    )
    assert hit is not None and hit.label.endswith("...")
    info = gw._classify_genesys_nodes(nodes)
    assert len(info["unlabeled_edits"]) == 1
    assert all(n.rect[2] <= 340 for n in info["call_controls"])


def test_single_slot_worker_recycles_on_timeout_and_skips_when_busy() -> None:
    import threading
    import time
    import screen_scanner as ss

    worker = ss._SingleSlotWorker("test-worker", max_recycles=2)
    gate = threading.Event()
    started = threading.Event()

    def _slow() -> str:
        started.set()
        gate.wait(timeout=3.0)
        return "slow"

    # Use a fresh instance to verify skip_if_busy cleanly.
    worker2 = ss._SingleSlotWorker("test-busy", max_recycles=2)
    err_box = []

    def _holder() -> None:
        try:
            worker2.run(_slow, timeout_s=2.0, recycle_on_timeout=False)
        except Exception as exc:
            err_box.append(exc)

    th = threading.Thread(target=_holder, daemon=True)
    th.start()
    assert started.wait(timeout=1.0)
    try:
        try:
            worker2.run(lambda: "fast", timeout_s=0.5, skip_if_busy=True)
            assert False, "Expected TimeoutError when worker is busy"
        except TimeoutError as exc:
            assert "busy" in str(exc)
    finally:
        gate.set()
        th.join(timeout=2.0)

    # Verify timeout triggers recycling so next fast task runs immediately.
    gate2 = threading.Event()
    try:
        try:
            worker.run(lambda: gate2.wait(timeout=3.0), timeout_s=0.1, recycle_on_timeout=True)
            assert False, "Expected TimeoutError"
        except TimeoutError:
            pass
        t0 = time.monotonic()
        assert worker.run(lambda: "recovered", timeout_s=1.0) == "recovered"
        assert time.monotonic() - t0 < 0.8
    finally:
        gate2.set()


def test_v283_stability_contracts_desktop_and_android() -> None:
    import time
    from bluetooth_server import BluetoothServer, BluetoothSession

    repo = Path(__file__).resolve().parents[2]
    main_src = (repo / "desktop-app" / "main.py").read_text(encoding="utf-8")
    assert "faulthandler.enable(" in main_src
    assert "self._editor_dialog" in main_src
    assert "Qt.WindowModality.NonModal" in main_src
    assert "zoltool-copy-worker" in main_src
    assert "dlg.exec()" not in main_src.split("def _open_editor", 1)[1].split("def _move_macro", 1)[0]

    bt_kt = (repo / "android-app" / "app" / "src" / "main" / "java" / "com" / "zoltool" / "app" / "BluetoothBridgeClient.kt").read_text(encoding="utf-8")
    wlb = bt_kt.split("private fun writeLineBlocking", 1)[1].split("private fun enqueueWrite", 1)[0]
    assert "synchronized(output)" in wlb
    assert "synchronized(socketLock)" not in wlb
    assert "expectedOutput: OutputStream? = null" in bt_kt

    # BluetoothServer.send must return immediately even while the underlying transport blocks.
    import threading
    sent = []
    release = threading.Event()

    class _FakeSession:
        authenticated = True
        _closed = False

        def send_json(self, payload):
            release.wait(timeout=2.0)
            sent.append(payload)
            return True

        def close(self):
            self._closed = True

    srv = BluetoothServer(pin_provider=lambda: "1234", on_message=lambda _m, _s: None)
    srv._active_session = _FakeSession()  # type: ignore[assignment]
    t0 = time.monotonic()
    assert srv.send({"type": "PING"}) is True
    assert time.monotonic() - t0 < 0.2
    release.set()
    for _ in range(40):
        if sent:
            break
        time.sleep(0.02)
    srv.stop()
    assert sent == [{"type": "PING"}]





def test_wrapup_heading_is_not_search_field() -> None:
    nodes = [
        gw.UiNode('Wrap-up Codes', 'button', (1400, 200, 300, 32)),
        gw.UiNode('After call work', 'text', (1400, 245, 200, 25)),
        gw.UiNode('Find wrap-up code', 'edit', (1400, 300, 300, 36)),
    ]
    info = gw._classify_genesys_nodes(nodes)
    assert info['search_boxes'] == [nodes[2]]
    assert info['wrapup_btns'] == [nodes[0]]


def test_unrelated_unlabeled_edit_is_not_guessed_as_search() -> None:
    nodes = [gw.UiNode('', 'edit', (1450, 300, 250, 32))]
    assert gw._pick_right_pane_edit(nodes, gw._classify_genesys_nodes(nodes), (0, 0, 1920, 1080)) is None


def test_calibrated_search_overrides_uia_for_both_codes(monkeypatch) -> None:
    import screen_scanner as ss

    class User32:
        def GetForegroundWindow(self):
            return 12

    class Automator:
        def __init__(self):
            self.events = []
        def click(self, button, double=False, x=0, y=0):
            self.events.append(('click', x, y))
        def hotkey(self, keys):
            self.events.append(('hotkey', tuple(keys)))
        def type_text(self, text):
            self.events.append(('type', text))

    monkeypatch.setattr(ss, '_win32_libs', lambda: (User32(), None, None))
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **kw: (12, (0, 0, 1920, 1080), True, 'Genesys'))
    monkeypatch.setattr(gw.time, 'sleep', lambda _: None)
    for code, mode in ((gw.DEFAULT_SILENT_CODE, 'silent'), (gw.DEFAULT_DISCONNECTED_CODE, 'disconnected')):
        nodes = [gw.UiNode('Find wrap-up code', 'edit', (1400, 240, 250, 32)),
                 gw.UiNode(code, 'item', (1400, 400, 300, 30))]
        monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **kw: (nodes, False))
        cfg = gw.GenesysConfig(search_box_pt=(1510, 350), auto_click_done=False)
        auto = Automator()
        result = gw._run_smart_wrap_up_locked(cfg, auto, target_code=code, mode=mode, allow_focus_window=False)
        assert result.ok
        assert auto.events[0] == ('click', 1510, 350)
        assert ('type', code) in auto.events
        assert auto.events[-1] == ('click', 1550, 415)


def test_manual_points_sequence_and_no_smart_guessing(monkeypatch) -> None:
    import screen_scanner as ss

    class User32:
        def GetForegroundWindow(self):
            return 12

    class Automator:
        def __init__(self):
            self.events = []
        def click(self, button, double=False, x=0, y=0):
            self.events.append(('click', x, y))
        def hotkey(self, keys):
            self.events.append(('hotkey', tuple(keys)))
        def type_text(self, text):
            self.events.append(('type', text))

    monkeypatch.setattr(ss, '_win32_libs', lambda: (User32(), None, None))
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **kw: (12, (0, 0, 1920, 1080), True, 'Genesys'))
    nodes = [gw.UiNode('Find wrap-up code', 'edit', (1300, 240, 200, 32)),
             gw.UiNode(gw.DEFAULT_SILENT_CODE, 'item', (1300, 400, 300, 30)),
             gw.UiNode('Done', 'button', (1300, 600, 80, 30))]
    calls = []
    monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **kw: (calls.append('safety') or nodes, False))
    monkeypatch.setattr(gw.time, 'sleep', lambda _: None)
    monkeypatch.setattr(gw, '_ocr_find_node', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('unexpected OCR')))
    for code, mode in ((gw.DEFAULT_SILENT_CODE, 'silent'), (gw.DEFAULT_DISCONNECTED_CODE, 'disconnected')):
        cfg = gw.GenesysConfig(manual_points=True, search_box_pt=(1028, 348), suggestion_pt=(1028, 450),
                               auto_click_done=True, done_btn_pt=(1028, 650))
        assert gw.GenesysConfig.from_dict(cfg.to_dict()).manual_points
        auto = Automator()
        result = gw._run_smart_wrap_up_locked(cfg, auto, target_code=code, mode=mode, allow_focus_window=False)
        assert result.ok and result.method == 'manual_points'
        assert auto.events == [('click', 1028, 348), ('hotkey', ('ctrl', 'a')), ('hotkey', ('backspace',)),
                               ('type', code), ('click', 1028, 450), ('click', 1028, 650)]
    assert calls == ['safety', 'safety']


def test_manual_points_fails_before_click_for_missing_or_unsafe_points(monkeypatch) -> None:
    import screen_scanner as ss

    class User32:
        def GetForegroundWindow(self):
            return 12
    class Automator:
        def click(self, *a, **kw):
            raise AssertionError('must not click')

    monkeypatch.setattr(ss, '_win32_libs', lambda: (User32(), None, None))
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **kw: (12, (0, 0, 1920, 1080), True, 'Genesys'))
    monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **kw: ([], False))
    configs = [
        gw.GenesysConfig(manual_points=True, search_box_pt=(1000, 300)),
        gw.GenesysConfig(manual_points=True, search_box_pt=(1000, 300), suggestion_pt=(2000, 400)),
        gw.GenesysConfig(manual_points=True, search_box_pt=(1000, 300), suggestion_pt=(1000, 400),
                         auto_click_done=True),
        gw.GenesysConfig(manual_points=True, search_box_pt=(1000, 300), suggestion_pt=(1000, 400),
                         disconnect_pt=(1000, 400)),
    ]
    for cfg in configs:
        result = gw._run_smart_wrap_up_locked(cfg, Automator(), target_code='code', mode='silent', allow_focus_window=False)
        assert not result.ok
    cfg = gw.GenesysConfig(manual_points=True, dry_run=True, search_box_pt=(1000, 300), suggestion_pt=(1000, 400))
    result = gw._run_smart_wrap_up_locked(cfg, Automator(), target_code='code', mode='silent', allow_focus_window=False)
    assert result.ok and result.dry_run


def test_manual_points_stop_when_window_loses_focus(monkeypatch) -> None:
    import screen_scanner as ss
    class User32:
        focused = True
        def GetForegroundWindow(self):
            return 12 if self.focused else 99
    u = User32()
    class Automator:
        def __init__(self):
            self.events = []
        def click(self, *a, **kw):
            self.events.append('click')
        def hotkey(self, *a):
            self.events.append('hotkey')
        def type_text(self, text):
            self.events.append('type')
            u.focused = False
    monkeypatch.setattr(ss, '_win32_libs', lambda: (u, None, None))
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **kw: (12, (0, 0, 1920, 1080), True, 'Genesys'))
    monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **kw: ([], False))
    monkeypatch.setattr(gw.time, 'sleep', lambda _: None)
    auto = Automator()
    cfg = gw.GenesysConfig(manual_points=True, search_box_pt=(1000, 300), suggestion_pt=(1000, 400))
    result = gw._run_smart_wrap_up_locked(cfg, auto, target_code='code', mode='silent', allow_focus_window=False)
    assert not result.ok and auto.events.count('click') == 1


def test_auto_manual_fast_grace_and_14_second_boundary() -> None:
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, manual_points=True, grace_delay_seconds=1.0)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)
    sm.step(_obs())
    sm.step(_obs(has_disconnect=True))
    clock.advance(.15)
    sm.step(_obs(has_disconnect=True))
    # A call first observed to end at 13.9s still qualifies if the
    # confirmation poll occurs after 14s; duration starts on first sighting.
    clock.advance(13.75)
    sm.step(_obs())
    clock.advance(.2)
    assert sm.step(_obs())[0] == gw.ACTION_NONE
    assert sm.state == gw.STATE_GRACE_WAIT
    assert 13.89 < sm.last_drop_elapsed_s < 13.91
    clock.advance(.31)
    assert sm.step(_obs())[0] == gw.ACTION_TRIGGER_DISCONNECTED
    assert sm.recommended_poll_ms() <= 200 or sm.state == gw.STATE_WRAPPING_UP


def test_auto_long_call_and_returning_disconnect_do_not_trigger() -> None:
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, manual_points=True)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)
    sm.step(_obs())
    sm.step(_obs(has_disconnect=True))
    clock.advance(.15)
    sm.step(_obs(has_disconnect=True))
    clock.advance(2)
    sm.step(_obs())
    clock.advance(.2)
    sm.step(_obs())
    assert sm.state == gw.STATE_GRACE_WAIT
    assert sm.step(_obs(has_disconnect=True))[1] == 'disconnect_returned'
    clock.advance(13)
    assert sm.step(_obs(has_disconnect=True))[0] == gw.ACTION_NONE
    assert sm.state == gw.STATE_AGENT_OWNED
    assert sm.step(_obs())[0] == gw.ACTION_NONE


def test_auto_config_change_or_disable_cancels_old_generation() -> None:
    cfg = gw.GenesysConfig(enabled=True, manual_points=True)
    svc = gw.GenesysWatcherService(cfg, object())
    generation = svc._config_generation
    assert not svc._auto_cancelled(generation)
    svc.update_config(gw.GenesysConfig(enabled=False, manual_points=True))
    assert svc._auto_cancelled(generation)
    svc.update_config(gw.GenesysConfig(enabled=True, manual_points=True))
    assert svc._auto_cancelled(generation)


def test_manual_auto_cancel_stops_before_suggestion(monkeypatch) -> None:
    import screen_scanner as ss
    class User32:
        def GetForegroundWindow(self):
            return 12
    cancelled = [False]
    class Automator:
        def __init__(self): self.events = []
        def click(self, button, double=False, x=0, y=0): self.events.append(('click', x, y))
        def hotkey(self, keys): self.events.append(('hotkey', tuple(keys)))
        def type_text(self, text):
            self.events.append(('type', text))
            cancelled[0] = True
    monkeypatch.setattr(ss, '_win32_libs', lambda: (User32(), None, None))
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **kw: (12, (0, 0, 1920, 1080), True, 'Genesys'))
    monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **kw: ([], False))
    monkeypatch.setattr(gw.time, 'sleep', lambda _: None)
    cfg = gw.GenesysConfig(enabled=True, manual_points=True, search_box_pt=(1000, 300), suggestion_pt=(1000, 400))
    auto = Automator()
    result = gw._run_smart_wrap_up_locked(cfg, auto, target_code=cfg.disconnected_code, mode='disconnected',
                                          allow_focus_window=False, is_cancelled=lambda: cancelled[0])
    assert not result.ok
    assert [e for e in auto.events if e[0] == 'click'] == [('click', 1000, 300)]


def test_uia_poll_errors_are_unknown_not_disconnect(monkeypatch) -> None:
    import screen_scanner as ss
    class Worker:
        def run(self, *args, **kwargs): raise RuntimeError('UIA unavailable')
    monkeypatch.setattr(gw.sys, 'platform', 'win32')
    monkeypatch.setattr(gw, '_get_poll_worker', lambda: Worker())
    nodes, unknown = gw._query_window_ui_nodes_ex(12, mode='poll', use_poll_worker=True)
    assert not nodes and unknown


def test_watcher_triggers_disconnected_automatically_with_calibrated_points(monkeypatch) -> None:
    import threading
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, manual_points=True, search_box_pt=(1000, 300),
                           suggestion_pt=(1000, 400), done_btn_pt=(1000, 500), auto_click_done=True)
    finished = threading.Event()
    emitted = []
    svc = gw.GenesysWatcherService(cfg, object(), on_wrap_result=lambda result: (emitted.append(result), finished.set()))
    svc._sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)
    samples = iter([_obs(), _obs(has_disconnect=True), _obs(has_disconnect=True),
                    _obs(), _obs(), _obs(), _obs()])
    count = [0]
    def observe(_cfg, in_grace):
        count[0] += 1
        clock.advance(1.1 if count[0] == 4 else .21)
        return next(samples, _obs())
    svc._observe = observe
    calls = []
    def run(config, automator, *, code, mode, allow_focus_window, is_cancelled):
        calls.append((config.search_box_pt, config.suggestion_pt, config.done_btn_pt, code, mode, allow_focus_window))
        assert not is_cancelled()
        return gw.WrapUpResult(ok=True, mode=mode, code=code, method='manual_points')
    monkeypatch.setattr(gw, 'run_smart_wrap_up', run)
    svc.start()
    try:
        assert finished.wait(4)
    finally:
        svc.stop()
    assert calls == [((1000, 300), (1000, 400), (1000, 500), cfg.disconnected_code, 'disconnected', False)]
    assert emitted[0].automatic


def test_watcher_armed_does_not_trigger_when_off_or_not_focused() -> None:
    clock = _FakeClock()
    sm = gw.GenesysStateMachine(gw.GenesysConfig(enabled=True, manual_points=True), monotonic_fn=clock)
    # Initial background observation is not treated as an idle screen.
    sm.step(_obs(window_foreground=False))
    assert sm.step(_obs(has_disconnect=True))[1] == 'enabled_mid_call'
    sm.step(_obs(on_queue=True))
    sm.step(_obs(has_disconnect=True))
    clock.advance(.2)
    sm.step(_obs(has_disconnect=True))
    clock.advance(2)
    for _ in range(4):
        assert sm.step(_obs(window_foreground=False))[0] == gw.ACTION_NONE
    sm.update_config(gw.GenesysConfig(enabled=False, manual_points=True))
    assert sm.step(_obs())[0] == gw.ACTION_NONE


def test_in_place_ui_config_toggle_updates_owned_watcher_snapshot() -> None:
    cfg = gw.GenesysConfig(enabled=False, manual_points=True)
    svc = gw.GenesysWatcherService(cfg, object())
    assert svc.state_name == gw.STATE_DISABLED
    cfg.enabled = True  # Same object the desktop settings page mutates.
    svc.update_config(cfg)
    assert svc.enabled and svc.state_name == gw.STATE_IDLE
    assert svc._config_generation == 1
    cfg.enabled = False
    svc.update_config(cfg)
    assert not svc.enabled and svc.state_name == gw.STATE_DISABLED
    assert svc._config_generation == 2


def test_disconnect_control_identification_handles_accessibility_labels():
    for text in ('Disconnect', 'Call: Disconnect', 'disconnectButton', 'End Call', 'Hang Up'):
        assert gw.is_disconnect_control_label(text)
        info = gw._classify_genesys_nodes([gw.UiNode(text, 'button', (200, 100, 80, 40))])
        assert len(info['disconnect']) == 1
    for text in ('Disconnected Call', 'Call Center Service-Disconnected Call', 'Wrap-up Codes', 'Reconnect'):
        assert not gw.is_disconnect_control_label(text)


def test_watcher_can_rearm_quickly_for_next_call():
    clock = _FakeClock()
    cfg = gw.GenesysConfig(enabled=True, manual_points=True)
    sm = gw.GenesysStateMachine(cfg, monotonic_fn=clock)
    sm.step(_obs())
    sm.step(_obs(has_disconnect=True))
    clock.advance(.2)
    sm.step(_obs(has_disconnect=True))
    clock.advance(3)
    sm.step(_obs())
    clock.advance(.2)
    sm.step(_obs())
    clock.advance(.4)
    assert sm.step(_obs())[0] == gw.ACTION_TRIGGER_DISCONNECTED
    sm.finish_wrap_up()
    clock.advance(.2)
    assert sm.step(_obs())[1] == 'cooldown_done'
    sm.step(_obs(has_disconnect=True))
    clock.advance(.2)
    assert sm.step(_obs(has_disconnect=True))[1] == 'call_entered_armed'


def test_cancellation_requires_clear_before_rearming():
    clock = _FakeClock()
    sm = gw.GenesysStateMachine(gw.GenesysConfig(enabled=True, manual_points=True), monotonic_fn=clock)
    sm.step(_obs())
    sm.step(_obs(has_disconnect=True))
    sm.step(_obs(has_disconnect=True))
    clock.advance(2)
    sm.step(_obs())
    sm.step(_obs())
    assert sm.state == gw.STATE_GRACE_WAIT
    assert sm.step(_obs(esc_pressed=True))[1] == 'grace_cancelled_esc'
    assert sm.step(_obs(has_disconnect=True))[0] == gw.ACTION_NONE
    assert sm.state == gw.STATE_COOLDOWN
    sm.step(_obs())
    assert sm.state == gw.STATE_COOLDOWN
    sm.step(_obs())
    assert sm.state == gw.STATE_IDLE


def test_poll_reads_accessible_id_and_never_treats_truncation_as_disconnect(monkeypatch):
    import types
    import screen_scanner as ss

    requested = set()
    class Element:
        CachedBoundingRectangle = types.SimpleNamespace(left=10, top=10, right=90, bottom=50)
        CachedControlType = 50000
        CachedIsOffscreen = False
        CachedIsEnabled = True
        CachedName = 'Call'
        CachedHelpText = ''
        def __init__(self, code=''): self.code = code
        def GetCachedPropertyValue(self, prop): return self.code if prop == 30011 else ''
    class Array:
        def __init__(self, items): self.items, self.Length = items, len(items)
        def GetElement(self, index): return self.items[index]
    class Cache:
        def AddProperty(self, prop):
            requested.add(prop)
    class Root:
        def __init__(self, items): self.items = items
        def FindAllBuildCache(self, *args): return Array(self.items)
    class Automation:
        def __init__(self, items): self.items = items
        def CreateCacheRequest(self): return Cache()
        def ElementFromHandle(self, hwnd): return Root(self.items)
        def CreatePropertyCondition(self, *args): return None
        def CreateOrCondition(self, *args): return None
    class Worker:
        def run(self, fn, **kwargs): return fn()
    monkeypatch.setattr(gw.sys, 'platform', 'win32')
    monkeypatch.setattr(gw, '_get_poll_worker', lambda: Worker())
    uia = types.SimpleNamespace(UIA_ButtonControlTypeId=50000, TreeScope_Subtree=7)
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (uia, Automation([Element('disconnectButton')]), ''))
    nodes, unknown = gw._query_window_ui_nodes_ex(12, mode='poll', use_poll_worker=True)
    assert not unknown and len(gw._classify_genesys_nodes(nodes)['disconnect']) == 1
    assert 30011 in requested and 30045 in requested
    icon = Element()
    icon.CachedControlType = 50025
    icon.GetCachedPropertyValue = lambda prop: 'End Call' if prop == 30045 else ''
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (uia, Automation([icon]), ''))
    nodes, unknown = gw._query_window_ui_nodes_ex(12, mode='poll', use_poll_worker=True)
    assert not unknown and len(gw._classify_genesys_nodes(nodes)['disconnect']) == 1
    monkeypatch.setattr(ss, '_get_uia_client', lambda: (uia, Automation([Element()] * 1201), ''))
    _, unknown = gw._query_window_ui_nodes_ex(12, mode='poll', use_poll_worker=True)
    assert unknown


def test_overlay_shared_controls_outside_three_sections():
    import xml.etree.ElementTree as ET
    root = ET.parse(Path(__file__).resolve().parents[2] / 'android-app/app/src/main/res/layout/overlay_control_pad.xml').getroot()
    aid = '{http://schemas.android.com/apk/res/android}id'
    def find(name):
        matches = [e for e in root.iter() if e.get(aid) == '@+id/' + name]
        assert len(matches) == 1, name
        return matches[0]
    sections = [find('scrollOverlayMain'), find('layoutTabMacros'), find('scrollOverlayInput')]
    for name in ('viewScrollStrip', 'btnCoreTabPrev', 'btnCoreTabNext', 'viewMiniTouchpad', 'btnFixedPaste', 'btnKeyboardEnter', 'btnKeyboardBackspace'):
        item = find(name)
        assert all(item not in list(section.iter()) for section in sections)
    assert find('layoutKeyboard') in list(sections[2].iter())
    shortcuts = find('containerKeyboardShortcuts')
    assert all(shortcuts not in list(section.iter()) for section in sections)
    assert not any(e.get(aid) in ('@+id/layoutTouchpadContainer', '@+id/btnInlineMouse', '@+id/btnOverlayToggleTouchpad') for e in root.iter())
    panel = find('overlayPanel')
    children = list(panel)
    assert children.index(find('layoutTabSwitchRow')) > children.index(find('layoutTabMacros'))
    row = find('layoutTabSwitchRow')
    assert find('btnArrangeFixed') not in list(row.iter())
    assert find('btnArrangeFixed') in list(find('overlayHeader').iter())
    assert find('btnOverlayTheme') in list(find('overlayHeader').iter())
    assert find('fullWindowTouchpad') not in list(panel.iter())
    assert not any(e.get(aid) == '@+id/overlayResizeGrip' for e in root.iter())
    for name in ('viewInputTouchpad', 'btnInputLeft', 'btnInputRight', 'btnInputMouse'):
        assert not any(e.get(aid) == '@+id/' + name for e in root.iter())
    assert find('viewMiniTouchpad') in list(find('layoutTabSwitchRow').iter())
    for name in ('tabOverlayMain', 'tabOverlayMacros', 'tabOverlayInput'):
        find(name)


def test_agent_owned_call_stays_owned_while_backgrounded():
    clock = _FakeClock()
    sm = gw.GenesysStateMachine(gw.GenesysConfig(enabled=True), monotonic_fn=clock)
    assert sm.step(_obs(has_disconnect=True))[1] == 'enabled_mid_call'
    for _ in range(6):
        sm.step(_obs(window_foreground=False, has_disconnect=False))
    assert sm.state == gw.STATE_AGENT_OWNED
    sm.step(_obs(has_disconnect=True))
    assert sm.state == gw.STATE_AGENT_OWNED
    sm.step(_obs(on_queue=True, has_disconnect=False))
    assert sm.state == gw.STATE_IDLE


def test_overlay_keyboard_uses_separate_live_and_shortcut_fields():
    import xml.etree.ElementTree as ET
    root = ET.parse(Path(__file__).resolve().parents[2] / 'android-app/app/src/main/res/layout/overlay_control_pad.xml').getroot()
    aid = '{http://schemas.android.com/apk/res/android}id'
    ids = {node.get(aid): node for node in root.iter() if node.get(aid)}
    assert ids['@+id/editRemoteText'].tag.endswith('LiveRemoteEditText')
    assert ids['@+id/editShortcutText'].tag == 'EditText'
    assert '@+id/btnSendRemoteText' not in ids
    parents = {child: parent for parent in root.iter() for child in parent}
    assert parents[ids['@+id/editRemoteText']] is parents[ids['@+id/editShortcutText']]
    assert parents[ids['@+id/editShortcutText']] is parents[ids['@+id/btnSaveShortcut']]


def test_invalid_calibrated_red_capture_is_unknown_not_a_drop(monkeypatch):
    monkeypatch.setattr(gw.sys, 'platform', 'win32')
    monkeypatch.setattr(gw, '_find_genesys_window', lambda *a, **k: (10, (0, 0, 500, 500), True, 'Genesys'))
    monkeypatch.setattr(gw, '_query_window_ui_nodes_ex', lambda *a, **k: ([], False))
    service = gw.GenesysWatcherService(gw.GenesysConfig(enabled=True), object())
    cfg = gw.GenesysConfig(enabled=True, disconnect_pt=(490, 490))
    obs = service._observe(cfg, in_grace=False)
    assert obs.uia_timed_out and not obs.has_disconnect
    cfg.disconnect_pt = (100, 100)
    def failed_capture(_point):
        raise RuntimeError('capture failed')
    monkeypatch.setattr(gw, '_check_red_patch', failed_capture)
    assert service._observe(cfg, in_grace=False).uia_timed_out
