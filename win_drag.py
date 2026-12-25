"""Windows: drag files or a window to another computer.

* Files: while the left button is held, thin invisible windows lie along the
  screen edges where another computer sits. They are OLE drop targets, so when
  you drag files from Explorer against such an edge, Windows hands us the list
  of files (DragEnter). mouseshare then cancels the drag here (Escape) and
  carries the files along to the other computer.
* Windows: GetGUIThreadInfo tells whether a window is being moved (you hold its
  title bar). Held against the edge, it is mirrored to the other computer:
  captured with PrintWindow, sent as JPEG frames; clicks on the copy are posted
  back to the real window.

Pure ctypes; Pillow (already used for the tray icon) encodes the frames.
"""

import ctypes
import ctypes.wintypes as W
import io

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

OUR_INPUT = 0x6D735348  # dwExtraInfo of input we inject ourselves: the hooks let it pass
HRESULT = ctypes.c_long
S_OK, E_NOINTERFACE = 0, -2147467262
DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
CF_HDROP, TYMED_HGLOBAL, DVASPECT_CONTENT = 15, 1, 1
GUI_INMOVESIZE = 0x2


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    import uuid
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


IID_IUNKNOWN = bytes(_guid("00000000-0000-0000-C000-000000000046"))
IID_IDROPTARGET = bytes(_guid("00000122-0000-0000-C000-000000000046"))


class FORMATETC(ctypes.Structure):
    _fields_ = [("cfFormat", ctypes.c_ushort), ("ptd", ctypes.c_void_p), ("dwAspect", W.DWORD),
                ("lindex", ctypes.c_long), ("tymed", W.DWORD)]


class STGMEDIUM(ctypes.Structure):
    _fields_ = [("tymed", W.DWORD), ("hGlobal", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]


# IDropTarget methods. POINTL is 8 bytes: on x64 it travels by value as one integer.
QI = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
REF = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
ENTER = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, W.DWORD, ctypes.c_int64,
                           ctypes.POINTER(W.DWORD))
OVER = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, W.DWORD, ctypes.c_int64, ctypes.POINTER(W.DWORD))
LEAVE = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p)
GETDATA = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(FORMATETC), ctypes.POINTER(STGMEDIUM))


class _VTBL(ctypes.Structure):
    _fields_ = [("QueryInterface", QI), ("AddRef", REF), ("Release", REF), ("DragEnter", ENTER),
                ("DragOver", OVER), ("DragLeave", LEAVE), ("Drop", ENTER)]


class _OBJ(ctypes.Structure):
    _fields_ = [("vtbl", ctypes.POINTER(_VTBL))]


shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, W.UINT, ctypes.c_wchar_p, W.UINT]
shell32.DragQueryFileW.restype = W.UINT
ole32.ReleaseStgMedium.argtypes = [ctypes.POINTER(STGMEDIUM)]
ole32.RegisterDragDrop.argtypes = [W.HWND, ctypes.c_void_p]
ole32.RevokeDragDrop.argtypes = [W.HWND]
ole32.OleGetClipboard.argtypes = [ctypes.POINTER(ctypes.c_void_p)]


