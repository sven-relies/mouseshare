"""macOS input capture and injection (Quartz event taps)."""

import os
import platform
import subprocess
import threading
import time
import traceback

import Quartz as Q

from keymap import MAC_MEDIA, MAC_MEDIA_TO_NAME, MAC_TO_NAME, NAME_TO_MAC
from i18n import T

_SHIFT = Q.kCGEventFlagMaskShift
_CTRL = Q.kCGEventFlagMaskControl
_ALT = Q.kCGEventFlagMaskAlternate
_CMD = Q.kCGEventFlagMaskCommand
MOD_MASK = {
    "lshift": _SHIFT, "rshift": _SHIFT, "lctrl": _CTRL, "rctrl": _CTRL,
    "lalt": _ALT, "ralt": _ALT, "lcmd": _CMD, "rcmd": _CMD,
}

MOVE_TYPES = (
    Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged,
    Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged,
)
BUTTON_TYPES = {
    Q.kCGEventLeftMouseDown: ("left", True), Q.kCGEventLeftMouseUp: ("left", False),
    Q.kCGEventRightMouseDown: ("right", True), Q.kCGEventRightMouseUp: ("right", False),
    Q.kCGEventOtherMouseDown: (None, True), Q.kCGEventOtherMouseUp: (None, False),
}
OTHER_BUTTON = {2: "middle", 3: "x1", 4: "x2"}
BUTTON_NUMBER = {"middle": 2, "x1": 3, "x2": 4}
# Trackpad gesture event types (swipe, pinch, rotate...). Swallowed while
# the cursor is on the other computer so a swipe doesn't switch Mac spaces.
GESTURE_TYPES = (18, 19, 20, 29, 30, 31, 32)
SYSTEM_DEFINED = 14  # NSEventTypeSystemDefined: media keys (subtype 8)


def _allow_background_cursor_hiding():
    """macOS only lets the frontmost app hide the cursor, unless this (private,
    long-standing) connection property is set. Comparable tools do the same."""
    try:
        import ctypes
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg._CGSDefaultConnection.restype = ctypes.c_int
        cg.CGSSetConnectionProperty.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        cg.CGSSetConnectionProperty.restype = ctypes.c_int
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        key = cf.CFStringCreateWithCString(None, b"SetsCursorInBackground", 0x08000100)
        true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
        cid = cg._CGSDefaultConnection()
        return cg.CGSSetConnectionProperty(cid, cid, key, true) == 0
    except (OSError, AttributeError, ValueError):
        return False


def _display_rects():
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    return [Q.CGDisplayBounds(d) for d in ids[:count]] or [Q.CGDisplayBounds(Q.CGMainDisplayID())]


def _display_bounds():
    rects = _display_rects()
    minx = min(r.origin.x for r in rects)
    miny = min(r.origin.y for r in rects)
    maxx = max(r.origin.x + r.size.width for r in rects)
    maxy = max(r.origin.y + r.size.height for r in rects)
    return [int(minx), int(miny), int(maxx), int(maxy)]


_activity = {}  # IOKit functions and our activity assertion id, made on first use


def _declare_user_activity():
    """IOPMAssertionDeclareUserActivity: True if macOS accepted it."""
    import ctypes
    if not _activity:
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        f = iokit.IOPMAssertionDeclareUserActivity
        f.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        f.restype = ctypes.c_int
        _activity["f"] = f
        _activity["name"] = cf.CFStringCreateWithCString(None, b"mouseshare", 0x08000100)  # UTF-8
        _activity["id"] = ctypes.c_uint32(0)
    a = _activity
    return a["f"](a["name"], 0, ctypes.byref(a["id"])) == 0  # kIOPMUserActiveLocal


def _bounds(w):
    b = w.get("kCGWindowBounds")
    if not b:
        return None
    x, y, bw, bh = b["X"], b["Y"], b["Width"], b["Height"]
    return (x, y, x + bw, y + bh) if bw > 0 and bh > 0 else None


