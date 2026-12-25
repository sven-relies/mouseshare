"""Windows input capture (low-level hooks) and injection (SendInput).

Pure ctypes: no extra packages needed on Windows.
"""

import ctypes
import os
import threading
import time
import traceback
from ctypes import wintypes as W

from imagefmt import dib_to_png as _dib_to_png, png_to_dib as _png_to_dib
from keymap import NAME_TO_WIN, WIN_TO_NAME, WIN_VK_EXTENDED, WIN_VK_KEYS, WIN_VK_TO_NAME
from i18n import T
import win_drag

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def session_lock_state():
    """True/False from WTSSessionInfoEx (Windows 8+), None if Windows can't tell."""
    try:
        wts = ctypes.WinDLL("wtsapi32")
    except OSError:
        return None
    buf = ctypes.c_void_p()
    size = W.DWORD()
    # WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION, WTSSessionInfoEx
    if not wts.WTSQuerySessionInformationW(None, W.DWORD(0xFFFFFFFF), 25,
                                            ctypes.byref(buf), ctypes.byref(size)):
        return None
    try:
        if size.value < 16 or ctypes.c_uint32.from_address(buf.value).value != 1:  # Level 1
            return None
        flags = ctypes.c_int32.from_address(buf.value + 12).value  # Data.WTSInfoExLevel1.SessionFlags
    finally:
        wts.WTSFreeMemory(buf)
    if flags == 0:   # WTS_SESSIONSTATE_LOCK
        return True
    if flags == 1:   # WTS_SESSIONSTATE_UNLOCK
        return False
    return None

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

# Use real pixels, not DPI-scaled ones, so hooks, cursor and screen sizes agree.
try:
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    if not user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise OSError
except (AttributeError, OSError):
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD),
                ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE),
                ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                ("lpszClassName", W.LPCWSTR), ("hIconSm", W.HICON)]


user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = W.ATOM
user32.UnregisterClassW.argtypes = [W.LPCWSTR, W.HINSTANCE]


