"""Network framing, device authentication, pairing and encryption (protocol v2).

No home-made cryptography:
  * transport: TLS 1.3 (Python's ssl / OpenSSL), so every frame is encrypted and
    authenticated, replayed or reordered records fail, and every connection has
    fresh ephemeral keys (forward secrecy);
  * identity: every computer has its own ECDSA P-256 key and self-signed
    certificate (identity.py). Computers recognise each other by the certificate
    fingerprint they stored when pairing (trust.py), like SSH;
  * the server proves its identity in the TLS handshake (the client pins its
    fingerprint); the client proves its identity by signing the server's
    fingerprint plus a fresh server nonce, so a signature cannot be replayed or
    relayed through a man in the middle (who would present another fingerprint);
  * pairing: the new computer shows a random 6-digit code, you type it on the
    server. Both run SPAKE2 (python-spake2) with that code, bound to both
    fingerprints, and confirm the result with HMAC. A man in the middle gets one
    guess (1 in a million) per attempt and learns nothing to crack offline.

TLS runs over memory BIOs with a lock, because OpenSSL forbids using one
connection from two threads at once (we send and receive on different threads).
"""

import base64
import hashlib
import hmac
import json
import secrets
import socket
import ssl
import struct
import threading

from spake2 import SPAKE2_A, SPAKE2_B

import identity as ident
from i18n import T
from trust import RateLimiter

DEFAULT_PORT = 24850
PROTOCOL_VERSION = 2
MAX_FRAME = 8 * 1024 * 1024     # after authentication
PRE_AUTH_FRAME = 16 * 1024      # before: handshake messages are small
HANDSHAKE_TIMEOUT = 10.0
PAIR_TIMEOUT = 120.0            # time you have to type the code on the server
CODE_DIGITS = 6
MAX_PENDING = 16                # handshakes in progress at the same time
V1_WAIT = 3.0                   # a 1.x client says nothing first: wait this long to notice


class AuthError(Exception):
    pass


class OldVersionError(AuthError):
    pass


# --------------------------------------------------------------------------- TLS

class TLSStream:
    def __init__(self, sock, ctx, server_side):
        self.sock = sock
        self._in = ssl.MemoryBIO()
        self._out = ssl.MemoryBIO()
        self._obj = ctx.wrap_bio(self._in, self._out, server_side=server_side)
        self._lock = threading.Lock()   # guards the SSL object and the BIOs
        self._wlock = threading.Lock()  # keeps socket writes in order
        self._closed = False
        while True:
            try:
                with self._lock:
                    self._obj.do_handshake()
                break
            except ssl.SSLWantReadError:
                self._flush()
                self._feed()
        self._flush()

    def _feed(self):
        data = self.sock.recv(65536)
        if not data:
            raise ConnectionError("verbinding verbroken")
        with self._lock:
            self._in.write(data)

    def _flush(self):
        with self._wlock:
            with self._lock:
                data = self._out.read()
            if data:
                self.sock.sendall(data)

    def peer_cert(self):
        return self._obj.getpeercert(binary_form=True)

    def version(self):
        return self._obj.version()

    def sendall(self, data):
        with self._wlock:
            with self._lock:
                self._obj.write(data)
                out = self._out.read()
            self.sock.sendall(out)

    def recv(self, n):
        while True:
            with self._lock:
                try:
                    data = self._obj.read(n)
                except ssl.SSLWantReadError:
                    data = None
                except ssl.SSLZeroReturnError:
                    data = b""
                pending = self._out.pending
            if pending:
                self._flush()
            if data is not None:
                return data
            self._feed()

    def settimeout(self, t):
        self.sock.settimeout(t)

    def shutdown(self, how):
        self.sock.shutdown(how)

    def close(self):
        self.sock.close()


