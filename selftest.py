"""Tests that need no keyboard/mouse permissions: run with `python3 selftest.py`."""

import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

import discovery
import keymap
import link as linkmod
import session as sessionmod
import mouseshare
from mouseshare import Client, Server
# The geometry tests below check exact positions and instant switching; the
# anti-bounce margins (AntiBounce) are tested separately with their real values.
REAL_INSET, REAL_GRACE = mouseshare.ENTRY_INSET, mouseshare.SWITCH_GRACE
mouseshare.ENTRY_INSET, mouseshare.RETURN_INSET, mouseshare.SWITCH_GRACE = 0, 2, 0

import net
from net import AuthError, make_security

ALL_PERMS = {"input": True, "clipboard": True, "files": True, "session": True}


def new_security(**kw):
    folder = tempfile.mkdtemp()
    return make_security(folder, **kw)


def pair_directly(ssec, csec, name="client", perms=ALL_PERMS, cperms=ALL_PERMS):
    """Both trust each other, as after pairing (no network)."""
    ssec.trust.add(csec.identity.fp, name, "windows", "client", perms)
    csec.trust.add(ssec.identity.fp, "server", "mac", "server", cperms)


class FakeInjector:
    def __init__(self):
        self.log = []

    def move(self, x, y):
        self.log.append(("move", x, y))

    def button(self, b, d):
        self.log.append(("btn", b, d))

    def scroll(self, dx, dy):
        self.log.append(("scroll", dx, dy))

    def key(self, k, d):
        self.log.append(("key", k, d))

    def release_all(self):
        self.log.append(("release",))


class FakePlat:
    """Stands in for the real OS layer: in-memory clipboard, recorded input."""

    def __init__(self, name="mac", bounds=(0, 0, 1440, 900)):
        self.name = name
        self.bounds = list(bounds)
        self.frozen = False
        self.cursor = None
        self.seq = 0
        self.text = None
        self.files = []
        self.image = None
        self.inj = FakeInjector()
        self.locked = False
        self.lock_calls = 0
        self.wake_calls = 0

    def screen_bounds(self):
        return self.bounds

    def start_capture(self, handler):
        pass

    def stop_capture(self):
        pass

    def freeze_cursor(self):
        self.frozen = True

    def unfreeze_cursor(self, x, y):
        self.frozen = False
        self.cursor = (x, y)

    def clipboard_seq(self):
        return self.seq

    def get_clipboard(self):
        return self.text

    def set_clipboard(self, text):
        self.text, self.files, self.image = text, [], None
        self.seq += 1

    def get_clipboard_files(self):
        return self.files

    def get_clipboard_image(self):
        return self.image

    def set_clipboard_content(self, text, png):
        self.text, self.image, self.files = text, png, []
        self.seq += 1

    def set_clipboard_files(self, paths):
        self.files, self.text = list(paths), None
        self.seq += 1

    def injector(self):
        return self.inj

    def is_locked(self):
        return self.locked

    def lock_screen(self):
        self.lock_calls += 1
        self.locked = True

    def wake_display(self):
        self.wake_calls += 1


def sent(srv, name="other"):
    """Messages the server queued (we don't run a real Link in the switching tests)."""
    return srv.peers[(name, "1.2.3.4")].link.msgs


class RecordingLink:
    def __init__(self):
        self.msgs = []
        self.bulk = []

    def add_bulk(self, iterator):
        self.bulk.append(iterator)

    def send(self, msg):
        if isinstance(msg, dict):
            self.msgs.append(msg)

    def close(self):
        pass


def add_peer(srv, name="other", edge=None, bounds=(0, 0, 1920, 1080)):
    """Pretends a computer is connected (no network)."""
    edge = edge or srv._free_edge(srv.layout.get(name, srv.edge))
    peer = mouseshare.Peer(name, "1.2.3.4", "windows", None, RecordingLink(), list(bounds),
                           keymap.CMD_CTRL_SWAP, edge, linkmod.ClipSync(srv.p, srv.recv_dir, print))
    srv.peers[peer.key] = peer
    return peer


def make_server(edge="right"):
    srv = Server(FakePlat(), edge, b"k" * 32, 0, recv_dir=tempfile.mkdtemp())
    add_peer(srv)
    return srv

class Switching(unittest.TestCase):
    def test_cross_right_and_back(self):
        s = make_server("right")
        self.assertFalse(s.on_move(700, 450, 5, 0))
        self.assertTrue(s.on_move(1439, 450, 5, 0))
        self.assertTrue(s.remote and s.p.frozen)
        enter = sent(s)[0]
        self.assertEqual((enter["t"], enter["x"], enter["y"]), ("enter", 0, 540))
        s.on_move(1439, 450, 100, 10)
        self.assertEqual(sent(s)[-1], {"t": "m", "x": 100, "y": 550})
        s.on_move(1439, 450, -101, 0)
        self.assertFalse(s.remote)
        self.assertEqual(sent(s)[-1], {"t": "leave"})
        self.assertEqual(s.p.cursor[0], 1437)

    def test_point_past_the_edge_counts(self):
        s = make_server("left")
        self.assertTrue(s.on_move(-7, 450, 0, 0))  # the hook may report a point off the screen
        self.assertTrue(s.remote)
        s2 = make_server("right")
        self.assertFalse(s2.on_move(-7, 450, 0, 0))  # past the other edge: nothing there

    def test_no_cross_while_dragging(self):
        s = make_server()
        s.on_button("left", True)
        self.assertFalse(s.on_move(1439, 450, 5, 0))
        self.assertFalse(s.remote)

    def test_keys_and_swap(self):
        s = make_server()
        s.on_move(1439, 450, 5, 0)
        del sent(s)[:]
        self.assertTrue(s.on_key("lcmd", True))
        self.assertTrue(s.on_key("c", True))
        self.assertEqual(sent(s), [{"t": "k", "k": "lctrl", "d": True}, {"t": "k", "k": "c", "d": True}])

    def test_key_held_across_switch_is_released_locally(self):
        s = make_server()
        self.assertFalse(s.on_key("lshift", True))   # pressed on the server
        s.on_move(1439, 450, 5, 0)
        self.assertFalse(s.on_key("lshift", False))  # release must reach the server OS
        self.assertNotIn("k", [m["t"] for m in sent(s)])

    def test_hotkey_toggles(self):
        s = make_server()
        for k in ("lctrl", "lalt", "lshift"):
            s.on_key(k, True)
        self.assertTrue(s.on_key("l", True))
        self.assertTrue(s.remote)
        self.assertTrue(s.on_key("l", True))
        self.assertFalse(s.remote)

    def test_other_edges(self):
        for edge, (x, y), back in (("left", (0, 450), (1, 0)), ("top", (700, 0), (0, 1)),
                                   ("bottom", (700, 899), (0, -1))):
            s = make_server(edge)
            self.assertTrue(s.on_move(x, y, 0, 0), edge)
            for _ in range(3):
                s.on_move(x, y, back[0], back[1])
            self.assertFalse(s.remote, edge)


class AntiBounce(unittest.TestCase):
    """Pushing against an edge jitters: that must not throw the cursor back."""

    def setUp(self):
        mouseshare.ENTRY_INSET, mouseshare.RETURN_INSET, mouseshare.SWITCH_GRACE = REAL_INSET, REAL_INSET, REAL_GRACE
        self.addCleanup(setattr, mouseshare, "RETURN_INSET", 2)
        self.addCleanup(setattr, mouseshare, "ENTRY_INSET", 0)
        self.addCleanup(setattr, mouseshare, "SWITCH_GRACE", 0)
        self.s = Server(FakePlat("windows", (0, 0, 2560, 1440)), "left", b"k" * 32, 0,
                        recv_dir=tempfile.mkdtemp())
        self.peer = add_peer(self.s, "imac", "left", (0, 0, 2560, 1440))

    def test_jitter_after_arriving_does_not_switch_back(self):
        s = self.s
        s.on_move(0, 700, -4, 0)
        self.assertIs(s.active, self.peer)
        self.assertEqual(s.vx, 2560 - 1 - REAL_INSET)  # a few pixels inside the iMac screen
        for dx in (1, 2, -1, 1):  # trembling hand right after the switch
            s.on_move(0, 700, dx, 0)
        self.assertIs(s.active, self.peer)

    def test_going_back_on_purpose_still_works(self):
        s = self.s
        s.on_move(0, 700, -4, 0)
        time.sleep(REAL_GRACE + 0.05)
        s.on_move(0, 700, 40, 0)
        self.assertIsNone(s.active)

    def test_no_bounce_back_right_after_returning(self):
        s = self.s
        s.on_move(0, 700, -4, 0)
        time.sleep(REAL_GRACE + 0.05)
        s.on_move(0, 700, 40, 0)  # back on the pc
        self.assertIsNone(s.active)
        s.on_move(0, 700, -1, 0)  # jitter at the edge right after returning
        self.assertIsNone(s.active)
        time.sleep(REAL_GRACE + 0.05)
        s.on_move(0, 700, -3, 0)  # pushing left on purpose: to the iMac again
        self.assertIs(s.active, self.peer)


