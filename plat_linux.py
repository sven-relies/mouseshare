"""Linux (X11) platform: capture via X grabs, injection via XTest, clipboard via xclip.

Works in X11 sessions (on Ubuntu: choose "Ubuntu on Xorg" at the login screen).
Wayland does not let programs read or move the mouse of other programs, so
there mouseshare says so instead of half-working.

Capture works like this, as in Synergy/Barrier: while the mouse is on this
computer we only watch where the pointer is (and grab the switch hotkey).
When it crosses an edge we grab the pointer and keyboard, park the pointer in
the middle of the screen with an invisible cursor, and every movement away
from the middle is a delta for the other computer.
"""

import hashlib
import os
import queue
import select
import shutil
import subprocess
import threading
import traceback
from urllib.parse import quote, unquote, urlparse

from i18n import T
from keymap import EVDEV_TO_NAME, NAME_TO_EVDEV

POLL = 0.004  # pointer position check while local (250 Hz)
BUTTONS = {1: "left", 2: "middle", 3: "right", 8: "x1", 9: "x2"}
BUTTON_CODES = {v: k for k, v in BUTTONS.items()}
WHEEL = {4: (0, 120), 5: (0, -120), 6: (-120, 0), 7: (120, 0)}  # network units: 120 per notch, +y up


