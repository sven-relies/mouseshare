"""A short ring around the cursor when it arrives on this screen.

The ring shrinks and fades in about half a second and follows the cursor.
It never takes clicks or keyboard focus away from the program you work in:
  * Mac:     a borderless, non-activating panel that ignores the mouse
  * Windows: a layered, click-through tool window shown without activation
  * Linux:   a shaped override-redirect window (only the ring is visible,
             and its input region is empty)
Everything here runs on the Tk thread (on the Mac that is the Cocoa main thread).
"""

import sys

SIZE = 140          # window size in pixels (points on the Mac)
DURATION = 0.5      # seconds
FRAME_MS = 16
R_START, R_END = 62, 20
RING = (59, 111, 212)   # accent blue
WIDTH = 6


def create(root):
    """Returns a highlighter with show(), or None if this system can't."""
    try:
        if sys.platform == "darwin":
            return MacRing(root)
        if sys.platform == "win32":
            return WinRing(root)
        return LinuxRing(root)
    except Exception:
        import traceback
        traceback.print_exc()
        return None


class _Animated:
    def __init__(self, root):
        self.root = root
        self.job = None
        self.step = 0
        self.steps = max(1, int(DURATION * 1000 / FRAME_MS))

    def show(self):
        self.step = 0
        if self.job is None:
            self._open()
            self._tick()

    def _tick(self):
        p = self.step / float(self.steps)
        if p >= 1.0:
            self.job = None
            self._close()
            return
        ease = 1 - (1 - p) ** 2  # fast at first, then slower
        self._frame(R_START + (R_END - R_START) * ease, 1.0 - p * p)
        self.step += 1
        self.job = self.root.after(FRAME_MS, self._tick)


class MacRing:
    """Mac: the ring is drawn by a small helper process that is never allowed to
    become the active app (Tk activates its own app as soon as any new window
    appears, which would take the keyboard away from the program you work in)."""

    def __init__(self, root):
        self.proc = None

    def _start(self):
        import subprocess
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--ring-helper"]
        else:
            import os
            cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"),
                   "--ring-helper"]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)

    def show(self):
        for _ in range(2):  # restart the helper once if it went away
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            try:
                self.proc.stdin.write(b"show\n")
                self.proc.stdin.flush()
                return
            except OSError:
                self.proc = None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.stdin.close()  # the helper quits when its input ends


def run_mac_helper():
    """The helper process: draws the ring on "show" lines from stdin, forever."""
    import threading

    import AppKit as ak
    import objc
    from Foundation import NSObject

    app = ak.NSApplication.sharedApplication()
    app.setActivationPolicy_(ak.NSApplicationActivationPolicyProhibited)

    class RingView(ak.NSView):
        def initWithFrame_(self, frame):
            self = objc.super(RingView, self).initWithFrame_(frame)
            if self is not None:
                self.radius = R_START
            return self

        def drawRect_(self, rect):
            c = SIZE / 2.0
            r = self.radius
            path = ak.NSBezierPath.bezierPathWithOvalInRect_(((c - r, c - r), (2 * r, 2 * r)))
            path.setLineWidth_(WIDTH + 3)
            ak.NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.9).setStroke()
            path.stroke()
            path.setLineWidth_(WIDTH)
            ak.NSColor.colorWithCalibratedRed_green_blue_alpha_(
                RING[0] / 255.0, RING[1] / 255.0, RING[2] / 255.0, 1.0).setStroke()
            path.stroke()

    style = ak.NSWindowStyleMaskBorderless | ak.NSWindowStyleMaskNonactivatingPanel
    panel = ak.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (SIZE, SIZE)), style, ak.NSBackingStoreBuffered, False)
    panel.setOpaque_(False)
    panel.setBackgroundColor_(ak.NSColor.clearColor())
    panel.setHasShadow_(False)
    panel.setIgnoresMouseEvents_(True)
    panel.setLevel_(ak.NSScreenSaverWindowLevel)
    panel.setCollectionBehavior_(ak.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | ak.NSWindowCollectionBehaviorStationary
                                 | ak.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setHidesOnDeactivate_(False)
    view = RingView.alloc().initWithFrame_(((0, 0), (SIZE, SIZE)))
    panel.setContentView_(view)
    steps = max(1, int(DURATION * 1000 / FRAME_MS))

    class Animator(NSObject):
        def start_(self, _):
            self.step = 0
            if getattr(self, "timer", None) is None:
                self.timer = ak.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    FRAME_MS / 1000.0, self, "tick:", None, True)
            self.tick_(None)
            panel.orderFrontRegardless()

        def tick_(self, _):
            p = self.step / float(steps)
            if p >= 1.0:
                self.timer.invalidate()
                self.timer = None
                panel.orderOut_(None)
                return
            ease = 1 - (1 - p) ** 2
            m = ak.NSEvent.mouseLocation()
            panel.setFrameOrigin_((m.x - SIZE / 2.0, m.y - SIZE / 2.0))
            view.radius = R_START + (R_END - R_START) * ease
            panel.setAlphaValue_(1.0 - p * p)
            view.setNeedsDisplay_(True)
            self.step += 1

        def quit_(self, _):
            app.terminate_(None)

    anim = Animator.alloc().init()

    def read():
        for line in sys.stdin:
            if line.strip() == "show":
                anim.performSelectorOnMainThread_withObject_waitUntilDone_("start:", None, False)
        anim.performSelectorOnMainThread_withObject_waitUntilDone_("quit:", None, False)

    threading.Thread(target=read, daemon=True).start()
    app.run()