class Geometry(unittest.TestCase):
    """Computers with more monitors, also ones that don't line up."""
    # big monitor, with a smaller one to its right placed lower
    TWO = [[0, 0, 1920, 1080], [1920, 300, 3200, 1100]]

    def test_outer_edges(self):
        import geometry as geo
        self.assertFalse(geo.at_outer_edge(self.TWO, 1919, 500, "right"))  # monitor 2 continues there
        self.assertTrue(geo.at_outer_edge(self.TWO, 1919, 100, "right"))   # above monitor 2: outer edge
        self.assertTrue(geo.at_outer_edge(self.TWO, 3199, 500, "right"))
        self.assertTrue(geo.at_outer_edge(self.TWO, 2500, 300, "top"))
        self.assertTrue(geo.at_outer_edge(self.TWO, 2500, 1099, "bottom"))

    def test_points_and_clamp(self):
        import geometry as geo
        self.assertEqual(geo.outer_point(self.TWO, "right", 500), (3199, 500))
        self.assertEqual(geo.outer_point(self.TWO, "right", 100), (1919, 100))
        self.assertEqual(geo.outer_point(self.TWO, "left", 1090), (1920, 1090))  # only monitor 2 is that low
        self.assertEqual(geo.clamp(self.TWO, 2500, 100), (2500, 300))  # the empty corner is no screen
        self.assertTrue(geo.beyond(self.TWO, 3200, 500, "right"))
        self.assertTrue(geo.beyond(self.TWO, 2500, 100, "top"))  # nothing above monitor 2: off the top
        self.assertFalse(geo.beyond(self.TWO, 1000, 500, "right"))

    def test_server_with_two_monitors(self):
        p = FakePlat("windows", (0, 0, 3200, 1100))
        p.screens = lambda: self.TWO
        s = Server(p, "right", b"k" * 32, 0, recv_dir=tempfile.mkdtemp())
        add_peer(s, "mac", "right", bounds=(0, 0, 1440, 900))
        self.assertFalse(s.on_move(1919, 500, 5, 0))  # between the two monitors: stay here
        self.assertTrue(s.on_move(3199, 550, 5, 0))   # right edge of the second monitor
        enter = sent(s, "mac")[0]
        self.assertEqual((enter["x"], enter["y"]), (0, 450))
        s.on_move(0, 0, -5, 0)
        self.assertEqual(s.p.cursor, (3197, 550))  # back on the second monitor

    def test_client_with_two_monitors(self):
        s = Server(FakePlat("windows", (0, 0, 1440, 900)), "right", b"k" * 32, 0,
                   recv_dir=tempfile.mkdtemp())
        peer = add_peer(s, "pc", "right", bounds=(0, 0, 3200, 1100))
        peer.screens = self.TWO
        s.on_move(1439, 450, 5, 0)
        s.on_move(0, 0, 2500, 0)       # across both monitors of the other computer
        self.assertEqual(sent(s, "pc")[-1]["x"], 2500)
        s.on_move(0, 0, 0, -1000)      # up into the empty corner: stays on the monitor
        self.assertEqual(sent(s, "pc")[-1], {"t": "m", "x": 2500, "y": 300})


class MoreComputers(unittest.TestCase):
    """The setup from real life: Mac left of the pc, laptop right of it."""

    def make(self):
        s = Server(FakePlat("windows", (0, 0, 1440, 900)), "left", b"k" * 32, 0,
                   recv_dir=tempfile.mkdtemp())
        mac = add_peer(s, "mac")        # gets the default edge: left
        laptop = add_peer(s, "laptop")  # left is taken: the first free edge
        return s, mac, laptop

    def test_each_gets_its_own_edge(self):
        s, mac, laptop = self.make()
        self.assertEqual((mac.edge, laptop.edge), ("left", "right"))

    def test_left_goes_to_mac_right_to_laptop(self):
        s, mac, laptop = self.make()
        self.assertTrue(s.on_move(0, 450, -5, 0))
        self.assertIs(s.active, mac)
        self.assertEqual(sent(s, "mac")[0]["t"], "enter")
        for _ in range(3):
            s.on_move(0, 0, 1, 0)  # back over the mac's right edge
        self.assertIsNone(s.active)
        self.assertTrue(s.on_move(1439, 450, 5, 0))
        self.assertIs(s.active, laptop)
        s.on_key("a", True)
        self.assertEqual(sent(s, "laptop")[-1], {"t": "k", "k": "a", "d": True})
        self.assertNotIn({"t": "k", "k": "a", "d": True}, sent(s, "mac"))

    def test_remembered_place_wins(self):
        s = Server(FakePlat(), "right", b"k" * 32, 0, recv_dir=tempfile.mkdtemp(),
                   layout={"laptop": "top"})
        self.assertEqual(add_peer(s, "laptop").edge, "top")
        self.assertEqual(add_peer(s, "mac").edge, "right")

    def test_set_edge_swaps(self):
        s, mac, laptop = self.make()
        saved = []
        s.on_layout = saved.append
        s.set_edge("mac", "right")
        self.assertEqual((mac.edge, laptop.edge), ("right", "left"))
        self.assertEqual(saved[-1], {"mac": "right", "laptop": "left"})

    def test_hotkey_cycles_through_all(self):
        s, mac, laptop = self.make()
        seen = []
        for _ in range(3):
            for k in ("lctrl", "lalt", "lshift"):
                s.on_key(k, True)
            s.on_key("l", True)
            seen.append(s.active)
            for k in ("l", "lctrl", "lalt", "lshift"):
                s.on_key(k, False)
        self.assertEqual(seen, [mac, laptop, None])

    def test_fifth_has_no_room(self):
        s, _, _ = self.make()
        add_peer(s, "c")
        add_peer(s, "d")
        self.assertIsNone(s._free_edge("left"))


