"""macOS input capture and injection (Quartz event taps)."""

import os
import subprocess
import threading
import time
import traceback

import Quartz as Q

from keymap import MAC_TO_NAME, NAME_TO_MAC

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

_CLIP_ENV = dict(os.environ, LANG="en_US.UTF-8", LC_CTYPE="en_US.UTF-8")


def _display_bounds():
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    rects = [Q.CGDisplayBounds(d) for d in ids[:count]] or [Q.CGDisplayBounds(Q.CGMainDisplayID())]
    minx = min(r.origin.x for r in rects)
    miny = min(r.origin.y for r in rects)
    maxx = max(r.origin.x + r.size.width for r in rects)
    maxy = max(r.origin.y + r.size.height for r in rects)
    return [int(minx), int(miny), int(maxx), int(maxy)]


class MacPlatform:
    name = "mac"

    def __init__(self):
        self.handler = None
        self.tap = None
        self._mods_down = set()
        self._error = None

    # ---- general ----
    def screen_bounds(self):
        return _display_bounds()

    def get_clipboard(self):
        try:
            out = subprocess.run(["pbpaste"], capture_output=True, env=_CLIP_ENV, timeout=3)
            return out.stdout.decode("utf-8", "replace")
        except Exception:
            return None

    def set_clipboard(self, text):
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), env=_CLIP_ENV, timeout=3)
        except Exception:
            pass

    def injector(self):
        return MacInjector()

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

    def open_permission_settings(self):
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])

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
        types = list(MOVE_TYPES) + list(BUTTON_TYPES) + list(GESTURE_TYPES) + [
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
            self._error = (
                "Kan toetsenbord/muis niet uitlezen. Geef je Terminal (of Python) toegang via\n"
                "Systeeminstellingen > Privacy en beveiliging > Toegankelijkheid én Invoermonitoring,\n"
                "en start daarna de Terminal opnieuw."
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
        return False

    def freeze_cursor(self):
        # Cursor stops moving but the mouse still reports movement (deltas).
        Q.CGAssociateMouseAndMouseCursorPosition(False)

    def unfreeze_cursor(self, x, y):
        Q.CGWarpMouseCursorPosition((x, y))
        Q.CGAssociateMouseAndMouseCursorPosition(True)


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

    def key(self, name, down):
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
