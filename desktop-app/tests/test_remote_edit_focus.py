from remote_edit_focus import focused_edit_at_point


def test_only_enabled_focusable_edit_containing_click_is_accepted():
    assert focused_edit_at_point(50004, True, True, False, (10, 20, 100, 30), 10, 20)
    assert not focused_edit_at_point(50004, True, True, False, (10, 20, 100, 30), 110, 30)
    assert not focused_edit_at_point(50000, True, True, False, (10, 20, 100, 30), 20, 30)
    assert not focused_edit_at_point(50004, False, True, False, (10, 20, 100, 30), 20, 30)
    assert not focused_edit_at_point(50004, True, False, False, (10, 20, 100, 30), 20, 30)
    assert not focused_edit_at_point(50004, True, True, False, None, 20, 30)


def test_readonly_or_unknown_edit_does_not_open_keyboard():
    assert not focused_edit_at_point(50004, True, True, True, (0, 0, 10, 10), 1, 1)
    assert not focused_edit_at_point(50004, True, True, None, (0, 0, 10, 10), 1, 1)