class Live(unittest.TestCase):
    """Real server and client over TCP on this machine, with fake mouse/keyboard."""

    PORT = 24990

    def setUp(self):
        self.saved = (linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT, sessionmod.POLL)
        linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT = 1.0, 0.2  # 10x faster than real
        sessionmod.POLL = 0.05
        Live.PORT += 1
        self.ssec, self.csec = new_security(), new_security()
        pair_directly(self.ssec, self.csec)
        self.sp = FakePlat("mac", (0, 0, 1440, 900))
        self.cp = FakePlat("windows", (0, 0, 1920, 1080))
        self.srv = mouseshare.Server(self.sp, "right", self.ssec, Live.PORT, log=lambda m: None,
                                     recv_dir=tempfile.mkdtemp(), discoverable=False)
        threading.Thread(target=self.srv.run, daemon=True).start()
        time.sleep(0.2)
        self.cli = Client(self.cp, "127.0.0.1", Live.PORT, self.csec, log=lambda m: None,
                          recv_dir=tempfile.mkdtemp())
        threading.Thread(target=self.cli.run, daemon=True).start()
        self.wait(lambda: self.srv.connected and self.cli.connected)

    def tearDown(self):
        self.cli.stop()
        self.srv.stop()
        time.sleep(0.6)
        linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT, sessionmod.POLL = self.saved

    def wait(self, cond, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timed out")

    def test_arrival_is_reported_on_both_sides(self):
        arrived = []
        self.cli.on_arrive = lambda: arrived.append("client")
        self.srv.on_arrive = lambda: arrived.append("server")
        self.srv.on_move(1439, 450, 5, 0)      # onto the client
        self.wait(lambda: arrived == ["client"])
        self.srv.on_move(0, 0, -100, 0)        # back onto the server
        self.assertEqual(arrived, ["client", "server"])

    def test_input_reaches_client(self):
        s = self.srv
        s.on_move(1439, 450, 5, 0)
        s.on_move(0, 0, 50, 0)
        s.on_key("lcmd", True)
        s.on_scroll(0, 120)
        self.wait(lambda: ("scroll", 0, 120) in self.cp.inj.log)
        self.assertEqual(self.cp.inj.log[:3], [("move", 0, 540), ("move", 50, 540), ("key", "lctrl", True)])

    def test_stays_connected_during_nonstop_movement(self):
        # Regression: the server used to drop the client after RECV_TIMEOUT of
        # continuous movement, throwing the cursor back to the server screen.
        s = self.srv
        s.on_move(1439, 450, 5, 0)
        end = time.time() + 3 * linkmod.RECV_TIMEOUT
        step = 1
        while time.time() < end:
            s.on_move(0, 0, step, 0)
            step = -step
            time.sleep(0.005)
        self.assertTrue(s.remote)
        self.assertTrue(s.connected)
        self.assertIsNone(self.sp.cursor)  # never pushed back to the server

    def test_text_clipboard_both_ways(self):
        self.sp.set_clipboard("van de mac")
        self.srv.on_move(1439, 450, 5, 0)
        self.wait(lambda: self.cp.text == "van de mac")
        self.cp.set_clipboard("van windows")
        self.srv.on_move(0, 0, -100, 0)  # back to the server
        self.wait(lambda: self.sp.text == "van windows")

    def test_files_and_folders(self):
        src = tempfile.mkdtemp()
        os.makedirs(os.path.join(src, "map", "sub"))
        big = os.urandom(3 * linkmod.CHUNK + 123)
        with open(os.path.join(src, "map", "sub", "groot.bin"), "wb") as f:
            f.write(big)
        with open(os.path.join(src, "één.txt"), "w", encoding="utf-8") as f:
            f.write("hallo")
        os.makedirs(os.path.join(src, "map", "leeg"))
        self.sp.set_clipboard_files([os.path.join(src, "één.txt"), os.path.join(src, "map")])
        self.srv.on_move(1439, 450, 5, 0)
        # mouse keeps moving during the transfer
        for i in range(50):
            self.srv.on_move(0, 0, 1, 0)
        self.wait(lambda: len(self.cp.files) == 2)
        got = {os.path.basename(p): p for p in self.cp.files}
        with open(got["één.txt"], encoding="utf-8") as f:
            self.assertEqual(f.read(), "hallo")
        with open(os.path.join(got["map"], "sub", "groot.bin"), "rb") as f:
            self.assertEqual(f.read(), big)
        self.assertTrue(os.path.isdir(os.path.join(got["map"], "leeg")))
        self.assertIn(("move", 50, 540), self.cp.inj.log)
        # unchanged clipboard is not sent back when returning
        self.srv.on_move(0, 0, -1000, 0)
        time.sleep(0.5)
        self.assertEqual(self.sp.files[0], os.path.join(src, "één.txt"))

    def test_image_with_text(self):
        png = b"\x89PNG" + os.urandom(2 * linkmod.CHUNK + 7)  # content is opaque to the transfer
        self.cp.set_clipboard_content("cel A1", png)  # e.g. copied from Excel on the client
        self.srv.on_move(1439, 450, 5, 0)
        time.sleep(0.3)
        self.srv.on_move(0, 0, -100, 0)  # back to the server: the client sends its clipboard
        self.wait(lambda: self.sp.image == png)
        self.assertEqual(self.sp.text, "cel A1")

    def test_lock_and_wake_together(self):
        self.sp.locked = True              # lock the server (Win+L)
        self.wait(lambda: self.cp.lock_calls == 1)
        time.sleep(0.4)
        self.assertEqual(self.sp.lock_calls, 0)  # the client's lock is not echoed back
        self.sp.locked = False             # unlock the server
        self.wait(lambda: self.cp.wake_calls == 1)
        self.assertTrue(self.cp.locked)    # the other side still needs its own password

    def test_server_lock_while_working_elsewhere_stays(self):
        # e.g. the pc locks by itself while you work on the other computer
        self.srv.on_move(1439, 450, 5, 0)
        self.sp.locked = True
        self.wait(lambda: not self.srv.remote)  # mouse given back to the server's login screen
        time.sleep(0.4)
        self.assertEqual(self.cp.lock_calls, 0)

    def test_client_lock_needs_typing_there(self):
        # Regression: a laptop that locked by itself (and said so when the mouse
        # arrived) locked every other computer too.
        self.srv.on_move(1439, 450, 5, 0)   # mouse arrives on the locked client
        self.cp.locked = True
        time.sleep(0.4)
        self.assertEqual(self.sp.lock_calls, 0)
        self.cp.locked = False
        time.sleep(0.2)
        # clicking or typing on its lock screen to get the PIN field is no lock of yours
        self.srv.on_button("left", True)
        self.srv.on_button("left", False)
        for k in ("space", "1", "2"):
            self.srv.on_key(k, True)
            self.srv.on_key(k, False)
        self.cp.locked = True
        time.sleep(0.4)
        self.assertEqual(self.sp.lock_calls, 0)
        self.cp.locked = False
        time.sleep(0.2)
        for k in ("lcmd", "l"):               # Win+L typed on the client
            self.srv.on_key(k, True)
        self.cp.locked = True
        self.wait(lambda: self.sp.lock_calls == 1)

    def test_second_computer_both_stay_connected(self):
        # Regression: a second computer used to kick out the first, and the two
        # then kept kicking each other out.
        lp = FakePlat("mac", (0, 0, 1280, 800))
        sec2 = new_security()
        pair_directly(self.ssec, sec2, "laptop")
        cli2 = Client(lp, "127.0.0.1", Live.PORT, sec2, log=lambda m: None,
                      recv_dir=tempfile.mkdtemp(), name="laptop")
        threading.Thread(target=cli2.run, daemon=True).start()
        self.addCleanup(cli2.stop)
        self.wait(lambda: len(self.srv.peers) == 2 and cli2.connected)
        time.sleep(3 * linkmod.RECV_TIMEOUT)
        self.assertTrue(self.cli.connected and cli2.connected)
        self.assertEqual(len(self.srv.peers), 2)
        edges = {p.name: p.edge for p in self.srv.peers.values()}
        self.assertEqual(edges["laptop"], "left")  # "right" was taken by the first
        self.srv.on_move(0, 400, -5, 0)
        self.srv.on_key("b", True)
        self.wait(lambda: ("key", "b", True) in lp.inj.log)
        self.assertNotIn(("key", "b", True), self.cp.inj.log)
        # a lock on one computer (Ctrl+Cmd+Q on the laptop) reaches the other through the server
        for k in ("lctrl", "lcmd", "q"):
            self.srv.on_key(k, True)
        lp.locked = True
        self.wait(lambda: self.cp.lock_calls == 1 and self.sp.lock_calls == 1)

    def test_rejects_path_escape(self):
        with self.assertRaises(ValueError):
            linkmod._safe_rel("../../etc/passwd")
        with self.assertRaises(ValueError):
            linkmod._safe_rel("C:/Windows")


class Recorder:
    """Socket wrapper: records what is sent and can flip a byte (tampering)."""

    def __init__(self, sock):
        self.sock, self.sent, self.tamper = sock, bytearray(), False

    def sendall(self, data):
        data = bytearray(data)
        if self.tamper and len(data) > 20:
            data[len(data) // 2] ^= 0x01
            self.tamper = False
        self.sent += data
        self.sock.sendall(bytes(data))

    def __getattr__(self, name):
        return getattr(self.sock, name)


class SecurityV2(unittest.TestCase):
    """Protocol 2: TLS 1.3, device identities, pairing with a code (SPAKE2)."""

    def setUp(self):
        self.saved_wait = net.V1_WAIT
        net.V1_WAIT = 0.3

    def tearDown(self):
        net.V1_WAIT = self.saved_wait

    def handshake(self, ssec, csec, wrap=None, ip="10.0.0.2"):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        res = {}

        def srv():
            try:
                res["server"] = net.server_accept(a, ssec, {"os": "mac", "name": "pc"}, ip)
            except Exception as e:
                res["server_err"] = e

        t = threading.Thread(target=srv)
        t.start()
        try:
            res["client"] = net.client_connect(wrap(b) if wrap else b, csec,
                                               {"os": "windows", "bounds": [0, 0, 1, 1], "name": "laptop"})
        except Exception as e:
            res["client_err"] = e
        t.join(15)
        return res

    def pairing_secs(self, wrong=False, refuse=False):
        shown = {}
        got = threading.Event()

        def on_code(code, srv, fp):
            shown["code"] = code
            got.set()

        def on_request(req):
            shown["request"] = req
            if refuse:
                return None
            got.wait(5)
            code = shown["code"]
            if wrong:
                code = "%06d" % ((int(code) + 1) % 1000000)
            return code, {"clipboard": True}

        return new_security(on_pair_request=on_request), new_security(on_pair_code=on_code), shown

    def test_trusted_devices_connect_over_tls13(self):
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        res = self.handshake(ssec, csec)
        self.assertNotIn("server_err", res)
        chan_s, info, fp = res["server"]
        chan_c = res["client"][0]
        self.assertEqual(fp, csec.identity.fp.hex())
        self.assertEqual(chan_c.sock.version(), "TLSv1.3")
        msg = {"t": "clip", "text": "héllo 🙂" * 2000}
        chan_s.max_frame = chan_c.max_frame = net.MAX_FRAME
        t = threading.Thread(target=chan_c.send, args=(msg,))
        t.start()
        self.assertEqual(chan_s.recv(), msg)
        t.join()

    def test_pairing_with_code(self):
        ssec, csec, shown = self.pairing_secs()
        res = self.handshake(ssec, csec)
        self.assertNotIn("server_err", res)
        self.assertNotIn("client_err", res)
        self.assertEqual(len(shown["code"]), 6)
        self.assertEqual(shown["request"].name, "laptop")
        dev = ssec.trust.get(csec.identity.fp)
        self.assertEqual(dev["role"], "client")
        self.assertEqual(dev["perms"], {"input": True, "clipboard": True, "files": False, "session": False})
        cdev = csec.trust.get(ssec.identity.fp)
        self.assertEqual(cdev["role"], "server")
        self.assertEqual(cdev["perms"], {"input": True, "clipboard": False, "files": False, "session": False})
        # the next connection needs no code
        shown.clear()
        res = self.handshake(ssec, csec)
        self.assertNotIn("server_err", res)
        self.assertNotIn("code", shown)

    def test_wrong_code_gives_no_access(self):
        ssec, csec, shown = self.pairing_secs(wrong=True)
        res = self.handshake(ssec, csec)
        self.assertIsInstance(res["server_err"], AuthError)
        self.assertIsInstance(res["client_err"], AuthError)
        self.assertEqual(ssec.trust.all(), {})
        self.assertEqual(csec.trust.all(), {})

    def test_refused_pairing(self):
        ssec, csec, _ = self.pairing_secs(refuse=True)
        res = self.handshake(ssec, csec)
        self.assertIsInstance(res["server_err"], AuthError)
        self.assertIsInstance(res["client_err"], AuthError)
        self.assertEqual(ssec.trust.all(), {})

    def test_unknown_device_is_refused_without_asking(self):
        asked = []
        ssec = new_security(on_pair_request=lambda r: asked.append(r))
        csec = new_security()
        csec.trust.add(new_security().identity.fp, "other", "mac", "server")
        csec.pair_allowed = False  # it trusts another server: it may not pair here
        res = self.handshake(ssec, csec)
        self.assertIsInstance(res["client_err"], AuthError)
        self.assertEqual(asked, [])
        # a client that does not ask to pair is refused by the server too
        ssec2, csec2 = new_security(), new_security()
        csec2.trust.add(ssec2.identity.fp, "server", "mac", "server")  # one-sided trust
        res = self.handshake(ssec2, csec2)
        self.assertIsInstance(res["server_err"], AuthError)
        self.assertIsInstance(res["client_err"], AuthError)

    def test_man_in_the_middle_is_detected(self):
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        mitm = new_security(on_pair_request=lambda r: None)
        csec.pair_allowed = False
        res = self.handshake(mitm, csec)  # the attacker answers instead of the real server
        self.assertIsInstance(res["client_err"], AuthError)
        self.assertNotIn("server", res)

    def test_relayed_signature_is_rejected(self):
        # An attacker in the middle cannot reuse the client's proof: it signs the
        # fingerprint the client saw (the attacker's), not the real server's.
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        attacker = new_security()
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("r", self._accept(a, ssec)))
        t.start()
        tls = net.TLSStream(b, attacker.cli_ctx, server_side=False)
        chan = net.Channel(tls)
        nonce = bytes.fromhex(chan.recv()["nonce"])
        relayed = csec.identity.sign(net._auth_data(attacker.identity.fp, nonce, csec.identity.fp))
        chan.send({"cert": net._b64(csec.identity.cert_der), "sig": net._b64(relayed), "info": {}, "pair": False})
        t.join(10)
        self.assertIsInstance(res["r"], AuthError)

    def _accept(self, sock, sec):
        try:
            return net.server_accept(sock, sec, {"os": "mac"}, "10.0.0.9")
        except Exception as e:
            return e

    def test_replayed_session_is_rejected(self):
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        rec = {}
        res = self.handshake(ssec, csec, wrap=lambda s: rec.setdefault("r", Recorder(s)))
        self.assertNotIn("server_err", res)
        recorded = bytes(rec["r"].sent)
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self._accept(a, ssec)))
        t.start()
        b.sendall(recorded)  # the attacker replays everything the client sent
        t.join(15)
        self.assertIsInstance(out["r"], Exception)
        self.assertNotIsInstance(out["r"], tuple)

    def test_tampered_record_is_rejected(self):
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        rec = {}
        res = self.handshake(ssec, csec, wrap=lambda s: rec.setdefault("r", Recorder(s)))
        chan_s, chan_c = res["server"][0], res["client"][0]
        rec["r"].tamper = True
        threading.Thread(target=chan_c.send, args=({"t": "k", "k": "a", "d": True},)).start()
        with self.assertRaises(Exception) as cm:
            chan_s.recv()
        self.assertNotIsInstance(cm.exception, AssertionError)

    def test_blocked_device_is_refused(self):
        ssec, csec = new_security(), new_security()
        pair_directly(ssec, csec)
        ssec.trust.remove(csec.identity.fp.hex(), block=True)
        res = self.handshake(ssec, csec)
        self.assertIsInstance(res["server_err"], AuthError)
        self.assertTrue(ssec.trust.is_blocked(csec.identity.fp))

    def test_old_version_client_is_told_to_update(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self._accept(a, new_security())))
        t.start()
        hello = net.Channel(b).recv()  # a 1.x client waits for this and checks "v"
        t.join(5)
        self.assertEqual(hello["v"], 2)
        self.assertIsInstance(out["r"], net.OldVersionError)

    def test_large_frame_before_login_is_refused(self):
        ssec = new_security()
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self._accept(a, ssec)))
        t.start()
        tls = net.TLSStream(b, new_security().cli_ctx, server_side=False)
        net.Channel(tls).recv()
        tls.sendall(b"\x00\x10\x00\x00" + b"x" * 100)  # announces 1 MB
        t.join(10)
        self.assertIsInstance(out["r"], ConnectionError)

    def test_rate_limit_after_wrong_codes(self):
        ssec, csec, _ = self.pairing_secs(wrong=True)
        for _ in range(3):
            self.handshake(ssec, csec, ip="10.0.0.66")
        res = self.handshake(ssec, csec, ip="10.0.0.66")
        self.assertIn("te veel", str(res["server_err"]))

    def test_identity_is_kept_and_private(self):
        folder = tempfile.mkdtemp()
        a = make_security(folder)
        b = make_security(folder)
        self.assertEqual(a.identity.fp, b.identity.fp)
        if sys.platform != "win32":
            mode = os.stat(os.path.join(folder, "device-key.pem")).st_mode & 0o777
            self.assertEqual(mode, 0o600)