_sck_windows = {}       # window number -> SCWindow
_sck_broken = [False]   # ScreenCaptureKit missing or not allowed: use the old way


def _sck_wait(call, timeout=3.0):
    """Runs an async ScreenCaptureKit call; its completion handler runs on another queue."""
    done, out = threading.Event(), []

    def handler(*args):
        out.append(args)
        done.set()
    call(handler)
    return out[0] if done.wait(timeout) and out else (None, None)


def _sck_capture(wid, w, h):
    """A picture of one window with ScreenCaptureKit, or None."""
    if _sck_broken[0]:
        return None
    try:
        import ScreenCaptureKit as SCK
        if not hasattr(SCK, "SCScreenshotManager"):
            raise ImportError("macOS 14 or later needed")
    except ImportError:
        _sck_broken[0] = True
        return None
    win = _sck_windows.get(wid)
    if win is None:
        content, err = _sck_wait(lambda cb: SCK.SCShareableContent
                                 .getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                                     True, False, cb))
        if content is None:
            return None
        for sw in content.windows():
            _sck_windows[sw.windowID()] = sw
        win = _sck_windows.get(wid)
        if win is None:
            return None
    flt = SCK.SCContentFilter.alloc().initWithDesktopIndependentWindow_(win)
    cfg = SCK.SCStreamConfiguration.alloc().init()
    cfg.setWidth_(w)
    cfg.setHeight_(h)
    cfg.setShowsCursor_(False)
    img, err = _sck_wait(lambda cb: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        flt, cfg, cb))
    if img is None:
        print("ScreenCaptureKit: %s (de oude manier wordt gebruikt)" % err)
        _sck_broken[0] = True  # e.g. not allowed: don't try every frame
    return img


