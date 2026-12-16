"""Finding the computer with the mouse on the local network (UDP broadcast).

The beacon only says "a mouseshare server named X listens on port P"; it
holds no secrets. Connecting still needs the shared password.
"""

import json
import socket
import threading
import time

BEACON_PORT = 24852
INTERVAL = 2.0
EXPIRE = 7.0


def computer_name():
    name = socket.gethostname()
    for suffix in (".local", ".lan", ".home", ".fritz.box"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    return name


class Beacon:
    def __init__(self, port, os_name, interval=INTERVAL, beacon_port=BEACON_PORT):
        self.msg = json.dumps({"app": "mouseshare", "v": 1, "name": computer_name(),
                               "os": os_name, "port": port}).encode("utf-8")
        self.interval = interval
        self.beacon_port = beacon_port
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            while not self._stop.is_set():
                for addr in ("255.255.255.255", "127.0.0.1"):
                    try:
                        s.sendto(self.msg, (addr, self.beacon_port))
                    except OSError:
                        pass  # no network right now; try again later
                self._stop.wait(self.interval)
        finally:
            s.close()


class Finder:
    """Keeps a list of servers heard recently."""

    def __init__(self, beacon_port=BEACON_PORT):
        self.servers = {}  # name -> dict(ip, port, os, seen)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.sock.bind(("", beacon_port))
        self.sock.settimeout(0.5)
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        try:
            while not self._stop.is_set():
                try:
                    data, addr = self.sock.recvfrom(2048)
                    msg = json.loads(data.decode("utf-8"))
                except (socket.timeout, ValueError, UnicodeDecodeError):
                    continue
                except OSError:
                    time.sleep(1)
                    continue
                if msg.get("app") != "mouseshare" or not msg.get("name"):
                    continue
                ip = addr[0]
                with self._lock:
                    old = self.servers.get(msg["name"])
                    # Prefer the LAN address over loopback for a server on this machine.
                    if ip.startswith("127.") and old and not old["ip"].startswith("127."):
                        ip = old["ip"]
                    self.servers[msg["name"]] = {"name": msg["name"], "ip": ip,
                                                 "port": int(msg.get("port", 0)),
                                                 "os": msg.get("os"), "seen": time.time()}
        finally:
            self.sock.close()

    def found(self):
        now = time.time()
        with self._lock:
            return sorted((s for s in self.servers.values() if now - s["seen"] < EXPIRE),
                          key=lambda s: s["name"].lower())