def _contexts(idn):
    srv = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.minimum_version = ssl.TLSVersion.TLSv1_3
    srv.load_cert_chain(idn.cert_path, idn.key_path)
    srv.num_tickets = 0  # no session resumption
    cli = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cli.minimum_version = ssl.TLSVersion.TLSv1_3
    cli.check_hostname = False
    cli.verify_mode = ssl.CERT_NONE  # verified by fingerprint pinning below, not by a CA
    return srv, cli


# --------------------------------------------------------------------------- framing

class Channel:
    def __init__(self, sock):
        self.sock = sock
        try:
            raw = getattr(sock, "sock", sock)
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # low latency
        except (OSError, AttributeError):
            pass  # not a TCP socket (tests)
        self._wlock = threading.Lock()
        self.max_frame = PRE_AUTH_FRAME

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
            self.sock.sendall(struct.pack(">I", len(data)) + data)

    def recv(self):
        (n,) = struct.unpack(">I", self._recv_exact(4))
        if n > self.max_frame:
            raise ConnectionError("bericht te groot")
        msg = json.loads(self._recv_exact(n).decode("utf-8"))
        if not isinstance(msg, dict):
            raise ValueError("ongeldig bericht")
        return msg


# --------------------------------------------------------------------------- security

class PairRequest:
    """A computer that wants to pair with this server (shown to the user)."""

    def __init__(self, name, os_name, ip, fp):
        self.name, self.os, self.ip, self.fp = name, os_name, ip, fp
        self.short_fp = ident.short_fp(fp)


class Security:
    """This computer's identity, its trusted computers and the pairing policy.

    on_pair_request(PairRequest) -> (code, perms) or None    (server side; blocks)
    on_pair_code(code, server_name, short_fp)                 (client side: show the code)
    on_pair_done(ok)                                          (client side: hide the code)
    """

    def __init__(self, identity, trust, on_pair_request=None, on_pair_code=None, on_pair_done=None):
        self.identity = identity
        self.trust = trust
        self.on_pair_request = on_pair_request
        self.on_pair_code = on_pair_code
        self.on_pair_done = on_pair_done
        self.srv_ctx, self.cli_ctx = _contexts(identity)
        self.limiter = RateLimiter(limit=3, window=600.0)
        self._pairing = threading.Lock()   # one pairing at a time
        self._pending = threading.BoundedSemaphore(MAX_PENDING)
        self.pair_allowed = True           # client: may start pairing with an unknown server


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _unb64(s, limit):
    if not isinstance(s, str) or len(s) > limit * 2:
        raise AuthError("ongeldig bericht")
    return base64.b64decode(s, validate=True)


def _auth_data(fp_s, nonce, fp_c):
    return b"mouseshare/v2/client-auth" + fp_s + nonce + fp_c


def _confirm(key, who, fp_s, fp_c, nonce):
    return hmac.new(key, b"mouseshare/v2/" + who + fp_s + fp_c + nonce, hashlib.sha256).digest()


def _looks_like_v1(sock, wait):
    """A version 1 peer talks first in plain JSON frames; TLS starts with 0x16."""
    sock.settimeout(wait)
    try:
        head = sock.recv(1, socket.MSG_PEEK)
    except socket.timeout:
        return True  # an old client waits for our plain hello
    if not head:
        raise ConnectionError("verbinding verbroken")
    return head[0] != 0x16


