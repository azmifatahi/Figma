import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_bundled_history_is_descending_and_has_current_release():
    rows = json.loads((ROOT / 'updates' / 'changelog_history.json').read_text(encoding='utf-8'))
    versions = [tuple(int(n) for n in row['version'].split('.')) for row in rows]
    assert versions == sorted(versions, reverse=True)
    assert len(set(versions)) == len(versions)
    assert rows[0]['version'] == '2.8.18'
    assert all(row.get('en') or row.get('ar') for row in rows)
    assert 'changelog_history.json' in (ROOT / 'desktop-app/build_exe.spec').read_text(encoding='utf-8')
    assert 'sourceSets.main.assets' in (ROOT / 'android-app/app/build.gradle').read_text(encoding='utf-8')


def test_compact_overlay_row_fits_default_width():
    import xml.etree.ElementTree as ET
    root = ET.parse(ROOT / 'android-app/app/src/main/res/layout/overlay_control_pad.xml').getroot()
    ns = '{http://schemas.android.com/apk/res/android}'
    def find(name):
        return next(e for e in root.iter() if e.get(ns + 'id') == '@+id/' + name)
    row = find('layoutTabSwitchRow')
    assert row.get(ns + 'layout_height') == '48dp'
    assert find('viewMiniTouchpad').get(ns + 'layout_width') == '37dp'
    assert find('btnCoreTabPrev').get(ns + 'textSize') == '24sp'
    widths = sum(int(child.get(ns + 'layout_width', '0dp')[:-2]) for child in row)
    margins = sum(int(child.get(ns + 'layout_marginEnd', '0dp')[:-2]) for child in row)
    # 270dp default, 9dp panel padding each side, and 3dp row padding each side.
    assert 270 - 18 - 6 - widths - margins >= 40  # >=20dp per weighted arrow


def test_overlay_feedback_is_below_fixed_bar_and_shared_input_is_section_independent():
    import xml.etree.ElementTree as ET
    root = ET.parse(ROOT / 'android-app/app/src/main/res/layout/overlay_control_pad.xml').getroot()
    ns = '{http://schemas.android.com/apk/res/android}'
    panel = next(e for e in root.iter() if e.get(ns + 'id') == '@+id/overlayPanel')
    ids = [e.get(ns + 'id') for e in panel]
    bar = ids.index('@+id/layoutTabSwitchRow')
    assert all(ids.index('@+id/' + name) > bar for name in ('layoutPhoneCandidates', 'layoutOverlayMacroProgress', 'tvOverlayFeedback', 'editRemoteTextShared'))
    src = (ROOT / 'android-app/app/src/main/java/com/zoltool/app/FloatingOverlayService.kt').read_text(encoding='utf-8')
    focus = src.split('override fun onRemoteEditFocus', 1)[1].split('override fun onStatusChanged', 1)[0]
    assert 'editRemoteTextShared' in focus and 'setKeyboardFocusable(true)' in focus
    assert 'tabOverlayInput?.performClick()' not in focus and 'btnInputKeyboard' not in focus
