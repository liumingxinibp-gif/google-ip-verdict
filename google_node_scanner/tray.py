"""Native Windows notification-area integration (no dependencies or threads).

The Win32 callback runs on Tk's GUI thread but only queues actions; Tk state is
changed by the normal event loop outside native window-message dispatch.
"""
import ctypes as ct
from ctypes import wintypes as w
from collections import deque
import sys
import tkinter as tk

WM_TRAY = 0x8000 + 0x253
WM_SYSCOMMAND = 0x0112
WM_NCDESTROY = 0x0082
WM_CONTEXTMENU = 0x007B
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIN_KEYSELECT = 0x0401
SC_MINIMIZE = 0xF020
ICON_ID = 1
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETFOCUS, NIM_SETVERSION = range(5)
OPEN, EXIT = 101, 102


class _Guid(ct.Structure):
    _fields_ = [("data1", w.DWORD), ("data2", w.WORD), ("data3", w.WORD),
                ("data4", w.BYTE * 8)]


class _IconData(ct.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
        ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
        ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
        ("guidItem", _Guid), ("hBalloonIcon", w.HICON),
    ]


class _IconIdentifier(ct.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
                ("guidItem", _Guid)]


def _fn(dll, name, result, *args):
    func = getattr(dll, name)
    func.argtypes, func.restype = args, result
    return func


class _WinAPI:
    def __init__(self):
        user = ct.WinDLL("user32", use_last_error=True)
        shell = ct.WinDLL("shell32", use_last_error=True)
        controls = ct.WinDLL("comctl32", use_last_error=True)
        hwnd, uint, boolean, integer = w.HWND, w.UINT, w.BOOL, ct.c_int
        p_rect = ct.POINTER(w.RECT)
        self.subclass_callback = ct.WINFUNCTYPE(
            ct.c_ssize_t, hwnd, uint, w.WPARAM, w.LPARAM, ct.c_size_t, ct.c_size_t)
        self.set_subclass = _fn(controls, "SetWindowSubclass", boolean, hwnd,
                                self.subclass_callback, ct.c_size_t, ct.c_size_t)
        self.remove_subclass = _fn(controls, "RemoveWindowSubclass", boolean, hwnd,
                                   self.subclass_callback, ct.c_size_t)
        self.default = _fn(controls, "DefSubclassProc", ct.c_ssize_t,
                           hwnd, uint, w.WPARAM, w.LPARAM)
        self.root_window = _fn(user, "GetAncestor", hwnd, hwnd, uint)
        self.load_image = _fn(user, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR,
                              uint, integer, integer, uint)
        self.destroy_icon = _fn(user, "DestroyIcon", boolean, w.HICON)
        self.metrics = _fn(user, "GetSystemMetrics", integer, integer)
        self.register = _fn(user, "RegisterWindowMessageW", uint, w.LPCWSTR)
        self.notify = _fn(shell, "Shell_NotifyIconW", boolean, w.DWORD, ct.POINTER(_IconData))
        self.icon_rect = _fn(shell, "Shell_NotifyIconGetRect", w.LONG,
                             ct.POINTER(_IconIdentifier), p_rect)
        self.create_menu = _fn(user, "CreatePopupMenu", w.HMENU)
        self.menu_item = _fn(user, "AppendMenuW", boolean, w.HMENU, uint, ct.c_size_t, w.LPCWSTR)
        self.default_item = _fn(user, "SetMenuDefaultItem", boolean, w.HMENU, uint, uint)
        self.display_menu = _fn(user, "TrackPopupMenu", boolean, w.HMENU, uint, integer,
                                 integer, integer, hwnd, p_rect)
        self.destroy_menu = _fn(user, "DestroyMenu", boolean, w.HMENU)
        self.cursor = _fn(user, "GetCursorPos", boolean, ct.POINTER(w.POINT))
        self.foreground = _fn(user, "SetForegroundWindow", boolean, hwnd)
        self.post = _fn(user, "PostMessageW", boolean, hwnd, uint, w.WPARAM, w.LPARAM)