class LivePermissions(unittest.TestCase):
    """Permissions and revocation on a real server and client."""

    PORT = 24940

    def setUp(self):
        self.saved = (linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT, sessionmod.POLL)
        linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT = 1.0, 0.2
        sessionmod.POLL = 0.05
        LivePermissions.PORT += 1

    def tearDown(self):
        for x in getattr(self, "running", []):
            x.stop()
        time.sleep(0.6)
        linkmod.RECV_TIMEOUT, linkmod.HEARTBEAT, sessionmod.POLL = self.saved

    def start(self, perms, cperms):
        self.ssec, self.csec = new_security(), new_security()
        pair_directly(self.ssec, self.csec, perms=perms, cperms=cperms)
        self.sp = FakePlat("mac", (0, 0, 1440, 900))
        self.cp = FakePlat("windows", (0, 0, 1920, 1080))
        self.srv = mouseshare.Server(self.sp, "right", self.ssec, LivePermissions.PORT, log=lambda m: None,
                                     recv_dir=tempfile.mkdtemp(), discoverable=False)
        threading.Thread(target=self.srv.run, daemon=True).start()
        time.sleep(0.2)
        self.cli = Client(self.cp, "127.0.0.1", LivePermissions.PORT, self.csec, log=lambda m: None,
                          recv_dir=tempfile.mkdtemp())
        threading.Thread(target=self.cli.run, daemon=True).start()
        self.running = [self.cli, self.srv]
        Live.wait(self, lambda: self.srv.connected and self.cli.connected)

    def test_clipboard_off_by_default_both_ways(self):
        default = {"input": True, "clipboard": False, "files": False, "session": False}
        self.start(default, default)
        self.cp.text = "geheim van de laptop"
        self.cp.seq += 1
        self.sp.text = "geheim van de pc"
        self.sp.seq += 1
        self.srv.on_move(1439, 400, 5, 0)  # to the client and back
        Live.wait(self, lambda: self.cp.inj.log)
        self.srv.on_move(0, 400, -3000, 0)
        time.sleep(1.0)
        self.assertEqual(self.cp.text, "geheim van de laptop")
        self.assertEqual(self.sp.text, "geheim van de pc")

    def test_client_can_refuse_input(self):
        self.start(ALL_PERMS, dict(ALL_PERMS, input=False))
        self.srv.on_move(1439, 400, 5, 0)
        self.srv.on_key("a", True)
        time.sleep(1.0)
        self.assertEqual([e for e in self.cp.inj.log if e[0] == "key"], [])

    def test_removing_a_device_cuts_it_off(self):
        self.start(ALL_PERMS, ALL_PERMS)
        self.ssec.trust.remove(self.csec.identity.fp.hex())
        Live.wait(self, lambda: not self.srv.connected)
        time.sleep(3)
        self.assertFalse(self.srv.connected)
        self.assertFalse(self.cli.connected)

    def test_permission_change_reconnects_with_new_rights(self):
        self.start(ALL_PERMS, ALL_PERMS)
        fp = self.csec.identity.fp.hex()
        self.ssec.trust.set_perm(fp, "files", False)
        Live.wait(self, lambda: self.srv.connected and list(self.srv.peers.values())[0].perms.get("files") is False)


class ReceivedFiles(unittest.TestCase):
    def clip(self, **kw):
        return linkmod.ClipSync(FakePlat(), tempfile.mkdtemp(), lambda m: None, **kw)

    def test_bad_names_are_refused(self):
        for bad in ("../x", "map/../../x", "C:/Windows/x", "map/D:/evil.dll", "map/D:evil.dll",
                    "file.txt:stream", "map/CON", "nul.txt", "a\x00b", "trailing. ", "x" * 2000):
            with self.assertRaises(ValueError, msg=bad):
                linkmod._safe_rel(bad)
        self.assertEqual(linkmod._safe_rel("map/sub/file.txt"), os.path.join("map", "sub", "file.txt"))

    def test_bad_name_stops_only_the_transfer(self):
        c = self.clip()
        c.handle({"t": "files", "id": "abc", "size": 10, "tops": ["map"]})
        self.assertTrue(c.handle({"t": "file", "id": "abc", "path": "map/D:/evil.dll", "size": 3}))
        self.assertIsNone(c._incoming)

    def test_more_than_announced_is_thrown_away(self):
        import base64
        c = self.clip()
        c.handle({"t": "files", "id": "abc", "size": 4, "tops": ["a.bin"]})
        folder = c._incoming["dir"]
        c.handle({"t": "file", "id": "abc", "path": "a.bin", "size": 4})
        c.handle({"t": "chunk", "id": "abc", "data": base64.b64encode(b"x" * 100).decode()})
        self.assertIsNone(c._incoming)
        self.assertFalse(os.path.exists(folder))

    def test_too_large_announcement_is_refused(self):
        c = self.clip()
        c.handle({"t": "files", "id": "abc", "size": linkmod.FILE_LIMIT + 1, "tops": ["a"]})
        self.assertIsNone(c._incoming)

    def test_not_allowed_means_ignored(self):
        p = FakePlat()
        c = linkmod.ClipSync(p, tempfile.mkdtemp(), lambda m: None, allow_clip=False, allow_files=False)
        c.handle({"t": "clip", "text": "binnengesmokkeld"})
        self.assertNotEqual(p.text, "binnengesmokkeld")
        c.handle({"t": "files", "id": "abc", "size": 1, "tops": ["a"]})
        self.assertIsNone(c._incoming)


class Discovery(unittest.TestCase):
    def test_finds_server_and_client_connects(self):
        port = 24970
        finder = discovery.Finder(beacon_port=port)
        beacon = discovery.Beacon(24850, "mac", interval=0.2, beacon_port=port)
        try:
            deadline = time.time() + 5
            while not finder.found() and time.time() < deadline:
                time.sleep(0.05)
            found = finder.found()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["name"], discovery.computer_name())
            self.assertEqual(found[0]["port"], 24850)
            cli = Client(FakePlat("windows"), "", 24850, b"k" * 32, log=lambda m: None,
                         finder=finder, recv_dir=tempfile.mkdtemp())
            self.assertEqual(cli._target()[0], discovery.computer_name())
        finally:
            beacon.stop()
            finder.stop()