class MacPlatform:
    name = "mac"

    def __init__(self):
        self.handler = None
        self.tap = None
        self._mods_down = set()
        self._error = None
        self._pb = None
        self._pb_lock = threading.Lock()
        self.hide_cursor = True
        self._cursor_hidden = False
        self._can_hide = None

    # ---- general ----
    def screen_bounds(self):
        return _display_bounds()

    def screens(self):
        return [[int(r.origin.x), int(r.origin.y), int(r.origin.x + r.size.width),
                 int(r.origin.y + r.size.height)] for r in _display_rects()]

    # ---- clipboard (NSPasteboard) ----
    def __init_pasteboard(self):
        if self._pb is None:
            import AppKit
            self._ak = AppKit
            self._pb = AppKit.NSPasteboard.generalPasteboard()
        return self._pb

    def clipboard_seq(self):
        with self._pb_lock:
            return int(self.__init_pasteboard().changeCount())

    def get_clipboard(self):
        with self._pb_lock:
            pb = self.__init_pasteboard()
            text = pb.stringForType_(self._ak.NSPasteboardTypeString)
            return str(text) if text is not None else None

    def set_clipboard(self, text):
        with self._pb_lock:
            pb = self.__init_pasteboard()
            pb.clearContents()
            pb.setString_forType_(text, self._ak.NSPasteboardTypeString)

    def get_clipboard_image(self):
        """PNG bytes of an image on the clipboard, or None."""
        with self._pb_lock:
            pb = self.__init_pasteboard()
            ak = self._ak
            data = pb.dataForType_(ak.NSPasteboardTypePNG)
            if data is None:
                tiff = pb.dataForType_(ak.NSPasteboardTypeTIFF)
                if tiff is None:
                    return None
                rep = ak.NSBitmapImageRep.imageRepWithData_(tiff)
                if rep is None:
                    return None
                data = rep.representationUsingType_properties_(ak.NSBitmapImageFileTypePNG, {})
            return bytes(data) if data is not None else None

    def set_clipboard_content(self, text, png):
        """Text and/or image at once; the app you paste into picks what it wants."""
        with self._pb_lock:
            pb = self.__init_pasteboard()
            ak = self._ak
            pb.clearContents()
            if text:
                pb.setString_forType_(text, ak.NSPasteboardTypeString)
            if png:
                import Foundation
                data = Foundation.NSData.dataWithBytes_length_(png, len(png))
                pb.setData_forType_(data, ak.NSPasteboardTypePNG)
                image = ak.NSImage.alloc().initWithData_(data)
                if image is not None:  # many Mac apps only read TIFF
                    pb.setData_forType_(image.TIFFRepresentation(), ak.NSPasteboardTypeTIFF)

    def get_clipboard_files(self):
        with self._pb_lock:
            pb = self.__init_pasteboard()
            ak = self._ak
            urls = pb.readObjectsForClasses_options_(
                [ak.NSURL], {ak.NSPasteboardURLReadingFileURLsOnlyKey: True}) or []
            return [str(u.path()) for u in urls if u.isFileURL()]

    def set_clipboard_files(self, paths):
        with self._pb_lock:
            pb = self.__init_pasteboard()
            pb.clearContents()
            pb.writeObjects_([self._ak.NSURL.fileURLWithPath_(p) for p in paths])

    def injector(self):
        return MacInjector()

    # ---- lock / wake ----
    def is_locked(self):
        info = Q.CGSessionCopyCurrentDictionary()
        return bool(info and info.get("CGSSessionScreenIsLocked", False))

    def lock_screen(self):
        try:
            import ctypes
            login = ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login")
            login.SACLockScreenImmediate()
        except (OSError, AttributeError):
            subprocess.run(["pmset", "displaysleepnow"])  # locks if "require password" is on

    def wake_display(self):
        """Tells macOS the user is active: the display turns on (and stays on).
        Moves we inject do not always wake a display that went to sleep."""
        try:
            if _declare_user_activity():
                return
        except Exception:
            traceback.print_exc()
        subprocess.Popen(["caffeinate", "-u", "-t", "2"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---- capture (server side) ----
    def ensure_permissions(self, capture):
        """Asks macOS for the permissions we need; returns the names still missing."""
        missing = []
        try:
            from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
            if not AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}):
                missing.append("Toegankelijkheid")
        except ImportError:
            pass
        if capture and hasattr(Q, "CGPreflightListenEventAccess"):
            if not Q.CGPreflightListenEventAccess():
                Q.CGRequestListenEventAccess()
                missing.append("Invoermonitoring")
        return missing

    PANES = {"Toegankelijkheid": "Privacy_Accessibility", "Invoermonitoring": "Privacy_ListenEvent"}

    def open_permission_settings(self, which=None):
        anchor = self.PANES.get(which, "Privacy_Accessibility")
        major = int((platform.mac_ver()[0] or "0").split(".")[0])
        if major >= 13:  # System Settings (Ventura and later)
            url = "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?" + anchor
        else:
            url = "x-apple.systempreferences:com.apple.preference.security?" + anchor
        subprocess.Popen(["open", url])

    # ---- files dragged over from the computer with the mouse ----
    def drop_folder(self):
        """The folder of the front Finder window if you are working in Finder, else None (Desktop)."""
        script = ('tell application "Finder"\n'
                  'if frontmost and (count of Finder windows) > 0 then '
                  'return POSIX path of (target of front Finder window as alias)\n'
                  'end tell')
        try:
            out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            return None
        path = out.stdout.strip()
        return path if out.returncode == 0 and path and os.path.isdir(path) else None

    def reveal(self, paths):
        subprocess.Popen(["open", "-R", paths[0]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---- a window of this Mac shown on the computer with the mouse ----
    def window_at(self, x, y):
        """(window number, bounds) of the front normal window at (x, y), or None."""
        own = os.getpid()
        info = Q.CGWindowListCopyWindowInfo(
            Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID)
        for w in info or []:  # front to back
            if w.get("kCGWindowLayer") != 0 or w.get("kCGWindowOwnerPID") == own:
                continue
            b = _bounds(w)
            if b and b[0] <= x < b[2] and b[1] <= y < b[3]:
                return int(w["kCGWindowNumber"]), b
        return None

    def window_bounds(self, wid):
        info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, wid)
        return _bounds(info[0]) if info else None

    def window_title(self, wid):
        info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, wid)
        if not info:
            return ""
        owner, name = info[0].get("kCGWindowOwnerName") or "", info[0].get("kCGWindowName") or ""
        return "%s - %s" % (name, owner) if name and name != owner else owner

    def can_capture_screen(self, ask=False):
        """Screen Recording permission (needed to send a window's picture)."""
        if not hasattr(Q, "CGPreflightScreenCaptureAccess"):
            return True
        if Q.CGPreflightScreenCaptureAccess():
            return True
        if ask:
            Q.CGRequestScreenCaptureAccess()
        return False

    def capture_window(self, wid, max_width=1920, quality=70):
        """(jpeg bytes, (left, top, right, bottom) in points), or None if it is gone."""
        import io
        from PIL import Image
        bounds = self.window_bounds(wid)
        if not bounds:
            return None
        w, h = int(bounds[2] - bounds[0]), int(bounds[3] - bounds[1])
        if w > max_width:
            w, h = max_width, max(1, round(h * max_width / w))
        img = _sck_capture(wid, w, h)  # fast (macOS 14+)
        if img is None:
            # The old way: on new macOS versions about one picture per second.
            img = Q.CGWindowListCreateImage(Q.CGRectNull, Q.kCGWindowListOptionIncludingWindow, wid,
                                            Q.kCGWindowImageBoundsIgnoreFraming | Q.kCGWindowImageNominalResolution)
        if img is None or Q.CGImageGetWidth(img) == 0:
            return None
        # Draw into a buffer with a known pixel layout (BGRX), scaling on the way.
        ctx = Q.CGBitmapContextCreate(None, w, h, 8, w * 4, Q.CGColorSpaceCreateDeviceRGB(),
                                      Q.kCGImageAlphaNoneSkipFirst | Q.kCGBitmapByteOrder32Little)
        Q.CGContextSetInterpolationQuality(ctx, Q.kCGInterpolationMedium)
        Q.CGContextDrawImage(ctx, Q.CGRectMake(0, 0, w, h), img)
        data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(Q.CGBitmapContextCreateImage(ctx)))
        pic = Image.frombuffer("RGB", (w, h), bytes(data), "raw", "BGRX", w * 4, 1)
        out = io.BytesIO()
        pic.save(out, "JPEG", quality=quality)
        return out.getvalue(), bounds

    def start_capture(self, handler):
        self.handler = handler
        self._error = None
        self._mods_down = set()
        ready = threading.Event()
        threading.Thread(target=self._tap_thread, args=(ready,), daemon=True).start()
        ready.wait(5)
        if self._error:
            raise RuntimeError(self._error)

    def _tap_thread(self, ready):
        types = list(MOVE_TYPES) + list(BUTTON_TYPES) + list(GESTURE_TYPES) + [SYSTEM_DEFINED,
            Q.kCGEventScrollWheel, Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged,
        ]
        mask = 0
        for t in types:
            mask |= 1 << t
        self.tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionDefault,
            mask, self._callback, None,
        )
        if not self.tap:
            self._error = T(
                "Kan toetsenbord/muis niet uitlezen. Geef mouseshare toegang via\n"
                "Systeeminstellingen > Privacy en beveiliging > Toegankelijkheid én Invoermonitoring,\n"
                "en start mouseshare daarna opnieuw."
            )
            ready.set()
            return
        self._loop = Q.CFRunLoopGetCurrent()
        source = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), source, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        ready.set()
        Q.CFRunLoopRun()

    def stop_capture(self):
        tap, self.tap = self.tap, None
        if tap:
            Q.CGEventTapEnable(tap, False)
            Q.CFMachPortInvalidate(tap)
            Q.CFRunLoopStop(self._loop)
        Q.CGAssociateMouseAndMouseCursorPosition(True)
        self._show_cursor()

    def _callback(self, proxy, etype, event, refcon):
        try:
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if self.tap:
                    Q.CGEventTapEnable(self.tap, True)
                return event
            return None if self._dispatch(etype, event) else event
        except Exception:
            traceback.print_exc()
            return event

    def _dispatch(self, etype, event):
        h = self.handler
        if etype in MOVE_TYPES:
            loc = Q.CGEventGetLocation(event)
            dx = Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaX)
            dy = Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventDeltaY)
            return h.on_move(loc.x, loc.y, dx, dy)
        if etype in BUTTON_TYPES:
            button, down = BUTTON_TYPES[etype]
            if button is None:
                num = Q.CGEventGetIntegerValueField(event, Q.kCGMouseEventButtonNumber)
                button = OTHER_BUTTON.get(num)
                if button is None:
                    return h.is_remote()
            return h.on_button(button, down)
        if etype == Q.kCGEventScrollWheel:
            fy = Q.CGEventGetDoubleValueField(event, Q.kCGScrollWheelEventFixedPtDeltaAxis1)
            fx = Q.CGEventGetDoubleValueField(event, Q.kCGScrollWheelEventFixedPtDeltaAxis2)
            # Network units: 120 per wheel notch, +y = up, +x = right.
            return h.on_scroll(-fx * 120, fy * 120)
        if etype in (Q.kCGEventKeyDown, Q.kCGEventKeyUp):
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            return h.on_key(MAC_TO_NAME.get(code), etype == Q.kCGEventKeyDown)
        if etype == Q.kCGEventFlagsChanged:
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            name = MAC_TO_NAME.get(code)
            if name == "capslock":
                # macOS reports caps lock as a toggle; send a full tap.
                result = h.on_key(name, True)
                h.on_key(name, False)
                return result
            if name in MOD_MASK:
                flags = Q.CGEventGetFlags(event)
                if not flags & MOD_MASK[name]:
                    down = False
                else:
                    down = name not in self._mods_down
                if down:
                    self._mods_down.add(name)
                else:
                    self._mods_down.discard(name)
                return h.on_key(name, down)
            return h.on_key(None, True)
        if etype in GESTURE_TYPES:
            return h.is_remote()
        if etype == SYSTEM_DEFINED:
            import AppKit
            ns = AppKit.NSEvent.eventWithCGEvent_(event)
            if ns is None or ns.subtype() != 8:
                return False
            data1 = ns.data1()
            name = MAC_MEDIA_TO_NAME.get((data1 & 0xFFFF0000) >> 16)
            if name is None:
                return False  # e.g. brightness: stays on the Mac
            return h.on_key(name, ((data1 & 0xFF00) >> 8) == 0xA)
        return False

    def freeze_cursor(self):
        # Cursor stops moving but the mouse still reports movement (deltas).
        Q.CGAssociateMouseAndMouseCursorPosition(False)
        if self.hide_cursor and not self._cursor_hidden:
            if self._can_hide is None:
                self._can_hide = _allow_background_cursor_hiding()
            if self._can_hide:
                Q.CGDisplayHideCursor(Q.CGMainDisplayID())
                self._cursor_hidden = True

    def unfreeze_cursor(self, x, y):
        Q.CGWarpMouseCursorPosition((x, y))
        Q.CGAssociateMouseAndMouseCursorPosition(True)
        self._show_cursor()

    def _show_cursor(self):
        if self._cursor_hidden:
            Q.CGDisplayShowCursor(Q.CGMainDisplayID())
            self._cursor_hidden = False


