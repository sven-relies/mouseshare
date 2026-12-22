"""Trusted (paired) and blocked computers, their permissions, and security events.

Each computer decides for itself what another computer may do to it: both
sides must allow the clipboard, files or lock sync before it works.
"""

import collections
import json
import os
import threading
import time

PERMS = ("input", "clipboard", "files", "session")
# least privilege: a new computer only gets mouse and keyboard
DEFAULT_PERMS = {"input": True, "clipboard": False, "files": False, "session": False}


class TrustStore:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self.devices = {}   # fingerprint hex -> {name, os, role, perms, added, last_seen}
        self.blocked = {}   # fingerprint hex -> {name, when}
        self.events = collections.deque(maxlen=100)  # (time, template, args) for the dashboard
        self.listeners = []  # called with (fp hex or None) when something changes
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for fp, d in (data.get("devices") or {}).items():
            if isinstance(d, dict) and len(fp) == 64:
                perms = dict(DEFAULT_PERMS)
                perms.update({k: bool(v) for k, v in (d.get("perms") or {}).items() if k in PERMS})
                d["perms"] = perms
                self.devices[fp] = d
        self.blocked = {fp: b for fp, b in (data.get("blocked") or {}).items() if len(fp) == 64}

    def _save(self):
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"devices": self.devices, "blocked": self.blocked}, f, indent=2)
        os.replace(tmp, self.path)

    def _changed(self, fp):
        for cb in list(self.listeners):
            try:
                cb(fp)
            except Exception:
                pass

    # ---- queries ----
    def get(self, fp):
        with self._lock:
            d = self.devices.get(fp.hex() if isinstance(fp, bytes) else fp)
            return json.loads(json.dumps(d)) if d else None

    def is_blocked(self, fp):
        with self._lock:
            return (fp.hex() if isinstance(fp, bytes) else fp) in self.blocked

    def allowed(self, fp, perm):
        d = self.get(fp)
        return bool(d and d["perms"].get(perm))

    def all(self):
        with self._lock:
            return json.loads(json.dumps(self.devices))

    def by_role(self, role):
        return {fp: d for fp, d in self.all().items() if d.get("role") == role}

    # ---- changes ----
    def add(self, fp, name, os_name, role, perms=None):
        fp = fp.hex() if isinstance(fp, bytes) else fp
        p = dict(DEFAULT_PERMS)
        p.update({k: bool(v) for k, v in (perms or {}).items() if k in PERMS})
        now = time.time()
        with self._lock:
            self.blocked.pop(fp, None)
            self.devices[fp] = {"name": str(name)[:64], "os": str(os_name or "")[:16], "role": role,
                                "perms": p, "added": now, "last_seen": now}
            self._save()
        self.event("Gekoppeld: %s", name)
        self._changed(fp)

    def set_perm(self, fp, perm, value):
        if perm not in PERMS:
            raise ValueError(perm)
        with self._lock:
            d = self.devices.get(fp)
            if not d:
                return
            d["perms"][perm] = bool(value)
            self._save()
        self._changed(fp)

    def remove(self, fp, block=False):
        with self._lock:
            d = self.devices.pop(fp, None)
            name = (d or {}).get("name") or (self.blocked.get(fp) or {}).get("name") or fp[:8]
            if block:
                self.blocked[fp] = {"name": name, "when": time.time()}
            self._save()
        self.event("Geblokkeerd: %s" if block else "Verwijderd: %s", name)
        self._changed(fp)

    def unblock(self, fp):
        with self._lock:
            self.blocked.pop(fp, None)
            self._save()
        self._changed(fp)

    def touch(self, fp, name=None):
        fp = fp.hex() if isinstance(fp, bytes) else fp
        with self._lock:
            d = self.devices.get(fp)
            if not d:
                return
            d["last_seen"] = time.time()
            if name:
                d["name"] = str(name)[:64]
            self._save()

    def event(self, template, *args):
        """template is Dutch with %s (translated when shown); args are names/addresses."""
        now = time.time()
        for when, t, a in list(self.events)[-10:]:
            if t == template and a == args and now - when < 60:
                return  # the same thing again within a minute (a computer retrying)
        self.events.append((now, template, args))
        self._changed(None)


class RateLimiter:
    """At most `limit` failures per `window` seconds per key (an IP address)."""

    def __init__(self, limit=3, window=600.0):
        self.limit = limit
        self.window = window
        self._fails = {}
        self._lock = threading.Lock()

    def _recent(self, key, now):
        lst = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = lst
        return lst

    def blocked(self, key):
        with self._lock:
            return len(self._recent(key, time.time())) >= self.limit

    def fail(self, key):
        with self._lock:
            self._recent(key, time.time()).append(time.time())