class LockSync(unittest.TestCase):
    def setUp(self):
        self.saved = sessionmod.POLL
        sessionmod.POLL = 0.02
        self.addCleanup(setattr, sessionmod, "POLL", self.saved)

    def test_slow_lock_is_not_sent_back(self):
        # Regression: a computer that reported its lock only after 10 seconds
        # sent it back, and then the computer that started it locked as well.
        p = FakePlat()
        p.lock_screen = lambda: None  # the screen reports the lock late
        sync = sessionmod.SessionSync(p, lambda m: None)
        self.addCleanup(sync.stop)
        link = RecordingLink()
        sync.attach(link)
        sync.handle({"t": "lock"}, source=link)  # as the client does: never back to the sender
        time.sleep(0.2)
        p.locked = True
        time.sleep(0.2)
        self.assertNotIn({"t": "lock"}, link.msgs)
        p.locked = False      # unlocked by hand: the other side wakes up
        time.sleep(0.2)
        self.assertIn({"t": "wake"}, link.msgs)
        p.locked = True       # and a lock of your own is sent again
        time.sleep(0.2)
        self.assertIn({"t": "lock"}, link.msgs)


class ArrivalRing(unittest.TestCase):
    """The ring must show, disappear again, and never take the focus."""

    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("no display: %s" % e)
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    @unittest.skipUnless(sys.platform == "darwin", "Mac only")
    def test_mac_helper(self):
        import highlight
        ring = highlight.create(self.root)
        ring.show()
        self.pump(1.0)
        self.assertIsNone(ring.proc.poll())  # helper is running
        ring.show()
        self.pump(0.2)
        ring.stop()
        ring.proc.wait(5)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_windows_ring(self):
        import ctypes
        import highlight
        u = ctypes.windll.user32
        ring = highlight.create(self.root)
        self.assertIsInstance(ring, highlight.WinRing)
        fg = u.GetForegroundWindow()
        ring.show()
        self.pump(0.1)
        self.assertTrue(u.IsWindowVisible(ring.hwnd))
        now = u.GetForegroundWindow()
        self.assertNotEqual(now, ring.hwnd)  # the ring never takes the focus
        if fg:
            self.assertEqual(now, fg)
        self.pump(0.8)
        self.assertFalse(u.IsWindowVisible(ring.hwnd))

    @unittest.skipUnless(sys.platform.startswith("linux") and os.environ.get("DISPLAY"), "Linux with X11 only")
    def test_linux_ring(self):
        import highlight
        ring = highlight.create(self.root)
        self.assertIsInstance(ring, highlight.LinuxRing)
        ring.show()
        self.pump(0.1)
        self.assertEqual(ring.top.state(), "normal")
        self.pump(0.8)
        self.assertEqual(ring.top.state(), "withdrawn")


class Translations(unittest.TestCase):
    def test_every_text_has_english(self):
        import ast
        import glob
        import i18n
        here = os.path.dirname(os.path.abspath(__file__))
        missing = []
        for f in sorted(glob.glob(os.path.join(here, "*.py"))):
            with open(f, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for n in ast.walk(tree):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "T" and n.args
                        and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)
                        and n.args[0].value not in i18n.EN):
                    missing.append("%s: %r" % (os.path.basename(f), n.args[0].value[:60]))
        self.assertEqual(missing, [])

    def test_placeholders_match(self):
        import re
        import i18n
        for nl, en in i18n.EN.items():
            self.assertEqual(re.findall(r"%[sd%]", nl), re.findall(r"%[sd%]", en), nl)

    def test_switch(self):
        import i18n
        try:
            i18n.set_language("en")
            self.assertEqual(i18n.T("Gestopt"), "Stopped")
            i18n.set_language("nl")
            self.assertEqual(i18n.T("Gestopt"), "Gestopt")
        finally:
            i18n.set_language("nl")


class Platforms(unittest.TestCase):
    def test_cmd_ctrl_swap_only_with_a_mac(self):
        self.assertTrue(mouseshare.needs_swap("mac", "windows"))
        self.assertTrue(mouseshare.needs_swap("linux", "mac"))
        self.assertFalse(mouseshare.needs_swap("windows", "linux"))
        self.assertFalse(mouseshare.needs_swap("mac", "mac"))

    def test_linux_keycodes(self):
        self.assertEqual(keymap.NAME_TO_EVDEV["a"], 30)   # KEY_A
        self.assertEqual(keymap.NAME_TO_EVDEV["lcmd"], 125)  # KEY_LEFTMETA
        self.assertEqual(keymap.NAME_TO_EVDEV["right"], 106)
        self.assertEqual(len(keymap.EVDEV_TO_NAME), len(keymap.NAME_TO_EVDEV))  # no two keys share a code

    def test_admin_task_xml(self):
        import xml.etree.ElementTree as ET
        import elevate
        xml = elevate.task_xml(r"C:\Program Files\mouseshare & co\mouseshare.exe", r"PC\sven")
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        root = ET.fromstring(xml.split("\n", 1)[1])  # skip the encoding line
        self.assertEqual(root.find(".//t:RunLevel", ns).text, "HighestAvailable")
        self.assertEqual(root.find(".//t:Command", ns).text, r"C:\Program Files\mouseshare & co\mouseshare.exe")
        self.assertEqual(root.find(".//t:Priority", ns).text, "4")  # normal priority: no input lag

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_admin_task_create_and_remove(self):
        import elevate
        if not elevate.is_admin():
            self.skipTest("needs administrator rights")
        name = "mouseshare-selftest"
        ok, msg = elevate.install_task(sys.executable, name=name)
        self.assertTrue(ok, msg)
        try:
            self.assertTrue(elevate.task_exists(name))
        finally:
            self.assertTrue(elevate.remove_task(name))
        self.assertFalse(elevate.task_exists(name))


@unittest.skipUnless(sys.platform.startswith("linux") and os.environ.get("DISPLAY"), "Linux with X11 only")
class LinuxX11(unittest.TestCase):
    def setUp(self):
        from plat_linux import LinuxPlatform
        from Xlib import display
        self.p = LinuxPlatform()
        self.d = display.Display()
        self.addCleanup(self.d.close)

    def pointer(self):
        p = self.d.screen().root.query_pointer()
        return p.root_x, p.root_y

    def test_screens(self):
        rects = self.p.screens()
        self.assertTrue(rects and rects[0][2] > rects[0][0])

    def test_injector_moves_and_clicks(self):
        inj = self.p.injector()
        inj.move(123, 77)
        self.assertEqual(self.pointer(), (123, 77))
        inj.button("left", True)
        inj.button("left", False)
        inj.key("lshift", True)
        inj.release_all()
        self.assertEqual(inj.keys, set())

    @unittest.skipUnless(shutil.which("xclip"), "needs xclip")
    def test_clipboard_text_image_files(self):
        self.p.set_clipboard("hallo vanaf linux ✓")
        time.sleep(0.3)
        self.assertEqual(self.p.get_clipboard(), "hallo vanaf linux ✓")
        seq = self.p.clipboard_seq()
        png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4  # xclip passes the bytes on as they are
        self.p.set_clipboard_content("plaatje", png)
        time.sleep(0.3)
        self.assertEqual(self.p.get_clipboard_image(), png)
        self.assertNotEqual(self.p.clipboard_seq(), seq)
        d = tempfile.mkdtemp()
        path = os.path.join(d, "een bestand.txt")
        open(path, "w").write("x")
        self.p.set_clipboard_files([path])
        time.sleep(0.3)
        self.assertEqual(self.p.get_clipboard_files(), [path])

    def test_capture_edge_and_grab(self):
        from Xlib.ext import xtest
        events = []

        class Handler:
            remote = False

            def on_move(h, x, y, dx, dy):
                events.append(("move", x, y, dx, dy))
                if not h.remote and x >= self.w - 1:
                    h.remote = True
                    self.p.freeze_cursor()  # what the server does when it switches
                return h.remote

            def on_button(h, b, d):
                events.append(("button", b, d))

            def on_scroll(h, dx, dy):
                events.append(("scroll", dx, dy))

            def on_key(h, n, d):
                events.append(("key", n, d))

            def is_remote(h):
                return h.remote

        self.w = self.p.screen_bounds()[2]
        self.p.start_capture(Handler())
        self.addCleanup(self.p.stop_capture)
        root = self.d.screen().root
        root.warp_pointer(self.w - 1, 100)  # to the right edge: switches
        self.d.sync()
        deadline = time.time() + 3
        while self.p.frozen is None and time.time() < deadline:
            time.sleep(0.02)
        self.assertIsNotNone(self.p.frozen)
        cx, cy = self.p.frozen
        del events[:]
        xtest.fake_input(self.d, 6, x=cx + 15, y=cy)  # 6 = MotionNotify: 15 px to the right
        self.d.sync()
        deadline = time.time() + 3
        while not any(e[0] == "move" and e[3] == 15 for e in events) and time.time() < deadline:
            time.sleep(0.02)
        self.assertIn(15, [e[3] for e in events if e[0] == "move"])
        self.p.unfreeze_cursor(200, 200)
        time.sleep(0.2)
        self.assertEqual(self.pointer(), (200, 200))


class DragPlat(FakePlat):
    """A Windows-like platform that can drag files and windows."""

    def __init__(self):
        super().__init__("windows")
        self.dragged = None
        self.moving = None
        self.calls = []
        self.edges = None

    def set_drag_edges(self, rects):
        self.edges = rects

    def dragged_files(self):
        return self.dragged

    def moving_window(self):
        return self.moving

    def cancel_drag(self):
        self.calls.append(("cancel",))

    def capture_window(self, hwnd):
        return None

    def window_title(self, hwnd):
        return "Kladblok"

    def window_mouse(self, hwnd, x, y, button=None, down=None, held=()):
        self.calls.append(("mouse", hwnd, round(x), round(y), button, down))

    def window_wheel(self, hwnd, x, y, delta):
        self.calls.append(("wheel", hwnd, round(x), round(y), delta))

    def focus_window(self, hwnd):
        self.calls.append(("focus", hwnd))


