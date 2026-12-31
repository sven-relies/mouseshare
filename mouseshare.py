#!/usr/bin/env python3
"""mouseshare: één muis en toetsenbord voor je Mac én je Windows-pc.

Server = de computer waar de muis en het toetsenbord aan vastzitten.
Client = de andere computer.

    python3 mouseshare.py server --edge right
    python  mouseshare.py client [--server <ip>]

Zonder --server zoekt de client de server zelf op het netwerk. De eerste keer
toont de client een koppelcode die je op de server intypt.
Sneltoets Ctrl+Alt+Shift+L (op de server-toetsen) wisselt direct van scherm.
"""

import argparse
import os
import socket
import sys
import tempfile
import threading
import time

import geometry as geo
import link as linkmod
import net
import uuid
from mirror import MirrorSender
from discovery import Beacon, Finder
from keymap import CMD_CTRL_SWAP
from link import ClipSync, Link
from session import SessionSync
from net import DEFAULT_PORT, AuthError, OldVersionError, client_connect, server_accept
from i18n import T

OS_NAMES = {"mac": "Mac", "windows": "Windows", "linux": "Linux"}
HOTKEY_GROUPS = ({"lctrl", "rctrl"}, {"lalt", "ralt"}, {"lshift", "rshift"})
# A lock reported by another computer is shared only if you pressed a shortcut
# on it this recently (Win+L, Ctrl+Cmd+Q: a key with Win/Cmd/Ctrl/Alt held).
# Locks that happen by themselves stay on that computer: idle timeout, lid
# closed, or a lock noticed only when you click or type on its lock screen.
LOCK_KEY_WINDOW = 5.0
SHORTCUT_MODS = {"lctrl", "rctrl", "lalt", "ralt", "lcmd", "rcmd"}
EDGE_ORDER = ("left", "right", "top", "bottom")
# Switching should not bounce: arrive a few pixels inside the other screen, and
# for a moment after a switch, a small movement back does not switch back
# (pushing a mouse against an edge always jitters a pixel or two).
ENTRY_INSET = 4    # arriving on another computer
RETURN_INSET = 4   # arriving back on this one
SWITCH_GRACE = 0.25
DRAG_DWELL = 0.5   # hold a moved window against an edge this long to send it over
MAX_MIRRORS = 4
PORT_FALLBACKS = (0, 10, 20)  # if our port is taken: these next ones (see Server._listen)
EDGE_NAMES = {"left": "links", "right": "rechts", "top": "boven", "bottom": "onder"}


def load_platform():
    if sys.platform == "darwin":
        from plat_mac import MacPlatform
        return MacPlatform()
    if sys.platform == "win32":
        from plat_win import WinPlatform
        return WinPlatform()
    if sys.platform.startswith("linux"):
        from plat_linux import LinuxPlatform
        return LinuxPlatform()
    sys.exit("mouseshare werkt alleen op macOS, Windows en Linux.")


def needs_swap(os_a, os_b):
    """Cmd <-> Ctrl only between a Mac and a non-Mac (Windows and Linux both use Ctrl)."""
    return (os_a == "mac") != (os_b == "mac")


def screens_of(plat):
    """One rectangle per monitor (platforms without screens(): the whole desktop)."""
    try:
        screens = _valid_screens(plat.screens())
    except (AttributeError, OSError, ValueError, TypeError):
        screens = None
    return screens or [list(plat.screen_bounds())]


def _valid_screens(screens):
    if not isinstance(screens, list) or not 0 < len(screens) <= 16:
        return None
    out = [[int(v) for v in r] for r in screens]
    if any(len(r) != 4 or r[2] <= r[0] or r[3] <= r[1] for r in out):
        return None
    return out


def default_recv_dir():
    return os.path.join(tempfile.gettempdir(), "mouseshare-ontvangen")


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# --------------------------------------------------------------------------
# Server
# --------------------------------------------------------------------------

class Peer:
    """One connected computer that this server controls."""

    def __init__(self, name, ip, os_name, chan, link, bounds, keymap, edge, clip, screens=None,
                 fp=None, perms=None):
        self.name, self.ip, self.os = name, ip, os_name
        self.fp = fp            # certificate fingerprint (hex) of this computer
        self.perms = perms or {}  # what it may do, as it was when it connected
        self.chan, self.link = chan, link
        self.screens = screens or [bounds]  # one rectangle per monitor
        self.cb = geo.bbox(self.screens)
        self.keymap = keymap
        self.edge = edge
        self.clip = clip  # per computer: each gets the clipboard when you go there
        self.last_key = 0.0  # when we last sent it a key press

    @property
    def key(self):
        return (self.name, self.ip)


