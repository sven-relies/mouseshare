"""Physical key table shared by macOS and Windows.

Keys travel over the network by a neutral name for their *physical* position
(US-ANSI layout naming). Each side turns that into its own key code, so the
receiving OS applies its own keyboard layout. Use the same layout on both
machines for the most predictable result.

Each row: name, macOS virtual keycode, Windows (scancode, extended-flag).
"""

KEYS = [
    # letters
    ("a", 0, (30, False)), ("b", 11, (48, False)), ("c", 8, (46, False)),
    ("d", 2, (32, False)), ("e", 14, (18, False)), ("f", 3, (33, False)),
    ("g", 5, (34, False)), ("h", 4, (35, False)), ("i", 34, (23, False)),
    ("j", 38, (36, False)), ("k", 40, (37, False)), ("l", 37, (38, False)),
    ("m", 46, (50, False)), ("n", 45, (49, False)), ("o", 31, (24, False)),
    ("p", 35, (25, False)), ("q", 12, (16, False)), ("r", 15, (19, False)),
    ("s", 1, (31, False)), ("t", 17, (20, False)), ("u", 32, (22, False)),
    ("v", 9, (47, False)), ("w", 13, (17, False)), ("x", 7, (45, False)),
    ("y", 16, (21, False)), ("z", 6, (44, False)),
    # digit row
    ("1", 18, (2, False)), ("2", 19, (3, False)), ("3", 20, (4, False)),
    ("4", 21, (5, False)), ("5", 23, (6, False)), ("6", 22, (7, False)),
    ("7", 26, (8, False)), ("8", 28, (9, False)), ("9", 25, (10, False)),
    ("0", 29, (11, False)),
    # punctuation
    ("minus", 27, (12, False)), ("equal", 24, (13, False)),
    ("lbracket", 33, (26, False)), ("rbracket", 30, (27, False)),
    ("semicolon", 41, (39, False)), ("quote", 39, (40, False)),
    ("grave", 50, (41, False)), ("backslash", 42, (43, False)),
    ("comma", 43, (51, False)), ("period", 47, (52, False)),
    ("slash", 44, (53, False)), ("intl_backslash", 10, (86, False)),
    # editing / whitespace
    ("escape", 53, (1, False)), ("backspace", 51, (14, False)),
    ("tab", 48, (15, False)), ("enter", 36, (28, False)),
    ("space", 49, (57, False)), ("capslock", 57, (58, False)),
    # modifiers
    ("lshift", 56, (42, False)), ("rshift", 60, (54, False)),
    ("lctrl", 59, (29, False)), ("rctrl", 62, (29, True)),
    ("lalt", 58, (56, False)), ("ralt", 61, (56, True)),
    ("lcmd", 55, (91, True)), ("rcmd", 54, (92, True)),
    ("menu", None, (93, True)),
    # function keys
    ("f1", 122, (59, False)), ("f2", 120, (60, False)), ("f3", 99, (61, False)),
    ("f4", 118, (62, False)), ("f5", 96, (63, False)), ("f6", 97, (64, False)),
    ("f7", 98, (65, False)), ("f8", 100, (66, False)), ("f9", 101, (67, False)),
    ("f10", 109, (68, False)), ("f11", 103, (87, False)), ("f12", 111, (88, False)),
    ("f13", 105, (100, False)), ("f14", 107, (101, False)), ("f15", 113, (102, False)),
    # navigation
    ("insert", 114, (82, True)), ("delete", 117, (83, True)),
    ("home", 115, (71, True)), ("end", 119, (79, True)),
    ("pageup", 116, (73, True)), ("pagedown", 121, (81, True)),
    ("left", 123, (75, True)), ("right", 124, (77, True)),
    ("up", 126, (72, True)), ("down", 125, (80, True)),
    ("printscreen", None, (55, True)), ("scrolllock", None, (70, False)),
    # keypad
    ("numlock", 71, None), ("kp_divide", 75, (53, True)),
    ("kp_multiply", 67, (55, False)), ("kp_minus", 78, (74, False)),
    ("kp_plus", 69, (78, False)), ("kp_enter", 76, (28, True)),
    ("kp_decimal", 65, (83, False)), ("kp_equal", 81, None),
    ("kp0", 82, (82, False)), ("kp1", 83, (79, False)), ("kp2", 84, (80, False)),
    ("kp3", 85, (81, False)), ("kp4", 86, (75, False)), ("kp5", 87, (76, False)),
    ("kp6", 88, (77, False)), ("kp7", 89, (71, False)), ("kp8", 91, (72, False)),
    ("kp9", 92, (73, False)),
]

NAME_TO_MAC = {n: m for n, m, _ in KEYS if m is not None}
MAC_TO_NAME = {m: n for n, m, _ in KEYS if m is not None}
NAME_TO_WIN = {n: w for n, _, w in KEYS if w is not None}
WIN_TO_NAME = {w: n for n, _, w in KEYS if w is not None}

# Keys Windows handles better by virtual-key code than by scancode (incl. media keys).
WIN_VK_KEYS = {
    "numlock": 0x90, "pause": 0x13,
    "mute": 0xAD, "vol_down": 0xAE, "vol_up": 0xAF,
    "next": 0xB0, "prev": 0xB1, "stop": 0xB2, "play": 0xB3,
}
WIN_VK_EXTENDED = {"numlock", "mute", "vol_down", "vol_up", "next", "prev", "stop", "play"}
WIN_VK_TO_NAME = {v: k for k, v in WIN_VK_KEYS.items()}

# Media keys on the Mac are "system defined" events with these NX_KEYTYPE codes.
MAC_MEDIA = {"vol_up": 0, "vol_down": 1, "mute": 7, "play": 16, "next": 17, "prev": 18}
MAC_MEDIA_TO_NAME = {v: k for k, v in MAC_MEDIA.items()}

MODIFIERS = {"lshift", "rshift", "lctrl", "rctrl", "lalt", "ralt", "lcmd", "rcmd"}

# Mac Cmd <-> Windows Ctrl, so Cmd+C on the Mac does Ctrl+C on Windows
# (and Ctrl+C on Windows does Cmd+C on the Mac).
CMD_CTRL_SWAP = {"lcmd": "lctrl", "rcmd": "rctrl", "lctrl": "lcmd", "rctrl": "rcmd"}

# Linux: evdev key codes (X11 keycode = evdev code + 8). For most keys this is
# the Windows scancode; extended keys and a few others differ.
_EVDEV_DIFFERENT = {
    "rctrl": 97, "ralt": 100, "lcmd": 125, "rcmd": 126, "menu": 127,
    "insert": 110, "delete": 111, "home": 102, "end": 107, "pageup": 104, "pagedown": 109,
    "left": 105, "right": 106, "up": 103, "down": 108, "printscreen": 99,
    "kp_divide": 98, "kp_enter": 96, "kp_equal": 117, "numlock": 69,
    "f13": 183, "f14": 184, "f15": 185, "pause": 119,
    "mute": 113, "vol_down": 114, "vol_up": 115, "next": 163, "play": 164, "prev": 165, "stop": 166,
}
NAME_TO_EVDEV = {n: w[0] for n, w in NAME_TO_WIN.items()}
NAME_TO_EVDEV.update(_EVDEV_DIFFERENT)
EVDEV_TO_NAME = {v: k for k, v in NAME_TO_EVDEV.items()}
