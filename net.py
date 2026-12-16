"""Network framing, password handshake and encryption.

Everything after the handshake is encrypted and authenticated, because
keystrokes (including passwords you type) travel over this connection.

Construction (stdlib only):
  * master key  = PBKDF2-HMAC-SHA256(password)
  * handshake   = mutual HMAC challenge/response with fresh random nonces
  * session keys per direction derived from master key + both nonces
  * each frame  = ciphertext (HMAC-SHA256 counter-mode keystream)
                  + 16-byte HMAC-SHA256 tag over (sequence number, ciphertext)
  * sequence numbers are implicit, so replayed or reordered frames fail.
"""

import hashlib
import hmac
import json
import os
import socket
import struct
import threading

from i18n import T

DEFAULT_PORT = 24850
MAX_FRAME = 8 * 1024 * 1024
PROTOCOL_VERSION = 1


class AuthError(Exception):
    pass


def _h(key, *parts):
    return hmac.new(key, b"".join(parts), hashlib.sha256).digest()


def derive_key(password):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"mouseshare/v1", 200000)


_COUNTERS = [struct.pack(">I", i) for i in range(1 << 15)]  # covers 1 MiB frames


def _keystream(key, seq, n):
    # Block i = HMAC(key, seq || i). Copying a primed HMAC avoids redoing the key setup.
    base = hmac.new(key, seq, hashlib.sha256)
    out = []
    for i in range((n + 31) // 32):
        c = base.copy()
        c.update(_COUNTERS[i] if i < len(_COUNTERS) else struct.pack(">I", i))
        out.append(c.digest())
    return b"".join(out)[:n]


def _xor(a, b):
    if not a:
        return b""
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


class Channel:
    def __init__(self, sock):
        self.sock = sock
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # low latency
        except OSError:
            pass  # not a TCP socket (tests)
        self._wlock = threading.Lock()
        self._out = None  # (enc_key, mac_key)
        self._in = None
        self._send_seq = 0
        self._recv_seq = 0

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("verbinding verbroken")
            buf += chunk
        return bytes(buf)

    def send(self, obj):
        data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        with self._wlock:
            if self._out:
                enc, mac = self._out
                seq = struct.pack(">Q", self._send_seq)
                self._send_seq += 1
                ct = _xor(data, _keystream(enc, seq, len(data)))
                data = ct + _h(mac, seq, ct)[:16]
            self.sock.sendall(struct.pack(">I", len(data)) + data)

    def recv(self):
        (n,) = struct.unpack(">I", self._recv_exact(4))
        if n > MAX_FRAME:
            raise ConnectionError("bericht te groot")
        data = self._recv_exact(n)
        if self._in:
            enc, mac = self._in
            if len(data) < 16:
                raise AuthError("ongeldig bericht")
            ct, tag = data[:-16], data[-16:]
            seq = struct.pack(">Q", self._recv_seq)
            self._recv_seq += 1
            if not hmac.compare_digest(tag, _h(mac, seq, ct)[:16]):
                raise AuthError("ongeldig bericht (verkeerd wachtwoord of geknoei)")
            data = _xor(ct, _keystream(enc, seq, len(ct)))
        return json.loads(data.decode("utf-8"))

    def _set_keys(self, key, ns, nc, is_server):
        c2s = (_h(key, b"c2s-enc", ns, nc), _h(key, b"c2s-mac", ns, nc))
        s2c = (_h(key, b"s2c-enc", ns, nc), _h(key, b"s2c-mac", ns, nc))
        self._out, self._in = (s2c, c2s) if is_server else (c2s, s2c)


def server_handshake(chan, key, info):
    """Returns the client's info dict, or raises AuthError."""
    ns = os.urandom(16)
    chan.send({"hello": "mouseshare", "v": PROTOCOL_VERSION, "nonce": ns.hex()})
    msg = chan.recv()
    nc = bytes.fromhex(msg["nonce"])
    if len(nc) != 16 or not hmac.compare_digest(
        bytes.fromhex(msg["proof"]), _h(key, b"client", ns, nc)
    ):
        chan.send({"error": "wachtwoord klopt niet"})
        raise AuthError("client gebruikte een verkeerd wachtwoord")
    chan.send({"proof": _h(key, b"server", ns, nc).hex(), "info": info})
    chan._set_keys(key, ns, nc, is_server=True)
    return msg["info"]


def client_handshake(chan, key, info):
    """Returns the server's info dict, or raises AuthError."""
    hello = chan.recv()
    if hello.get("hello") != "mouseshare":
        raise AuthError("dit is geen mouseshare-server")
    if hello.get("v") != PROTOCOL_VERSION:
        raise AuthError("andere versie van mouseshare op de server")
    ns = bytes.fromhex(hello["nonce"])
    nc = os.urandom(16)
    chan.send({"nonce": nc.hex(), "proof": _h(key, b"client", ns, nc).hex(), "info": info})
    msg = chan.recv()
    if "error" in msg:
        raise AuthError(T(msg["error"]))
    if not hmac.compare_digest(bytes.fromhex(msg["proof"]), _h(key, b"server", ns, nc)):
        raise AuthError("server kent het wachtwoord niet")
    chan._set_keys(key, ns, nc, is_server=False)
    return msg["info"]