def server_accept(sock, sec, info, ip):
    """Runs on a fresh connection. Returns (chan, client_info, fp hex) of a trusted
    computer, or raises AuthError (unknown, blocked, wrong code, old version)."""
    if sec.limiter.blocked(ip):
        raise AuthError("te veel mislukte pogingen vanaf %s: even geblokkeerd" % ip)
    if not sec._pending.acquire(blocking=False):
        raise AuthError("te veel verbindingen tegelijk")
    try:
        if _looks_like_v1(sock, V1_WAIT):
            # Tell an old version (1.x) in its own words that it must be updated.
            Channel(sock).send({"hello": "mouseshare", "v": PROTOCOL_VERSION, "nonce": "00" * 16})
            raise OldVersionError("oude versie van mouseshare: werk die computer bij")
        sock.settimeout(HANDSHAKE_TIMEOUT)
        try:
            chan = Channel(TLSStream(sock, sec.srv_ctx, server_side=True))
        except ssl.SSLError as e:
            raise AuthError("TLS mislukt (%s)" % e.reason)
        nonce = secrets.token_bytes(32)
        fp_s = sec.identity.fp
        chan.send({"hello": "mouseshare", "v": PROTOCOL_VERSION, "nonce": nonce.hex(), "info": info})
        msg = chan.recv()
        cert = _unb64(msg.get("cert"), 4096)
        fp_c = ident.fingerprint(cert)
        if fp_c == fp_s:
            raise AuthError("verbinding met zichzelf")
        if not ident.verify(cert, _auth_data(fp_s, nonce, fp_c), _unb64(msg.get("sig"), 512)):
            sec.limiter.fail(ip)
            raise AuthError("ongeldige handtekening")
        cinfo = msg.get("info") if isinstance(msg.get("info"), dict) else {}
        name = str(cinfo.get("name") or ip)[:64]
        if sec.trust.is_blocked(fp_c):
            chan.send({"error": "deze computer is geblokkeerd"})
            raise AuthError("geblokkeerde computer %s" % name)
        dev = sec.trust.get(fp_c)
        if dev and dev.get("role") == "client":
            chan.send({"ok": True})
            sec.trust.touch(fp_c, name)
            return chan, cinfo, fp_c.hex()
        if not msg.get("pair"):
            chan.send({"error": "onbekende computer: koppel hem eerst"})
            sec.trust.event("Onbekende computer geweigerd: %s (%s)", name, ip)
            raise AuthError("onbekende computer %s" % name)
        _server_pair(chan, sec, msg, cinfo, name, ip, fp_s, fp_c, nonce, sock)
        return chan, cinfo, fp_c.hex()
    finally:
        sec._pending.release()


def _server_pair(chan, sec, msg, cinfo, name, ip, fp_s, fp_c, nonce, sock):
    msg_a = _unb64(msg.get("spake"), 256)
    if not sec.on_pair_request or not sec._pairing.acquire(blocking=False):
        chan.send({"error": "koppelen kan nu niet: probeer het zo opnieuw"})
        raise AuthError("koppelverzoek van %s genegeerd (al bezig)" % name)
    try:
        sec.trust.event("Koppelverzoek van %s (%s)", name, ip)
        chan.send({"pair": "wait"})
        sock.settimeout(PAIR_TIMEOUT + 10)
        answer = sec.on_pair_request(PairRequest(name, cinfo.get("os"), ip, fp_c))
        if not answer:
            chan.send({"error": "koppelen geweigerd"})
            sec.trust.event("Koppelen geweigerd: %s", name)
            raise AuthError("koppelen met %s geweigerd" % name)
        code, perms = answer
        s = SPAKE2_B(str(code).strip().encode("ascii"), idA=fp_c, idB=fp_s)
        msg_b = s.start()
        try:
            key = s.finish(msg_a)
        except Exception:
            raise AuthError("ongeldig koppelbericht")
        chan.send({"spake": _b64(msg_b), "confirm": _confirm(key, b"server", fp_s, fp_c, nonce).hex()})
        sock.settimeout(HANDSHAKE_TIMEOUT)
        try:
            reply = chan.recv()
            theirs = bytes.fromhex(str(reply.get("confirm") or ""))
            ok = hmac.compare_digest(theirs, _confirm(key, b"client", fp_s, fp_c, nonce))
        except (OSError, ValueError, ConnectionError):
            ok = False
        if not ok:  # every failed guess counts, also when the other side just hangs up
            sec.limiter.fail(ip)
            sec.trust.event("Koppelen mislukt (verkeerde code): %s (%s)", name, ip)
            try:
                chan.send({"error": "verkeerde code"})
            except OSError:
                pass
            raise AuthError("verkeerde koppelcode voor %s" % name)
        sec.trust.add(fp_c, name, cinfo.get("os"), "client", perms)
        chan.send({"ok": True})
    finally:
        sec._pairing.release()


