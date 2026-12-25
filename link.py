"""Connection plumbing shared by server and client.

Link: one sender thread per connection.
  * control messages (mouse, keys) always go first;
  * bulk transfers (files) are sent in chunks only while no control message waits,
    so the mouse never lags behind a file copy;
  * a heartbeat goes out whenever the line has been quiet for HEARTBEAT seconds.
    Both sides do this on their own, so a connection only counts as dead when
    the other side really stopped sending (this used to drop the connection
    after 10 s of non-stop mouse movement).

ClipSync: sends the clipboard (text or files) to the other side and applies
what comes in.
"""

import base64
import collections
import os
import queue
import shutil
import threading
import time
import uuid
from i18n import T

HEARTBEAT = 1.0          # seconds of silence before sending a heartbeat
RECV_TIMEOUT = 10.0      # seconds without anything received = connection lost
CHUNK = 256 * 1024       # file chunk size
FILE_LIMIT = 500 * 1024 * 1024  # max total size of copied files
TEXT_LIMIT = 4 * 1024 * 1024
IMAGE_LIMIT = 64 * 1024 * 1024  # PNG bytes


class Link:
    def __init__(self, chan, on_dead=None):
        self.chan = chan
        self.on_dead = on_dead
        self.q = queue.Queue()
        self.bulk = collections.deque()  # iterators yielding messages
        self.alive = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def send(self, msg):
        """msg: dict, or callable(link) run on the sender thread (may return a dict)."""
        self.q.put(msg)

    def add_bulk(self, iterator):
        self.bulk.append(iterator)
        self.q.put(_WAKE)

    def close(self):
        self.alive = False
        self.q.put(None)

    def _next_item(self):
        while True:
            try:
                return self.q.get(timeout=0 if self.bulk else HEARTBEAT)
            except queue.Empty:
                pass
            if not self.bulk:
                return {"t": "hb"}
            try:
                return next(self.bulk[0])
            except StopIteration:
                self.bulk.popleft()
            except Exception as e:  # e.g. a file vanished mid-transfer
                print("Bulkoverdracht afgebroken: %s" % e)
                self.bulk.popleft()

    def _run(self):
        try:
            while True:
                item = self._next_item()
                if item is None:
                    return
                if item is _WAKE:
                    continue
                if callable(item):
                    item = item(self)
                    if item is None:
                        continue
                self.chan.send(item)
        except Exception:
            pass
        finally:
            self.alive = False
            self.chan.close()
            if self.on_dead:
                self.on_dead()


_WAKE = object()


# ---------------------------------------------------------------- clipboard

def _walk(paths):
    """Yields (absolute path, relative path, size) for files; dirs as size None."""
    for top in paths:
        top = os.path.abspath(top)
        base = os.path.dirname(top)
        if os.path.isdir(top):
            for root, dirs, files in os.walk(top):
                dirs.sort()
                yield root, os.path.relpath(root, base), None
                for f in sorted(files):
                    p = os.path.join(root, f)
                    if os.path.isfile(p):
                        yield p, os.path.relpath(p, base), os.path.getsize(p)
        elif os.path.isfile(top):
            yield top, os.path.basename(top), os.path.getsize(top)


_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(10)} | {"lpt%d" % i for i in range(10)}


def _safe_rel(rel):
    """A relative path from the other computer, made safe to join to our folder:
    no "..", no drive letters or streams (":"), no reserved Windows names."""
    if not isinstance(rel, str) or len(rel) > 1024 or "\x00" in rel:
        raise ValueError("ongeldige bestandsnaam")
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or len(parts) > 64:
        raise ValueError("ongeldige bestandsnaam: %r" % rel)
    for p in parts:
        if p == ".." or ":" in p or p.split(".")[0].strip().lower() in _RESERVED \
                or p != p.rstrip(" .") or any(ord(c) < 32 for c in p):
            raise ValueError("ongeldige bestandsnaam: %r" % rel)
    return os.path.join(*parts)


def _inside(folder, path):
    """path must stay inside folder (also after resolving symbolic links)."""
    root = os.path.realpath(folder)
    full = os.path.realpath(path)
    if os.path.commonpath([root, full]) != root:
        raise ValueError("bestand buiten de ontvangstmap")
    return path


