"""Tests that need no keyboard/mouse permissions: run with `python3 selftest.py`."""

import socket
import threading
import unittest

import keymap
from mouseshare import Server
from net import AuthError, Channel, client_handshake, derive_key, server_handshake


class FakePlat:
    name = "mac"

    def __init__(self):
        self.frozen = False
        self.cursor = None

    def screen_bounds(self):
        return [0, 0, 1440, 900]

    def freeze_cursor(self):
        self.frozen = True

    def unfreeze_cursor(self, x, y):
        self.frozen = False
        self.cursor = (x, y)

    def get_clipboard(self):
        return None


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get())
    return out


def make_server(edge="right"):
    srv = Server(FakePlat(), edge, b"k" * 32, 0)
    srv.chan = object()  # pretend a client is connected
    srv.cb = [0, 0, 1920, 1080]
    srv.keymap = keymap.CMD_CTRL_SWAP
    return srv


class Handshake(unittest.TestCase):
    def run_pair(self, spw, cpw):
        a, b = socket.socketpair()
        sc, cc = Channel(a), Channel(b)
        res = {}

        def srv():
            try:
                res["client_info"] = server_handshake(sc, derive_key(spw), {"os": "mac"})
            except Exception as e:
                res["server_err"] = e

        t = threading.Thread(target=srv)
        t.start()
        try:
            res["server_info"] = client_handshake(cc, derive_key(cpw), {"os": "windows", "bounds": [0, 0, 1, 1]})
        except Exception as e:
            res["client_err"] = e
        t.join()
        return sc, cc, res

    def test_ok_and_encrypted_roundtrip(self):
        sc, cc, res = self.run_pair("wachtwoord1", "wachtwoord1")
        self.assertEqual(res["server_info"]["os"], "mac")
        msgs = [{"t": "k", "k": "a", "d": True}, {"t": "clip", "text": "héllo 🙂" * 500}]
        for m in msgs:
            for tx, rx in ((sc, cc), (cc, sc)):
                t = threading.Thread(target=tx.send, args=(m,))
                t.start()
                self.assertEqual(rx.recv(), m)
                t.join()

    def test_wrong_password(self):
        _, _, res = self.run_pair("wachtwoord1", "anders123")
        self.assertIsInstance(res["server_err"], AuthError)
        self.assertIsInstance(res["client_err"], AuthError)

    def test_tamper_detected(self):
        sc, cc, _ = self.run_pair("wachtwoord1", "wachtwoord1")
        sc._send_seq += 1  # simulates a replayed/skipped frame
        sc.send({"t": "ping"})
        with self.assertRaises(AuthError):
            cc.recv()


class Switching(unittest.TestCase):
    def test_cross_right_and_back(self):
        s = make_server("right")
        self.assertFalse(s.on_move(700, 450, 5, 0))
        self.assertTrue(s.on_move(1439, 450, 5, 0))
        self.assertTrue(s.remote and s.p.frozen)
        enter = drain(s.outq)[0]
        self.assertEqual((enter["t"], enter["x"], enter["y"]), ("enter", 0, 540))
        s.on_move(1439, 450, 100, 10)
        self.assertEqual(drain(s.outq)[-1], {"t": "m", "x": 100, "y": 550})
        s.on_move(1439, 450, -101, 0)
        self.assertFalse(s.remote)
        self.assertEqual(drain(s.outq)[-1], {"t": "leave"})
        self.assertEqual(s.p.cursor[0], 1437)

    def test_no_cross_while_dragging(self):
        s = make_server()
        s.on_button("left", True)
        self.assertFalse(s.on_move(1439, 450, 5, 0))
        self.assertFalse(s.remote)

    def test_keys_and_swap(self):
        s = make_server()
        s.on_move(1439, 450, 5, 0)
        drain(s.outq)
        self.assertTrue(s.on_key("lcmd", True))
        self.assertTrue(s.on_key("c", True))
        self.assertEqual(drain(s.outq), [{"t": "k", "k": "lctrl", "d": True}, {"t": "k", "k": "c", "d": True}])

    def test_key_held_across_switch_is_released_locally(self):
        s = make_server()
        self.assertFalse(s.on_key("lshift", True))   # pressed on the server
        s.on_move(1439, 450, 5, 0)
        self.assertFalse(s.on_key("lshift", False))  # release must reach the server OS
        self.assertNotIn("k", [m["t"] for m in drain(s.outq)])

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


class Keymap(unittest.TestCase):
    def test_tables_are_unique(self):
        names = [n for n, _, _ in keymap.KEYS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(keymap.MAC_TO_NAME), len(keymap.NAME_TO_MAC))
        self.assertEqual(len(keymap.WIN_TO_NAME), len(keymap.NAME_TO_WIN))


if __name__ == "__main__":
    unittest.main(verbosity=1)
