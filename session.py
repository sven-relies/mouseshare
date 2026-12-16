"""Locking and waking both computers together.

Each side checks every POLL seconds whether its own screen is locked and
tells the other side when that changes:
  * locked   -> {"t": "lock"}  the other computer locks too
  * unlocked -> {"t": "wake"}  the other computer's screen wakes up, so you
                               can type its password right away
Unlocking the other side automatically is deliberately not done: that would
need its password.
"""

import threading
import time

POLL = 1.5
ECHO_GUARD = 10.0  # after locking because the other side asked, don't send our own lock back


class SessionSync:
    def __init__(self, plat, log, enabled=True, on_local_change=None):
        self.p = plat
        self.log = log
        self.enabled = enabled
        self.on_local_change = on_local_change
        self.links = []
        self._ignore_lock_until = 0.0
        self._stop = threading.Event()
        if hasattr(plat, "is_locked"):
            threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stop.set()

    def attach(self, link):
        self.links.append(link)

    def detach(self, link):
        if link in self.links:
            self.links.remove(link)

    def _send(self, msg, skip=None):
        for link in list(self.links):
            if link is not skip:
                link.send(msg)

    def _locked(self):
        try:
            return bool(self.p.is_locked())
        except Exception:
            return False

    def _run(self):
        was = self._locked()
        while not self._stop.wait(POLL):
            locked = self._locked()
            if locked == was:
                continue
            was = locked
            if self.on_local_change:
                self.on_local_change(locked)
            if not self.enabled:
                continue
            if locked and time.time() > self._ignore_lock_until:
                self._send({"t": "lock"})
            elif not locked:
                self._send({"t": "wake"})

    def handle(self, msg, source=None):
        """Returns True if msg was a lock/wake message. With more computers
        connected (on the server), it is passed on to the others as well."""
        t = msg.get("t")
        if t == "lock":
            if self.enabled:
                self._ignore_lock_until = time.time() + ECHO_GUARD
                self._send(msg, skip=source)
                if not self._locked():
                    self.log("Een andere computer is vergrendeld: deze ook.")
                    self.p.lock_screen()
            return True
        if t == "wake":
            if self.enabled:
                self._send(msg, skip=source)
                self.p.wake_display()
            return True
        return False
