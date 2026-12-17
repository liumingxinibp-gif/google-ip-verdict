"""Manual Windows tray integration with fictitious data; no global inputs.

Use the actual desktop shell, not a simulated Windows module. The tests
send native messages only to the window they own. Menu selection uses a
TrackPopupMenu return stub to avoid stealing user focus.
Run once normally for the round-trip, and once with --fallback for icon-add
failure and native X. No ports, real settings, or system preferences read.
"""

import ctypes as c
from ctypes import wintypes as w
import sys
from unittest.mock import patch
import time
if sys.platform != "win32":
    raise SystemExit("This test checks the Windows native tray")
from test_ui_offline import no_io, render, invisibly, ui, ROWS
from google_node_scanner.tray import (
    ICON_ID, WM_TRAY, WM_CONTEXTMENU, WM_LBUTTONDBLCLK, NIN_KEYSELECT,
    NIM_ADD, NIM_DELETE, OPEN, EXIT,
)

class Identifier(c.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
                ("guidItem", c.c_ubyte * 16)]

u = c.windll.user32
s = c.windll.shell32
rect_of = s.Shell_NotifyIconGetRect
rect_of.argtypes, rect_of.restype = [c.POINTER(Identifier), c.POINTER(w.RECT)], c.c_long
send = u.SendMessageW
send.argtypes, send.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], c.c_ssize_t
u.IsWindow.argtypes, u.IsWindow.restype = [w.HWND], w.BOOL
u.IsWindowVisible.argtypes, u.IsWindowVisible.restype = [w.HWND], w.BOOL

WM_SYSCOMMAND = 0x0112
SC_MINIMIZE = 0xF020
WM_CLOSE = 0x0010

def registered(hwnd, icon_id):
    ident = Identifier(c.sizeof(Identifier), hwnd, icon_id)
    coords = w.RECT()
    rc = rect_of(c.byref(ident), c.byref(coords))
    return rc == 0


def wait(app, predicate, message):
    end = time.monotonic() + 2.5
    while not predicate() and time.monotonic() < end:
        render(app)
        time.sleep(.025)
    assert predicate(), message


def close_through_event_loop(app, hwnd, trigger):
    # Use normal Tk dispatch, not Tcl.update() after a destroyed root.
    app.after(2400, app.quit)
    app.after_idle(trigger)
    app.mainloop()
    assert not u.IsWindow(hwnd), "window remained open"


def tray_roundtrip():
    app = ui.App(preview=True)
    errors = []
    try:
        app.report_callback_exception = lambda typ, exc, tb: errors.append(str(exc))
        invisibly(app)
        tray = app._tray
        assert tray and tray._hwnd
        hwnd = tray._hwnd
        assert u.IsWindow(hwnd) and u.IsWindowVisible(hwnd)
        assert not tray.installed and not registered(hwnd, ICON_ID)
        start = len(app.tree.get_children())
        assert start > 0
        current = app._scan_id
        app._begin_scan([r["node"] for r in ROWS[:2]])
        assert current != app._scan_id
        current = app._scan_id
        app._handle(("result", ROWS[0].copy(), current))
        app.search_var.set(ROWS[0]["node"])
        def minimize():
            send(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
            wait(app, lambda: tray.hidden and registered(hwnd, ICON_ID), "real shell icon not registered")
            assert app.state() == "withdrawn" and not u.IsWindowVisible(hwnd)
        def event(event):
            if tray._version4:
                send(hwnd, WM_TRAY, 0, (ICON_ID << 16) | event)
            else:
                send(hwnd, WM_TRAY, ICON_ID, event)
        def restored():
            return not tray.hidden and bool(u.IsWindowVisible(hwnd))
        minimize()
        print("Native minimum → withdraw + Shell_NotifyIconGetRect OK, v4 =", tray._version4, flush=True)
        app.q.put(("result", ROWS[1].copy(), current))
        app.q.put(("done", [], current))
        wait(app, lambda: len(app.results) == 2 and not app.scanning, "results did not update while hidden")
        event(WM_LBUTTONDBLCLK)
        wait(app, restored, "double-click callback did not restore")
        assert app.search_var.get() == ROWS[0]["node"]
        assert len(app.tree.get_children()) == 1 and len(app.results) == 2 and not app.scanning
        minimize()
        event(NIN_KEYSELECT)
        wait(app, restored, "keyboard callback did not restore")
        assert len(app.results) == 2
        minimize()
        if tray._taskbar_message:
            with patch.object(tray._api, "notify", wraps=tray._api.notify) as notify:
                send(hwnd, tray._taskbar_message, 0, 0)
                wait(app, lambda: any(call.args[0] == NIM_ADD for call in notify.call_args_list),
                     "simulated Explorer-restart path did not re-add the icon")
                wait(app, lambda: registered(hwnd, ICON_ID), "Explorer did not report re-added icon")
                assert tray.hidden
        with patch.object(tray._api, "display_menu", return_value=OPEN) as selected:
            event(WM_CONTEXTMENU)
            wait(app, restored, "native menu OPEN callback did not restore")
            selected.assert_called_once()
        minimize()
        app._begin_scan([ROWS[0]["node"]])
        with patch.object(tray._api, "display_menu", return_value=EXIT) as selected, \
                patch.object(tray._api, "notify", wraps=tray._api.notify) as notify:
            close_through_event_loop(app, hwnd, lambda: event(WM_CONTEXTMENU))
            selected.assert_called_once()
            assert any(call.args[0] == NIM_DELETE for call in notify.call_args_list), "missing NIM_DELETE"
        assert app._closed.is_set() and app._cancel.is_set()
        assert not tray.installed and not registered(hwnd, ICON_ID)
        assert not errors,errors
        print("Double-click and keyboard restore + background results + taskbar icon re-add + OPEN/EXIT dispatch + icon cleanup OK", flush=True)
    finally:
        if getattr(app, "_tray", None) is not None:
            app._tray.close()
        try:
            if app.winfo_exists():
                app.destroy()
        except ui.tk.TclError:
            pass


def fallback_roundtrip():
    app = ui.App(preview=True)
    errors = []
    try:
        app.report_callback_exception = lambda typ, exc, tb: errors.append(str(exc))
        invisibly(app)
        tray = app._tray
        assert tray and tray._hwnd
        hwnd = tray._hwnd
        notify=tray._api.notify
        def no_shell(code, data):
            return False if code == NIM_ADD else notify(code, data)
        with patch.object(tray._api, "notify", side_effect=no_shell):
            send(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
            for i in range(30):
                render(app)
                if app.state() == "iconic":
                    break
                time.sleep(.025)
        assert app.state() == "iconic", app.state()
        assert not tray.hidden and not tray.installed and not registered(hwnd, ICON_ID)
        app.deiconify()
        render(app)
        assert u.IsWindowVisible(hwnd) and app.state()=="normal"
        close_through_event_loop(app, hwnd, lambda: send(hwnd, WM_CLOSE, 0, 0))
        assert not registered(hwnd, ICON_ID)
        assert not errors,errors
        print("Forced tray ADD failure → real native minimize fallback; window X exits",flush=True)
    finally:
        if getattr(app, "_tray", None) is not None:
            app._tray.close()
        try:
            if app.winfo_exists():
                app.destroy()
        except ui.tk.TclError:
            pass


if __name__ == "__main__":
    with no_io():
        (fallback_roundtrip if "--fallback" in sys.argv else tray_roundtrip)()

