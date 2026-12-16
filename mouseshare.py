#!/usr/bin/env python3
"""mouseshare: één muis en toetsenbord voor je Mac én je Windows-pc.

Server = de computer waar de muis en het toetsenbord aan vastzitten.
Client = de andere computer.

    python3 mouseshare.py server --edge right --password <geheim>
    python  mouseshare.py client [--server <ip>] --password <geheim>

Zonder --server zoekt de client de server zelf op het netwerk.
Sneltoets Ctrl+Alt+Shift+L (op de server-toetsen) wisselt direct van scherm.
"""

import argparse
import getpass
import os
import socket
import sys
import tempfile
import threading

import link as linkmod
from discovery import Beacon, Finder
from keymap import CMD_CTRL_SWAP
from link import ClipSync, Link
from session import SessionSync
from net import DEFAULT_PORT, AuthError, Channel, client_handshake, derive_key, server_handshake

OS_NAMES = {"mac": "Mac", "windows": "Windows"}
HOTKEY_GROUPS = ({"lctrl", "rctrl"}, {"lalt", "ralt"}, {"lshift", "rshift"})


def load_platform():
    if sys.platform == "darwin":
        from plat_mac import MacPlatform
        return MacPlatform()
    if sys.platform == "win32":
        from plat_win import WinPlatform
        return WinPlatform()
    sys.exit("mouseshare werkt alleen op macOS en Windows.")


def default_recv_dir():
    return os.path.join(tempfile.gettempdir(), "mouseshare-ontvangen")


def _map(v, a0, a1, b0, b1):
    return b0 + (v - a0) * (b1 - b0) / max(1.0, a1 - a0)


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