def client_connect(sock, sec, info, server_name=None):
    """Returns (chan, server_info, fp hex) once the server is verified (and
    paired if needed). Raises AuthError otherwise."""
    sock.settimeout(HANDSHAKE_TIMEOUT)
    try:
        tls = TLSStream(sock, sec.cli_ctx, server_side=False)
    except ssl.SSLError:
        raise OldVersionError("de server heeft een oude versie van mouseshare: werk die bij")
    chan = Channel(tls)
    fp_s = ident.fingerprint(tls.peer_cert())
    hello = chan.recv()
    if hello.get("hello") != "mouseshare" or hello.get("v") != PROTOCOL_VERSION:
        raise AuthError("andere versie van mouseshare op de server")
    sinfo = hello.get("info") if isinstance(hello.get("info"), dict) else {}
    nonce = bytes.fromhex(str(hello.get("nonce") or ""))
    if len(nonce) != 32:
        raise AuthError("ongeldig bericht")
    fp_c = sec.identity.fp
    if sec.trust.is_blocked(fp_s):
        raise AuthError("deze server is geblokkeerd")
    dev = sec.trust.get(fp_s)
    trusted = bool(dev and dev.get("role") == "server")
    if not trusted and not sec.pair_allowed:
        raise AuthError("onbekende server (andere sleutel dan de gekoppelde): koppel opnieuw als dit klopt")
    out = {"cert": _b64(sec.identity.cert_der), "info": info,
           "sig": _b64(sec.identity.sign(_auth_data(fp_s, nonce, fp_c))), "pair": not trusted}
    if trusted:
        chan.send(out)
        reply = chan.recv()
        if "error" in reply:
            raise AuthError(T(str(reply["error"])))
        sec.trust.touch(fp_s, sinfo.get("name"))
        return chan, sinfo, fp_s.hex()
    code = "%0*d" % (CODE_DIGITS, secrets.randbelow(10 ** CODE_DIGITS))
    s = SPAKE2_A(code.encode("ascii"), idA=fp_c, idB=fp_s)
    out["spake"] = _b64(s.start())
    chan.send(out)
    shown = False
    try:
        reply = chan.recv()
        if "error" in reply:
            raise AuthError(T(str(reply["error"])))
        if reply.get("pair") != "wait":
            raise AuthError("ongeldig bericht")
        if sec.on_pair_code:
            sec.on_pair_code(code, sinfo.get("name") or server_name or "?", ident.short_fp(fp_s))
            shown = True
        sock.settimeout(PAIR_TIMEOUT + 10)
        reply = chan.recv()
        if "error" in reply:
            raise AuthError(T(str(reply["error"])))
        try:
            key = s.finish(_unb64(reply.get("spake"), 256))
        except AuthError:
            raise
        except Exception:
            raise AuthError("ongeldig koppelbericht")
        theirs = bytes.fromhex(str(reply.get("confirm") or ""))
        if not hmac.compare_digest(theirs, _confirm(key, b"server", fp_s, fp_c, nonce)):
            chan.send({"error": "verkeerde code"})
            raise AuthError("koppelen mislukt: de code klopt niet")
        chan.send({"confirm": _confirm(key, b"client", fp_s, fp_c, nonce).hex()})
        reply = chan.recv()
        if "error" in reply:
            raise AuthError(T(str(reply["error"])))
        sec.trust.add(fp_s, sinfo.get("name") or server_name or "server", sinfo.get("os"), "server")
        if shown and sec.on_pair_done:
            sec.on_pair_done(True)
            shown = False
        return chan, sinfo, fp_s.hex()
    finally:
        if shown and sec.on_pair_done:
            sec.on_pair_done(False)


def make_security(folder, **callbacks):
    import os
    from trust import TrustStore
    return Security(ident.Identity(folder), TrustStore(os.path.join(folder, "devices.json")), **callbacks)
