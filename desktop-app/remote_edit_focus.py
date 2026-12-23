"""Best-effort, bounded UI Automation probe after a remote mouse click.

No typed text or field contents are read or stored. A stalled provider may block
one COM worker but can never block Bluetooth dispatch or create unlimited threads.
"""
import ctypes
import sys
import threading
import time

_lock = threading.Lock()
_busy = False


def focused_edit_at_point(kind, enabled, focusable, read_only, bounds, x, y):
    """Only confidently identify an enabled Edit control containing the click."""
    try:
        left, top, width, height = (float(n) for n in bounds)
        return (int(kind) == 50004 and bool(enabled) and bool(focusable)
                and isinstance(read_only, (bool, int)) and not bool(read_only)
                and width > 0 and height > 0
                and left <= x < left + width and top <= y < top + height)
    except (TypeError, ValueError, OverflowError):
        return False


def _probe(x, y, hwnd):
    import screen_scanner as ss
    _, automation, _ = ss._get_uia_client()
    if automation is None:
        return False
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    if int(user32.GetForegroundWindow() or 0) != hwnd:
        return False
    el = automation.GetFocusedElement()
    if el is None:
        return False
    rect = el.CurrentBoundingRectangle
    result = focused_edit_at_point(el.CurrentControlType, el.CurrentIsEnabled,
                                   el.CurrentIsKeyboardFocusable, el.GetCurrentPropertyValue(30046),
                                   (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top), x, y)
    return result and int(user32.GetForegroundWindow() or 0) == hwnd


def request_probe(session, request_id):
    """Schedule at most one probe. Results are advisory and expire on the phone."""
    global _busy
    if sys.platform != 'win32' or not isinstance(request_id, str) or not request_id or len(request_id) > 64:
        return
    class POINT(ctypes.Structure):
        _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    point = POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return
    with _lock:
        if _busy:
            return
        _busy = True

    def run():
        global _busy
        try:
            # UIA providers may never return. Keep this single daemon occupied in
            # that case rather than blocking the Bluetooth receive loop or spawning more.
            time.sleep(0.08)  # Allow the target application to process the injected click.
            ok = _probe(point.x, point.y, hwnd)
            if ok and not getattr(session, '_closed', False):
                session.send_json({'type': 'REMOTE_EDIT_FOCUS', 'requestId': request_id})
        except Exception:
            pass
        finally:
            with _lock:
                _busy = False
    threading.Thread(target=run, daemon=True, name='zoltool-remote-edit-probe').start()