def _register_class(wc):
    """(Re)registers a window class. After Stop and Start the old class still
    exists and points to a callback that is gone: replace it."""
    user32.UnregisterClassW(wc.lpszClassName, wc.hInstance)
    if not user32.RegisterClassExW(ctypes.byref(wc)):
        raise OSError("RegisterClassExW %d" % ctypes.get_last_error())
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateCursor.argtypes = [W.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_void_p, ctypes.c_void_p]
user32.CreateCursor.restype = W.HANDLE
user32.SetCursor.argtypes = [W.HANDLE]
user32.SetCursor.restype = W.HANDLE
user32.SetLayeredWindowAttributes.argtypes = [W.HWND, W.DWORD, ctypes.c_ubyte, W.DWORD]
user32.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT]
user32.ShowWindowAsync.argtypes = [W.HWND, ctypes.c_int]
user32.OpenInputDesktop.argtypes = [W.DWORD, W.BOOL, W.DWORD]
user32.OpenInputDesktop.restype = W.HANDLE
user32.SwitchDesktop.argtypes = [W.HANDLE]
user32.CloseDesktop.argtypes = [W.HANDLE]
kernel32.SetThreadExecutionState.argtypes = [W.DWORD]
kernel32.SetThreadExecutionState.restype = W.DWORD
user32.DestroyWindow.argtypes = [W.HWND]

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HHOOK
user32.CallNextHookEx.argtypes = [W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
user32.GetMessageW.restype = W.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(W.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(W.MSG)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(W.POINT)]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.SendInput.argtypes = [W.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = W.UINT
user32.OpenClipboard.argtypes = [W.HWND]
user32.GetClipboardData.argtypes = [W.UINT]
user32.GetClipboardData.restype = W.HANDLE
user32.SetClipboardData.argtypes = [W.UINT, W.HANDLE]
user32.SetClipboardData.restype = W.HANDLE
user32.PostThreadMessageW.argtypes = [W.DWORD, W.UINT, W.WPARAM, W.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [W.HHOOK]
kernel32.GetCurrentThreadId.restype = W.DWORD
user32.GetClipboardSequenceNumber.restype = W.DWORD
user32.IsClipboardFormatAvailable.argtypes = [W.UINT]
user32.RegisterClipboardFormatW.argtypes = [W.LPCWSTR]
user32.RegisterClipboardFormatW.restype = W.UINT
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
shell32.DragQueryFileW.restype = W.UINT
kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]
kernel32.GetModuleHandleW.restype = W.HMODULE
kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = W.HGLOBAL
kernel32.GlobalLock.argtypes = [W.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [W.HGLOBAL]
kernel32.GlobalFree.argtypes = [W.HGLOBAL]
kernel32.GlobalSize.argtypes = [W.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x200, 0x20A, 0x20E
WM_APP_STRIPS = 0x8001  # thread message: rebuild the drop strips
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x20B, 0x20C
BUTTON_MSGS = {
    0x201: ("left", True), 0x202: ("left", False),
    0x204: ("right", True), 0x205: ("right", False),
    0x207: ("middle", True), 0x208: ("middle", False),
}
SM_CXSCREEN, SM_CYSCREEN = 0, 1
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79

MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x1, 0x8000, 0x4000
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x800, 0x1000
BUTTON_FLAGS = {  # name: (down flag, up flag, mouseData)
    "left": (0x2, 0x4, 0), "right": (0x8, 0x10, 0), "middle": (0x20, 0x40, 0),
    "x1": (0x80, 0x100, 1), "x2": (0x80, 0x100, 2),
}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x1, 0x2, 0x8
CF_UNICODETEXT = 13
CF_HDROP = 15
CF_DIB = 8
GMEM_MOVEABLE, GMEM_ZEROINIT = 0x0002, 0x0040


class DROPFILES(ctypes.Structure):
    _fields_ = [("pFiles", W.DWORD), ("pt", W.POINT), ("fNC", W.BOOL), ("fWide", W.BOOL)]


def _global_from_bytes(data):
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, len(data))
    if not handle:
        raise MemoryError("GlobalAlloc mislukt")
    ptr = kernel32.GlobalLock(handle)
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(handle)
    return handle


def _virtual_bounds():
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return [x, y, x + w, y + h]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)


def _monitor_rects():
    """One [x0, y0, x1, y1] per monitor, in virtual-desktop pixels."""
    rects = []

    def cb(hmon, hdc, rect, data):
        r = rect.contents
        rects.append([r.left, r.top, r.right, r.bottom])
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(cb), 0)
    return rects


def _open_clipboard():
    for _ in range(10):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


class WinPlatform:
    name = "windows"

    def __init__(self):
        self.handler = None
        self.frozen = None
        self._error = None
        self.hide_cursor = True
        self._cover = None  # tiny invisible window with a blank cursor
        self._drop = None   # OLE drop target on the strips along shared edges
        self._strips = []
        self._strip_rects = []
        self._base = None   # where the cursor is while it clicks in a mirrored window

    # ---- general ----
    def screen_bounds(self):
        return _virtual_bounds()

    def screens(self):
        return _monitor_rects() or [_virtual_bounds()]

    def get_clipboard(self):
        if not _open_clipboard():
            return None
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def set_clipboard(self, text):
        data = (text + "\0").encode("utf-16-le")
        self._set_clipboard_data([(CF_UNICODETEXT, data)])

    def clipboard_seq(self):
        return int(user32.GetClipboardSequenceNumber())

    def _read_format(self, fmt):
        handle = user32.GetClipboardData(fmt)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.string_at(ptr, kernel32.GlobalSize(handle))
        finally:
            kernel32.GlobalUnlock(handle)

    def get_clipboard_image(self):
        """PNG bytes of an image on the clipboard, or None."""
        png_fmt = user32.RegisterClipboardFormatW("PNG")
        has_png = user32.IsClipboardFormatAvailable(png_fmt)
        if not has_png and not user32.IsClipboardFormatAvailable(CF_DIB):
            return None
        if not _open_clipboard():
            return None
        try:
            if has_png:
                return self._read_format(png_fmt)
            dib = self._read_format(CF_DIB)
        finally:
            user32.CloseClipboard()
        return _dib_to_png(dib) if dib else None

    def set_clipboard_content(self, text, png):
        """Text and/or image at once; the app you paste into picks what it wants."""
        items = []
        if text:
            items.append((CF_UNICODETEXT, (text + "\0").encode("utf-16-le")))
        if png:
            items.append((user32.RegisterClipboardFormatW("PNG"), png))
            dib = _png_to_dib(png)
            if dib:
                items.append((CF_DIB, dib))
        self._set_clipboard_data(items)

    def get_clipboard_files(self):
        if not user32.IsClipboardFormatAvailable(CF_HDROP):
            return []
        if not _open_clipboard():
            return []
        try:
            handle = user32.GetClipboardData(CF_HDROP)
            if not handle:
                return []
            count = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
            paths = []
            for i in range(count):
                n = shell32.DragQueryFileW(handle, i, None, 0)
                buf = ctypes.create_unicode_buffer(n + 1)
                shell32.DragQueryFileW(handle, i, buf, n + 1)
                paths.append(buf.value)
            return paths
        finally:
            user32.CloseClipboard()

    def set_clipboard_files(self, paths):
        header = DROPFILES(ctypes.sizeof(DROPFILES), W.POINT(0, 0), False, True)
        names = ("\0".join(paths) + "\0\0").encode("utf-16-le")
        effect = user32.RegisterClipboardFormatW("Preferred DropEffect")
        self._set_clipboard_data([(CF_HDROP, bytes(header) + names),
                                  (effect, (1).to_bytes(4, "little"))])  # DROPEFFECT_COPY

    def _set_clipboard_data(self, items):
        if not _open_clipboard():
            return
        try:
            user32.EmptyClipboard()
            for fmt, data in items:
                handle = _global_from_bytes(data)
                if not user32.SetClipboardData(fmt, handle):
                    kernel32.GlobalFree(handle)
        finally:
            user32.CloseClipboard()

    def injector(self):
        return WinInjector()

    # ---- lock / wake ----
    def is_locked(self):
        # Locked = Windows says the session is locked AND the input is on another
        # desktop. The desktop test alone also fires for a UAC prompt (a secure
        # desktop, no lock); asking Windows alone said "locked" for a session with
        # nobody at the screen. Both together fail safe: when in doubt, not locked.
        if session_lock_state() is False:
            return False
        desk = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desk:
            return True
        try:
            return not user32.SwitchDesktop(desk)
        finally:
            user32.CloseDesktop(desk)

    def lock_screen(self):
        user32.LockWorkStation()

    def wake_display(self):
        kernel32.SetThreadExecutionState(0x00000002)  # ES_DISPLAY_REQUIRED, once
        inp = INPUT(type=0)
        inp.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_MOVE, 0, 0)  # a zero move counts as activity
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    # ---- capture (server side) ----
    def ensure_permissions(self, capture):
        return []  # Windows needs no extra permission

    def open_permission_settings(self, which=None):
        pass

    def start_capture(self, handler):
        self.handler = handler
        self._error = None
        ready = threading.Event()
        threading.Thread(target=self._hook_thread, args=(ready,), daemon=True).start()
        ready.wait(5)
        if self._error:
            raise RuntimeError(self._error)

    def _hook_thread(self, ready):
        # Keep references to the callbacks, or Python frees them.
        self._mouse_cb = HOOKPROC(self._mouse_proc)
        self._key_cb = HOOKPROC(self._key_proc)
        self._tid = kernel32.GetCurrentThreadId()
        hmod = kernel32.GetModuleHandleW(None)
        mh = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_cb, hmod, 0)
        kh = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._key_cb, hmod, 0)
        if not mh or not kh:
            self._error = T("Kan muis en toetsenbord niet uitlezen (Windows-fout %d).") % ctypes.get_last_error()
            for h in (mh, kh):
                if h:
                    user32.UnhookWindowsHookEx(h)
            ready.set()
            return
        try:
            self._create_cover(hmod)
        except Exception:
            traceback.print_exc()  # hiding the cursor is optional
            self._cover = None
        try:
            self._init_drag(hmod)
        except Exception:
            traceback.print_exc()  # dragging to other computers is optional
            self._drop = None
        ready.set()
        msg = W.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.hWnd is None and msg.message == WM_APP_STRIPS:
                    self._make_strips()
                    continue
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._destroy_strips()
            user32.UnhookWindowsHookEx(mh)
            user32.UnhookWindowsHookEx(kh)
            if self._cover:
                user32.DestroyWindow(self._cover)
                self._cover = None

    # The cursor is parked in the middle of the screen while you work on the
    # other computer. Hiding it: a tiny, nearly transparent topmost window
    # under it whose cursor is blank. Created on the hook thread, which pumps
    # its messages.
    def _create_cover(self, hmod):
        self._blank = user32.CreateCursor(hmod, 0, 0, 32, 32,
                                          ctypes.create_string_buffer(b"\xff" * 128),
                                          ctypes.create_string_buffer(b"\x00" * 128))
        self._wndproc = WNDPROC(self._cover_proc)  # keep a reference
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hmod
        wc.hCursor = self._blank
        wc.lpszClassName = "mouseshareCursorCover"
        _register_class(wc)
        ex = 0x00000008 | 0x00000080 | 0x00080000 | 0x08000000  # TOPMOST|TOOLWINDOW|LAYERED|NOACTIVATE
        hwnd = user32.CreateWindowExW(ex, "mouseshareCursorCover", "", 0x80000000,  # WS_POPUP
                                      0, 0, 1, 1, None, None, hmod, None)
        if not hwnd:
            raise OSError("CreateWindowExW %d" % ctypes.get_last_error())
        user32.SetLayeredWindowAttributes(hwnd, 0, 1, 0x2)  # LWA_ALPHA: almost invisible
        self._cover = hwnd

    def _cover_proc(self, hwnd, msg, wparam, lparam):
        if msg == 0x0020:  # WM_SETCURSOR
            user32.SetCursor(self._blank)
            return 1
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_cover(self, x, y):
        if not (self.hide_cursor and self._cover):
            return
        user32.SetWindowPos(self._cover, W.HWND(-1), x - 64, y - 64, 128, 128,
                            0x0010 | 0x0040)  # HWND_TOPMOST, SWP_NOACTIVATE|SWP_SHOWWINDOW
        user32.SetCursor(self._blank)

    def _hide_cover(self):
        if self._cover:
            # Async: this may run on the network thread while the hook thread waits for a lock.
            user32.ShowWindowAsync(self._cover, 0)  # SW_HIDE

    # ---- dragging files and windows to another computer (see win_drag.py) ----
    def _init_drag(self, hmod):
        win_drag.ole32.OleInitialize(None)  # this thread becomes a COM apartment: drop targets live here
        self._drop = win_drag.DropTarget()
        self._strip_proc = WNDPROC(lambda hwnd, m, wp, lp: user32.DefWindowProcW(hwnd, m, wp, lp))
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._strip_proc
        wc.hInstance = hmod
        wc.lpszClassName = "mouseshareDropStrip"
        _register_class(wc)
        self._hmod = hmod
        self._make_strips()

    def set_drag_edges(self, rects):
        """Screen strips (x0, y0, x1, y1) where another computer sits; any thread."""
        self._strip_rects = [tuple(int(v) for v in r) for r in rects]
        tid = getattr(self, "_tid", None)
        if tid:
            user32.PostThreadMessageW(tid, WM_APP_STRIPS, 0, 0)

    def _make_strips(self):
        self._destroy_strips()
        if not getattr(self, "_drop", None):
            return
        ex = 0x00000008 | 0x00000080 | 0x00080000 | 0x08000000  # TOPMOST|TOOLWINDOW|LAYERED|NOACTIVATE
        for x0, y0, x1, y1 in getattr(self, "_strip_rects", []):
            hwnd = user32.CreateWindowExW(ex, "mouseshareDropStrip", "", 0x80000000,
                                          x0, y0, max(1, x1 - x0), max(1, y1 - y0), None, None, self._hmod, None)
            if hwnd:
                user32.SetLayeredWindowAttributes(hwnd, 0, 1, 0x2)  # invisible, but still a drop target
                win_drag.ole32.RegisterDragDrop(hwnd, self._drop.ptr)
                self._strips.append(hwnd)

    def _destroy_strips(self):
        for hwnd in getattr(self, "_strips", []):
            win_drag.ole32.RevokeDragDrop(hwnd)
            user32.DestroyWindow(hwnd)
        self._strips = []

    def _show_strips(self, show):
        for hwnd in getattr(self, "_strips", []):
            user32.SetWindowPos(hwnd, W.HWND(-1), 0, 0, 0, 0,
                                0x0001 | 0x0002 | 0x0010 | (0x0040 if show else 0x0080))
        if not show and getattr(self, "_drop", None):
            self._drop.files = None

    def dragged_files(self):
        drop = getattr(self, "_drop", None)
        return list(drop.files) if drop and drop.files else None

    def moving_window(self):
        return win_drag.moving_window()

    def _tap(self, vk):
        for up in (0, 2):  # KEYEVENTF_KEYUP
            inp = INPUT(type=1)
            inp.ki = KEYBDINPUT(vk, 0, up, 0, win_drag.OUR_INPUT)
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def cancel_drag(self):
        """Escape: Explorer stops dragging, a moved window goes back where it was."""
        self._tap(0x1B)
        if getattr(self, "_drop", None):
            self._drop.files = None

    def capture_window(self, hwnd):
        return win_drag.capture(hwnd)

    def window_title(self, hwnd):
        return win_drag.window_title(hwnd)

    # Clicks on a mirrored window are real clicks here: many programs (Chrome,
    # Tk, ...) ignore posted mouse messages and look at the real button state.
    # The hidden cursor jumps to that point of the real window, clicks, and goes
    # back to its parking spot once no button is held.
    def _abs_move(self, x, y, flags=0, data=0):
        vx, vy, vx2, vy2 = _virtual_bounds()
        nx = int(round((x - vx) * 65535.0 / max(1, vx2 - vx - 1)))
        ny = int(round((y - vy) * 65535.0 / max(1, vy2 - vy - 1)))
        inp = INPUT(type=0)
        inp.mi = MOUSEINPUT(nx, ny, data & 0xFFFFFFFF,
                            MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK | flags,
                            0, win_drag.OUR_INPUT)
        return inp

    def _inject(self, *inputs):
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def _go_to(self, x, y):
        if self.frozen and self._base is None:
            self._hide_cover()  # the blank-cursor window must not catch the click
        self._base = (int(x), int(y))

    def _go_back(self):
        if self._base is None:
            return
        self._base = None
        if self.frozen:
            self._inject(self._abs_move(*self.frozen))
            self._show_cover(*self.frozen)

    def window_mouse(self, hwnd, x, y, button=None, down=None, held=()):
        x, y = int(x), int(y)
        if button is None:  # a move: only while dragging inside the window
            if held:
                self._go_to(x, y)
                self._inject(self._abs_move(x, y))
            return
        if button not in BUTTON_FLAGS:
            return
        down_flag, up_flag, data = BUTTON_FLAGS[button]
        self._go_to(x, y)
        self._inject(self._abs_move(x, y, down_flag if down else up_flag, data))
        if not down and not held:
            self._go_back()

    def window_wheel(self, hwnd, x, y, delta):
        x, y = int(x), int(y)
        away = self._base is None
        self._go_to(x, y)
        self._inject(self._abs_move(x, y, MOUSEEVENTF_WHEEL, int(delta)))
        if away:
            self._go_back()

    def focus_window(self, hwnd):
        user32.SetForegroundWindow(hwnd)  # the click itself also brings it to the front

    def reveal(self, paths):
        import subprocess
        subprocess.Popen(["explorer", "/select,", os.path.normpath(paths[0])])

    def stop_capture(self):
        self.frozen = None
        tid, self._tid = getattr(self, "_tid", None), None
        if tid:
            user32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT

    def _mouse_proc(self, code, wparam, lparam):
        if code == 0:
            try:
                data = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if self._mouse(wparam, data):
                    return 1
            except Exception:
                traceback.print_exc()
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _key_proc(self, code, wparam, lparam):
        if code == 0:
            try:
                data = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if self._key(wparam, data):
                    return 1
            except Exception:
                traceback.print_exc()
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _mouse(self, msg, d):
        if d.dwExtraInfo == win_drag.OUR_INPUT:
            return False  # a click we make in a mirrored window
        h = self.handler
        if msg == WM_MOUSEMOVE:
            x, y = d.pt.x, d.pt.y
            frozen = self.frozen
            if frozen:
                frozen = self._base or frozen  # parked on a mirrored window for a moment
                dx, dy = x - frozen[0], y - frozen[1]
                if dx == 0 and dy == 0:
                    return True
                return h.on_move(x, y, dx, dy)
            return h.on_move(x, y, 0, 0)
        if msg in BUTTON_MSGS:
            button, down = BUTTON_MSGS[msg]
            if button == "left":
                self._show_strips(down)
            return h.on_button(button, down)
        if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            which = (d.mouseData >> 16) & 0xFFFF
            return h.on_button("x1" if which == 1 else "x2", msg == WM_XBUTTONDOWN)
        if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            delta = ctypes.c_short((d.mouseData >> 16) & 0xFFFF).value
            if msg == WM_MOUSEWHEEL:
                return h.on_scroll(0, delta)
            return h.on_scroll(delta, 0)
        return h.is_remote()

    def _key(self, msg, d):
        if d.dwExtraInfo == win_drag.OUR_INPUT:
            return False  # injected by us (Escape to end a drag, Alt to focus a window)
        down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
        ext = bool(d.flags & 0x1)
        name = (
            WIN_VK_TO_NAME.get(d.vkCode)
            or WIN_TO_NAME.get((d.scanCode, ext))
            or WIN_TO_NAME.get((d.scanCode, not ext))
        )
        return self.handler.on_key(name, down)

    def freeze_cursor(self):
        # Park the cursor in the middle of the main screen: from there every
        # (suppressed) movement still shows up as a delta in the hook.
        cx = user32.GetSystemMetrics(SM_CXSCREEN) // 2
        cy = user32.GetSystemMetrics(SM_CYSCREEN) // 2
        user32.SetCursorPos(cx, cy)
        p = W.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        self.frozen = (p.x, p.y)
        self._show_cover(p.x, p.y)
        user32.SetCursorPos(p.x, p.y)  # makes Windows ask the cover window for its (blank) cursor

    def unfreeze_cursor(self, x, y):
        self.frozen = None
        self._base = None
        self._hide_cover()
        user32.SetCursorPos(int(x), int(y))