class DragToOtherComputer(unittest.TestCase):
    """Left computer (Mac) and right computer (laptop), both connected."""

    def setUp(self):
        self.s = Server(DragPlat(), "right", b"k" * 32, 0, recv_dir=tempfile.mkdtemp())
        self.mac = add_peer(self.s, "mac", "left")
        self.laptop = add_peer(self.s, "laptop", "right")
        for peer in (self.mac, self.laptop):
            peer.perms = dict(ALL_PERMS)
            peer.clip.allow_files = True
        self.s._update_drag_edges()

    def tearDown(self):
        for m in list(self.s.mirrors.values()):
            m.stop(tell=False)

    def test_drop_strips_on_both_shared_edges(self):
        self.assertEqual(sorted(self.s.p.edges), [(0, 0, 2, 900), (1438, 0, 1440, 900)])
        self.s.drag_share = False
        self.s._update_drag_edges()
        self.assertEqual(self.s.p.edges, [])

    def test_files_go_to_the_computer_at_that_edge(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "rapport.txt")
        with open(f, "w") as fh:
            fh.write("hallo")
        s = self.s
        s.on_button("left", True)
        self.assertFalse(s.on_move(0, 400, -5, 0))  # at the Mac's edge, Explorer not there yet
        self.assertFalse(s.remote)
        s.p.dragged = [f]
        self.assertTrue(s.on_move(0, 400, -5, 0))
        self.assertIs(s.active, self.mac)
        self.assertIn(("cancel",), s.p.calls)
        self.assertEqual(self.mac.link.msgs[-1], {"t": "drag", "count": 1})
        s.on_move(0, 400, -300, 20)
        self.assertFalse(s.on_button("left", False), "the release must reach Windows (it saw the press)")
        self.assertEqual(s.local_buttons, set())
        self.assertEqual(self.laptop.link.bulk, [])
        msgs = list(self.mac.link.bulk[0])
        self.assertEqual(msgs[0]["t"], "files")
        self.assertTrue(msgs[0]["drop"])
        self.assertEqual(msgs[0]["tops"], ["rapport.txt"])
        self.assertNotIn("b", [m["t"] for m in self.mac.link.msgs], "no click on the Mac")

    def test_files_need_the_files_permission(self):
        self.laptop.perms["files"] = False
        s = self.s
        s.on_button("left", True)
        s.p.dragged = ["/tmp/x"]
        self.assertFalse(s.on_move(1439, 400, 5, 0))
        self.assertFalse(s.remote)

    def test_plain_drag_still_does_not_switch(self):
        s = self.s
        s.on_button("left", True)
        for _ in range(3):
            self.assertFalse(s.on_move(1439, 400, 5, 0))
        self.assertFalse(s.remote)

    def mirror_on_laptop(self):
        s = self.s
        s.on_button("left", True)
        s.p.moving = 77
        self.assertFalse(s.on_move(1439, 400, 5, 0))  # starts the dwell
        self.assertFalse(s.remote)
        s._dwell = (s._dwell[0], s._dwell[1], time.time() - 1)
        self.assertTrue(s.on_move(1439, 400, 5, 0))
        self.assertIs(s.active, self.laptop)
        self.assertFalse(s.on_button("left", False))
        (m,) = s.mirrors.values()
        self.assertEqual(self.laptop.link.msgs[-1]["t"], "win_open")
        self.assertEqual(self.laptop.link.msgs[-1]["title"], "Kladblok")
        m.rect = (100, 100, 500, 400)    # the real window on the PC
        s._mirror_msg(self.laptop, {"t": "win_rect", "id": m.id, "x": 1000, "y": 200, "w": 200, "h": 150})
        return m

    def test_window_held_at_edge_is_mirrored(self):
        m = self.mirror_on_laptop()
        self.assertEqual(m.view, (1000.0, 200.0, 200.0, 150.0))
        self.assertEqual(m.peer, self.laptop)
        # only the computer it was sent to may move or close it
        self.s._mirror_msg(self.mac, {"t": "win_close", "id": m.id})
        self.assertIn(m.id, self.s.mirrors)

    def test_clicks_scroll_and_keys_in_the_mirror_go_to_the_real_window(self):
        m = self.mirror_on_laptop()
        s, calls = self.s, self.s.p.calls
        s.vx, s.vy = 1100, 275  # middle of the copy on the laptop
        del calls[:]
        n = len(self.laptop.link.msgs)
        self.assertTrue(s.on_button("left", True))
        self.assertTrue(s.on_button("left", False))
        self.assertEqual(calls, [("focus", 77), ("mouse", 77, 300, 250, "left", True),
                                 ("mouse", 77, 300, 250, "left", False)])
        self.assertTrue(s.on_scroll(0, -120))
        self.assertEqual(calls[-1], ("wheel", 77, 300, 250, -120))
        self.assertFalse(s.on_key("a", True), "typing goes to the real window here")
        self.assertFalse(s.on_key("a", False))
        self.assertEqual([x["t"] for x in self.laptop.link.msgs[n:]], [])
        s.vx, s.vy = 50, 50  # click outside the copy: back to the laptop
        self.assertTrue(s.on_button("left", True))
        self.assertTrue(s.on_button("left", False))
        self.assertTrue(s.on_key("a", True))
        self.assertEqual([x["t"] for x in self.laptop.link.msgs[n:]], ["b", "b", "k"])

    def test_closing_the_copy_or_dropping_the_computer_ends_the_mirror(self):
        m = self.mirror_on_laptop()
        self.s._mirror_msg(self.laptop, {"t": "win_close", "id": m.id})
        self.assertEqual(self.s.mirrors, {})
        self.s._leave_locked(700, 400)
        m2 = self.mirror_on_laptop()
        self.laptop.chan = RecordingLink()  # something to close
        self.s._drop_locked(self.laptop)
        self.assertTrue(m2.stopped)
        self.assertEqual(self.s.mirrors, {})
        self.assertEqual(self.s.p.edges, [(0, 0, 2, 900)])


class WindowsFromTheOtherComputer(unittest.TestCase):
    """A window on the Mac (left) dragged to the PC with the mouse."""

    def setUp(self):
        self.shown = []
        self.s = Server(DragPlat(), "left", b"k" * 32, 0, recv_dir=tempfile.mkdtemp(),
                        on_window=self.shown.append)
        self.mac = add_peer(self.s, "mac", "left")
        self.laptop = add_peer(self.s, "laptop", "right")
        for peer in (self.mac, self.laptop):
            peer.perms = dict(ALL_PERMS)

    def test_holding_a_window_against_the_edge_asks_for_it(self):
        s = self.s
        self.assertTrue(s.on_move(0, 400, -5, 0))     # over to the Mac
        self.assertIs(s.active, self.mac)
        s.on_button("left", True)                     # grab a window there
        s.on_move(0, 0, -300, 0)
        s.on_move(0, 0, 2000, 0)                       # past its right edge: back to the PC side
        self.assertIs(s.active, self.mac, "with the button held you stay on the Mac")
        s._grab = (self.mac, time.time() - 1)
        s.on_move(0, 0, 20, 0)
        self.assertIsNone(s.active)
        ts = [m["t"] for m in self.mac.link.msgs]
        self.assertEqual(ts[-2:], ["win_grab", "leave"])

    def test_shown_here_and_input_goes_back(self):
        s = self.s
        s._mirror_msg(self.mac, {"t": "win_open", "id": "abc123", "title": "Safari"})
        s._mirror_msg(self.mac, {"t": "win_frame", "id": "abc123", "jpg": "", "rect": [0, 0, 10, 10]})
        s._mirror_msg(self.laptop, {"t": "win_frame", "id": "abc123", "jpg": "x"})  # not its window
        self.assertEqual([m["t"] for m in self.shown], ["win_open", "win_frame"])
        s.to_window_owner({"t": "m", "id": "abc123", "x": 5, "y": 6})
        s.to_window_owner({"t": "b", "id": "abc123", "b": "left", "d": True})
        self.assertEqual(self.mac.link.msgs[-1], {"t": "b", "id": "abc123", "b": "left", "d": True})
        self.assertEqual(self.laptop.link.msgs, [])
        # typing in it
        s.view_focus = "abc123"
        self.assertTrue(s.on_key("lctrl", True))
        self.assertTrue(s.on_key("c", True))
        self.assertTrue(s.on_key("c", False))
        self.assertTrue(s.on_key("lctrl", False))
        self.assertFalse(s.on_key("lalt", True), "Alt stays here (Alt+Tab)")
        self.assertFalse(s.on_key("lalt", False))
        keys = [(m["k"], m["d"]) for m in self.mac.link.msgs if m["t"] == "k"]
        self.assertEqual(keys, [("lcmd", True), ("c", True), ("c", False), ("lcmd", False)])
        s.to_window_owner({"t": "win_close", "id": "abc123"})
        self.assertEqual(s.remote_wins, {})
        self.assertIsNone(s.view_focus)
        self.assertFalse(s.on_key("c", True))

    def test_refused_when_dragging_is_off_or_not_allowed(self):
        s = self.s
        s.drag_share = False
        s._mirror_msg(self.mac, {"t": "win_open", "id": "abc", "title": "x"})
        self.assertEqual(self.mac.link.msgs[-1], {"t": "win_close", "id": "abc"})
        s.drag_share = True
        self.laptop.perms["input"] = False
        s._mirror_msg(self.laptop, {"t": "win_open", "id": "def", "title": "x"})
        self.assertEqual(s.remote_wins, {})
        self.assertEqual(self.shown, [])

    def test_gone_when_the_computer_goes(self):
        s = self.s
        s._mirror_msg(self.mac, {"t": "win_open", "id": "abc", "title": "x"})
        self.mac.chan = RecordingLink()
        s._drop_locked(self.mac)
        self.assertEqual(s.remote_wins, {})
        self.assertEqual(self.shown[-1], {"t": "win_close", "id": "abc"})

    def test_client_sends_the_window_you_moved(self):
        class MacLike(FakePlat):
            moved = True

            def window_at(self, x, y):
                return 9, (100, 100, 500, 400)

            def window_bounds(self, wid):
                return (130, 100, 530, 400) if self.moved else (100, 100, 500, 400)

            def can_capture_screen(self, ask=False):
                return True

            def window_title(self, wid):
                return "Safari"

            def capture_window(self, wid):
                return b"jpg", (130, 100, 530, 400)
        p = MacLike()
        c = Client(p, "127.0.0.1", 1, new_security(), log=lambda m: None, recv_dir=tempfile.mkdtemp())
        link = RecordingLink()
        c._press = p.window_at(0, 0)
        p.moved = False
        c._grab_window(link)
        self.assertEqual(c.mirrors, {}, "a click without moving the window sends nothing")
        p.moved = True
        c._press = p.window_at(0, 0)
        c._grab_window(link)
        try:
            (m,) = c.mirrors.values()
            self.assertEqual(link.msgs[-1], {"t": "win_open", "id": m.id, "title": "Safari"})
            frame = m._frame(link)
            self.assertEqual(frame["rect"], [130, 100, 530, 400])
        finally:
            for m in c.mirrors.values():
                m.stop(tell=False)


