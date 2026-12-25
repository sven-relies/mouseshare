"""A window of the computer with the mouse, shown on another computer.

The program keeps running where it is. MirrorSender (on the computer with the
mouse) sends JPEG frames of the window, about 15 per second, a new one only
when the previous one is out (so a slow network never builds up a delay).
MirrorViewer (on the other computer) shows them in a normal window and reports
where that window is, so clicks and scrolls on the copy can be sent to the
real window.

Messages: server -> client  win_open {id, title, x, y}, win_frame {id, jpg},
                            win_close {id}
          client -> server  win_rect {id, x, y, w, h}, win_close {id}
"""

import base64
import threading
import time

FPS = 15


class MirrorSender:
    def __init__(self, plat, peer, hwnd, wid, log=print):
        self.p, self.peer, self.hwnd, self.id, self.log = plat, peer, hwnd, wid, log
        self.rect = None   # the real window on this screen: left, top, right, bottom
        self.view = None   # the copy on the other screen: x, y, w, h
        self._pending = False
        self._stop = threading.Event()

    def start(self, x, y):
        title = ""
        try:
            title = self.p.window_title(self.hwnd)
        except Exception:
            pass
        msg = {"t": "win_open", "id": self.id, "title": title[:200]}
        if x is not None:
            msg["x"], msg["y"] = round(x), round(y)
        self.peer.link.send(msg)
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def stopped(self):
        return self._stop.is_set()

    def stop(self, tell=True):
        if not self._stop.is_set():
            self._stop.set()
            if tell:
                self.peer.link.send({"t": "win_close", "id": self.id})

    def _run(self):
        while not self._stop.wait(1.0 / FPS):
            if not self._pending:
                self._pending = True
                self.peer.link.send(self._frame)  # captured on the sender thread, when the line is free

    def _frame(self, link):
        self._pending = False
        if self._stop.is_set():
            return None
        try:
            res = self.p.capture_window(self.hwnd)
        except Exception as e:
            print("venster vastleggen mislukt: %r" % e)
            res = None
        if not res:
            self._stop.set()
            return {"t": "win_close", "id": self.id}  # the window is gone or minimised
        jpg, self.rect = res
        return {"t": "win_frame", "id": self.id, "jpg": base64.b64encode(jpg).decode("ascii"),
                "rect": [round(v) for v in self.rect]}

    def set_view(self, msg):
        try:
            x, y, w, h = (float(msg[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            return
        if 1 <= w <= 100000 and 1 <= h <= 100000 and abs(x) < 1e6 and abs(y) < 1e6:
            self.view = (x, y, w, h)

    def to_screen(self, vx, vy, clamp=False):
        """Point on the copy (other screen) -> point on the real window, or None if outside."""
        if not self.view or not self.rect:
            return None
        x, y, w, h = self.view
        fx, fy = (vx - x) / w, (vy - y) / h
        if not clamp and not (0 <= fx < 1 and 0 <= fy < 1):
            return None
        fx, fy = min(max(fx, 0.0), 0.999), min(max(fy, 0.0), 0.999)
        left, top, right, bottom = self.rect
        return left + fx * (right - left), top + fy * (bottom - top)


class MirrorViewer:
    """Tk side: one window per mirrored window. send(msg) goes to the server."""

    def __init__(self, root, send, title_suffix="", with_input=False, on_focus=None):
        self.root = root
        self.send = send
        # with_input: clicks, scrolling and moves in the copy are sent (as
        # "m"/"b"/"s" with the id) to the computer the window belongs to. Used on
        # the computer with the mouse; on the others the server routes input itself.
        self.with_input = with_input
        self.on_focus = on_focus  # callable(id or None): which copy has the keyboard
        self.suffix = title_suffix
        self.wins = {}
        self._latest = {}
        self._scheduled = False

    def handle(self, msg):
        t, wid = msg.get("t"), str(msg.get("id", ""))[:32]
        if t == "win_open":
            self._open(wid, msg)
        elif t == "win_frame" and wid in self.wins:
            self._latest[wid] = msg.get("jpg") or ""
            rect = msg.get("rect")
            if isinstance(rect, list) and len(rect) == 4 and all(isinstance(v, (int, float)) for v in rect):
                self.wins[wid]["rect"] = rect
            if not self._scheduled:
                self._scheduled = True
                self.root.after_idle(self._render)
        elif t == "win_close":
            self._close(wid, tell=False)

    def close_all(self):
        for wid in list(self.wins):
            self._close(wid, tell=False)

    def _open(self, wid, msg):
        import tkinter as tk
        self._close(wid, tell=False)
        top = tk.Toplevel(self.root)
        top.title((str(msg.get("title") or "?")[:120]) + self.suffix)
        label = tk.Label(top, borderwidth=0, highlightthickness=0, bg="black")
        label.pack(fill="both", expand=True)
        try:
            if "x" in msg:
                x, y = int(msg["x"]), int(msg["y"])
            else:  # from another computer: where the mouse is here
                x, y = self.root.winfo_pointerxy()
                x -= 200
            top.geometry("+%d+%d" % (max(0, x - 60), max(0, y - 20)))
        except (TypeError, ValueError):
            pass
        top.protocol("WM_DELETE_WINDOW", lambda: self._close(wid, tell=True))
        top.bind("<Configure>", lambda e: self._report(wid))
        self.wins[wid] = {"top": top, "label": label, "photo": None, "size": None, "rect": None}
        if self.with_input:
            label.bind("<Motion>", lambda e: self._mouse(wid, e, None))
            label.bind("<ButtonPress>", lambda e: self._mouse(wid, e, True))
            label.bind("<ButtonRelease>", lambda e: self._mouse(wid, e, False))
            label.bind("<MouseWheel>", lambda e: self._wheel(wid, e))
            top.bind("<FocusIn>", lambda e: self.on_focus and self.on_focus(wid))
            top.bind("<FocusOut>", lambda e: self.on_focus and self.on_focus(None))

    def _point(self, wid, e):
        """Point on the label -> point on the real window over there."""
        w = self.wins.get(wid)
        if not w or not w["rect"] or not w["size"]:
            return None
        lw, lh = max(1, w["label"].winfo_width()), max(1, w["label"].winfo_height())
        fx, fy = min(max(e.x / lw, 0.0), 0.999), min(max(e.y / lh, 0.0), 0.999)
        l, t, r, b = w["rect"]
        return round(l + fx * (r - l)), round(t + fy * (b - t))

    def _mouse(self, wid, e, down):
        pt = self._point(wid, e)
        if not pt:
            return
        self.send({"t": "m", "id": wid, "x": pt[0], "y": pt[1]})
        if down is not None:
            aqua = self.root.tk.call("tk", "windowingsystem") == "aqua"  # Mac Tk: 2 is the right button
            button = {1: "left", 2: "right" if aqua else "middle", 3: "middle" if aqua else "right"}.get(e.num)
            if button:
                self.send({"t": "b", "id": wid, "b": button, "d": down})

    def _wheel(self, wid, e):
        pt = self._point(wid, e)
        if pt:
            self.send({"t": "m", "id": wid, "x": pt[0], "y": pt[1]})
            self.send({"t": "s", "id": wid, "dx": 0, "dy": e.delta})

    def _close(self, wid, tell):
        w = self.wins.pop(wid, None)
        self._latest.pop(wid, None)
        if w:
            try:
                w["top"].destroy()
            except Exception:
                pass
            if tell:
                self.send({"t": "win_close", "id": wid})

    def _render(self):
        self._scheduled = False
        from PIL import Image, ImageTk
        import io
        latest, self._latest = self._latest, {}
        for wid, data in latest.items():
            w = self.wins.get(wid)
            if not w:
                continue
            try:
                img = Image.open(io.BytesIO(base64.b64decode(data)))
                img.load()
            except Exception:
                continue
            if w["size"] is None:  # first frame: fit on this screen
                sw, sh = self.root.winfo_screenwidth() * 0.9, self.root.winfo_screenheight() * 0.85
                scale = min(1.0, sw / img.width, sh / img.height)
                w["size"] = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
            if img.size != w["size"]:
                img = img.resize(w["size"], Image.BILINEAR)
            w["photo"] = ImageTk.PhotoImage(img)
            w["label"].configure(image=w["photo"], width=w["size"][0], height=w["size"][1])
        for wid in latest:
            self._report(wid)

    def _report(self, wid):
        w = self.wins.get(wid)
        if not w or not w["size"]:
            return
        lab = w["label"]
        try:
            rect = (lab.winfo_rootx(), lab.winfo_rooty(), lab.winfo_width(), lab.winfo_height())
        except Exception:
            return
        if rect != w.get("reported") and rect[2] > 1 and rect[3] > 1:
            w["reported"] = rect
            self.send({"t": "win_rect", "id": wid, "x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3]})