class ClipSync:
    def __init__(self, plat, recv_root, log, allow_clip=True, allow_files=True):
        self.p = plat
        self.allow_clip = allow_clip    # text and images, both ways
        self.allow_files = allow_files  # files and folders, both ways
        self.recv_root = recv_root
        self.log = log
        self.last_seq = None
        self._lock = threading.Lock()
        self._incoming = None  # transfer being received
        self.on_drop = None    # callable(paths): files dragged over (else they go on the clipboard)
        _cleanup(recv_root)

    # ---- outgoing (runs on the Link sender thread) ----
    def push(self, link):
        with self._lock:
            seq = self.p.clipboard_seq()
            if seq == self.last_seq:
                return None
            self.last_seq = seq
        files = self.p.get_clipboard_files() if (self.allow_files or self.allow_clip) else None
        if files:
            if not self.allow_files:
                return None
            entries = list(_walk(files))
            total = sum(e[2] or 0 for e in entries)
            nfiles = sum(1 for e in entries if e[2] is not None)
            if total > FILE_LIMIT:
                self.log(T("Gekopieerde bestanden zijn te groot (%d MB, max %d MB): niet meegestuurd.")
                         % (total >> 20, FILE_LIMIT >> 20))
                return None
            link.add_bulk(self._file_stream(entries, nfiles, total))
            return None
        if not self.allow_clip:
            return None
        text = self.p.get_clipboard()
        if text and len(text) > TEXT_LIMIT:
            text = None
        image = self.p.get_clipboard_image()
        if image and len(image) <= IMAGE_LIMIT:
            link.add_bulk(self._image_stream(text, image))
            return None
        if text:
            return {"t": "clip", "text": text}
        return None

    def send_files(self, link, paths, drop=False):
        """Sends files and folders (dragged ones: drop=True). False if not allowed or too big."""
        if not self.allow_files:
            return False
        entries = list(_walk(paths))
        total = sum(e[2] or 0 for e in entries)
        if not entries or total > FILE_LIMIT:
            if entries:
                self.log(T("Bestanden zijn te groot (%d MB, max %d MB): niet meegestuurd.")
                         % (total >> 20, FILE_LIMIT >> 20))
            return False
        link.add_bulk(self._file_stream(entries, sum(1 for e in entries if e[2] is not None), total, drop))
        return True

    def _image_stream(self, text, png):
        tid = uuid.uuid4().hex[:12]
        yield {"t": "image", "id": tid, "size": len(png), "text": text or ""}
        for i in range(0, len(png), CHUNK):
            yield {"t": "chunk", "id": tid, "data": base64.b64encode(png[i:i + CHUNK]).decode("ascii")}
        yield {"t": "image_end", "id": tid}

    def _file_stream(self, entries, nfiles, total, drop=False):
        tid = uuid.uuid4().hex[:12]
        tops = sorted({_top(rel) for _, rel, _ in entries})
        head = {"t": "files", "id": tid, "count": nfiles, "size": total, "tops": tops}
        if drop:
            head["drop"] = True
        yield head
        for path, rel, size in entries:
            if size is None:
                yield {"t": "dir", "id": tid, "path": rel}
                continue
            yield {"t": "file", "id": tid, "path": rel, "size": size}
            with open(path, "rb") as f:
                while True:
                    data = f.read(CHUNK)
                    if not data:
                        break
                    yield {"t": "chunk", "id": tid, "data": base64.b64encode(data).decode("ascii")}
        yield {"t": "files_end", "id": tid}

    # ---- incoming (runs on the receive thread) ----
    def handle(self, msg):
        try:
            return self._handle(msg)
        except (ValueError, TypeError, KeyError, OSError) as e:
            # a bad name or a full disk stops this transfer, not the connection
            inc = self._incoming
            self.abort()
            if inc and inc.get("kind") == "files":
                shutil.rmtree(inc["dir"], ignore_errors=True)
            self.log(T("Overdracht gestopt: %s") % e)
            return True

    def _handle(self, msg):
        t = msg.get("t")
        if t in ("clip", "image") and not self.allow_clip or t == "files" and not self.allow_files:
            self._incoming = None  # not allowed for this computer: ignore it and what follows
            return True
        if t == "clip":
            text = msg.get("text") or ""
            if isinstance(text, str) and len(text) <= TEXT_LIMIT and text:
                self.p.set_clipboard(text)
                self._mark_set()
            return True
        if t == "files":
            self._close_incoming()
            size = msg.get("size", 0)
            tid = str(msg.get("id", ""))
            if not isinstance(size, int) or size < 0 or size > FILE_LIMIT or not tid.isalnum():
                self._incoming = None
                self.log(T("Bestanden geweigerd: te groot of ongeldig."))
                return True
            folder = os.path.join(self.recv_root, time.strftime("%Y%m%d-%H%M%S-") + tid[:32])
            os.makedirs(folder, exist_ok=True)
            self._incoming = {"id": msg["id"], "kind": "files", "dir": folder, "file": None,
                              "left": size, "drop": msg.get("drop") is True, "tops": [_safe_rel(x) for x in msg.get("tops", [])][:10000]}
            if msg.get("size", 0) > 20 * 1024 * 1024:
                self.log(T("Bestanden ontvangen (%d MB)...") % (msg["size"] >> 20))
            return True
        if t == "image":
            self._close_incoming()
            if msg.get("size", 0) > IMAGE_LIMIT:
                self._incoming = None
                return True
            self._incoming = {"id": msg["id"], "kind": "image", "buf": bytearray(),
                              "text": msg.get("text") or None, "file": None}
            return True
        inc = self._incoming
        if t in ("dir", "file", "chunk", "files_end", "image_end") and (not inc or inc["id"] != msg.get("id")):
            return True  # leftovers of a transfer we abandoned
        if t == "dir":
            os.makedirs(_inside(inc["dir"], os.path.join(inc["dir"], _safe_rel(msg["path"]))), exist_ok=True)
        elif t == "file":
            if inc["file"]:
                inc["file"].close()
            path = _inside(inc["dir"], os.path.join(inc["dir"], _safe_rel(msg["path"])))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            inc["file"] = open(path, "xb")  # never overwrite
        elif t == "chunk":
            data = base64.b64decode(msg["data"])
            if inc["kind"] == "image":
                if len(inc["buf"]) + len(data) > IMAGE_LIMIT:
                    self._incoming = None
                    return True
                inc["buf"] += data
            elif inc["file"]:
                inc["left"] -= len(data)
                if inc["left"] < 0:  # more than announced: stop and throw it away
                    self.abort()
                    shutil.rmtree(inc["dir"], ignore_errors=True)
                    self.log(T("Bestanden geweigerd: te groot of ongeldig."))
                    return True
                inc["file"].write(data)
        elif t == "image_end":
            self._incoming = None
            self.p.set_clipboard_content(inc["text"], bytes(inc["buf"]))
            self._mark_set()
            self.log(T("Afbeelding gekopieerd: plak met %s.") % ("Cmd+V" if self.p.name == "mac" else "Ctrl+V"))
        elif t == "files_end":
            self._close_incoming()
            paths = [os.path.join(inc["dir"], top) for top in inc["tops"]]
            paths = [p for p in paths if os.path.lexists(p)]
            if inc.get("drop") and self.on_drop:
                self.on_drop(paths)
                return True
            self.p.set_clipboard_files(paths)
            self._mark_set()
            n = len(paths)
            self.log(T("%d %s gekopieerd: plak met %s.") % (
                n, T("bestand/map") if n == 1 else T("bestanden/mappen"),
                "Cmd+V" if self.p.name == "mac" else "Ctrl+V"))
        else:
            return False
        return True

    def _mark_set(self):
        with self._lock:
            self.last_seq = self.p.clipboard_seq()  # don't echo it back

    def _close_incoming(self):
        inc = self._incoming
        if inc and inc.get("file"):
            inc["file"].close()
            inc["file"] = None

    def abort(self):
        self._close_incoming()
        self._incoming = None


def place_files(paths, folder):
    """Moves received files into folder without overwriting anything
    ("name (2).ext"). Returns the new paths."""
    out = []
    for p in paths:
        base = os.path.basename(p)
        stem, ext = os.path.splitext(base)
        dest, n = os.path.join(folder, base), 2
        while os.path.lexists(dest):
            dest = os.path.join(folder, "%s (%d)%s" % (stem, n, ext))
            n += 1
        shutil.move(p, dest)
        out.append(dest)
    return out


def desktop_folder():
    home = os.path.expanduser("~")
    for p in (os.path.join(home, "Desktop"), os.path.join(home, "OneDrive", "Desktop"),
              os.path.join(home, "OneDrive", "Bureaublad"), os.path.join(home, "Bureaublad")):
        if os.path.isdir(p):
            return p
    return home


def _top(rel):
    return rel.replace("\\", "/").split("/")[0]


def _cleanup(root, max_age=24 * 3600):
    """Removes received files older than a day."""
    try:
        os.makedirs(root, exist_ok=True)
        now = time.time()
        for name in os.listdir(root):
            p = os.path.join(root, name)
            if now - os.path.getmtime(p) > max_age:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass
