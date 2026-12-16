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
from i18n import T

POLL = 1.5
ASKED_TIMEOUT = 60.0  # a lock we were asked for that never showed up is forgotten after this


class SessionSync:
    def __init__(self, plat, log, enabled=True, on_local_change=None, share_lock=None):
        self.p = plat
        self.log = log
        self.enabled = enabled
        self.on_local_change = on_local_change
        # share_lock() -> False: this lock stays here (the server says you were
        # working on another computer, so it was not you who locked this one)
        self.share_lock = share_lock
        self.links = []
        # Locked because another computer asked: that lock must never be sent
        # back, however long the screen takes to report it. Cleared on unlock.
        self._asked_at = None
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
            asked = self._asked_at is not None
            if asked and not locked and time.time() - self._asked_at > ASKED_TIMEOUT:
                self._asked_at = asked = None
            if locked == was:
                continue
            was = locked
            if not locked:
                self._asked_at = None
            share = not (locked and self.share_lock and not self.share_lock())
            if self.on_local_change:
                self.on_local_change(locked)
            if not self.enabled:
                continue
            if locked and not asked and share:
                self._send({"t": "lock"})
            elif not locked:
                self._send({"t": "wake"})

    def handle(self, msg, source=None):
        """Returns True if msg was a lock/wake message. With more computers
        connected (on the server), it is passed on to the others as well."""
        t = msg.get("t")
        if t == "lock":
            if self.enabled:
                self._send(msg, skip=source)
                if not self._locked():
                    self._asked_at = time.time()
                    self.log(T("Een andere computer is vergrendeld: deze ook."))
                    self.p.lock_screen()
            return True
        if t == "wake":
            if self.enabled:
                self._send(msg, skip=source)
                self.p.wake_display()
            return True
        return False