class Server:
    """The computer with the mouse. Up to four others connect, one per screen edge.

    layout: {computer name: edge} from the settings. Computers not in it get the
    default edge if it is free, otherwise the first free edge. on_layout(name,
    edge) is called when a computer gets an edge, so the app can remember it.
    """

    def __init__(self, plat, edge, sec, port, swap=True, invert_scroll=False, log=print,
                 recv_dir=None, discoverable=True, lock_sync=True, layout=None, on_layout=None,
                 on_arrive=None, drag_share=True, on_window=None):
        self.p = plat
        self.log = log
        self._stop = threading.Event()
        self.edge = edge  # default edge for a computer without a place yet
        self.layout = dict(layout or {})
        self.on_layout = on_layout
        self.on_arrive = on_arrive  # called when the cursor comes back to this screen
        self.sec = sec  # net.Security: our identity and the computers we trust
        self.port = port
        self.swap = swap
        self.invert_scroll = invert_scroll
        self.discoverable = discoverable
        self.recv_dir = recv_dir or default_recv_dir()
        self.lock = threading.RLock()
        self.screens = screens_of(plat)
        self.sb = geo.bbox(self.screens)
        self.lock_sync = lock_sync
        self.session = None

        self.peers = {}         # (name, ip) -> Peer
        self.active = None      # the Peer we are working on, or None when local
        self.vx = self.vy = 0.0
        self.held = set()            # every key held right now (for the hotkey)
        self.local_keys = set()      # pressed while local: their release stays local
        self.remote_keys = set()     # pressed while remote: their release stays remote
        self.local_buttons = set()
        self.remote_buttons = set()
        self._switched_at = 0.0   # when the cursor last changed computer
        self._last_left = None    # the computer it just came back from
        self.drag_share = drag_share  # drag files and windows over an edge
        self._drag = None         # {"peer", "files"}: carried over with the left button held
        self._dwell = None        # (peer, window, since): a window held against an edge
        self.mirrors = {}         # id -> MirrorSender: windows shown on another computer
        self._mirror_keys = None  # the mirrored window you clicked in: typing goes there
        self._mirror_press = {}   # button -> MirrorSender it was pressed in
        # the other way: windows of another computer shown here
        self.on_window = on_window  # callable(msg) for win_open/win_frame/win_close, any thread
        self.remote_wins = {}       # window id -> Peer it belongs to
        self.view_focus = None      # id of such a window that has the keyboard focus here
        self._view_keys = set()     # keys pressed into it (their release goes there too)
        self._grab = None           # (peer, since): a window held against the edge over there

    # ---- network ----
    def run(self):
        """Blocks until stop() is called. Raises RuntimeError on startup failure."""
        srv = self._listen()
        srv.listen(8)
        srv.settimeout(0.5)  # lets stop() and Ctrl+C through
        try:
            self.p.start_capture(self)
        except Exception:
            srv.close()
            raise
        beacon = Beacon(self.port, self.p.name) if self.discoverable else None
        self.sec.trust.listeners.append(self._trust_changed)
        self.session = SessionSync(self.p, self.log, self.lock_sync, on_local_change=self._on_local_lock,
                                   share_lock=lambda: self.active is None)
        self._update_drag_edges()
        try:
            self.log(T("Actief op %s. Wacht op de andere computers...") % local_ip())
            while not self._stop.is_set():
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                conn.settimeout(None)
                threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()
        finally:
            if self._trust_changed in self.sec.trust.listeners:
                self.sec.trust.listeners.remove(self._trust_changed)
            if beacon:
                beacon.stop()
            self.session.stop()
            srv.close()
            with self.lock:
                for peer in list(self.peers.values()):
                    self._drop_locked(peer)
            self._update_drag_edges()
            self.p.stop_capture()

    def _listen(self):
        """The listening socket. If our port is taken (e.g. by an old mouseshare
        that hung), use one of the next ones: the others find us by the
        announcement on the network, which says which port."""
        wanted = self.port
        for port in [wanted + extra for extra in PORT_FALLBACKS]:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if sys.platform == "win32":
                # Not SO_REUSEADDR: on Windows that lets us share a port another
                # (hung) program still listens on, and connections may go there.
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                srv.bind(("0.0.0.0", port))
            except OSError:
                srv.close()
                continue
            if port != wanted:
                self.log(T("Poort %d is bezet (misschien een vastgelopen mouseshare): nu poort %d.")
                         % (wanted, port))
            self.port = port
            return srv
        raise RuntimeError(T("Poort %d is al in gebruik (draait mouseshare al?).") % wanted)

    def stop(self):
        self._stop.set()

    def disconnect_all(self):
        """Emergency stop: drop every connection right now (they may reconnect if trusted)."""
        with self.lock:
            for peer in list(self.peers.values()):
                self._drop_locked(peer)

    def _trust_changed(self, fp):
        """A computer was removed, blocked or got other permissions: drop its
        connection, so it can only come back with what it is allowed now."""
        if fp is None:
            return
        dev = self.sec.trust.get(fp)
        with self.lock:
            for peer in list(self.peers.values()):
                if peer.fp == fp and (not dev or dev["perms"] != peer.perms):
                    self.log(T("Verbinding met %s verbroken: rechten gewijzigd of apparaat verwijderd.") % peer.name)
                    self._drop_locked(peer)

    @property
    def connected(self):
        return bool(self.peers)

    @property
    def remote(self):
        return self.active is not None

    def peer_names(self):
        with self.lock:
            return sorted(p.name for p in self.peers.values())

    def placements(self):
        """[(name, edge)] of the connected computers."""
        with self.lock:
            return sorted((p.name, p.edge) for p in self.peers.values())

    def _free_edge(self, wanted, exclude=None):
        used = {p.edge for p in self.peers.values() if p is not exclude}
        for e in [wanted, self.edge] + list(EDGE_ORDER):
            if e in EDGE_ORDER and e not in used:
                return e
        return None

    def set_edge(self, name, edge):
        """Moves a computer to another edge; one already there swaps places."""
        with self.lock:
            self.layout[name] = edge
            mine = [p for p in self.peers.values() if p.name == name]
            for peer in mine:
                if peer.edge == edge:
                    continue
                for other in self.peers.values():
                    if other is not peer and other.edge == edge:
                        other.edge = peer.edge
                        self.layout[other.name] = other.edge
                peer.edge = edge
            self._update_drag_edges()
        if self.on_layout:
            self.on_layout(dict(self.layout))

    def _serve(self, conn, addr):
        chan = None
        try:
            from discovery import computer_name
            chan, info, fp = server_accept(conn, self.sec, {"os": self.p.name, "name": computer_name()},
                                           addr[0])
            bounds = [int(v) for v in info["bounds"]][:4]
            if len(bounds) != 4:
                raise ValueError("ongeldige schermmaten")
            screens = _valid_screens(info.get("screens"))
        except Exception as e:
            if not isinstance(e, (AuthError, ValueError, KeyError, TypeError)):
                e = T("verbinding mislukt (%s)") % e.__class__.__name__
            self.log(T("Verbinding van %s geweigerd: %s") % (addr[0], T(str(e))))
            (chan or conn).close()
            return
        conn.settimeout(linkmod.RECV_TIMEOUT)
        chan.max_frame = net.MAX_FRAME
        perms = (self.sec.trust.get(fp) or {}).get("perms") or {}
        name = str(info.get("name") or addr[0])[:64]
        swap = self.swap and needs_swap(self.p.name, info.get("os"))
        with self.lock:
            if self._stop.is_set():
                chan.close()
                return
            old = self.peers.get((name, addr[0]))
            if old:  # the same computer reconnecting: the old connection is dead
                self._drop_locked(old)
            edge = self._free_edge(self.layout.get(name, self.edge))
            if edge is None:
                self.log(T("%s geweigerd: er zijn al vier computers verbonden.") % name)
                chan.close()
                return
            peer = Peer(name, addr[0], info.get("os"), chan, Link(chan), bounds,
                        CMD_CTRL_SWAP if swap else {}, edge,
                        ClipSync(self.p, self.recv_dir, self.log, allow_clip=perms.get("clipboard"),
                                 allow_files=perms.get("files")), screens, fp=fp, perms=perms)
            self.peers[peer.key] = peer
            if perms.get("session"):
                self.session.attach(peer.link)
            changed = self.layout.get(name) != edge
            self.layout[name] = edge
            self._update_drag_edges()
        if changed and self.on_layout:
            self.on_layout(dict(self.layout))
        self.log(T("Verbonden met %s (%s, %s)%s.") % (
            name, OS_NAMES.get(info.get("os"), "?"), T(EDGE_NAMES[edge]),
            T(", Cmd en Ctrl omgewisseld") if swap else ""))
        try:
            while True:
                msg = chan.recv()
                if msg.get("t") in ("lock", "wake") and not perms.get("session"):
                    continue  # this computer may not lock or wake the others
                if msg.get("t") in ("win_rect", "win_close", "win_open", "win_frame"):
                    self._mirror_msg(peer, msg)
                    continue
                if msg.get("t") == "lock" and not self.lock_was_deliberate(peer):
                    self.log(T("%s is vergrendeld (niet doorgegeven: je typte er niet op).") % name)
                    continue
                if not self.session.handle(msg, source=peer.link):
                    peer.clip.handle(msg)  # heartbeats and unknown messages are ignored
        except Exception as e:
            if not self._stop.is_set() and self.peers.get(peer.key) is peer:
                print("verbinding verbroken: %r" % e)
                self.log(T("Verbinding met %s verbroken. Wacht tot die terug is...") % name)
        finally:
            peer.clip.abort()
            with self.lock:
                if self.peers.get(peer.key) is peer:
                    self._drop_locked(peer)

    def lock_was_deliberate(self, peer):
        with self.lock:
            return self.active is peer and time.time() - peer.last_key < LOCK_KEY_WINDOW

    def _drop_locked(self, peer):
        if self.active is peer:
            self._leave_locked(*self._server_center(), notify=False)
        for wid, m in list(self.mirrors.items()):
            if m.peer is peer:
                m.stop(tell=False)
                del self.mirrors[wid]
        for wid, p in list(self.remote_wins.items()):
            if p is peer:
                del self.remote_wins[wid]
                if self.on_window:
                    self.on_window({"t": "win_close", "id": wid})
        if self.session:
            self.session.detach(peer.link)
        peer.link.close()
        peer.chan.close()
        if self.peers.get(peer.key) is peer:
            del self.peers[peer.key]
            self._update_drag_edges()

    def _on_local_lock(self, locked):
        # Locked while working on another computer: give the mouse back, so
        # you can log in here.
        if locked:
            with self.lock:
                if self.active:
                    self._leave_locked(*self._server_center())

    def _send(self, msg):
        if self.active:
            self.active.link.send(msg)

    # ---- geometry ----
    def _server_center(self):
        x0, y0, x1, y1 = self.sb
        return geo.clamp(self.screens, (x0 + x1) / 2.0, (y0 + y1) / 2.0)

    def _at_edge(self, x, y, e):
        """On the outer edge, or already past it: pushing against the edge, the
        hook can report a point outside the screen that the cursor never reaches."""
        if geo.at_outer_edge(self.screens, x, y, e):
            return True
        return geo.find(self.screens, x, y) is None and geo.beyond(self.screens, x, y, e)

    def _entry_point(self, peer, x, y):
        e = peer.edge
        t = geo.map_along(e, geo.along(e, x, y), self.sb, peer.cb)
        return geo.outer_point(peer.screens, geo.OPPOSITE[e], t, inset=ENTRY_INSET)

    def _exit_point(self):
        """Where the cursor lands on the server, or None if still on the other computer."""
        peer, vx, vy = self.active, self.vx, self.vy
        e = peer.edge
        if not geo.beyond(peer.screens, vx, vy, geo.OPPOSITE[e]):
            return None
        t = geo.map_along(e, geo.along(e, vx, vy), peer.cb, self.sb)
        return geo.outer_point(self.screens, e, t, inset=RETURN_INSET)

    # ---- switching ----
    def _enter_locked(self, peer, cx, cy):
        self._switched_at = time.time()
        self.active = peer
        self.vx, self.vy = float(cx), float(cy)
        self.p.freeze_cursor()
        self._send({"t": "enter", "x": round(cx), "y": round(cy)})
        self._send(peer.clip.push)  # our clipboard goes along (runs on the sender thread)

    def _leave_locked(self, sx, sy, notify=True):
        peer, self.active = self.active, None
        self._switched_at, self._last_left = time.time(), peer
        self.remote_buttons.clear()
        self._drag = None
        self._mirror_press.clear()
        self.p.unfreeze_cursor(sx, sy)
        if notify and peer:
            peer.link.send({"t": "leave"})
            if self.on_arrive:
                self.on_arrive()

    def _ordered_peers(self):
        return sorted(self.peers.values(), key=lambda p: EDGE_ORDER.index(p.edge))

    def _toggle_locked(self):
        """Hotkey: here -> each other computer in turn -> back here."""
        order = self._ordered_peers()
        nxt = None
        if self.active in order:
            i = order.index(self.active)
            nxt = order[i + 1] if i + 1 < len(order) else None
        elif order:
            nxt = order[0]
        if self.active:
            self._leave_locked(*self._server_center())
        if nxt:
            cx0, cy0, cx1, cy1 = nxt.cb
            self._enter_locked(nxt, *geo.clamp(nxt.screens, (cx0 + cx1) / 2.0, (cy0 + cy1) / 2.0))

    # ---- events from the capture layer; return True to swallow locally ----
    def is_remote(self):
        return self.active is not None

    def on_move(self, x, y, dx, dy):
        with self.lock:
            if not self.active:
                if self.peers and self.drag_share and self.local_buttons == {"left"}:
                    return self._drag_over_edge_locked(x, y)
                self._dwell = None
                if self.peers and not self.local_buttons:
                    settling = time.time() - self._switched_at < SWITCH_GRACE
                    for peer in self.peers.values():
                        if settling and peer is self._last_left:
                            continue  # just came back from there: don't bounce
                        if self._at_edge(x, y, peer.edge):
                            self._enter_locked(peer, *self._entry_point(peer, x, y))
                            return True
                return False
            prev = (self.vx, self.vy)
            self.vx += dx
            self.vy += dy
            if not self.remote_buttons and not self._mirror_press \
                    and time.time() - self._switched_at >= SWITCH_GRACE:
                out = self._exit_point()
                if out:
                    self._leave_locked(*out)
                    return True
            elif self.remote_buttons == {"left"} and self.drag_share and not self._mirror_press:
                out = self._exit_point()
                if out and self._grab_window_locked(out):
                    return True
                if not out:
                    self._grab = None
            self.vx, self.vy = geo.clamp(self.active.screens, self.vx, self.vy, prev)
            self._send({"t": "m", "x": round(self.vx), "y": round(self.vy)})
            m, pt = self._mirror_target()
            if m:
                self._call("window_mouse", m.hwnd, *pt, held=set(self._mirror_press))
            return True

    def on_button(self, button, down):
        with self.lock:
            if self.active:
                if self._drag and button == "left" and not down:
                    self._drop_drag_locked()
                    return False  # the release goes to this computer, where the button went down
                m, pt = self._mirror_target(button if not down else None)
                if m:
                    if down:
                        self._mirror_press[button] = m
                        self._mirror_keys = m
                        self._call("focus_window", m.hwnd)
                    else:
                        self._mirror_press.pop(button, None)
                    self._call("window_mouse", m.hwnd, *pt, button=button, down=down,
                               held=set(self._mirror_press))
                    return True
                if down:
                    self._mirror_keys = None  # clicked elsewhere on that computer
                (self.remote_buttons.add if down else self.remote_buttons.discard)(button)
                self._send({"t": "b", "b": button, "d": down})
                return True
            if not down and button in self.remote_buttons:
                self.remote_buttons.discard(button)
                return True
            (self.local_buttons.add if down else self.local_buttons.discard)(button)
            return False

    def on_scroll(self, dx, dy):
        with self.lock:
            if not self.active:
                return False
            m, pt = self._mirror_target()
            if m:
                if dy:
                    self._call("window_wheel", m.hwnd, pt[0], pt[1], dy)
                return True
            if self.invert_scroll:
                dx, dy = -dx, -dy
            self._send({"t": "s", "dx": round(dx, 2), "dy": round(dy, 2)})
            return True

    def on_key(self, name, down):
        with self.lock:
            (self.held.add if down else self.held.discard)(name)
            if down and name == "l" and all(self.held & g for g in HOTKEY_GROUPS):
                self._toggle_locked()
                return True
            if self.active:
                if not down and name in self.local_keys:
                    self.local_keys.discard(name)
                    return False
                if name is None:
                    return True
                m = self._mirror_keys
                if m and not m.stopped and m.peer is self.active and name not in self.remote_keys:
                    (self.local_keys.add if down else self.local_keys.discard)(name)
                    return False  # typing in a mirrored window: it goes to the real one here
                (self.remote_keys.add if down else self.remote_keys.discard)(name)
                if down and name not in SHORTCUT_MODS and self.remote_keys & SHORTCUT_MODS:
                    self.active.last_key = time.time()  # a shortcut, like Win+L
                self._send({"t": "k", "k": self.active.keymap.get(name, name), "d": down})
                return True
            if not down and name in self.remote_keys:
                self.remote_keys.discard(name)  # the other computer released it on "leave"
                return True
            if self._view_key_locked(name, down):
                return True
            (self.local_keys.add if down else self.local_keys.discard)(name)
            return False

    # ---- dragging files and windows to another computer ----
    def _call(self, name, *args, **kw):
        """A platform feature that only some platforms have (else None)."""
        f = getattr(self.p, name, None)
        if f is None:
            return None
        try:
            return f(*args, **kw)
        except Exception as e:
            print("%s mislukt: %r" % (name, e))
            return None

    def _update_drag_edges(self):
        """Invisible drop zones on this screen's edges where another computer sits."""
        strips = []
        if self.drag_share and not self._stop.is_set():
            for peer in self.peers.values():
                strips += _edge_strips(self.screens, peer.edge)
        self._call("set_drag_edges", strips)

    def _drag_over_edge_locked(self, x, y):
        """Left button held at an edge: files from Explorer go over at once, a
        window you move goes over after holding it there DRAG_DWELL seconds."""
        for peer in self.peers.values():
            if not self._at_edge(x, y, peer.edge):
                continue
            files = self._call("dragged_files")
            if files:
                if not peer.perms.get("files"):
                    return False
                self._call("cancel_drag")
                self._dwell = None
                self._enter_locked(peer, *self._entry_point(peer, x, y))
                self._drag = {"peer": peer, "files": files}
                self._send({"t": "drag", "count": len(files)})
                return True
            hwnd = self._call("moving_window")
            if not hwnd or not hasattr(self.p, "capture_window"):
                self._dwell = None
                return False
            now = time.time()
            if not self._dwell or self._dwell[:2] != (peer, hwnd):
                self._dwell = (peer, hwnd, now)
                return False
            if now - self._dwell[2] < DRAG_DWELL:
                return False
            self._dwell = None
            self._call("cancel_drag")  # the window goes back to where it was
            cx, cy = self._entry_point(peer, x, y)
            self._enter_locked(peer, cx, cy)
            self._drag = {"peer": peer, "files": None}
            self._start_mirror_locked(peer, hwnd, cx, cy)
            return True
        self._dwell = None
        return False

    def _grab_window_locked(self, out):
        """Holding the left button, pushed past the edge back to this screen for
        DRAG_DWELL seconds: the window you move over there is shown here."""
        peer, now = self.active, time.time()
        if not self._grab or self._grab[0] is not peer:
            self._grab = (peer, now)
            return False
        if now - self._grab[1] < DRAG_DWELL:
            return False
        self._grab = None
        peer.link.send({"t": "win_grab"})  # before "leave": that releases the button there
        self._leave_locked(*out)
        return True

    def _drop_drag_locked(self):
        drag, self._drag = self._drag, None
        self.local_buttons.discard("left")
        peer = drag["peer"]
        if drag["files"] and peer is self.active:
            if peer.clip.send_files(peer.link, drag["files"], drop=True):
                n = len(drag["files"])
                self.log(T("%d %s naar %s gesleept.") % (
                    n, T("bestand/map") if n == 1 else T("bestanden/mappen"), peer.name))

    def _start_mirror_locked(self, peer, hwnd, x, y):
        for wid, m in list(self.mirrors.items()):
            if m.stopped or m.hwnd == hwnd:
                m.stop()
                del self.mirrors[wid]
        while len(self.mirrors) >= MAX_MIRRORS:
            wid = next(iter(self.mirrors))
            self.mirrors.pop(wid).stop()
        m = MirrorSender(self.p, peer, hwnd, uuid.uuid4().hex[:12], self.log)
        self.mirrors[m.id] = m
        m.start(x, y)
        self.log(T("Venster op %s getoond. Klikken en typen erin gaat naar het echte venster hier.") % peer.name)

    def _mirror_msg(self, peer, msg):
        wid = str(msg.get("id", ""))[:32]
        if msg["t"] in ("win_open", "win_frame") or wid in self.remote_wins:
            self._remote_window(peer, wid, msg)
            return
        with self.lock:
            m = self.mirrors.get(wid)
            if not m or m.peer is not peer:
                return  # only the computer it was sent to can move or close it
            if msg["t"] == "win_rect":
                m.set_view(msg)
            else:
                m.stop(tell=False)
                del self.mirrors[m.id]
                if self._mirror_keys is m:
                    self._mirror_keys = None

    # ---- windows of another computer, shown here (see mirror.py) ----
    def _remote_window(self, peer, wid, msg):
        with self.lock:
            owner = self.remote_wins.get(wid)
            if owner is not None and owner is not peer:
                return  # an id of another computer's window
            if msg["t"] == "win_open":
                if not self.drag_share or not peer.perms.get("input") or not wid.isalnum():
                    peer.link.send({"t": "win_close", "id": wid})
                    return
                if sum(1 for p in self.remote_wins.values() if p is peer) >= MAX_MIRRORS:
                    peer.link.send({"t": "win_close", "id": wid})
                    return
                self.remote_wins[wid] = peer
                self.log(T("Venster van %s hier getoond. Klikken en typen erin gaat naar %s.") % (peer.name, peer.name))
            elif owner is None:
                return
            elif msg["t"] == "win_close":
                del self.remote_wins[wid]
                if self.view_focus == wid:
                    self.view_focus = None
        if self.on_window:
            self.on_window(dict(msg, id=wid))

    def to_window_owner(self, msg):
        """From a shown window (its id in msg): to the computer it belongs to."""
        wid = str(msg.get("id", ""))
        with self.lock:
            peer = self.remote_wins.get(wid)
            if peer is None:
                return
            if msg.get("t") == "win_close":
                del self.remote_wins[wid]
                if self.view_focus == wid:
                    self.view_focus = None
            peer.link.send(msg)

    def _view_key_locked(self, name, down):
        """Typing in a shown window of another computer: the keys go there.
        Alt and the Windows key stay here (Alt+Tab, the Start menu)."""
        if name is None:
            return False
        peer = self.remote_wins.get(self.view_focus) if self.view_focus else None
        if not down and name in self._view_keys:
            self._view_keys.discard(name)
            if peer:
                peer.link.send({"t": "k", "k": peer.keymap.get(name, name), "d": False})
            return True
        if not down or peer is None or name in ("lalt", "ralt", "lcmd", "rcmd") or name in self.local_keys:
            return False
        self._view_keys.add(name)
        peer.link.send({"t": "k", "k": peer.keymap.get(name, name), "d": True})
        return True

    def _mirror_target(self, release=None):
        """(mirror, point on the real window) under the cursor on the other
        computer, or (None, None). release: a button being released, which goes
        to the mirror it was pressed in, wherever the cursor is now."""
        if release:
            held = self._mirror_press.get(release)
        else:  # a move while dragging inside a window stays with that window
            held = next(iter(self._mirror_press.values()), None)
        if held is not None:
            if held.stopped:
                self._mirror_press.clear()
                return None, None
            pt = held.to_screen(self.vx, self.vy, clamp=True)
            return (held, pt) if pt else (None, None)
        if release:
            return None, None
        for m in reversed(list(self.mirrors.values())):
            if m.peer is self.active and not m.stopped:
                pt = m.to_screen(self.vx, self.vy)
                if pt:
                    return m, pt
        return None, None


