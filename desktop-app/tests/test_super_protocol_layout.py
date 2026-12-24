from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
NS = '{http://schemas.android.com/apk/res/android}'


def test_super_is_distinct_scrollable_section_and_does_not_replace_fixed_controls():
    xml = ROOT / 'android-app/app/src/main/res/layout/overlay_control_pad.xml'
    root = ET.parse(xml).getroot()
    ids = {node.get(NS + 'id'): node for node in root.iter()}
    assert '@+id/tabOverlaySuper' in ids
    assert ids['@+id/scrollOverlaySuper'].get(NS + 'visibility') == 'gone'
    assert ids['@+id/scrollOverlaySuper'].tag == 'ScrollView'
    assert ids['@+id/layoutTabSwitchRow'] is not None
    assert ids['@+id/containerSuperButtons'] is not None


def test_super_wire_paths_are_explicit_and_correlated():
    android = (ROOT / 'android-app/app/src/main/java/com/zoltool/app/BluetoothBridgeClient.kt').read_text(encoding='utf-8')
    desktop = (ROOT / 'desktop-app/main.py').read_text(encoding='utf-8')
    for name in ('SUPER_BUTTONS', 'SUPER_CANDIDATES', 'SUPER_CHOICE', 'RUN_SUPER'):
        assert '"' + name + '"' in android
        assert '"' + name + '"' in desktop
    assert 'promptId' in android and 'promptId' in desktop