def is_wayland():
    return os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or (
        os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"))


def _require_x11():
    if is_wayland():
        raise RuntimeError(T("mouseshare werkt op Linux alleen in een X11-sessie. Kies bij het inloggen "
                             "voor \"Ubuntu on Xorg\" (of een andere X11-sessie)."))
    if not os.environ.get("DISPLAY"):
        raise RuntimeError(T("Geen X11-scherm gevonden (DISPLAY is leeg)."))


def _display():
    _require_x11()
    from Xlib import display
    return display.Display()


def _screens(d):
    root = d.screen().root
    try:
        from Xlib.ext import randr  # noqa: F401  (registers the extension methods)
        if d.has_extension("RANDR"):
            mons = root.xrandr_get_monitors(is_active=True).monitors
            rects = [[m.x, m.y, m.x + m.width_in_pixels, m.y + m.height_in_pixels] for m in mons]
            if rects:
                return rects
    except Exception:
        pass
    s = d.screen()
    return [[0, 0, s.width_in_pixels, s.height_in_pixels]]


# ---------------------------------------------------------------- clipboard (xclip)

def _xclip(*args, data=None):
    if not shutil.which("xclip"):
        return None
    try:
        r = subprocess.run(["xclip", "-selection", "clipboard"] + list(args), input=data,
                           capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _targets():
    out = _xclip("-o", "-t", "TARGETS")
    return out.decode("utf-8", "replace").split() if out else []


FILE_TARGETS = ("x-special/gnome-copied-files", "text/uri-list")


def _uris_to_paths(text):
    paths = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("file://"):
            p = unquote(urlparse(line).path)
            if os.path.exists(p):
                paths.append(p)
    return paths


class LinuxPlatform:
    name = "linux"

    def __init__(self):
        self.handler = None
        self.hide_cursor = True
        self.frozen = None
        self._requests = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._error = None

    # ---- screen ----
    def screen_bounds(self):
        rects = self.screens()
        return [min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects)]

    def screens(self):
        d = _display()
        try:
            return _screens(d)
        finally:
            d.close()

    # ---- clipboard ----
    def clipboard_seq(self):
        """A fingerprint of the clipboard (X11 has no change counter we can read cheaply)."""
        targets = _targets()
        h = hashlib.sha1(" ".join(sorted(targets)).encode())
        for t in FILE_TARGETS + ("image/png", "UTF8_STRING"):
            if t in targets:
                h.update(_xclip("-o", "-t", t) or b"")
                break
        return h.hexdigest()

    def get_clipboard(self):
        targets = _targets()
        for t in ("UTF8_STRING", "text/plain;charset=utf-8", "STRING", "TEXT"):
            if t in targets:
                out = _xclip("-o", "-t", t)
                return out.decode("utf-8", "replace") if out else None
        return None

    def set_clipboard(self, text):
        _xclip("-i", "-t", "UTF8_STRING", data=text.encode("utf-8"))

    def get_clipboard_image(self):
        if "image/png" in _targets():
            return _xclip("-o", "-t", "image/png")
        return None

    def set_clipboard_content(self, text, png):
        # xclip offers one format at a time: the image wins (text is usually its name).
        if png:
            _xclip("-i", "-t", "image/png", data=png)
        elif text:
            self.set_clipboard(text)

    def get_clipboard_files(self):
        targets = _targets()
        for t in FILE_TARGETS:
            if t in targets:
                out = _xclip("-o", "-t", t)
                return _uris_to_paths(out.decode("utf-8", "replace")) if out else None
        return None

    def set_clipboard_files(self, paths):
        uris = "\n".join("file://" + quote(os.path.abspath(p)) for p in paths)
        _xclip("-i", "-t", "x-special/gnome-copied-files", data=("copy\n" + uris).encode("utf-8"))

    # ---- session ----
    def is_locked(self):
        sid = os.environ.get("XDG_SESSION_ID") or "self"
        try:
            out = subprocess.run(["loginctl", "show-session", sid, "-p", "LockedHint"],
                                 capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return out.strip().lower() == "lockedhint=yes"

    def lock_screen(self):
        for cmd in (["loginctl", "lock-session"], ["xdg-screensaver", "lock"]):
            try:
                if subprocess.run(cmd, capture_output=True, timeout=5).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                continue

    def wake_display(self):
        for cmd in (["xset", "dpms", "force", "on"], ["xset", "s", "reset"]):
            try:
                subprocess.run(cmd, capture_output=True, timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass

    # ---- capture (server side) ----
    def ensure_permissions(self, capture):
        return []  # X11 needs no extra permission

    def open_permission_settings(self, which=None):
        pass

    def start_capture(self, handler):
        _require_x11()
        self.handler = handler
        self._stop.clear()
        self._error = None
        ready = threading.Event()
        self._thread = threading.Thread(target=self._capture_thread, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(5)
        if self._error:
            raise RuntimeError(self._error)

    def stop_capture(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2)

    def freeze_cursor(self):
        self._requests.put(("freeze",))

    def unfreeze_cursor(self, x, y):
        self.frozen = None
        self._requests.put(("unfreeze", int(x), int(y)))

    def _capture_thread(self, ready):
        from Xlib import X, error
        try:
            d = _display()
            root = d.screen().root
        except Exception as e:
            self._error = str(e)
            ready.set()
            return
        mods = X.ControlMask | X.Mod1Mask | X.ShiftMask
        hot = NAME_TO_EVDEV["l"] + 8
        catch = error.CatchError(error.BadAccess)
        for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):  # with caps/num lock on too
            root.grab_key(hot, mods | extra, True, X.GrabModeAsync, X.GrabModeAsync, onerror=catch)
        pix = root.create_pixmap(1, 1, 1)
        blank = pix.create_cursor(pix, (0, 0, 0), (0, 0, 0), 0, 0)
        d.sync()
        ready.set()
        h = self.handler
        center = None
        grabbed = False
        try:
            while not self._stop.is_set():
                # requests from the server logic (any thread)
                while True:
                    try:
                        req = self._requests.get_nowait()
                    except queue.Empty:
                        break
                    if req[0] == "freeze" and not grabbed:
                        rects = _screens(d)
                        r = rects[0]
                        center = ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
                        mask = X.PointerMotionMask | X.ButtonPressMask | X.ButtonReleaseMask
                        root.grab_pointer(False, mask, X.GrabModeAsync, X.GrabModeAsync, X.NONE,
                                          blank if self.hide_cursor else X.NONE, X.CurrentTime)
                        root.grab_keyboard(False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)
                        root.warp_pointer(*center)
                        d.sync()
                        self.frozen = center
                        grabbed = True
                    elif req[0] == "unfreeze":
                        if grabbed:
                            d.ungrab_pointer(X.CurrentTime)
                            d.ungrab_keyboard(X.CurrentTime)
                            grabbed = False
                        root.warp_pointer(req[1], req[2])
                        d.sync()
                # X events: grabbed input, or the hotkey while local
                while d.pending_events():
                    ev = d.next_event()
                    try:
                        self._event(ev, grabbed, center, root, d)
                    except Exception:
                        traceback.print_exc()
                if not grabbed:
                    p = root.query_pointer()
                    # a button held = dragging: never switch computers in the middle of a drag
                    if not p.mask & (X.Button1Mask | X.Button2Mask | X.Button3Mask):
                        # also when it did not move: pushing against an edge must switch
                        h.on_move(p.root_x, p.root_y, 0, 0)
                select.select([d.fileno()], [], [], POLL)
        except Exception:
            traceback.print_exc()
        finally:
            try:
                if grabbed:
                    d.ungrab_pointer(X.CurrentTime)
                    d.ungrab_keyboard(X.CurrentTime)
                d.close()
            except Exception:
                pass

    def _event(self, ev, grabbed, center, root, d):
        from Xlib import X
        h = self.handler
        if ev.type == X.MotionNotify and grabbed:
            dx, dy = ev.root_x - center[0], ev.root_y - center[1]
            if dx or dy:
                root.warp_pointer(*center)
                d.flush()
                h.on_move(ev.root_x, ev.root_y, dx, dy)
        elif ev.type in (X.ButtonPress, X.ButtonRelease) and grabbed:
            down = ev.type == X.ButtonPress
            if ev.detail in WHEEL:
                if down:
                    h.on_scroll(*WHEEL[ev.detail])
            elif ev.detail in BUTTONS:
                h.on_button(BUTTONS[ev.detail], down)
        elif ev.type in (X.KeyPress, X.KeyRelease):
            down = ev.type == X.KeyPress
            name = EVDEV_TO_NAME.get(ev.detail - 8)
            if not grabbed:
                # only the hotkey reaches us while local: tell the server which
                # modifiers are held, as the other platforms do with every key
                if not down:
                    return
                held = [n for n, m in (("lctrl", X.ControlMask), ("lalt", X.Mod1Mask), ("lshift", X.ShiftMask))
                        if ev.state & m]
                for n in held:
                    h.on_key(n, True)
                h.on_key(name, True)
                for n in held:
                    h.on_key(n, False)
                return
            h.on_key(name, down)

    def injector(self):
        return LinuxInjector()


class LinuxInjector:
    """Replays events received from the server on this Linux computer (XTest)."""

    def __init__(self):
        from Xlib import X
        from Xlib.ext import xtest
        self.X, self.xtest = X, xtest
        self.d = _display()
        if not self.d.has_extension("XTEST"):
            raise RuntimeError(T("De X-server mist de XTEST-uitbreiding; mouseshare kan de muis niet bewegen."))
        self.buttons = set()
        self.keys = set()
        self.scroll_acc = [0.0, 0.0]
        self.lock = threading.Lock()

    def _fake(self, *args, **kw):
        with self.lock:
            self.xtest.fake_input(self.d, *args, **kw)
            self.d.sync()

    def move(self, x, y):
        self._fake(self.X.MotionNotify, x=int(x), y=int(y))

    def button(self, name, down):
        code = BUTTON_CODES.get(name)
        if not code:
            return
        (self.buttons.add if down else self.buttons.discard)(name)
        self._fake(self.X.ButtonPress if down else self.X.ButtonRelease, code)

    def scroll(self, dx, dy):
        acc = self.scroll_acc
        acc[0] += dx
        acc[1] += dy
        for axis, neg, pos in ((1, 5, 4), (0, 6, 7)):
            notches = int(acc[axis] / 120)
            acc[axis] -= notches * 120
            code = pos if notches > 0 else neg
            for _ in range(abs(notches)):
                self._fake(self.X.ButtonPress, code)
                self._fake(self.X.ButtonRelease, code)

    def key(self, name, down):
        code = NAME_TO_EVDEV.get(name)
        if code is None:
            return
        (self.keys.add if down else self.keys.discard)(name)
        self._fake(self.X.KeyPress if down else self.X.KeyRelease, code + 8)

    def release_all(self):
        for b in list(self.buttons):
            self.button(b, False)
        for k in list(self.keys):
            self.key(k, False)
        self.scroll_acc = [0.0, 0.0]