class Server:
    def __init__(self, plat, edge, key, port, swap=True, invert_scroll=False, log=print,
                 recv_dir=None, discoverable=True, lock_sync=True):
        self.p = plat
        self.log = log
        self._stop = threading.Event()
        self.edge = edge
        self.key = key
        self.port = port
        self.swap = swap
        self.invert_scroll = invert_scroll
        self.discoverable = discoverable
        self.lock = threading.RLock()
        self.sb = plat.screen_bounds()
        self.clip = ClipSync(plat, recv_dir or default_recv_dir(), log)
        self.lock_sync = lock_sync
        self.session = None

        self.chan = None
        self.link = None
        self.cb = None          # client screen bounds
        self.keymap = {}

        self.remote = False
        self.vx = self.vy = 0.0
        self.held = set()            # every key held right now (for the hotkey)
        self.local_keys = set()      # pressed while local: their release stays local
        self.remote_keys = set()     # pressed while remote: their release stays remote
        self.local_buttons = set()
        self.remote_buttons = set()

    # ---- network ----
    def run(self):
        """Blocks until stop() is called. Raises RuntimeError on startup failure."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("0.0.0.0", self.port))
        except OSError:
            srv.close()
            raise RuntimeError("Poort %d is al in gebruik (draait mouseshare al?)." % self.port)
        srv.listen(2)
        srv.settimeout(0.5)  # lets stop() and Ctrl+C through
        try:
            self.p.start_capture(self)
        except Exception:
            srv.close()
            raise
        beacon = Beacon(self.port, self.p.name) if self.discoverable else None
        self.session = SessionSync(self.p, self.log, self.lock_sync, on_local_change=self._on_local_lock)
        try:
            self.log("Actief op %s. Wacht op de andere computer..." % local_ip())
            while not self._stop.is_set():
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                conn.settimeout(None)
                threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()
        finally:
            if beacon:
                beacon.stop()
            self.session.stop()
            srv.close()
            with self.lock:
                if self.chan:
                    self._drop_locked()
            self.p.stop_capture()

    def stop(self):
        self._stop.set()

    @property
    def connected(self):
        return self.chan is not None

    def _serve(self, conn, addr):
        conn.settimeout(10)
        chan = Channel(conn)
        try:
            info = server_handshake(chan, self.key, {"os": self.p.name})
            bounds = [int(v) for v in info["bounds"]]
        except Exception as e:
            self.log("Verbinding van %s geweigerd: %s" % (addr[0], e))
            chan.close()
            return
        conn.settimeout(linkmod.RECV_TIMEOUT)
        with self.lock:
            if self._stop.is_set():
                chan.close()
                return
            if self.chan:
                self._drop_locked()
            self.chan, self.cb = chan, bounds
            self.link = Link(chan)
            self.session.attach(self.link)
            swap = self.swap and info.get("os") != self.p.name
            self.keymap = CMD_CTRL_SWAP if swap else {}
            self.peer_name = info.get("name") or addr[0]
        self.log("Verbonden met %s (%s)%s." % (
            info.get("name") or addr[0], OS_NAMES.get(info.get("os"), "?"),
            ", Cmd en Ctrl omgewisseld" if swap else ""))
        try:
            while True:
                msg = chan.recv()
                if not self.session.handle(msg):
                    self.clip.handle(msg)  # heartbeats and unknown messages are ignored
        except Exception as e:
            if not self._stop.is_set() and self.chan is chan:
                print("verbinding verbroken: %r" % e)
                self.log("Verbinding met %s verbroken. Wacht op de andere computer..."
                         % (info.get("name") or addr[0]))
        finally:
            self.clip.abort()
            with self.lock:
                if self.chan is chan:
                    self._drop_locked()

    def _drop_locked(self):
        if self.remote:
            self._leave_locked(*self._server_center(), notify=False)
        if self.session:
            self.session.detach(self.link)
        self.link.close()
        self.chan.close()
        self.chan = self.link = None

    def _on_local_lock(self, locked):
        # Locked while working on the other computer: give the mouse back, so
        # you can log in here.
        if locked:
            with self.lock:
                if self.remote:
                    self._leave_locked(*self._server_center())

    def _send(self, msg):
        if self.link:
            self.link.send(msg)

    # ---- geometry ----
    def _server_center(self):
        x0, y0, x1, y1 = self.sb
        return (x0 + x1) / 2.0, (y0 + y1) / 2.0

    def _at_edge(self, x, y):
        x0, y0, x1, y1 = self.sb
        e = self.edge
        return ((e == "right" and x >= x1 - 1) or (e == "left" and x <= x0)
                or (e == "bottom" and y >= y1 - 1) or (e == "top" and y <= y0))

    def _entry_point(self, x, y):
        sx0, sy0, sx1, sy1 = self.sb
        cx0, cy0, cx1, cy1 = self.cb
        e = self.edge
        if e in ("left", "right"):
            cy = _map(y, sy0, sy1, cy0, cy1)
            return (cx0 if e == "right" else cx1 - 1), cy
        cx = _map(x, sx0, sx1, cx0, cx1)
        return cx, (cy0 if e == "bottom" else cy1 - 1)

    def _exit_point(self):
        """Where the cursor lands on the server, or None if still on the client."""
        sx0, sy0, sx1, sy1 = self.sb
        cx0, cy0, cx1, cy1 = self.cb
        e, vx, vy = self.edge, self.vx, self.vy
        if e == "right" and vx < cx0:
            return sx1 - 3, _map(vy, cy0, cy1, sy0, sy1)
        if e == "left" and vx > cx1 - 1:
            return sx0 + 2, _map(vy, cy0, cy1, sy0, sy1)
        if e == "bottom" and vy < cy0:
            return _map(vx, cx0, cx1, sx0, sx1), sy1 - 3
        if e == "top" and vy > cy1 - 1:
            return _map(vx, cx0, cx1, sx0, sx1), sy0 + 2
        return None

    # ---- switching ----
    def _enter_locked(self, cx, cy):
        self.remote = True
        self.vx, self.vy = float(cx), float(cy)
        self.p.freeze_cursor()
        self._send({"t": "enter", "x": round(cx), "y": round(cy)})
        self._send(self.clip.push)  # our clipboard goes along (runs on the sender thread)

    def _leave_locked(self, sx, sy, notify=True):
        self.remote = False
        self.remote_buttons.clear()
        self.p.unfreeze_cursor(sx, sy)
        if notify:
            self._send({"t": "leave"})

    def _toggle_locked(self):
        if self.remote:
            self._leave_locked(*self._server_center())
        elif self.chan:
            cx0, cy0, cx1, cy1 = self.cb
            self._enter_locked((cx0 + cx1) / 2.0, (cy0 + cy1) / 2.0)

    # ---- events from the capture layer; return True to swallow locally ----
    def is_remote(self):
        return self.remote

    def on_move(self, x, y, dx, dy):
        with self.lock:
            if not self.remote:
                if self.chan and not self.local_buttons and self._at_edge(x, y):
                    self._enter_locked(*self._entry_point(x, y))
                    return True
                return False
            self.vx += dx
            self.vy += dy
            if not self.remote_buttons:
                out = self._exit_point()
                if out:
                    self._leave_locked(*out)
                    return True
            cx0, cy0, cx1, cy1 = self.cb
            self.vx = min(max(self.vx, cx0), cx1 - 1)
            self.vy = min(max(self.vy, cy0), cy1 - 1)
            self._send({"t": "m", "x": round(self.vx), "y": round(self.vy)})
            return True

    def on_button(self, button, down):
        with self.lock:
            if self.remote:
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
            if not self.remote:
                return False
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
            if self.remote:
                if not down and name in self.local_keys:
                    self.local_keys.discard(name)
                    return False
                if name is None:
                    return True
                (self.remote_keys.add if down else self.remote_keys.discard)(name)
                self._send({"t": "k", "k": self.keymap.get(name, name), "d": down})
                return True
            if not down and name in self.remote_keys:
                self.remote_keys.discard(name)
                return True
            (self.local_keys.add if down else self.local_keys.discard)(name)
            return False


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

class Client:
    """host="" means: find the server on the network (prefer server_name)."""

    def __init__(self, plat, host, port, key, log=print, server_name=None, recv_dir=None,
                 on_connected=None, finder=None, lock_sync=True):
        self.p = plat
        self.host = (host or "").strip()
        self.port = port
        self.key = key
        self.server_name = server_name
        self.on_connected = on_connected
        self.finder = finder
        self.clip = ClipSync(plat, recv_dir or default_recv_dir(), log)
        self.lock_sync = lock_sync
        self.session = None
        self._log = log
        self._last_log = None
        self._stop = threading.Event()
        self._chan = None
        self.connected = False

    def log(self, text):
        if text != self._last_log:  # don't repeat "no connection" every retry
            self._last_log = text
            self._log(text)

    def stop(self):
        self._stop.set()
        chan = self._chan
        if chan:
            chan.close()

    def _target(self):
        """(name, ip, port) to connect to, or None while nothing suitable is found."""
        if self.host:
            return self.host, self.host, self.port
        servers = self.finder.found()
        for s in servers:
            if s["name"] == self.server_name:
                return s["name"], s["ip"], s["port"]
        if len(servers) == 1:  # the only one around (also if it was renamed)
            s = servers[0]
            return s["name"], s["ip"], s["port"]
        if len(servers) > 1:
            self.log("Meerdere computers met mouseshare gevonden: kies er een in de instellingen.")
            return None
        self.log("Zoekt %s op het netwerk... (staat mouseshare daar aan?)"
                 % (self.server_name or "de computer met de muis"))
        return None

    def run(self):
        own_finder = self.finder is None and not self.host
        if own_finder:
            self.finder = Finder()
        self.session = SessionSync(self.p, self.log, self.lock_sync)
        try:
            self._loop()
        finally:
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
            chan = link = None
            try:
                sock = socket.create_connection((ip, port), timeout=5)
                sock.settimeout(10)
                chan = self._chan = Channel(sock)
                if self._stop.is_set():
                    break
                from discovery import computer_name
                info = client_handshake(chan, self.key, {"os": self.p.name, "name": computer_name(),
                                                         "bounds": self.p.screen_bounds()})
                sock.settimeout(linkmod.RECV_TIMEOUT)
                link = Link(chan)
                self.session.attach(link)
                self.connected = True
                self.log("Verbonden met %s (%s). Beweeg de muis over de rand van dat scherm."
                         % (name, OS_NAMES.get(info.get("os"), "?")))
                if self.on_connected:
                    self.on_connected(name, ip)
                self.peer_name = name
                while True:
                    msg = chan.recv()
                    t = msg.get("t")
                    if t == "m":
                        inj.move(msg["x"], msg["y"])
                    elif t == "b":
                        inj.button(msg["b"], msg["d"])
                    elif t == "s":
                        inj.scroll(msg["dx"], msg["dy"])
                    elif t == "k":
                        inj.key(msg["k"], msg["d"])
                    elif t == "enter":
                        if msg.get("clip"):  # sent inline by version 1.0 servers
                            self.clip.handle({"t": "clip", "text": msg["clip"]})
                        inj.move(msg["x"], msg["y"])
                    elif t == "leave":
                        inj.release_all()
                        link.send(self.clip.push)
                    elif t == "ping":  # version 1.0 servers
                        link.send({"t": "pong"})
                    elif not self.session.handle(msg):
                        self.clip.handle(msg)
            except AuthError as e:
                if not self._stop.is_set():
                    self.log("Inloggen bij %s mislukt: %s." % (name, e))
            except (OSError, ValueError, KeyError) as e:
                if not self._stop.is_set():
                    if self.connected:
                        print("verbinding verbroken: %r" % e)
                    self.log("Zoekt %s... (staat mouseshare daar aan?)" % name)
            finally:
                self.connected = False
                inj.release_all()
                self.clip.abort()
                self._chan = None
                if link:
                    self.session.detach(link)
                    link.close()
                if chan:
                    chan.close()
            self._stop.wait(2)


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
        p.add_argument("--password", help="gedeeld wachtwoord (anders wordt erom gevraagd)")

    args = ap.parse_args()
    password = args.password or getpass.getpass("Wachtwoord (zelfde op beide computers): ")
    if len(password) < 8:
        sys.exit("Kies een wachtwoord van minstens 8 tekens.")
    key = derive_key(password)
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