class DroppedFiles(unittest.TestCase):
    def test_drop_flag_calls_on_drop_instead_of_clipboard(self):
        import base64
        p = FakePlat()
        c = linkmod.ClipSync(p, tempfile.mkdtemp(), lambda m: None, allow_files=True)
        got = []
        c.on_drop = got.append
        c.handle({"t": "files", "id": "abc", "size": 2, "tops": ["a.txt"], "drop": True})
        c.handle({"t": "file", "id": "abc", "path": "a.txt", "size": 2})
        c.handle({"t": "chunk", "id": "abc", "data": base64.b64encode(b"hi").decode()})
        c.handle({"t": "files_end", "id": "abc"})
        self.assertEqual(p.files, [])
        self.assertEqual(len(got), 1)
        with open(got[0][0], "rb") as f:
            self.assertEqual(f.read(), b"hi")

    def test_placing_never_overwrites(self):
        src, dst = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (src, dst):
            with open(os.path.join(d, "a.txt"), "w") as f:
                f.write(d)
        os.mkdir(os.path.join(src, "map"))
        placed = linkmod.place_files([os.path.join(src, "a.txt"), os.path.join(src, "map")], dst)
        self.assertEqual([os.path.basename(x) for x in placed], ["a (2).txt", "map"])
        with open(os.path.join(dst, "a.txt")) as f:
            self.assertEqual(f.read(), dst)

    def test_client_puts_them_in_the_drop_folder(self):
        dst = tempfile.mkdtemp()
        p = FakePlat()
        p.drop_folder = lambda: dst
        shown = []
        p.reveal = shown.append
        c = Client(p, "127.0.0.1", 1, new_security(), log=lambda m: None, recv_dir=tempfile.mkdtemp())
        src = tempfile.mkdtemp()
        f = os.path.join(src, "foto.jpg")
        open(f, "w").close()
        c._dropped([f])
        for _ in range(50):
            if shown:
                break
            time.sleep(0.05)
        self.assertEqual(shown, [[os.path.join(dst, "foto.jpg")]])


class MirrorGeometry(unittest.TestCase):
    def test_copy_to_real_window(self):
        from mirror import MirrorSender
        m = MirrorSender(FakePlat(), None, 1, "x")
        self.assertIsNone(m.to_screen(5, 5))
        m.rect = (100, 100, 500, 400)
        m.set_view({"x": 10, "y": 20, "w": 200, "h": 150})
        self.assertEqual(m.to_screen(10, 20), (100, 100))
        self.assertEqual(m.to_screen(110, 95), (300, 250))
        self.assertIsNone(m.to_screen(300, 95))
        self.assertEqual(m.to_screen(300, 95, clamp=True)[1], 250)
        m.set_view({"x": "evil", "y": 0, "w": 1, "h": 1})
        m.set_view({"x": 0, "y": 0, "w": 0, "h": 1})
        self.assertEqual(m.view, (10.0, 20.0, 200.0, 150.0))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsDrag(unittest.TestCase):
    def test_drop_target_reads_dragged_files(self):
        import ctypes
        import win_drag
        from plat_win import WinPlatform
        d = tempfile.mkdtemp()
        a = os.path.join(d, "één.txt")
        open(a, "w").close()
        WinPlatform().set_clipboard_files([a])
        win_drag.ole32.OleInitialize(None)
        pdo = ctypes.c_void_p()
        self.assertEqual(win_drag.ole32.OleGetClipboard(ctypes.byref(pdo)), 0)
        try:
            self.assertEqual(win_drag.files_from_dataobject(pdo.value), [a])
            t = win_drag.DropTarget()
            vtbl = t._obj.vtbl.contents
            effect = ctypes.c_ulong(0)
            vtbl.DragEnter(t.ptr, pdo.value, 1, 0, ctypes.byref(effect))  # through the COM table
            self.assertEqual(effect.value, win_drag.DROPEFFECT_COPY)
            self.assertEqual(t.files, [a])
            vtbl.DragLeave(t.ptr)
            self.assertIsNone(t.files)
        finally:
            win_drag.release(pdo.value)

    def test_capture_and_click_a_real_window(self):
        import io
        import tkinter as tk
        from PIL import Image
        import win_drag
        from plat_win import WinPlatform
        p = WinPlatform()
        root = tk.Tk()
        try:
            clicked = []
            root.attributes("-topmost", True)
            root.geometry("300x200+50+50")
            b = tk.Button(root, text="Klik", command=lambda: clicked.append(1))
            b.pack(expand=True, fill="both")
            root.lift()
            for _ in range(20):
                root.update()
                time.sleep(0.02)
            hwnd = int(root.wm_frame(), 16)
            jpg, rect = win_drag.capture(hwnd)
            img = Image.open(io.BytesIO(jpg))
            self.assertGreater(img.width, 200)
            self.assertGreater(rect[2] - rect[0], 200)
            x, y = b.winfo_rootx() + b.winfo_width() // 2, b.winfo_rooty() + b.winfo_height() // 2
            p.focus_window(hwnd)
            p.window_mouse(hwnd, x, y, "left", True, {"left"})
            p.window_mouse(hwnd, x, y, "left", False, ())
            for _ in range(20):
                root.update()
                time.sleep(0.02)
            self.assertEqual(clicked, [1], "click did not reach the button")
        finally:
            root.destroy()

    def test_moving_a_window_against_the_edge_mirrors_it(self):
        """The real thing: a window of another program, moved by its title bar
        with real mouse input, pushed against the left edge where the "Mac" is."""
        import ctypes
        import subprocess
        import win_drag
        from plat_win import WinPlatform, INPUT, MOUSEINPUT
        u = ctypes.windll.user32
        child = subprocess.Popen([sys.executable, "-c", (
            "import tkinter as tk\n"
            "r = tk.Tk(); r.title('sleeptest'); r.geometry('400x300+600+300')\n"
            "r.attributes('-topmost', True); r.update(); r.focus_force()\n"
            "print(int(r.wm_frame(), 16), flush=True)\n"
            "r.after(20000, r.destroy); r.mainloop()\n")], stdout=subprocess.PIPE, text=True)
        p = WinPlatform()
        srv = Server(p, "left", b"k" * 32, 0, recv_dir=tempfile.mkdtemp())
        peer = add_peer(srv, "mac", "left")
        peer.perms = dict(ALL_PERMS)
        seen = []
        real_move = srv.on_move

        def on_move(x, y, dx, dy):
            if not srv.active:
                seen.append((x, y, p.moving_window()))
            return real_move(x, y, dx, dy)
        srv.on_move = on_move

        def mouse(flags, dx=0, dy=0):
            inp = INPUT(type=0)
            inp.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
            u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        try:
            hwnd = int(child.stdout.readline())
            time.sleep(0.5)
            l, t, r, b = win_drag.frame_rect(hwnd)
            p.start_capture(srv)
            srv._update_drag_edges()
            u.SetCursorPos(l + 80, t + 12)  # on the title bar
            time.sleep(0.3)
            mouse(0x2)  # left down
            time.sleep(0.3)
            deadline = time.time() + 4
            while time.time() < deadline and not srv.active:
                mouse(0x1, -40, 0)
                time.sleep(0.02)
            mouse(0x4)  # left up
            time.sleep(0.3)
            xs = [x for x, _, _ in seen]
            movers = {w for _, _, w in seen if w}
            print("venster slepen: %d bewegingen, kleinste x %s, verplaatst venster %s (verwacht %s), scherm %s"
                  % (len(seen), min(xs) if xs else None, movers, hwnd, srv.screens))
            self.assertIn(hwnd, movers, "Windows did not report the window being moved")
            self.assertIs(srv.active, peer, "the cursor did not go to the computer on the left")
            (m,) = srv.mirrors.values()
            self.assertEqual(m.hwnd, hwnd)
            self.assertEqual([x["t"] for x in peer.link.msgs][-1], "win_open")
            self.assertEqual(peer.link.msgs[-1]["title"], "sleeptest")
            jpg, rect = p.capture_window(hwnd)
            self.assertGreater(len(jpg), 1000)
        finally:
            for m in list(srv.mirrors.values()):
                m.stop(tell=False)
            with srv.lock:
                if srv.active:
                    srv._leave_locked(300, 300)
            p.stop_capture()
            child.kill()

    def test_drop_strips_are_made(self):
        from plat_win import WinPlatform
        p = WinPlatform()

        class H:
            def __getattr__(self, name):
                return lambda *a: False
        p.start_capture(H())
        try:
            self.assertIsNotNone(p._drop, "drop target not created")
            self.assertIsNotNone(p._cover, "cursor cover not created on a second start")
            p.set_drag_edges([(0, 0, 2, 300)])
            for _ in range(50):
                if p._strips:
                    break
                time.sleep(0.02)
            self.assertEqual(len(p._strips), 1)
        finally:
            p.stop_capture()


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsClipboard(unittest.TestCase):
    def test_lock_state_is_readable(self):
        # the test machine's desktop is usable, so it is not locked (whatever the session says)
        from plat_win import WinPlatform, session_lock_state
        print("sessie volgens Windows:", {True: "vergrendeld", False: "open", None: "onbekend"}[session_lock_state()])
        self.assertFalse(WinPlatform().is_locked())

    def test_text_and_files(self):
        from plat_win import WinPlatform
        p = WinPlatform()
        seq = p.clipboard_seq()
        p.set_clipboard("tekst met € en 🙂")
        self.assertEqual(p.get_clipboard(), "tekst met € en 🙂")
        self.assertNotEqual(p.clipboard_seq(), seq)
        d = tempfile.mkdtemp()
        a = os.path.join(d, "één.txt")
        b = os.path.join(d, "map met spatie")
        open(a, "w").close()
        os.mkdir(b)
        p.set_clipboard_files([a, b])
        self.assertEqual(p.get_clipboard_files(), [a, b])

    def test_image(self):
        import io
        from PIL import Image
        src = Image.new("RGB", (30, 20), (10, 200, 30))
        src.putpixel((4, 6), (250, 1, 2))
        b = io.BytesIO()
        src.save(b, "PNG")
        p = __import__("plat_win").WinPlatform()
        p.set_clipboard_content("met tekst", b.getvalue())
        self.assertEqual(p.get_clipboard(), "met tekst")
        got = Image.open(io.BytesIO(p.get_clipboard_image())).convert("RGB")
        self.assertEqual(got.getpixel((4, 6)), (250, 1, 2))

    def test_screen_and_hooks(self):
        from plat_win import WinPlatform
        p = WinPlatform()
        x0, y0, x1, y1 = p.screen_bounds()
        self.assertGreater(x1 - x0, 0)

        class H:
            def __getattr__(self, name):
                return lambda *a: False
        p.start_capture(H())
        try:
            self.assertIsNotNone(p._cover, "cursor cover window not created")
            p.freeze_cursor()
            self.assertIsNotNone(p.frozen)
            p.unfreeze_cursor(10, 10)
            self.assertIsNone(p.frozen)
        finally:
            p.stop_capture()