def files_from_dataobject(pdo):
    """The file list (CF_HDROP) in an IDataObject, or None."""
    if not pdo:
        return None
    vtbl = ctypes.cast(pdo, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    get_data = GETDATA(vtbl[3])
    fmt = FORMATETC(CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
    stg = STGMEDIUM()
    if get_data(pdo, ctypes.byref(fmt), ctypes.byref(stg)) != S_OK:
        return None
    try:
        files = []
        for i in range(shell32.DragQueryFileW(stg.hGlobal, 0xFFFFFFFF, None, 0)):
            n = shell32.DragQueryFileW(stg.hGlobal, i, None, 0)
            buf = ctypes.create_unicode_buffer(n + 1)
            shell32.DragQueryFileW(stg.hGlobal, i, buf, n + 1)
            files.append(buf.value)
        return files or None
    finally:
        ole32.ReleaseStgMedium(ctypes.byref(stg))


def release(punk):
    vtbl = ctypes.cast(punk, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    REF(vtbl[2])(punk)


class DropTarget:
    """A COM IDropTarget in Python: remembers the files dragged over it."""

    def __init__(self):
        self.files = None
        self._vtbl = _VTBL(QI(self._qi), REF(lambda this: 1), REF(lambda this: 1), ENTER(self._enter),
                           OVER(self._over), LEAVE(self._leave), ENTER(self._drop))
        self._obj = _OBJ(ctypes.pointer(self._vtbl))
        self.ptr = ctypes.addressof(self._obj)

    def _qi(self, this, riid, ppv):
        if ctypes.string_at(riid, 16) in (IID_IUNKNOWN, IID_IDROPTARGET):
            ppv[0] = this
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _enter(self, this, pdo, keys, pt, effect):
        try:
            self.files = files_from_dataobject(pdo)
        except Exception:
            self.files = None
        effect[0] = DROPEFFECT_COPY if self.files else DROPEFFECT_NONE
        return S_OK

    def _over(self, this, keys, pt, effect):
        effect[0] = DROPEFFECT_COPY if self.files else DROPEFFECT_NONE
        return S_OK

    def _leave(self, this):
        self.files = None
        return S_OK

    def _drop(self, this, pdo, keys, pt, effect):
        # Let go right on the edge: nothing happens here (it goes over when you cross).
        effect[0] = DROPEFFECT_NONE
        self.files = None
        return S_OK


# ------------------------------------------------------------------ moving windows

class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


user32.GetGUIThreadInfo.argtypes = [W.DWORD, ctypes.POINTER(GUITHREADINFO)]


def moving_window():
    """The window you are moving by its title bar right now, or None."""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)):
        return None
    if info.flags & GUI_INMOVESIZE and info.hwndMoveSize:
        return info.hwndMoveSize
    return None


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_alive(hwnd):
    return bool(user32.IsWindow(hwnd))


# ------------------------------------------------------------------ capturing

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", W.WORD), ("biBitCount", W.WORD), ("biCompression", W.DWORD),
                ("biSizeImage", W.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]


for f, a, r in (
        (user32.GetWindowRect, [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL),
        (user32.GetDC, [W.HWND], W.HDC),
        (user32.ReleaseDC, [W.HWND, W.HDC], ctypes.c_int),
        (user32.PrintWindow, [W.HWND, W.HDC, W.UINT], W.BOOL),
        (gdi32.CreateCompatibleDC, [W.HDC], W.HDC),
        (gdi32.CreateCompatibleBitmap, [W.HDC, ctypes.c_int, ctypes.c_int], W.HBITMAP),
        (gdi32.SelectObject, [W.HDC, W.HGDIOBJ], W.HGDIOBJ),
        (gdi32.DeleteObject, [W.HGDIOBJ], W.BOOL),
        (gdi32.DeleteDC, [W.HDC], W.BOOL),
        (gdi32.GetDIBits, [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p,
                           ctypes.POINTER(BITMAPINFOHEADER), W.UINT], ctypes.c_int),
        (user32.PostMessageW, [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        (user32.ScreenToClient, [W.HWND, ctypes.POINTER(W.POINT)], W.BOOL),
        (user32.RealChildWindowFromPoint, [W.HWND, W.POINT], W.HWND),
        (user32.IsWindow, [W.HWND], W.BOOL),
        (user32.IsIconic, [W.HWND], W.BOOL),
        (user32.SetForegroundWindow, [W.HWND], W.BOOL),
        (user32.GetWindowTextLengthW, [W.HWND], ctypes.c_int),
        (user32.GetWindowTextW, [W.HWND, ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int),
        (dwmapi.DwmGetWindowAttribute, [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD], HRESULT)):
    f.argtypes, f.restype = a, r


def frame_rect(hwnd):
    """The visible window on screen (without the invisible resize borders)."""
    r = W.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != S_OK:  # extended frame
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def capture(hwnd, max_width=1920, quality=70):
    """(jpeg bytes, (left, top, right, bottom) on screen), or None if it can't be seen."""
    from PIL import Image
    if not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
        return None
    wr = W.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    w, h = wr.right - wr.left, wr.bottom - wr.top
    if w <= 0 or h <= 0 or w * h > 8000 * 8000:
        return None
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        user32.PrintWindow(hwnd, mem, 2)  # PW_RENDERFULLCONTENT: also GPU-drawn content
        bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h,
                               biPlanes=1, biBitCount=32, biCompression=0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0):
            return None
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    fl, ft, fr, fb = frame_rect(hwnd)
    box = (max(0, fl - wr.left), max(0, ft - wr.top), min(w, fr - wr.left), min(h, fb - wr.top))
    if box[2] > box[0] and box[3] > box[1]:
        img = img.crop(box)
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)), Image.BILINEAR)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality)
    return out.getvalue(), (fl, ft, fr, fb)


# ------------------------------------------------------------------ input for the real window

WM_MOUSEMOVE, WM_MOUSEWHEEL = 0x200, 0x20A
BUTTON_MSG = {("left", True): 0x201, ("left", False): 0x202, ("right", True): 0x204,
              ("right", False): 0x205, ("middle", True): 0x207, ("middle", False): 0x208}
MK = {"left": 0x1, "right": 0x2, "middle": 0x10}


def _target(hwnd, sx, sy):
    """The deepest child window at screen point (sx, sy) and the point in its coordinates."""
    h = hwnd
    for _ in range(32):
        pt = W.POINT(sx, sy)
        user32.ScreenToClient(h, ctypes.byref(pt))
        child = user32.RealChildWindowFromPoint(h, pt)
        if not child or child == h:
            break
        h = child
    pt = W.POINT(sx, sy)
    user32.ScreenToClient(h, ctypes.byref(pt))
    return h, pt.x, pt.y


def _lparam(x, y):
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def post_mouse(hwnd, sx, sy, button=None, down=None, held=()):
    """A move, or a button press/release, delivered to the window at (sx, sy)."""
    h, x, y = _target(hwnd, sx, sy)
    keys = 0
    for b in held:
        keys |= MK.get(b, 0)
    if button is None:
        user32.PostMessageW(h, WM_MOUSEMOVE, keys, _lparam(x, y))
        return
    msg = BUTTON_MSG.get((button, bool(down)))
    if msg:
        user32.PostMessageW(h, WM_MOUSEMOVE, keys, _lparam(x, y))
        user32.PostMessageW(h, msg, keys, _lparam(x, y))


def post_wheel(hwnd, sx, sy, delta):
    h, _, _ = _target(hwnd, sx, sy)
    user32.PostMessageW(h, WM_MOUSEWHEEL, (int(delta) & 0xFFFF) << 16, _lparam(sx, sy))


def focus(hwnd, tap_alt):
    """Bring the real window to the front so typed keys go there. Windows only
    allows that right after input from us: tap Alt first (marked as ours)."""
    tap_alt()
    user32.SetForegroundWindow(hwnd)