def _edge_strips(screens, edge, width=2):
    """Rectangles along the outer edge `edge` of the screens."""
    out = []
    for x0, y0, x1, y1 in screens:
        mx, my = (x0 + x1) // 2, (y0 + y1) // 2
        probe = {"left": (x0, my), "right": (x1 - 1, my), "top": (mx, y0), "bottom": (mx, y1 - 1)}[edge]
        if not geo.at_outer_edge(screens, probe[0], probe[1], edge):
            continue
        out.append({"left": (x0, y0, x0 + width, y1), "right": (x1 - width, y0, x1, y1),
                    "top": (x0, y0, x1, y0 + width), "bottom": (x0, y1 - width, x1, y1)}[edge])
    return out


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

class Client:
    """host="" means: find the server on the network (prefer server_name)."""

    def __init__(self, plat, host, port, sec, log=print, server_name=None, recv_dir=None,
                 on_connected=None, finder=None, lock_sync=True, name=None, on_arrive=None,
                 on_window=None):
        self.p = plat
        self.host = (host or "").strip()
        self.port = port
        self.sec = sec  # net.Security: our identity and the servers we trust
        self.server_name = server_name
        self.on_connected = on_connected
        self.finder = finder
        self.clip = ClipSync(plat, recv_dir or default_recv_dir(), log, allow_clip=False, allow_files=False)
        self.clip.on_drop = self._dropped
        self.on_window = on_window  # mirrored windows from the server: callable(msg), any thread
        self._link = None
        self._misses = 0        # failed connection attempts in a row (to try the other ports)
        self._awake_at = 0.0    # when we last told the system the user is active
        self._pos = (0, 0)      # where the server put our cursor
        self._press = None      # (window, bounds) under the cursor when the left button went down
        self.mirrors = {}       # id -> MirrorSender: our windows shown on the server
        self.fp = None  # fingerprint of the server we are connected to
        self.perms = {}
        self.pair_requested = False  # you asked to pair with a new server
        self.lock_sync = lock_sync
        self.session = None
        self._log = log
        self._last_log = None
        self._stop = threading.Event()
        self._chan = None
        self.connected = False
        self.peer_name = None
        self.name = name  # how the server knows us (default: this computer's name)
        self.on_arrive = on_arrive  # called when the cursor arrives on this screen

    def peer_names(self):
        return [self.peer_name] if self.connected and self.peer_name else []

    def send(self, msg):
        """To the server (e.g. where a mirrored window is now); dropped when not connected."""
        link = self._link
        if link and self.connected:
            link.send(msg)

    def _keep_awake(self, force=False):
        """The mouse is here: wake the display if it went off (at most once a second)."""
        now = time.time()
        if force or now - self._awake_at >= 1.0:
            self._awake_at = now
            try:
                self.p.wake_display()
            except Exception as e:
                print("scherm wekken mislukt: %r" % e)

    def _grab_window(self, link):
        """The server says: the window you are moving goes to my screen."""
        press, self._press = self._press, None
        if not press or not hasattr(self.p, "capture_window"):
            return
        wid, before = press
        now = self.p.window_bounds(wid)
        if not now or now == before:
            return  # not moved: you were dragging something else (text, a file)
        if not self.p.can_capture_screen(ask=True):
            self.log(T("Geef mouseshare toestemming voor Schermopname om vensters naar %s te slepen "
                       "(Systeeminstellingen > Privacy en beveiliging).") % (self.peer_name or "?"))
            return
        for k, m in list(self.mirrors.items()):
            if m.stopped or m.hwnd == wid:
                m.stop()
                del self.mirrors[k]
        while len(self.mirrors) >= MAX_MIRRORS:
            self.mirrors.pop(next(iter(self.mirrors))).stop()
        import types
        m = MirrorSender(self.p, types.SimpleNamespace(link=link), wid, uuid.uuid4().hex[:12], self.log)
        self.mirrors[m.id] = m
        m.start(None, None)
        self.log(T("Venster op %s getoond.") % (self.peer_name or "?"))

    def _dropped(self, paths):
        """Files dragged over from the server: put them where you are working."""
        def place():
            try:
                folder = getattr(self.p, "drop_folder", lambda: None)() or linkmod.desktop_folder()
                placed = linkmod.place_files(paths, folder)
            except OSError as e:
                self.log(T("Overdracht gestopt: %s") % e)
                return
            n = len(placed)
            self.log(T("%d %s neergezet in %s.") % (
                n, T("bestand/map") if n == 1 else T("bestanden/mappen"), folder))
            reveal = getattr(self.p, "reveal", None)
            if reveal and placed:
                try:
                    reveal(placed)
                except Exception as e:
                    print("tonen mislukt: %r" % e)
        threading.Thread(target=place, daemon=True).start()

    def log(self, text):
        if text != self._last_log:  # don't repeat "no connection" every retry
            self._last_log = text
            self._log(text)

    def stop(self):
        self._stop.set()
        self.disconnect_all()

    def disconnect_all(self):
        chan = self._chan
        if chan:
            chan.close()

    def _trust_changed(self, fp):
        if fp is not None and fp == self.fp:
            dev = self.sec.trust.get(fp)
            if not dev or dev["perms"] != self.perms:
                self.log(T("Verbinding verbroken: rechten gewijzigd of apparaat verwijderd."))
                self.disconnect_all()

    def _target(self):
        """(name, ip, port) to connect to, or None while nothing suitable is found."""
        if self.host:  # a fixed address: also try the ports the server moves to when ours is taken
            port = self.port + PORT_FALLBACKS[self._misses % len(PORT_FALLBACKS)]
            return self.host, self.host, port
        servers = self.finder.found()
        for s in servers:
            if s["name"] == self.server_name:
                return s["name"], s["ip"], s["port"]
        if len(servers) == 1:  # the only one around (also if it was renamed)
            s = servers[0]
            return s["name"], s["ip"], s["port"]
        if len(servers) > 1:
            self.log(T("Meerdere computers met mouseshare gevonden: kies er een in de instellingen."))
            return None
        self.log(T("Zoekt %s op het netwerk... (staat mouseshare daar aan?)")
                 % (self.server_name or T("de computer met de muis")))
        return None

    def run(self):
        own_finder = self.finder is None and not self.host
        if own_finder:
            self.finder = Finder()
        self.session = SessionSync(self.p, self.log, self.lock_sync)
        self.sec.trust.listeners.append(self._trust_changed)
        try:
            self._loop()
        finally:
            if self._trust_changed in self.sec.trust.listeners:
                self.sec.trust.listeners.remove(self._trust_changed)
            self.session.stop()
            if own_finder:
                self.finder.stop()

    def _loop(self):
        inj = self.p.injector()
        while not self._stop.is_set():
            target = self._target()
            if not target:
                self._stop.wait(1)
                continue
            name, ip, port = target
            chan = link = sock = None
            wait = 2
            try:
                sock = socket.create_connection((ip, port), timeout=5)
                self._chan = sock
                if self._stop.is_set():
                    break
                from discovery import computer_name
                # Pair only with a server you chose: the first one, or after "pair again".
                self.sec.pair_allowed = self.pair_requested or not self.sec.trust.by_role("server")
                chan, info, fp = client_connect(sock, self.sec, {"os": self.p.name,
                                                                  "name": self.name or computer_name(),
                                                                  "bounds": self.p.screen_bounds(),
                                                                  "screens": screens_of(self.p)}, name)
                self._chan = chan
                self.pair_requested = False
                self.fp = fp
                self.perms = perms = (self.sec.trust.get(fp) or {}).get("perms") or {}
                self.clip.allow_clip = bool(perms.get("clipboard"))
                self.clip.allow_files = bool(perms.get("files"))
                sock.settimeout(linkmod.RECV_TIMEOUT)
                chan.max_frame = net.MAX_FRAME
                link = Link(chan)
                self._link = link
                if perms.get("session"):
                    self.session.attach(link)
                self.peer_name = name
                self.connected = True
                self.log(T("Verbonden met %s (%s). Beweeg de muis over de rand van dat scherm.")
                         % (name, OS_NAMES.get(info.get("os"), "?")))
                if self.on_connected:
                    self.on_connected(name, ip)
                allow_input = bool(perms.get("input"))
                while True:
                    msg = chan.recv()
                    t = msg.get("t")
                    if t in ("m", "b", "s", "k", "enter", "win_open", "win_frame", "win_close", "win_grab") \
                            and not allow_input:
                        continue  # this server may not control this computer
                    if t in ("lock", "wake") and not perms.get("session"):
                        continue
                    if t == "m":
                        self._pos = (msg["x"], msg["y"])
                        inj.move(msg["x"], msg["y"])
                        self._keep_awake()
                    elif t == "b":
                        if msg["b"] == "left" and msg["d"] and hasattr(self.p, "window_at"):
                            try:
                                self._press = self.p.window_at(*self._pos)
                            except Exception as e:
                                print("venster zoeken mislukt: %r" % e)
                        inj.button(msg["b"], msg["d"])
                    elif t == "s":
                        inj.scroll(msg["dx"], msg["dy"])
                    elif t == "k":
                        inj.key(msg["k"], msg["d"])
                    elif t == "enter":
                        self._pos = (msg["x"], msg["y"])
                        self._keep_awake(force=True)
                        if msg.get("clip"):  # sent inline by version 1.0 servers
                            self.clip.handle({"t": "clip", "text": msg["clip"]})
                        inj.move(msg["x"], msg["y"])
                        if self.on_arrive:
                            self.on_arrive()
                    elif t == "leave":
                        inj.release_all()
                        link.send(self.clip.push)
                    elif t == "win_grab":
                        self._grab_window(link)
                    elif t == "win_close" and str(msg.get("id")) in self.mirrors:
                        self.mirrors.pop(str(msg.get("id"))).stop(tell=False)  # closed over there
                    elif t in ("win_open", "win_frame", "win_close"):
                        if self.on_window:
                            self.on_window(msg)
                    elif t == "drag":
                        pass  # files are on their way; they arrive as a normal transfer
                    elif t == "ping":  # version 1.0 servers
                        link.send({"t": "pong"})
                    elif not self.session.handle(msg, source=link):
                        self.clip.handle(msg)
            except AuthError as e:
                if not self._stop.is_set():
                    self.log(T("Inloggen bij %s mislukt: %s.") % (name, T(str(e))))
                wait = 30 if isinstance(e, OldVersionError) else 10  # don't hammer the server
            except (OSError, ValueError, KeyError, TypeError) as e:
                if not self.connected:
                    self._misses += 1
                if not self._stop.is_set():
                    if self.connected:
                        print("verbinding verbroken: %r" % e)
                    self.log(T("Zoekt %s... (staat mouseshare daar aan?)") % name)
            finally:
                self.connected = False
                self._link = None
                for m in self.mirrors.values():
                    m.stop(tell=False)
                self.mirrors.clear()
                if self.on_window:
                    self.on_window({"t": "disconnected"})
                inj.release_all()
                self.clip.abort()
                self._chan = None
                self.fp = None
                if link:
                    self.session.detach(link)
                    link.close()
                if chan:
                    chan.close()
                elif sock:
                    sock.close()
            self._stop.wait(wait)


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Deel één muis en toetsenbord tussen Mac en Windows.")
    sub = ap.add_subparsers(dest="mode", required=True)

    s = sub.add_parser("server", help="op de computer met de muis en het toetsenbord")
    s.add_argument("--edge", choices=["left", "right", "top", "bottom"], default="right",
                   help="aan welke kant van dit scherm staat de andere computer (standaard: right)")
    s.add_argument("--no-swap", action="store_true", help="Cmd en Ctrl níet omwisselen tussen Mac en Windows")
    s.add_argument("--invert-scroll", action="store_true", help="scrollrichting omdraaien op de client")

    c = sub.add_parser("client", help="op de andere computer")
    c.add_argument("--server", default="", help="IP-adres van de server (leeg = zelf zoeken)")

    for p in (s, c):
        p.add_argument("--port", type=int, default=DEFAULT_PORT)
        p.add_argument("--data", default=os.path.join(os.path.expanduser("~"), ".mouseshare-cli"),
                       help="map met de sleutel van deze computer en de gekoppelde computers")

    args = ap.parse_args()
    from net import make_security

    def ask_code(req):
        print("Koppelverzoek van %s (%s, %s), vingerafdruk %s" % (req.name, req.os, req.ip, req.short_fp))
        code = input("Typ de code die op die computer staat (leeg = weigeren): ").strip()
        return (code, None) if code else None

    key = make_security(args.data, on_pair_request=ask_code,
                        on_pair_code=lambda code, srv, fp: print(
                            "Koppelcode voor %s (vingerafdruk %s): %s" % (srv, fp, code)))
    plat = load_platform()

    try:
        if args.mode == "server":
            Server(plat, args.edge, key, args.port,
                   swap=not args.no_swap, invert_scroll=args.invert_scroll).run()
        else:
            Client(plat, args.server, args.port, key).run()
    except KeyboardInterrupt:
        print("\nGestopt.")
    except RuntimeError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
