import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NS = '{http://schemas.android.com/apk/res/android}'


def test_mobile_navigation_keeps_existing_functional_controls_accessible():
    root = ET.parse(ROOT / 'android-app/app/src/main/res/layout/activity_main.xml').getroot()
    ids = {e.get(NS + 'id'): e for e in root.iter() if e.get(NS + 'id')}
    def section(name): return ids['@+id/' + name]
    def descendants(name): return {e.get(NS + 'id') for e in section(name).iter()}
    assert {'@+id/btnConnectToggle', '@+id/btnOverlayToggle', '@+id/etPin'} <= descendants('sectionControl')
    assert {'@+id/btnAddMacro', '@+id/rvMacros', '@+id/cardProAutomation', '@+id/containerMainSuper'} <= descendants('sectionAutomation')
    assert {'@+id/btnBackupNow', '@+id/btnCheckUpdates', '@+id/btnExitApp'} <= descendants('sectionSettings')
    assert {'@+id/btnHomeCopy', '@+id/btnHomePaste', '@+id/btnHomePrev', '@+id/btnHomeNext'} <= descendants('sectionHome')
    assert {'@+id/navHome', '@+id/navControl', '@+id/navAutomation', '@+id/navSettings'} <= set(ids)
    # Execution progress and updates remain independent of selected section.
    assert '@+id/layoutActiveMacro' in ids and '@+id/cardUpdateBanner' in ids
    for name in ('sectionControl', 'sectionAutomation', 'sectionSettings'):
        assert section(name).get(NS + 'visibility') == 'gone'


def test_major_version_request_does_not_require_updating_published_manifest():
    workflow = (ROOT / '.github/workflows/build-and-release.yml').read_text(encoding='utf-8')
    notes = (ROOT / 'updates/release_notes.json').read_text(encoding='utf-8')
    assert 'parse_semver(requested) > parse_semver(cur_version)' in workflow
    assert 'not tag_exists(f"v{requested}")' in workflow
    import json
    assert len(json.loads(notes)['version'].split('.')) == 3


def test_dashboard_uses_bundled_arabic_font_and_semantic_colors():
    main = ROOT / 'android-app/app/src/main'
    themes = (main / 'res/values/themes.xml').read_text(encoding='utf-8')
    manifest = (main / 'AndroidManifest.xml').read_text(encoding='utf-8')
    assert 'Theme.ZolTool.Dashboard' in themes and 'Theme.ZolTool.Dashboard' in manifest
    for name in ('cairo_regular.ttf', 'cairo_bold.ttf'):
        assert (main / 'res/font' / name).stat().st_size > 100_000
        assert (ROOT / 'desktop-app/assets' / name).stat().st_size > 100_000
    assert (main / 'assets/licenses/CAIRO_OFL.txt').exists()
    assert (ROOT / 'desktop-app/assets/CAIRO_OFL.txt').exists()
    layout = ET.parse(main / 'res/layout/activity_main.xml').getroot()
    ids = {node.get(NS + 'id'): node for node in layout.iter()}
    assert ids['@+id/cardHomeConnection'].get(NS + 'clickable') == 'true'
    assert ids['@+id/btnHomeMacros'].get(NS + 'clickable') == 'true'
    assert ids['@+id/btnHomeSuper'].get(NS + 'clickable') == 'true'
    assert '@+id/viewHomeStatusDot' in ids
    for folder in ('values', 'values-night'):
        resources = ET.parse(main / 'res' / folder / 'colors.xml').getroot()
        names = {x.get('name') for x in resources}
        assert {'dashboard_teal', 'dashboard_violet', 'dashboard_bg_top', 'dashboard_button_bg'} <= names


def test_dashboard_shortcut_order_follows_rtl_reference():
    main = ROOT / 'android-app/app/src/main/res/layout/activity_main.xml'
    root = ET.parse(main).getroot()
    ids = [node.get(NS + 'id') for node in root.iter()]
    # Android places the first child at the start edge, i.e. the right in Arabic.
    assert ids.index('@+id/btnHomeCopy') < ids.index('@+id/btnHomePaste')
    assert ids.index('@+id/btnHomeSuper') < ids.index('@+id/btnHomeMacros')


def test_desktop_overview_editor_opens_existing_macro_page():
    source = (ROOT / 'desktop-app/main.py').read_text(encoding='utf-8')
    assert 'self.btn_dashboard_editor.clicked.connect(lambda: self._select_dashboard_page("macros"))' in source
    assert 'self.overview_super_layout = QHBoxLayout()' in source


def test_phone_shortcut_manager_and_long_payload_fits_transport_frame():
    import json
    from bluetooth_server import MAX_LINE_BYTES
    main = ROOT / 'android-app/app/src/main'
    root = ET.parse(main / 'res/layout/activity_main.xml').getroot()
    ids = {node.get(NS + 'id') for node in root.iter()}
    assert '@+id/btnTextShortcuts' in ids
    source = (main / 'java/com/zoltool/app/MainActivity.kt').read_text(encoding='utf-8')
    assert 'KeyboardShortcuts.save(this, entries)' in source
    assert 'editPhoneTextShortcut' in source
    # Even a worst-case JSON-escaped shortcut stays below the server's frame cap.
    payload = json.dumps({'type': 'TYPE_TEXT', 'requestId': '12345678', 'text': '\x01' * 32768})
    assert len(payload.encode('utf-8')) + 1 < MAX_LINE_BYTES