class _TkRing(_Animated):
    KEY = "#ff00fe"  # Windows: this colour becomes see-through

    def __init__(self, root):
        super().__init__(root)
        import tkinter as tk
        top = self.top = tk.Toplevel(root)
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        self.canvas = tk.Canvas(top, width=SIZE, height=SIZE, highlightthickness=0, bd=0, bg=self.KEY)
        self.canvas.pack()
        self.color = "#%02x%02x%02x" % RING

    def _draw(self, radius):
        c, r = SIZE / 2.0, radius
        cv = self.canvas
        cv.delete("all")
        cv.create_oval(c - r, c - r, c + r, c + r, outline="white", width=WIDTH + 3)
        cv.create_oval(c - r, c - r, c + r, c + r, outline=self.color, width=WIDTH)

    def _pointer(self):
        return self.root.winfo_pointerxy()


class WinRing(_TkRing):
    def __init__(self, root):
        super().__init__(root)
        import ctypes
        from ctypes import wintypes as W
        self.user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetWindowLongW.restype = ctypes.c_long
        u.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_uint]
        u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
        self.top.attributes("-transparentcolor", self.KEY)
        self.top.update_idletasks()
        self.hwnd = int(self.top.wm_frame(), 16)
        GWL_EXSTYLE = -20
        WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x80000, 0x20
        WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80, 0x8000000, 0x8
        style = u.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(self.hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT
                         | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        # Tk keeps the window "withdrawn"; from here on Windows itself shows and
        # hides it, so it is never activated.
        self.top.deiconify()
        u.ShowWindow(self.hwnd, 0)  # SW_HIDE

    def _move(self, show=False):
        x, y = self._pointer()
        SWP_NOSIZE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x10, 0x40
        flags = SWP_NOSIZE | SWP_NOACTIVATE | (SWP_SHOWWINDOW if show else 0)
        self.user32.SetWindowPos(self.hwnd, -1, x - SIZE // 2, y - SIZE // 2, 0, 0, flags)  # -1 = HWND_TOPMOST

    def _open(self):
        self._draw(R_START)
        self.top.attributes("-alpha", 1.0)
        self._move(show=True)

    def _frame(self, radius, alpha):
        self._draw(radius)
        self.top.attributes("-alpha", max(0.0, alpha))
        self._move()

    def _close(self):
        self.user32.ShowWindow(self.hwnd, 0)


class LinuxRing(_TkRing):
    """Without a compositor X11 has no see-through windows: the window is plain
    blue and its shape (an X SHAPE mask) is the ring. Nothing is drawn on it, so
    the shape and the picture can never be out of step."""

    def __init__(self, root):
        super().__init__(root)
        self.canvas.configure(bg=self.color)
        from Xlib import display
        from Xlib.ext import shape  # noqa: F401  (registers the SHAPE methods)
        self.d = display.Display()
        if not self.d.has_extension("SHAPE"):
            raise RuntimeError("X server without SHAPE")
        self.top.update_idletasks()
        self.top.deiconify()  # override-redirect: never takes focus
        self.top.update_idletasks()
        self.win = self.d.create_resource_object("window", int(self.top.wm_frame(), 16))
        self._shape(0)  # empty until shown
        self.top.withdraw()

    def _shape(self, radius):
        from Xlib.ext import shape
        w = self.win
        mask = w.create_pixmap(SIZE, SIZE, 1)
        gc = mask.create_gc(foreground=0, background=0)
        mask.fill_rectangle(gc, 0, 0, SIZE, SIZE)
        if radius:
            gc.change(foreground=1, line_width=WIDTH + 2)
            r = int(radius)
            c = SIZE // 2
            mask.arc(gc, c - r, c - r, 2 * r, 2 * r, 0, 360 * 64)
        w.shape_mask(shape.SO.Set, shape.SK.Bounding, 0, 0, mask)
        w.shape_rectangles(shape.SO.Set, shape.SK.Input, 0, 0, 0, [])  # clicks go through
        gc.free()
        mask.free()
        self.d.flush()

    def _move(self):
        x, y = self._pointer()
        self.top.geometry("%dx%d+%d+%d" % (SIZE, SIZE, x - SIZE // 2, y - SIZE // 2))

    def _open(self):
        self._move()
        self.top.deiconify()
        self.top.update_idletasks()
        self._shape(R_START)

    def _frame(self, radius, alpha):
        self._move()
        self._shape(radius)

    def _close(self):
        self._shape(0)
        self.top.withdraw()