class WindowsTray:
    """Minimize to the Explorer tray only when the tray is usable."""

    @classmethod
    def attach(cls, window, icon_path, on_exit, tooltip):
        if sys.platform != "win32":
            return None
        try:
            tray = cls(window, icon_path, on_exit, tooltip)
            return tray if tray._hwnd else None
        except (AttributeError, OSError, tk.TclError):
            # Unsupported shell / console / missing icon: built-in minimize still works.
            return None

    def __init__(self, window, icon_path, on_exit, tooltip):
        self._api = api = _WinAPI()
        self._window = window
        self._on_exit = on_exit
        self._events = deque()
        self._timer = None
        self._fallback = self._menu_open = self._closed = False
        self.hidden = self.installed = self._version4 = False
        self._state_before_hide = "normal"
        self._taskbar_message = api.register("TaskbarCreated")
        self._hwnd = api.root_window(window.winfo_id(), 2)   # GA_ROOT, the actual Tk wrapper
        self._icon = None
        if not self._hwnd:
            return
        self._icon = api.load_image(None, str(icon_path), 1, api.metrics(49), api.metrics(50), 0x10)
        if not self._icon:
            self._hwnd = None
            return
        self._tip = str(tooltip)[:62]  # below the 128 UTF-16 unit limit, even for non-BMP chars
        self._callback = api.subclass_callback(self._message)    # retain for the lifetime of the hook
        if not api.set_subclass(self._hwnd, self._callback, ICON_ID, 0):
            api.destroy_icon(self._icon)
            self._hwnd = self._icon = None
            return
        try:
            self._timer = window.after(50, self._dispatch)
        except tk.TclError:
            self.close()
            raise

    def _data(self):
        data = _IconData()
        data.cbSize, data.hWnd, data.uID = ct.sizeof(data), self._hwnd, ICON_ID
        data.uFlags = 0x87  # NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        data.uCallbackMessage, data.hIcon, data.szTip = WM_TRAY, self._icon, self._tip
        return data

    def _install(self):
        if not self._hwnd:
            return False
        data = self._data()
        if self.installed and self._api.notify(NIM_MODIFY, ct.byref(data)):
            return True
        self.installed = self._version4 = False
        if not self._api.notify(NIM_ADD, ct.byref(data)):
            return False
        self.installed = True
        data.uVersion = 4
        self._version4 = bool(self._api.notify(NIM_SETVERSION, ct.byref(data)))
        return True

    def _message(self, hwnd, message, wparam, lparam, _subclass_id, _ref_data):
        if message == WM_NCDESTROY:
            self._release_native()
        elif not self._closed:
            if message == WM_SYSCOMMAND and (wparam & 0xFFF0) == SC_MINIMIZE and not self._fallback:
                if not self.hidden:
                    self._events.append("minimize")
                return 0
            if self._taskbar_message and message == self._taskbar_message:
                self._events.append("taskbar")
            elif message == WM_TRAY and self.installed:
                if self._version4:
                    if ((lparam >> 16) & 0xFFFF) != ICON_ID:
                        return 0
                    event = lparam & 0xFFFF
                else:
                    if wparam != ICON_ID:
                        return 0
                    event = lparam
                if event in (WM_LBUTTONDBLCLK, NIN_KEYSELECT):
                    self._events.append("restore")
                elif event in (WM_CONTEXTMENU, WM_RBUTTONUP) and not self._menu_open and "menu" not in self._events:
                    # Prefer icon position for keyboard and mouse, including taskbar overflow.
                    self._events.append("menu")
                return 0
        return self._api.default(hwnd, message, wparam, lparam)

    def _dispatch(self):
        self._timer = None
        try:
            while self._events and not self._closed:
                action = self._events.popleft()
                if action == "minimize":
                    self._minimize()
                elif action == "restore":
                    self.restore()
                elif action == "taskbar" and (self.hidden or self.installed):
                    if self.installed:
                        self._api.notify(NIM_DELETE, ct.byref(self._data()))
                    self.installed = self._version4 = False
                    if not self._install() and self.hidden:
                        self.restore()   # losing Explorer must never strand a hidden app
                elif action == "menu" and self.installed:
                    self._menu()
        except tk.TclError:
            self.close()
        finally:
            if not self._closed:
                self._timer = self._window.after(50, self._dispatch)

    def _minimize(self):
        if self.hidden:
            return
        window = self._window
        # A settings/dialog grab should stay reachable; use native minimize with a modal open.
        if window.grab_current() is not None or not self._install():
            self._fallback = True
            try:
                window.iconify()
            finally:
                self._fallback = False
            return
        self._state_before_hide = window.state()
        window.withdraw()
        self.hidden = True

    def restore(self):
        if self._closed:
            return
        window = self._window
        if self.hidden or window.state() in {"withdrawn", "iconic"}:
            window.deiconify()
            if self._state_before_hide == "zoomed":
                window.state("zoomed")
            self.hidden = False
        window.lift()
        if self._hwnd:
            self._api.foreground(self._hwnd)

    def _anchor(self):
        ident = _IconIdentifier()
        ident.cbSize, ident.hWnd, ident.uID = ct.sizeof(ident), self._hwnd, ICON_ID
        rect = w.RECT()
        if self._api.icon_rect(ct.byref(ident), ct.byref(rect)) == 0:
            return (rect.left + rect.right) // 2, rect.top
        pt = w.POINT()
        self._api.cursor(ct.byref(pt))
        return pt.x, pt.y

    def _menu(self):
        if self._menu_open:
            return
        hwnd, api = self._hwnd, self._api
        menu = api.create_menu()
        if not menu:
            return
        self._menu_open = True
        command = 0
        try:
            if not api.menu_item(menu, 0, OPEN, "打开窗口(&O)"):
                return
            if not api.menu_item(menu, 0, EXIT, "退出(&X)"):
                return
            api.default_item(menu, OPEN, 0)
            x, y = self._anchor()
            api.foreground(hwnd)
            flags = 0x0100 | 0x0080 | 0x0020 | 0x0002
            # TPM_RETURNCMD | TPM_NONOTIFY | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON
            command = api.display_menu(menu, flags, x, y, 0, hwnd, None)
            api.post(hwnd, 0, 0, 0)   # WM_NULL lets the context menu reliably release focus
        finally:
            api.destroy_menu(menu)
            self._menu_open = False
        if self._closed:
            return
        if command == OPEN:
            self.restore()
        elif command == EXIT:
            self._on_exit()
        elif self.installed:
            api.notify(NIM_SETFOCUS, ct.byref(self._data()))

    def _release_native(self):
        self._closed = True
        hwnd, api = self._hwnd, self._api
        if hwnd:
            if self.installed:
                api.notify(NIM_DELETE, ct.byref(self._data()))
            self.installed = self.hidden = False
            api.remove_subclass(hwnd, self._callback, ICON_ID)
            self._hwnd = None
        if self._icon:
            api.destroy_icon(self._icon)
            self._icon = None

    def close(self):
        if self._timer is not None:
            try:
                self._window.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        self._events.clear()
        self._release_native()