class WinInjector:
    """Replays events received from the server on this Windows PC."""

    def __init__(self):
        self.keys = set()
        self.buttons = set()

    @staticmethod
    def _send(inp):
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _mouse(self, flags, dx=0, dy=0, data=0):
        inp = INPUT(type=0)
        inp.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
        self._send(inp)

    def move(self, x, y):
        vx, vy, vx2, vy2 = _virtual_bounds()
        nx = int(round((x - vx) * 65535.0 / max(1, vx2 - vx - 1)))
        ny = int(round((y - vy) * 65535.0 / max(1, vy2 - vy - 1)))
        self._mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny)

    def button(self, name, down):
        if name not in BUTTON_FLAGS:
            return
        down_flag, up_flag, data = BUTTON_FLAGS[name]
        if down:
            self.buttons.add(name)
        else:
            self.buttons.discard(name)
        self._mouse(down_flag if down else up_flag, data=data)

    def scroll(self, dx, dy):
        dx, dy = int(round(dx)), int(round(dy))
        if dy:
            self._mouse(MOUSEEVENTF_WHEEL, data=dy)
        if dx:
            self._mouse(MOUSEEVENTF_HWHEEL, data=dx)

    def key(self, name, down):
        inp = INPUT(type=1)
        if name in WIN_VK_KEYS:
            flags = KEYEVENTF_EXTENDEDKEY if name in WIN_VK_EXTENDED else 0
            inp.ki = KEYBDINPUT(WIN_VK_KEYS[name], 0, flags | (0 if down else KEYEVENTF_KEYUP), 0, 0)
        elif name in NAME_TO_WIN:
            scan, ext = NAME_TO_WIN[name]
            flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if ext else 0)
            inp.ki = KEYBDINPUT(0, scan, flags | (0 if down else KEYEVENTF_KEYUP), 0, 0)
        else:
            return
        if down:
            self.keys.add(name)
        else:
            self.keys.discard(name)
        self._send(inp)

    def release_all(self):
        for b in list(self.buttons):
            self.button(b, False)
        for k in list(self.keys):
            self.key(k, False)