class ImageFormats(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")

    def test_screenshot_style_dib(self):
        # Win+Shift+S puts a 32-bit BI_BITFIELDS DIB on the clipboard.
        import io
        import struct
        from PIL import Image
        import imagefmt
        w, h = 4, 3
        header = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 32, 3, w * h * 4, 0, 0, 0, 0)
        masks = struct.pack("<III", 0x00FF0000, 0x0000FF00, 0x000000FF)
        rows = b"".join(bytes([x * 10, y * 50, 200, 0]) * 1 for y in range(h) for x in range(w))  # BGRA, bottom-up
        png = imagefmt.dib_to_png(header + masks + rows)
        img = Image.open(io.BytesIO(png)).convert("RGB")
        self.assertEqual(img.size, (w, h))
        self.assertEqual(img.getpixel((1, h - 1)), (200, 0, 10))  # first stored row is the bottom one

    def test_png_dib_roundtrip(self):
        import io
        from PIL import Image
        import imagefmt
        src = Image.new("RGBA", (9, 5), (10, 200, 30, 255))
        src.putpixel((2, 3), (250, 1, 2, 255))
        b = io.BytesIO()
        src.save(b, "PNG")
        back = Image.open(io.BytesIO(imagefmt.dib_to_png(imagefmt.png_to_dib(b.getvalue())))).convert("RGB")
        self.assertEqual(back.getpixel((2, 3)), (250, 1, 2))


class WakeTheScreen(unittest.TestCase):
    def test_arriving_and_moving_wake_the_display(self):
        p = FakePlat()
        c = Client(p, "127.0.0.1", 1, new_security(), log=lambda m: None, recv_dir=tempfile.mkdtemp())
        c._keep_awake(force=True)          # the mouse arrives
        self.assertEqual(p.wake_calls, 1)
        for _ in range(50):                # moving: at most once a second
            c._keep_awake()
        self.assertEqual(p.wake_calls, 1)
        c._awake_at -= 1.5
        c._keep_awake()
        self.assertEqual(p.wake_calls, 2)

    @unittest.skipUnless(sys.platform == "darwin", "Mac only")
    def test_mac_tells_the_system_the_user_is_active(self):
        import plat_mac
        self.assertTrue(plat_mac._declare_user_activity())


class PortTaken(unittest.TestCase):
    def test_server_moves_to_a_free_port(self):
        blocker = socket.socket()
        blocker.bind(("0.0.0.0", 0))
        blocker.listen(1)  # like a hung mouseshare that still holds the port
        port = blocker.getsockname()[1]
        logs = []
        srv = Server(FakePlat(), "right", new_security(), port, recv_dir=tempfile.mkdtemp(), log=logs.append)
        try:
            sock = srv._listen()
        finally:
            blocker.close()
        sock.close()
        self.assertEqual(srv.port, port + mouseshare.PORT_FALLBACKS[1])
        self.assertIn(str(port + 10), logs[-1])

    def test_client_with_fixed_address_tries_the_other_ports(self):
        c = Client(FakePlat(), "192.168.1.245", 24850, new_security(), log=lambda m: None,
                   recv_dir=tempfile.mkdtemp())
        ports = []
        for _ in range(4):
            ports.append(c._target()[2])
            c._misses += 1
        self.assertEqual(ports, [24850, 24860, 24870, 24850])


class SingleInstance(unittest.TestCase):
    """A hung copy that still holds the port must not stop mouseshare from starting."""

    def setUp(self):
        os.environ.setdefault("MOUSESHARE_DATA_DIR", tempfile.mkdtemp())  # never the real settings
        import app
        self.app = app
        self.saved = app.INSTANCE_PORTS
        ports = []
        for _ in range(3):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            ports.append(s.getsockname()[1])
            s.close()
        app.INSTANCE_PORTS = tuple(ports)
        self.socks = []

    def tearDown(self):
        self.app.INSTANCE_PORTS = self.saved
        for s in self.socks:
            s.close()

    def keep(self, s):
        self.socks.append(s)
        return s

    def test_hung_copy_is_skipped(self):
        app = self.app
        hung = self.keep(app._bind_instance(app.INSTANCE_PORTS[0]))  # listens, never answers
        self.assertIsNotNone(hung)
        t = time.time()
        lock, woke = app.acquire_single_instance()
        self.keep(lock)
        self.assertIsNotNone(lock, "a hung copy blocked starting")
        self.assertFalse(woke)
        self.assertEqual(lock.getsockname()[1], app.INSTANCE_PORTS[1])
        self.assertLess(time.time() - t, 5)

    def test_working_copy_is_woken(self):
        import queue
        app = self.app
        lock, woke = app.acquire_single_instance()
        self.keep(lock)
        self.assertEqual(lock.getsockname()[1], app.INSTANCE_PORTS[0])
        running = type("Running", (), {"events": queue.Queue()})()
        threading.Thread(target=app.App._instance_listener, args=(running, lock), daemon=True).start()
        lock2, woke2 = app.acquire_single_instance()
        self.assertIsNone(lock2)
        self.assertTrue(woke2)
        self.assertEqual(running.events.get(timeout=2), ("show", None))


class StartAtLogin(unittest.TestCase):
    def test_logon_task_starts_elevated_at_login(self):
        import xml.dom.minidom
        import elevate
        x = elevate.task_xml(r"C:\Program Files\mouseshare\mouseshare.exe", r"PC\sven",
                             "--elevated --autostart", logon=True)
        doc = xml.dom.minidom.parseString(x.replace("UTF-16", "UTF-8"))
        trig = doc.getElementsByTagName("LogonTrigger")
        self.assertEqual(len(trig), 1)
        self.assertEqual(trig[0].getElementsByTagName("UserId")[0].firstChild.data, r"PC\sven")
        self.assertEqual(doc.getElementsByTagName("Arguments")[0].firstChild.data, "--elevated --autostart")
        self.assertEqual(doc.getElementsByTagName("RunLevel")[0].firstChild.data, "HighestAvailable")

    def test_on_demand_task_has_no_trigger(self):
        import elevate
        self.assertNotIn("Trigger", elevate.task_xml("m.exe", "sven"))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_logon_task_can_be_created(self):
        import elevate
        if not elevate.is_admin():
            self.skipTest("needs administrator rights")
        name = "mouseshare-selftest-logon"
        ok, msg = elevate.install_task(sys.executable, name=name, arguments="--elevated --autostart", logon=True)
        try:
            self.assertTrue(ok, msg)
            self.assertTrue(elevate.task_exists(name))
        finally:
            elevate.remove_task(name)


class Updater(unittest.TestCase):
    def test_versions(self):
        import updater
        v = updater.parse_version
        self.assertGreater(v("v1.10.0"), v("1.9.9"))
        self.assertEqual(v("v1.2"), (1, 2, 0))
        self.assertGreater(v("v1.2.0"), v("1.1.0"))

    def test_mac_installer_matches_the_processor(self):
        import platform
        from unittest import mock
        import updater
        with mock.patch.object(sys, "platform", "darwin"):
            with mock.patch.object(platform, "machine", return_value="x86_64"):
                self.assertEqual(updater.asset_suffix(), "-mac-intel.dmg")
            with mock.patch.object(platform, "machine", return_value="arm64"):
                self.assertEqual(updater.asset_suffix(), "-mac.dmg")
        self.assertFalse("mouseshare-1.7.0-mac-intel.dmg".endswith("-mac.dmg"))


class Keymap(unittest.TestCase):
    def test_tables_are_unique(self):
        names = [n for n, _, _ in keymap.KEYS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(keymap.MAC_TO_NAME), len(keymap.NAME_TO_MAC))
        self.assertEqual(len(keymap.WIN_TO_NAME), len(keymap.NAME_TO_WIN))


if __name__ == "__main__":
    unittest.main(verbosity=1)