class MacInjector:
    """Replays events received from the server on this Mac."""

    def __init__(self):
        self.src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
        self.keys = set()
        self.buttons = set()
        self.pos = (0, 0)
        self.last_click = (None, 0.0, 0)  # button, time, click count
        self.scroll_acc = [0.0, 0.0]

    def _flags(self):
        flags = 0
        for k in self.keys:
            flags |= MOD_MASK.get(k, 0)
        return flags

    def _post(self, ev):
        Q.CGEventSetFlags(ev, self._flags())
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def move(self, x, y):
        self.pos = (x, y)
        b = self.buttons
        if "left" in b:
            t, mb = Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft
        elif "right" in b:
            t, mb = Q.kCGEventRightMouseDragged, Q.kCGMouseButtonRight
        elif b:
            t, mb = Q.kCGEventOtherMouseDragged, Q.kCGMouseButtonCenter
        else:
            t, mb = Q.kCGEventMouseMoved, Q.kCGMouseButtonLeft
        ev = Q.CGEventCreateMouseEvent(self.src, t, self.pos, mb)
        if t == Q.kCGEventOtherMouseDragged:
            Q.CGEventSetIntegerValueField(
                ev, Q.kCGMouseEventButtonNumber, BUTTON_NUMBER.get(next(iter(b)), 2)
            )
        self._post(ev)

    def button(self, name, down):
        if name == "left":
            t = Q.kCGEventLeftMouseDown if down else Q.kCGEventLeftMouseUp
            mb = Q.kCGMouseButtonLeft
        elif name == "right":
            t = Q.kCGEventRightMouseDown if down else Q.kCGEventRightMouseUp
            mb = Q.kCGMouseButtonRight
        elif name in BUTTON_NUMBER:
            t = Q.kCGEventOtherMouseDown if down else Q.kCGEventOtherMouseUp
            mb = Q.kCGMouseButtonCenter
        else:
            return
        if down:
            self.buttons.add(name)
            last_b, last_t, count = self.last_click
            now = time.monotonic()
            count = count + 1 if (last_b == name and now - last_t < 0.4) else 1
            self.last_click = (name, now, count)
        else:
            self.buttons.discard(name)
            count = self.last_click[2] if self.last_click[0] == name else 1
        ev = Q.CGEventCreateMouseEvent(self.src, t, self.pos, mb)
        if name in BUTTON_NUMBER:
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventButtonNumber, BUTTON_NUMBER[name])
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, count)
        self._post(ev)

    def scroll(self, dx, dy):
        acc = self.scroll_acc
        acc[0] += dx
        acc[1] += dy
        lines_x = int(acc[0] / 120)
        lines_y = int(acc[1] / 120)
        acc[0] -= lines_x * 120
        acc[1] -= lines_y * 120
        if lines_x or lines_y:
            ev = Q.CGEventCreateScrollWheelEvent(
                self.src, Q.kCGScrollEventUnitLine, 2, lines_y, -lines_x
            )
            self._post(ev)

    def _media(self, nx, down):
        import AppKit
        flags = 0xA00 if down else 0xB00
        ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeSystemDefined, (0, 0), flags, 0, 0, None, 8, (nx << 16) | flags, -1)
        Q.CGEventPost(Q.kCGHIDEventTap, ev.CGEvent())

    def key(self, name, down):
        if name in MAC_MEDIA:
            self._media(MAC_MEDIA[name], down)
            return
        code = NAME_TO_MAC.get(name)
        if code is None:
            return
        if down:
            self.keys.add(name)
        else:
            self.keys.discard(name)
        ev = Q.CGEventCreateKeyboardEvent(self.src, code, down)
        if name in MOD_MASK:
            Q.CGEventSetType(ev, Q.kCGEventFlagsChanged)
        self._post(ev)

    def release_all(self):
        for b in list(self.buttons):
            self.button(b, False)
        for k in list(self.keys):
            self.key(k, False)
