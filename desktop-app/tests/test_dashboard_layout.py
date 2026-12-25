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
    assert '"version": "3.0.0"' in notes
