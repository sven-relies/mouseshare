"""mouseshare desktop app: settings window, menu bar / tray icon, background engine.

This is the entry point the installers ship. `mouseshare.py` stays usable
as a command-line tool.
"""

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time

APP_NAME = "mouseshare"
VERSION = "1.9.3"
HOMEPAGE = "https://github.com/sven-relies/mouseshare"
FROZEN = getattr(sys, "frozen", False)
# localhost-only: keeps the app single and lets a 2nd launch show the window.
# A copy that holds the first port but no longer answers (hung) is skipped.
INSTANCE_PORTS = (24851, 24852, 24853)
INSTANCE_HELLO = b"mouseshare\n"


def data_dir():
    override = os.environ.get("MOUSESHARE_DATA_DIR")  # tests: never touch the real settings
    if override:
        os.makedirs(override, exist_ok=True)
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def resource_dir():
    if FROZEN:
        return os.path.join(sys._MEIPASS, "assets")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


LOG_PATH = os.path.join(data_dir(), "mouseshare.log")


def setup_logging():
    # A windowed app has no console: send output (and crash traces) to a log file.
    if FROZEN or sys.stdout is None:
        try:
            if os.path.getsize(LOG_PATH) > 1024 * 1024:
                os.replace(LOG_PATH, LOG_PATH + ".old")
        except OSError:
            pass
        f = open(LOG_PATH, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = f
        print("\n=== mouseshare %s gestart %s ===" % (VERSION, time.strftime("%Y-%m-%d %H:%M:%S")))


setup_logging()

import tkinter as tk  # noqa: E402
from tkinter import messagebox, ttk  # noqa: E402

import elevate  # noqa: E402
import highlight  # noqa: E402
import i18n  # noqa: E402
import updater  # noqa: E402
from discovery import Finder, computer_name  # noqa: E402
from i18n import T  # noqa: E402
from mouseshare import Client, Server, load_platform, local_ip  # noqa: E402
import identity  # noqa: E402
from net import DEFAULT_PORT, PAIR_TIMEOUT, make_security  # noqa: E402
from trust import DEFAULT_PERMS  # noqa: E402
from tray import create_tray  # noqa: E402

CONFIG_PATH = os.path.join(data_dir(), "config.json")
RECV_DIR = os.path.join(data_dir(), "ontvangen")
AUTOSTART_FLAG = os.path.join(data_dir(), "autostart-request")
EDGE_KEYS = ("right", "left", "top", "bottom")
DEFAULTS = {"role": "server", "edge": "right", "host": "", "server_name": "", "swap": True,
            "invert_scroll": False, "hide_cursor": True, "key": "", "port": DEFAULT_PORT,
            "auto_update": True, "notifications": True, "lock_sync": True,
            "layout": {}, "language": "auto", "highlight": True, "drag_share": True,
            # sharing was on when mouseshare last ran: switch it on again by itself
            # (after a restart, an update or logging in). Off only after you press Stop.
            "active": True}
UPDATE_EVERY_MS = 6 * 3600 * 1000
LANGUAGES = (("auto", "Automatisch"), ("nl", "Nederlands"), ("en", "English"))

# colours used in the drawings (the rest follows the system theme)
ACCENT = "#3b6fd4"
OK = "#2f9e57"
WAIT = "#d99a1e"
OFF = "#9a9a9a"


def edge_name(edge):
    return T({"right": "rechts", "left": "links", "top": "boven", "bottom": "onder"}[edge])


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    if sys.platform != "win32":
        os.chmod(tmp, 0o600)  # holds the key derived from your password
    os.replace(tmp, CONFIG_PATH)


def open_path(path):
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------------------------------------------------------------- autostart

class Autostart:
    MAC_PLIST = os.path.expanduser("~/Library/LaunchAgents/local.mouseshare.plist")
    LINUX_DESKTOP = os.path.expanduser("~/.config/autostart/mouseshare.desktop")
    WIN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    @staticmethod
    def available():
        return FROZEN  # only the installed app has a stable path to start

    @classmethod
    def enabled(cls):
        if sys.platform == "win32":
            if elevate.task_exists(elevate.LOGON_TASK):
                return True
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.WIN_KEY) as k:
                    winreg.QueryValueEx(k, APP_NAME)
                return True
            except OSError:
                return False
        if sys.platform == "darwin":
            return os.path.exists(cls.MAC_PLIST)
        return os.path.exists(cls.LINUX_DESKTOP)

    @classmethod
    def set(cls, on):
        if sys.platform == "win32":
            import winreg
            # With admin mode, a logon task starts mouseshare elevated right away at
            # login (the Run key is started late by Windows, and then hands over).
            fast = False
            if elevate.is_admin():
                if on and elevate.task_exists():
                    fast = elevate.install_task(name=elevate.LOGON_TASK, arguments="--elevated --autostart",
                                                logon=True)[0]
                elif elevate.task_exists(elevate.LOGON_TASK):
                    elevate.remove_task(elevate.LOGON_TASK)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.WIN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on and not fast:
                    winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, '"%s" --autostart' % sys.executable)
                else:
                    try:
                        winreg.DeleteValue(k, APP_NAME)
                    except OSError:
                        pass
            return
        path, text = cls.MAC_PLIST, None
        if sys.platform == "darwin":
            # sys.executable = .../mouseshare.app/Contents/MacOS/mouseshare
            app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            text = MAC_PLIST_TEMPLATE % app
        else:
            path = cls.LINUX_DESKTOP
            text = LINUX_DESKTOP_TEMPLATE % sys.executable
        if on:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        elif os.path.exists(path):
            os.remove(path)


MAC_PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.mouseshare</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/open</string><string>-a</string><string>%s</string>
    <string>--args</string><string>--autostart</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
"""

LINUX_DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Name=mouseshare
Exec="%s" --autostart
X-GNOME-Autostart-enabled=true
"""


# ---------------------------------------------------------------- look

def apply_theme(root):
    """Native look on the Mac; the modern Sun Valley theme on Windows and Linux."""
    style = ttk.Style(root)
    if sys.platform == "darwin":
        return style
    try:
        import sv_ttk
        sv_ttk.set_theme("dark" if system_dark() else "light", root)
    except Exception as e:
        print("thema niet geladen: %r" % e)
        if "clam" in style.theme_names() and sys.platform != "win32":
            style.theme_use("clam")
    return style


def system_dark():
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    if sys.platform.startswith("linux"):
        try:
            out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                 capture_output=True, text=True, timeout=2).stdout
            return "dark" in out
        except (OSError, subprocess.SubprocessError):
            return False
    return False


# ---------------------------------------------------------------- window

class App:
    def __init__(self, root, autostart_launch, instance_sock=None, with_tray=True, first_run_prompt=True):
        self.root = root
        self.plat = load_platform()
        first_run = not os.path.exists(CONFIG_PATH)
        self.cfg = load_config()
        self.engine = None
        self.thread = None
        self.events = queue.Queue()
        self.connected = False
        self.peers = set()   # names of the computers connected right now
        self.told = set()    # names we sent a "connected" notification for
        self.finder = None
        self.choice_map = {}
        self.drag = None
        self.updating = False
        self._last_drawn = None
        self.ring = None  # created on first use

        root.title(APP_NAME)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::ReopenApplication", self.show)
            root.createcommand("::tk::mac::Quit", self.quit)
        else:
            try:
                if sys.platform == "win32":
                    root.iconbitmap(os.path.join(resource_dir(), "icon.ico"))
                else:
                    root.iconphoto(True, tk.PhotoImage(file=os.path.join(resource_dir(), "icon.png")))
            except tk.TclError:
                pass
        self.style = apply_theme(root)
        self.muted = "#8a8a8a"
        self.style.configure("Title.TLabel", font=("", 20, "bold"))
        self.style.configure("Muted.TLabel", foreground=self.muted)
        self.style.configure("Status.TLabel", font=("", 13, "bold"))
        self.style.configure("Section.TLabel", font=("", 12, "bold"))

        self.tray = None
        if with_tray:
            post = self.events.put
            self.tray = create_tray(resource_dir(),
                                    on_show=lambda: post(("show", None)),
                                    on_toggle=lambda: post(("toggle", None)),
                                    on_quit=lambda: post(("quit", None)),
                                    on_update=(lambda: post(("check_update", True)))
                                    if updater.available() else None)
        if instance_sock is not None:
            threading.Thread(target=self._instance_listener, args=(instance_sock,), daemon=True).start()

        # Our own key and the computers we trust (protocol 2). The old shared
        # password (version 1.x) is no longer used: forget it.
        self.sec = make_security(data_dir(), on_pair_request=self._pair_request,
                                 on_pair_code=lambda code, srv, fp: self.events.put(("pair_code", (code, srv, fp))),
                                 on_pair_done=lambda ok: self.events.put(("pair_done", ok)))
        self.sec.trust.listeners.append(lambda fp: self.events.put(("trust", fp)))
        self.pair_win = None
        if self.cfg.get("key"):
            self.cfg["key"] = ""
            save_config(self.cfg)
            self.sec.trust.event("Oud wachtwoord verwijderd: koppel de computers opnieuw met een code")

        self._build()
        self._on_role()
        self._set_state(T("Gestopt"), "off")
        root.after(100, self._poll)
        root.after(500, self._refresh_found)
        if updater.available():
            root.after(15000, self._auto_check)

        if with_tray:  # the real app, not a test run
            self._autostart_defaults(first_run)
        # autostart_launch: "login" (started at login), "resume" (restarted after an
        # update) or False (started by you). Sharing starts right away if it was on.
        # No password any more: only the very first start waits for the welcome question.
        if not first_run and (autostart_launch == "login" or self.cfg.get("active", True)):
            self.start()
            if autostart_launch:
                root.after(300, self.hide)
        elif first_run and first_run_prompt:
            root.after(300, self._first_run)

    # ------------------------------------------------------------ layout
    def _build(self):
        c = self.cfg
        outer = ttk.Frame(self.root, padding=(20, 16, 20, 14))
        outer.grid(sticky="nsew")
        outer.columnconfigure(0, weight=1)

        # header: icon, name, status, start button
        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        try:
            img = tk.PhotoImage(file=os.path.join(resource_dir(), "icon.png"))
            factor = max(1, img.width() // 48)
            self.logo = img.subsample(factor, factor)
            ttk.Label(head, image=self.logo).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        except tk.TclError:
            pass
        ttk.Label(head, text=APP_NAME, style="Title.TLabel").grid(row=0, column=1, sticky="sw")
        ttk.Label(head, text=T("Eén muis en toetsenbord voor al je computers"),
                  style="Muted.TLabel").grid(row=1, column=1, sticky="nw")
        side = ttk.Frame(head)
        side.grid(row=0, column=2, rowspan=2, sticky="e")
        state = ttk.Frame(side)
        state.grid(row=0, column=0, padx=(0, 14))
        self.dot = tk.Canvas(state, width=12, height=12, highlightthickness=0,
                             bg=self._bg())
        self.dot.grid(row=0, column=0, padx=(0, 6))
        self.state_text = tk.StringVar()
        ttk.Label(state, textvariable=self.state_text, style="Status.TLabel").grid(row=0, column=1)
        self.start_btn = ttk.Button(side, text=T("Start"), command=self.toggle, width=10)
        if sys.platform != "darwin":
            self.start_btn.configure(style="Accent.TButton")
        self.start_btn.grid(row=0, column=1)

        self.book = ttk.Notebook(outer)
        self.book.grid(row=1, column=0, sticky="nsew", pady=(14, 8))
        self.inputs = []
        self._build_overview()
        self._build_settings(c)
        self._build_devices()
        self._build_log()
        self._build_about(c)

        self.status = tk.StringVar(value=T("Gestopt."))
        ttk.Label(outer, textvariable=self.status, style="Muted.TLabel",
                  wraplength=560).grid(row=2, column=0, sticky="w")

    def _bg(self, in_tab=False):
        if sys.platform == "darwin":  # Aqua: tab panes are one shade lighter than the window
            return "systemWindowBackgroundColor1" if in_tab else "systemWindowBackgroundColor"
        try:
            return self.style.lookup("TFrame", "background") or self.root.cget("bg")
        except tk.TclError:
            return self.root.cget("bg")

    def _page(self, title):
        page = ttk.Frame(self.book, padding=16)
        page.columnconfigure(1, weight=1)
        self.book.add(page, text=" %s " % title)
        return page

    def _build_overview(self):
        p = self.ov = self._page(T("Overzicht"))
        # server: screen layout
        self.layout_box = lay = ttk.Frame(p)
        lay.grid(row=0, column=0, columnspan=2, sticky="ew")
        lay.columnconfigure(0, weight=1)
        ttk.Label(lay, text=T("Schermindeling"), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.canvas = tk.Canvas(lay, width=LAYOUT_W, height=LAYOUT_H, highlightthickness=0, bg=self._bg(True))
        self.canvas.grid(row=1, column=0, pady=(8, 6))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        ttk.Label(lay, style="Muted.TLabel", wraplength=LAYOUT_W, justify="center", text=T(
            "Sleep een computer naar de kant waar hij echt staat. Er kunnen tot vier computers "
            "tegelijk verbonden zijn; ze vinden deze computer vanzelf.")).grid(row=2, column=0)
        # client: who controls us
        self.client_card = card = ttk.Frame(p)
        card.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(card, text=T("Bestuurd vanaf"), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.controller = tk.StringVar(value="—")
        ttk.Label(card, textvariable=self.controller, font=("", 16)).grid(row=1, column=0, sticky="w", pady=(6, 2))
        self.found_label = ttk.Label(card, style="Muted.TLabel", wraplength=LAYOUT_W,
                                     text=T("Zoekt op het netwerk..."))
        self.found_label.grid(row=2, column=0, sticky="w")
        ttk.Label(card, style="Muted.TLabel", wraplength=LAYOUT_W, justify="left", text=T(
            "Kies in Instellingen welke computer de muis heeft als er meer dan één is.")).grid(
            row=3, column=0, sticky="w", pady=(16, 0))

        paste = "Cmd+V" if sys.platform == "darwin" else "Ctrl+V"
        tips = ttk.Frame(p)
        tips.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        ttk.Separator(tips).grid(row=0, column=0, sticky="ew", pady=(0, 10))
        tips.columnconfigure(0, weight=1)
        ttk.Label(tips, style="Muted.TLabel", justify="left", text=T(
            "Kopiëren en plakken werkt tussen alle computers: tekst, afbeeldingen en bestanden (%s).\n"
            "Ctrl+Alt+Shift+L springt langs alle schermen en terug.") % paste).grid(row=1, column=0, sticky="w")

    def _build_settings(self, c):
        p = self._page(T("Instellingen"))
        row = 0

        def section(text, top=14):
            nonlocal row
            ttk.Label(p, text=text, style="Section.TLabel").grid(row=row, column=0, columnspan=2,
                                                                 sticky="w", pady=(top, 4))
            row += 1

        section(T("Deze computer"), top=0)
        self.role = tk.StringVar(value=c["role"])
        for value, text in (("server", T("heeft de muis en het toetsenbord")),
                            ("client", T("wordt bestuurd vanaf een andere computer"))):
            rb = ttk.Radiobutton(p, text=text, variable=self.role, value=value, command=self._on_role)
            rb.grid(row=row, column=0, columnspan=2, sticky="w")
            self.inputs.append(rb)
            row += 1

        # server options
        self.server_box = s = ttk.Frame(p)
        s.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        s.columnconfigure(1, weight=1)
        ttk.Label(s, text=T("Een nieuwe computer komt:")).grid(row=0, column=0, sticky="w")
        self.edge = tk.StringVar(value=edge_name(c["edge"]))
        cb = ttk.Combobox(s, textvariable=self.edge, values=[edge_name(e) for e in EDGE_KEYS],
                          state="readonly", width=10)
        cb.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.inputs.append(cb)
        ttk.Label(s, text=T("Naam en IP-adres:")).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ip = ttk.Entry(s, width=32)
        ip.insert(0, "%s  (%s)" % (computer_name(), local_ip()))
        ip.configure(state="readonly")
        ip.grid(row=1, column=1, sticky="w", padx=(10, 0), pady=(6, 0))

        # client options
        self.client_box = cl = ttk.Frame(p)
        cl.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        cl.columnconfigure(1, weight=1)
        ttk.Label(cl, text=T("Computer met de muis:")).grid(row=0, column=0, sticky="w")
        self.target = tk.StringVar(value=c["host"] or (c["server_name"] or T("Automatisch zoeken")))
        self.target_box = ttk.Combobox(cl, textvariable=self.target, width=30, values=[T("Automatisch zoeken")])
        self.target_box.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.inputs.append(self.target_box)
        row += 1

        section(T("Muis en toetsenbord"))
        self.swap = tk.BooleanVar(value=c["swap"])
        self.invert = tk.BooleanVar(value=c["invert_scroll"])
        self.hide_cursor = tk.BooleanVar(value=c["hide_cursor"])
        for var, text in ((self.swap, T("Cmd en Ctrl omwisselen tussen Mac en Windows/Linux")),
                          (self.invert, T("Scrollrichting omdraaien op de andere computers")),
                          (self.hide_cursor, T("Muis op deze computer verbergen als je op een andere werkt"))):
            w = ttk.Checkbutton(p, text=text, variable=var)
            w.grid(row=row, column=0, columnspan=2, sticky="w")
            self.inputs.append(w)
            row += 1
        self.highlight = tk.BooleanVar(value=c["highlight"])
        ttk.Checkbutton(p, text=T("Muis laten oplichten als hij op een ander scherm aankomt"),
                        variable=self.highlight, command=self._on_highlight).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1

        section(T("Algemeen"))
        self.lock_sync = tk.BooleanVar(value=c["lock_sync"])
        w = ttk.Checkbutton(p, text=T("Samen vergrendelen en wakker worden"), variable=self.lock_sync)
        w.grid(row=row, column=0, columnspan=2, sticky="w")
        self.inputs.append(w)
        row += 1
        self.drag_share = tk.BooleanVar(value=c["drag_share"])
        w = ttk.Checkbutton(p, text=T("Bestanden en vensters naar een andere computer slepen (vanaf Windows)"),
                            variable=self.drag_share)
        w.grid(row=row, column=0, columnspan=2, sticky="w")
        self.inputs.append(w)
        row += 1
        self.notifications = tk.BooleanVar(value=c["notifications"])
        ttk.Checkbutton(p, text=T("Meldingen tonen (verbonden, verbinding kwijt, updates)"),
                        variable=self.notifications, command=self._on_general).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1
        self.autostart = tk.BooleanVar(value=Autostart.available() and Autostart.enabled())
        w = ttk.Checkbutton(p, text=T("Automatisch starten bij inloggen"), variable=self.autostart,
                            command=self._on_autostart)
        w.grid(row=row, column=0, columnspan=2, sticky="w")
        if not Autostart.available():
            w.state(["disabled"])
        row += 1
        if elevate.available():
            self.admin_mode = tk.BooleanVar(value=elevate.task_exists())
            w = ttk.Checkbutton(p, text=T("Ook vensters met beheerrechten bedienen (Taakbeheer, installaties)"),
                                variable=self.admin_mode, command=self._on_admin_mode)
            w.grid(row=row, column=0, columnspan=2, sticky="w")
            if not FROZEN:
                w.state(["disabled"])
            row += 1
            self.admin_hint = ttk.Label(p, style="Muted.TLabel")
            self.admin_hint.grid(row=row, column=0, columnspan=2, sticky="w", padx=(26, 0))
            self._update_admin_hint()
            row += 1

        lang = ttk.Frame(p)
        lang.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Label(lang, text=T("Taal:")).grid(row=0, column=0)
        names = [T(n) if k == "auto" else n for k, n in LANGUAGES]
        self.language = tk.StringVar(value=names[[k for k, _ in LANGUAGES].index(c.get("language", "auto"))])
        lb = ttk.Combobox(lang, textvariable=self.language, values=names, state="readonly", width=14)
        lb.grid(row=0, column=1, padx=(10, 0))
        lb.bind("<<ComboboxSelected>>", lambda e: self._on_language(names))

    def _build_log(self):
        p = self._page(T("Logboek"))
        p.rowconfigure(0, weight=1)
        box = ttk.Frame(p)
        box.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self.log_box = tk.Text(box, height=14, width=70, state="disabled", relief="flat", wrap="word",
                               font=("Menlo" if sys.platform == "darwin" else "Consolas", 10),
                               borderwidth=0, padx=6, pady=4)
        sb = ttk.Scrollbar(box, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        self.log_box.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        btns = ttk.Frame(p)
        btns.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(btns, text=T("Logbestand openen"), command=lambda: open_path(LOG_PATH)).grid(row=0, column=0)
        ttk.Button(btns, text=T("Ontvangen bestanden"),
                   command=lambda: (os.makedirs(RECV_DIR, exist_ok=True), open_path(RECV_DIR))).grid(
            row=0, column=1, padx=(8, 0))

    def _build_about(self, c):
        p = self._page(T("Over"))
        ttk.Label(p, text="%s %s" % (APP_NAME, VERSION), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(p, style="Muted.TLabel", wraplength=520, justify="left", text=T(
            "Deel één muis en toetsenbord tussen Mac, Windows en Linux. Gratis en open source; "
            "alles gaat versleuteld en alleen over je eigen netwerk.")).grid(row=1, column=0, sticky="w", pady=(4, 0))
        link = ttk.Label(p, text=HOMEPAGE, foreground=ACCENT, cursor="hand2")
        link.grid(row=2, column=0, sticky="w", pady=(8, 0))
        link.bind("<Button-1>", lambda e: open_path(HOMEPAGE))

        ttk.Label(p, text=T("Updates"), style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(18, 4))
        upd = ttk.Frame(p)
        upd.grid(row=4, column=0, sticky="ew")
        self.auto_update = tk.BooleanVar(value=c["auto_update"])
        au = ttk.Checkbutton(upd, text=T("Automatisch op updates controleren"), variable=self.auto_update,
                             command=self._on_auto_update)
        au.grid(row=0, column=0, sticky="w")
        self.update_btn = ttk.Button(upd, text=T("Nu controleren"), command=lambda: self.check_update(True))
        self.update_btn.grid(row=0, column=1, padx=(16, 0))
        if not updater.available():
            au.state(["disabled"])
            self.update_btn.state(["disabled"])
        ttk.Label(p, style="Muted.TLabel", text=T("Licentie: MIT. Gebruik op eigen risico.")).grid(
            row=5, column=0, sticky="w", pady=(18, 0))

    # ------------------------------------------------------------ settings
    def _on_role(self):
        server = self.role.get() == "server"
        for box, show in ((self.server_box, server), (self.layout_box, server),
                          (self.client_box, not server), (self.client_card, not server)):
            box.grid() if show else box.grid_remove()
        if not server and self.finder is None:
            try:
                self.finder = Finder()
            except OSError as e:
                self.found_label.configure(text=T("Automatisch zoeken werkt niet: %s") % e)

    def _refresh_found(self):
        if self.finder:
            servers = self.finder.found()
            self.choice_map = {"%s  (%s)" % (s["name"], s["ip"]): s["name"] for s in servers}
            self.target_box.configure(values=[T("Automatisch zoeken")] + list(self.choice_map))
            if not self.connected:
                if servers:
                    self.found_label.configure(text=T("Gevonden: %s") % ", ".join(s["name"] for s in servers))
                else:
                    self.found_label.configure(text=T(
                        "Nog niets gevonden. Staat mouseshare aan op de computer met de muis?"))
        self.root.after(2000, self._refresh_found)

    def _on_auto_update(self):
        self.cfg["auto_update"] = self.auto_update.get()
        save_config(self.cfg)

    def _on_highlight(self):
        self.cfg["highlight"] = self.highlight.get()
        save_config(self.cfg)
        if self.cfg["highlight"]:
            self.show_ring()  # a preview

    def show_ring(self):
        if self.ring is None:
            self.ring = highlight.create(self.root) or False
        if self.ring:
            self.ring.show()

    def _on_general(self):
        self.cfg["notifications"] = self.notifications.get()
        save_config(self.cfg)

    def _on_language(self, names):
        lang = LANGUAGES[names.index(self.language.get())][0]
        if lang == self.cfg.get("language", "auto"):
            return
        self.cfg["language"] = lang
        save_config(self.cfg)
        if messagebox.askyesno(APP_NAME, T("De nieuwe taal is te zien na een herstart van mouseshare.\n\n"
                                           "Nu opnieuw starten?")):
            self.restart()

    def _autostart_defaults(self, first_run):
        """Start at login is on by default (once; switching it off later is respected).
        Windows with admin mode: move it to the logon task, which starts sooner."""
        if not Autostart.available():
            return
        try:
            if not self.cfg.get("autostart_default_done"):
                self.cfg["autostart_default_done"] = True
                save_config(self.cfg)
                if not Autostart.enabled():
                    Autostart.set(True)
                    self.autostart.set(True)
            elif (sys.platform == "win32" and elevate.is_admin() and elevate.task_exists()
                  and Autostart.enabled() and not elevate.task_exists(elevate.LOGON_TASK)):
                Autostart.set(True)
        except OSError as e:
            print("automatisch starten instellen mislukt: %r" % e)

    def _on_autostart(self):
        try:
            Autostart.set(self.autostart.get())
        except OSError as e:
            messagebox.showerror(APP_NAME, T("Automatisch starten instellen lukte niet:\n%s") % e)

    def _update_admin_hint(self):
        if elevate.is_admin():
            text = T("mouseshare draait nu met beheerrechten.")
        elif self.admin_mode.get():
            text = T("Werkt na een herstart van mouseshare.")
        else:
            text = T("Windows vraagt één keer om toestemming.")
        self.admin_hint.configure(text=text)

    def _on_admin_mode(self):
        on = self.admin_mode.get()
        args = ["--install-task"] if on else ["--remove-task"]
        if elevate.is_admin():
            ok = elevate.install_task()[0] if on else elevate.remove_task()
        else:
            code = elevate.run_as_admin(args)
            ok = code == 0
            if code is None:  # said no to UAC
                self.admin_mode.set(not on)
                return
        if not ok:
            self.admin_mode.set(elevate.task_exists())
            messagebox.showerror(APP_NAME, T("Dat lukte niet. Details staan in het logbestand."))
            return
        self._update_admin_hint()
        if on and not elevate.is_admin() and messagebox.askyesno(
                APP_NAME, T("Klaar. mouseshare moet daarvoor opnieuw starten.\n\nNu opnieuw starten?")):
            self.restart()

    def notify(self, text):
        if self.tray and self.cfg.get("notifications", True):
            try:
                self.tray.notify(APP_NAME, text)
            except Exception as e:  # a notification is never worth a crash
                print("melding mislukt: %r" % e)

    def _first_run(self):
        """First start: ask the one question that decides the whole setup."""
        self.show()
        has_mouse = messagebox.askyesno(
            APP_NAME,
            T("Welkom bij mouseshare!\n\n"
              "Zitten de muis en het toetsenbord die je wilt delen aan DEZE computer?\n\n"
              "Ja = deze computer deelt zijn muis en toetsenbord.\n"
              "Nee = deze computer wordt bestuurd vanaf een andere."))
        self.role.set("server" if has_mouse else "client")
        self._on_role()
        self.cfg["role"] = self.role.get()
        save_config(self.cfg)
        messagebox.showinfo(
            APP_NAME,
            T("Druk op Start.\n\nDe computers vinden elkaar vanzelf op het netwerk. De eerste keer "
              "toont de andere computer een koppelcode van 6 cijfers: typ die in op de computer "
              "met de muis. Alleen gekoppelde computers krijgen toegang."))

    def _ask_permissions(self, missing):
        """Mac: explain exactly which switch is missing and offer a restart afterwards."""
        self.show()
        steps = "\n".join("  • %s" % T(m) for m in missing)
        messagebox.showinfo(
            APP_NAME,
            T("macOS moet mouseshare eerst toestemming geven voor:\n%s\n\n"
              "Er opent nu Systeeminstellingen > Privacy en beveiliging. Zet daar het schakelaartje "
              "bij mouseshare aan (staat mouseshare er niet tussen? Klik dan op + en kies mouseshare "
              "in de map Programma's).\n\n"
              "Staat het al aan maar werkt het toch niet? Zet het uit en weer aan.") % steps)
        self.plat.open_permission_settings(missing[0])
        if FROZEN and sys.platform == "darwin" and messagebox.askyesno(
                APP_NAME, T("Heb je het aangezet? macOS laat het pas werken na een herstart van "
                            "mouseshare.\n\nNu opnieuw starten?")):
            self.restart()

    def restart(self):
        if sys.platform == "darwin":
            app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            if app.endswith(".app"):
                subprocess.Popen(["/bin/sh", "-c", 'sleep 2; open "$0"', app], start_new_session=True)
        elif sys.platform == "win32":
            if elevate.task_exists():
                cmd = "timeout /t 2 >nul & schtasks /Run /TN %s" % elevate.TASK
            else:
                cmd = "timeout /t 2 >nul & start \"\" \"%s\"" % sys.executable
            subprocess.Popen(["cmd", "/c", cmd], creationflags=0x08000000)  # CREATE_NO_WINDOW
        elif FROZEN:
            subprocess.Popen(["/bin/sh", "-c", 'sleep 2; exec "$0"', sys.executable], start_new_session=True)
        self.quit()

    # ------------------------------------------------------------ updates
    def _auto_check(self):
        if self.cfg.get("auto_update", True):
            self.check_update(False)
        self.root.after(UPDATE_EVERY_MS, self._auto_check)

    def check_update(self, manual):
        if self.updating:
            return
        self.updating = True
        if manual:
            self.update_btn.state(["disabled"])
            self.status.set(T("Zoekt naar updates..."))

        def run():
            try:
                self.events.put(("update_result", (manual, updater.check(VERSION), None)))
            except updater.UpdateError as e:
                self.events.put(("update_result", (manual, None, str(e))))
        threading.Thread(target=run, daemon=True).start()

    def _on_update_result(self, manual, release, error):
        self.updating = False
        if updater.available():
            self.update_btn.state(["!disabled"])
        if error:
            print("update-controle: " + error)
            if manual:
                self.status.set(T("Controleren op updates mislukt."))
                messagebox.showwarning(APP_NAME, T("Controleren op updates mislukt: %s.") % error)
            return
        if not release:
            if manual:
                self.status.set(T("Je hebt de nieuwste versie (%s).") % VERSION)
                messagebox.showinfo(APP_NAME, T("Je hebt de nieuwste versie (%s).") % VERSION)
            return
        if not manual and self.cfg.get("skip_version") == release["version"]:
            return
        if not manual:
            self.notify(T("Nieuwe versie %s beschikbaar.") % release["version"])
        self.show()
        notes = release["notes"].strip()
        if len(notes) > 900:
            notes = notes[:900] + "…"
        answer = messagebox.askyesnocancel(
            APP_NAME,
            T("Er is een nieuwe versie: %s (je hebt %s).\n\n%s\n\nNu bijwerken? mouseshare start daarna "
              "vanzelf opnieuw.\n\n(Nee = deze versie overslaan, Annuleren = later)")
            % (release["version"], VERSION, notes))
        if answer is None:
            return
        if answer is False:
            self.cfg["skip_version"] = release["version"]
            save_config(self.cfg)
            return
        self._download_update(release)

    def _download_update(self, release):
        self.updating = True
        self.update_btn.state(["disabled"])
        self.status.set(T("Update downloaden..."))

        def progress(done, total):
            self.events.put(("update_progress", int(done * 100 / total)))

        def run():
            try:
                self.events.put(("update_ready", updater.download(release, progress)))
            except updater.UpdateError as e:
                self.events.put(("update_failed", str(e)))
        threading.Thread(target=run, daemon=True).start()

    def _install_update(self, path):
        self.status.set(T("Update installeren..."))
        self.root.update()
        self.stop(wait=True)  # gives the mouse and keyboard back first
        try:
            updater.install(path)
        except updater.UpdateError as e:
            self.updating = False
            self.update_btn.state(["!disabled"])
            messagebox.showerror(APP_NAME, T("Bijwerken mislukt: %s.") % e)
            return False
        self.quit()
        return True

    # ------------------------------------------------------------ devices and pairing
    def _build_devices(self):
        p = self._page(T("Apparaten"))
        p.rowconfigure(2, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text=T("Alleen gekoppelde computers krijgen toegang. Verbindingen zijn versleuteld "
                              "met TLS 1.3."), style="Muted.TLabel", wraplength=420).grid(row=0, column=0, sticky="w")
        ttk.Button(top, text=T("Alles verbreken"), command=self._disconnect_all).grid(row=0, column=1, padx=(8, 0))
        ttk.Label(top, text=T("Vingerafdruk van deze computer: %s") % identity.short_fp(self.sec.identity.fp),
                  style="Muted.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 8))

        cols = ("role", "os", "seen", "perms")
        self.dev_tree = ttk.Treeview(p, columns=cols, height=5, selectmode="browse")
        self.dev_tree.heading("#0", text=T("Computer"))
        for col, title, w in (("role", T("Soort"), 110), ("os", T("Systeem"), 70),
                              ("seen", T("Laatst gezien"), 110), ("perms", T("Rechten"), 170)):
            self.dev_tree.heading(col, text=title)
            self.dev_tree.column(col, width=w, stretch=col == "perms")
        self.dev_tree.column("#0", width=140)
        self.dev_tree.grid(row=2, column=0, columnspan=2, sticky="nsew")
        self.dev_tree.bind("<<TreeviewSelect>>", lambda e: self._on_device_select())

        perms = ttk.Frame(p)
        perms.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.perm_vars = {}
        for i, (perm, text) in enumerate((("input", T("mag deze computer besturen")),
                                          ("clipboard", T("klembord")), ("files", T("bestanden")),
                                          ("session", T("samen vergrendelen")))):
            v = tk.BooleanVar()
            cb = ttk.Checkbutton(perms, text=text, variable=v, command=lambda k=perm: self._set_perm(k))
            cb.grid(row=0, column=i, sticky="w", padx=(0, 12))
            self.perm_vars[perm] = (v, cb)
        btns = ttk.Frame(p)
        btns.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.dev_remove = ttk.Button(btns, text=T("Verwijderen"), command=lambda: self._remove_device(False))
        self.dev_remove.grid(row=0, column=0)
        self.dev_block = ttk.Button(btns, text=T("Blokkeren"), command=lambda: self._remove_device(True))
        self.dev_block.grid(row=0, column=1, padx=(8, 0))
        self.dev_unblock = ttk.Button(btns, text=T("Deblokkeren"), command=self._unblock_device)
        self.dev_unblock.grid(row=0, column=2, padx=(8, 0))
        self.pair_btn = ttk.Button(btns, text=T("Met een nieuwe server koppelen"), command=self._pair_again)
        self.pair_btn.grid(row=0, column=3, padx=(8, 0))

        ttk.Label(p, text=T("Beveiligingsmeldingen"), style="Section.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(12, 4))
        self.sec_events = tk.Listbox(p, height=4, relief="flat", borderwidth=0, activestyle="none")
        self.sec_events.grid(row=6, column=0, columnspan=2, sticky="ew")
        self._refresh_devices()

    def _refresh_devices(self):
        tree = self.dev_tree
        sel = tree.selection()
        tree.delete(*tree.get_children())
        perm_names = {"input": T("besturen"), "clipboard": T("klembord"), "files": T("bestanden"),
                      "session": T("vergrendelen")}
        active = set()
        engine = self.engine
        if engine is not None:
            active = {getattr(peer, "fp", None) for peer in getattr(engine, "peers", {}).values()}
            active.add(getattr(engine, "fp", None))
        for fp, d in sorted(self.sec.trust.all().items(), key=lambda kv: kv[1].get("name", "")):
            role = T("server (bestuurt mij)") if d.get("role") == "server" else T("client")
            seen = T("nu verbonden") if fp in active else time.strftime(
                "%d-%m %H:%M", time.localtime(d.get("last_seen") or 0))
            granted = ", ".join(perm_names[k] for k in perm_names if d["perms"].get(k)
                                and (k != "input" or d.get("role") == "server")) or T("niets")
            tree.insert("", "end", iid=fp, text=d.get("name", "?"),
                        values=(role, d.get("os", ""), seen, granted))
        for fp, b in self.sec.trust.blocked.items():
            tree.insert("", "end", iid=fp, text=b.get("name", fp[:8]), values=(T("geblokkeerd"), "", "", ""))
        if sel and tree.exists(sel[0]):
            tree.selection_set(sel[0])
        self._on_device_select()
        self.sec_events.delete(0, "end")
        for when, template, args in list(self.sec.trust.events)[-20:][::-1]:
            self.sec_events.insert("end", "%s  %s" % (time.strftime("%H:%M", time.localtime(when)),
                                                      T(template) % args))

    def _selected_fp(self):
        sel = self.dev_tree.selection()
        return sel[0] if sel else None

    def _on_device_select(self):
        fp = self._selected_fp()
        dev = self.sec.trust.get(fp) if fp else None
        for perm, (v, cb) in self.perm_vars.items():
            v.set(bool(dev and dev["perms"].get(perm)))
            usable = dev is not None and (perm != "input" or dev.get("role") == "server")
            cb.state(["!disabled"] if usable else ["disabled"])
        self.dev_remove.state(["!disabled"] if dev else ["disabled"])
        self.dev_block.state(["!disabled"] if dev else ["disabled"])
        self.dev_unblock.state(["!disabled"] if fp and self.sec.trust.is_blocked(fp) else ["disabled"])
        self.pair_btn.grid() if self.role.get() == "client" else self.pair_btn.grid_remove()

    def _set_perm(self, perm):
        fp = self._selected_fp()
        if fp:
            self.sec.trust.set_perm(fp, perm, self.perm_vars[perm][0].get())

    def _remove_device(self, block):
        fp = self._selected_fp()
        dev = self.sec.trust.get(fp) if fp else None
        if not dev:
            return
        question = (T("%s blokkeren? Deze computer kan dan niet meer verbinden of koppelen.") if block
                    else T("%s verwijderen? Om weer te verbinden moet je opnieuw koppelen."))
        if messagebox.askyesno(APP_NAME, question % dev["name"]):
            self.sec.trust.remove(fp, block=block)

    def _unblock_device(self):
        fp = self._selected_fp()
        if fp:
            self.sec.trust.unblock(fp)

    def _disconnect_all(self):
        engine = self.engine
        if engine is not None:
            engine.disconnect_all()
            self.sec.trust.event("Alle verbindingen verbroken")
        self.stop()

    def _pair_again(self):
        if messagebox.askyesno(APP_NAME, T("Met een nieuwe server koppelen? Bij de volgende verbinding "
                                          "verschijnt een code die je op die server intypt.")):
            engine = self.engine
            if engine is not None and hasattr(engine, "pair_requested"):
                engine.pair_requested = True
                engine.disconnect_all()
            else:
                messagebox.showinfo(APP_NAME, T("Druk eerst op Start."))

    def _pair_request(self, req):
        """Engine thread: a new computer wants to pair. Blocks until you answer."""
        done = threading.Event()
        answer = []
        self.events.put(("pair_request", (req, done, answer)))
        if not done.wait(PAIR_TIMEOUT):
            self.events.put(("pair_done", False))
            return None
        return answer[0] if answer else None

    def _close_pair_win(self):
        if self.pair_win is not None:
            try:
                self.pair_win.destroy()
            except tk.TclError:
                pass
            self.pair_win = None

    def _show_pair_request(self, req, done, answer):
        self._close_pair_win()
        self.show()
        w = self.pair_win = tk.Toplevel(self.root)
        w.title(T("Koppelverzoek"))
        w.transient(self.root)
        w.resizable(False, False)
        f = ttk.Frame(w, padding=18)
        f.grid(sticky="nsew")
        ttk.Label(f, text=T("Een computer wil koppelen"), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(f, text=T("Naam: %s\nSysteem: %s\nAdres: %s\nVingerafdruk: %s") % (
            req.name, req.os or "?", req.ip, req.short_fp), justify="left").grid(row=1, column=0, sticky="w",
                                                                                 pady=(6, 10))
        ttk.Label(f, text=T("Typ de code van 6 cijfers die op die computer staat:")).grid(row=2, column=0, sticky="w")
        code = tk.StringVar()
        e = ttk.Entry(f, textvariable=code, width=10, font=("TkDefaultFont", 16))
        e.grid(row=3, column=0, sticky="w", pady=(4, 10))
        ttk.Label(f, text=T("Deze computer mag:")).grid(row=4, column=0, sticky="w")
        pv = {}
        for i, (perm, text) in enumerate((("clipboard", T("klembord delen")), ("files", T("bestanden sturen")),
                                          ("session", T("samen vergrendelen")))):
            pv[perm] = tk.BooleanVar(value=DEFAULT_PERMS[perm])
            ttk.Checkbutton(f, text=text, variable=pv[perm]).grid(row=5 + i, column=0, sticky="w")
        ttk.Label(f, text=T("Muis en toetsenbord gaan altijd mee. Ken je deze computer niet? Weiger dan."),
                  style="Muted.TLabel", wraplength=320).grid(row=8, column=0, sticky="w", pady=(8, 0))
        b = ttk.Frame(f)
        b.grid(row=9, column=0, sticky="e", pady=(12, 0))

        def finish(ok):
            digits = "".join(ch for ch in code.get() if ch.isdigit())
            if ok and len(digits) != 6:
                messagebox.showwarning(APP_NAME, T("Typ de 6 cijfers van de code."), parent=w)
                return
            if ok:
                perms = {k: v.get() for k, v in pv.items()}
                perms["input"] = True
                answer.append((digits, perms))
            done.set()
            self._close_pair_win()

        ttk.Button(b, text=T("Weigeren"), command=lambda: finish(False)).grid(row=0, column=0)
        ttk.Button(b, text=T("Koppelen"), command=lambda: finish(True)).grid(row=0, column=1, padx=(8, 0))
        w.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        w.bind("<Return>", lambda ev: finish(True))
        e.focus_set()

    def _show_pair_code(self, code, server, fp):
        self._close_pair_win()
        self.show()
        w = self.pair_win = tk.Toplevel(self.root)
        w.title(T("Koppelcode"))
        w.transient(self.root)
        w.resizable(False, False)
        f = ttk.Frame(w, padding=22)
        f.grid(sticky="nsew")
        ttk.Label(f, text=T("Typ deze code in op %s:") % server).grid(row=0, column=0)
        ttk.Label(f, text="%s %s" % (code[:3], code[3:]), font=("TkDefaultFont", 36, "bold")).grid(
            row=1, column=0, pady=10)
        ttk.Label(f, text=T("Vingerafdruk van die computer: %s") % fp, style="Muted.TLabel").grid(row=2, column=0)
        ttk.Label(f, text=T("Deel deze code met niemand anders."), style="Muted.TLabel").grid(row=3, column=0)

    # ------------------------------------------------------------ events from other threads
    def log(self, text):
        self.events.put(("log", text))

    def _poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self._show_log(data)
                elif kind == "stopped":
                    self.engine = self.thread = None
                    self._set_running(False)
                    if data:
                        self.status.set(data)
                        self.show()
                        messagebox.showerror(APP_NAME, data)
                    else:
                        self.status.set(T("Gestopt."))
                    self._update_tray(data or T("Gestopt"))
                elif kind == "connected":
                    name, ip = data
                    if self.cfg["role"] == "client" and not self.cfg["host"] and name != self.cfg["server_name"]:
                        self.cfg["server_name"] = name  # remember it, so a new IP address is no problem
                        save_config(self.cfg)
                elif kind == "pair_request":
                    self._show_pair_request(*data)
                elif kind == "pair_code":
                    self._show_pair_code(*data)
                elif kind == "pair_done":
                    self._close_pair_win()
                    if data:
                        self.status.set(T("Gekoppeld."))
                elif kind == "trust":
                    self._refresh_devices()
                elif kind == "arrive":
                    if self.cfg.get("highlight", True):
                        self.show_ring()
                elif kind == "layout":
                    self.cfg["layout"] = data
                    save_config(self.cfg)
                    self._draw_layout()
                elif kind == "check_update":
                    self.check_update(data)
                elif kind == "update_result":
                    self._on_update_result(*data)
                elif kind == "update_progress":
                    self.status.set(T("Update downloaden... %d%%") % data)
                elif kind == "update_ready":
                    if self._install_update(data):
                        return  # the app is quitting
                elif kind == "update_failed":
                    self.updating = False
                    self.update_btn.state(["!disabled"])
                    self.status.set(T("Update mislukt."))
                    messagebox.showerror(APP_NAME, T("Update downloaden mislukt: %s.") % data)
                elif kind == "window":
                    self._on_window(data)
                elif kind == "show":
                    self.show()
                elif kind == "toggle":
                    self.toggle()
                elif kind == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        engine = self.engine
        peers = set(engine.peer_names()) if engine else set()
        if peers != self.peers:
            for name in sorted(peers - self.told):  # no repeat after a short hiccup
                self.notify(T("Verbonden met %s.") % name)
            self.told |= peers
            for name in self.peers - peers:
                self.root.after(5000, self._maybe_notify_lost, name)
            self.peers = peers
            self.connected = bool(peers)
            self._refresh_state()
        self._draw_layout()
        self.root.after(30, self._poll)  # short: the arrival ring should appear right away

    def _on_window(self, msg):
        """A window of the computer with the mouse, shown here (see mirror.py)."""
        viewer = getattr(self, "mirror_view", None)
        if msg.get("t") == "disconnected":
            if viewer:
                viewer.close_all()
            return
        engine = self.engine
        if viewer is not None and viewer.engine is not engine:
            viewer.close_all()  # sharing was restarted (maybe in the other role)
            viewer = None
        if viewer is None:
            if engine is None:
                return
            from mirror import MirrorViewer
            if isinstance(engine, Client):
                viewer = MirrorViewer(self.root, engine.send, title_suffix=" — mouseshare")
            else:  # windows of another computer, shown on the computer with the mouse
                def focus(wid):
                    engine.view_focus = wid
                viewer = MirrorViewer(self.root, engine.to_window_owner, title_suffix=" — mouseshare",
                                      with_input=True, on_focus=focus)
            viewer.engine = engine
            self.mirror_view = viewer
        try:
            viewer.handle(msg)
        except Exception:
            import traceback
            traceback.print_exc()  # a broken frame or missing Pillow must not stop the app

    def _maybe_notify_lost(self, name):
        if self.engine and name not in self.peers and name in self.told:
            self.notify(T("Verbinding met %s kwijt. mouseshare probeert het opnieuw.") % name)
            self.told.discard(name)

    # ------------------------------------------------------------ status
    def _set_state(self, text, kind):
        self.state_text.set(text)
        self.dot.delete("all")
        self.dot.create_oval(1, 1, 11, 11, fill={"ok": OK, "wait": WAIT, "off": OFF}[kind], outline="")

    def _refresh_state(self):
        if not self.engine:
            self._set_state(T("Gestopt"), "off")
        elif self.peers:
            if self.cfg["role"] == "server":
                n = len(self.peers)
                self._set_state(T("Verbonden") if n == 1 else T("%d verbonden") % n, "ok")
            else:
                self._set_state(T("Verbonden"), "ok")
        else:
            self._set_state(T("Wacht...") if self.cfg["role"] == "server" else T("Zoekt..."), "wait")
        self.controller.set(", ".join(sorted(self.peers)) if self.peers and self.cfg["role"] == "client" else "—")
        if self.cfg["role"] == "client" and self.peers:
            self.found_label.configure(text=T("Beweeg de muis over de rand van dat scherm om hier te komen."))
        self._update_tray(self.status.get())

    # ------------------------------------------------------------ screen layout (server)
    def _slots(self):
        w, h, bw, bh, gap = LAYOUT_W, LAYOUT_H, 140, 64, 12
        cx, cy = w / 2, h / 2
        return {
            "left": (cx - bw * 1.5 - gap, cy - bh / 2, cx - bw / 2 - gap, cy + bh / 2),
            "right": (cx + bw / 2 + gap, cy - bh / 2, cx + bw * 1.5 + gap, cy + bh / 2),
            "top": (cx - bw / 2, cy - bh * 1.5 - gap, cx + bw / 2, cy - bh / 2 - gap),
            "bottom": (cx - bw / 2, cy + bh / 2 + gap, cx + bw / 2, cy + bh * 1.5 + gap),
            "me": (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2),
        }

    def _placement(self):
        """{edge: (name, connected)}: computers connected now, then remembered ones."""
        out = {}
        for name, edge in sorted(self.cfg.get("layout", {}).items()):
            if edge in EDGE_KEYS:
                out.setdefault(edge, (name, False))
        if isinstance(self.engine, Server):
            for name, edge in self.engine.placements():
                out[edge] = (name, True)
        return out

    def _screen(self, x0, y0, x1, y1, fill, outline, text, fg, sub=None, dash=None, tags=()):
        cv = self.canvas
        r = 8
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        cv.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=1.5, dash=dash, tags=tags)
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        if sub:
            cv.create_text(mx, my - 8, text=text, fill=fg, font=("", 11, "bold"), tags=tags)
            cv.create_text(mx, my + 10, text=sub, fill=fg, font=("", 9), tags=tags)
        else:
            cv.create_text(mx, my, text=text, fill=fg, font=("", 11, "bold" if not dash else ""), tags=tags)

    def _draw_layout(self, force=False):
        place = self._placement()
        state = (tuple(sorted(place.items())), self.drag and self.drag[0])
        if state == self._last_drawn and not force:
            return
        self._last_drawn = state
        self.canvas.delete("all")
        slots = self._slots()
        self._screen(*slots["me"], fill=ACCENT, outline=ACCENT, text=T("Deze computer"), fg="white",
                     sub=computer_name()[:18])
        for edge in EDGE_KEYS:
            box = slots[edge]
            who = place.get(edge)
            if not who:
                self._screen(*box, fill="", outline=OFF, text=edge_name(edge), fg=OFF, dash=(4, 3))
                continue
            name, live = who
            short = name if len(name) <= 16 else name[:15] + "…"
            dragging = self.drag and self.drag[0] == name
            self._screen(*box, fill=OK if live else "", outline=OK if live else OFF,
                         text=short, fg="white" if live else OFF,
                         sub=T("verbonden") if live else T("offline"),
                         dash=(2, 2) if dragging else None, tags=("peer",))

    def _slot_at(self, x, y):
        for edge in EDGE_KEYS:
            x0, y0, x1, y1 = self._slots()[edge]
            if x0 - 12 <= x <= x1 + 12 and y0 - 12 <= y <= y1 + 12:
                return edge
        return None

    def _drag_start(self, ev):
        edge = self._slot_at(ev.x, ev.y)
        who = self._placement().get(edge)
        self.drag = (who[0], edge) if who else None
        if self.drag:
            self.canvas.configure(cursor="fleur")
            self._draw_layout(force=True)

    def _drag_move(self, ev):
        if self.drag:
            self.canvas.delete("ghost")
            self.canvas.create_text(ev.x, ev.y, text=self.drag[0], fill=ACCENT, font=("", 12, "bold"),
                                    tags="ghost")

    def _drag_end(self, ev):
        self.canvas.delete("ghost")
        self.canvas.configure(cursor="")
        drag, self.drag = self.drag, None
        target = self._slot_at(ev.x, ev.y)
        if not drag or not target or target == drag[1]:
            self._draw_layout(force=True)
            return
        self.move_computer(drag[0], target)

    def move_computer(self, name, edge):
        if isinstance(self.engine, Server):
            self.engine.set_edge(name, edge)  # saved through the "layout" event
            self._draw_layout(force=True)
            return
        layout = dict(self.cfg.get("layout", {}))
        old = layout.get(name)
        for other, e in list(layout.items()):
            if other != name and e == edge:
                if old:
                    layout[other] = old
                else:
                    del layout[other]
        layout[name] = edge
        self.cfg["layout"] = layout
        save_config(self.cfg)
        self._draw_layout(force=True)

    # ------------------------------------------------------------ log
    def _show_log(self, text):
        self.status.set(text)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S  ") + text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        print(text)
        self._update_tray(text)

    def _update_tray(self, text):
        if self.tray:
            try:
                self.tray.set_status(text.rstrip("."), bool(self.engine), self.connected)
            except Exception:
                import traceback
                traceback.print_exc()

    def _set_running(self, running):
        self.start_btn.configure(text=T("Stop") if running else T("Start"))
        for w in self.inputs:
            try:
                w.state(["disabled"] if running else ["!disabled"])
            except (AttributeError, tk.TclError):
                pass
        if not running:
            self.peers = set()
            self.connected = False
        self._refresh_state()

    # ------------------------------------------------------------ start / stop
    def toggle(self):
        if self.engine:
            self.stop()
            self.cfg["active"] = False  # you stopped it: stays off until you press Start
            save_config(self.cfg)
        else:
            self.start()

    def _read_target(self):
        text = self.target.get().strip()
        if not text or text == T("Automatisch zoeken"):
            return "", self.cfg["server_name"]
        if text in self.choice_map:
            return "", self.choice_map[text]
        if text == self.cfg["server_name"]:
            return "", text
        return text, self.cfg["server_name"]  # typed by hand: an IP address or computer name

    def start(self):
        c = self.cfg
        c["role"] = self.role.get()
        c["edge"] = {edge_name(e): e for e in EDGE_KEYS}.get(self.edge.get(), "right")
        c["host"], c["server_name"] = self._read_target()
        c["swap"] = self.swap.get()
        c["invert_scroll"] = self.invert.get()
        c["hide_cursor"] = self.hide_cursor.get()
        c["notifications"] = self.notifications.get()
        c["lock_sync"] = self.lock_sync.get()
        c["drag_share"] = self.drag_share.get()
        save_config(c)

        missing = self.plat.ensure_permissions(capture=c["role"] == "server")
        if missing:
            self._ask_permissions(missing)
            return

        key = self.sec
        if c["role"] == "server":
            self.plat.hide_cursor = c["hide_cursor"]
            self.engine = Server(self.plat, c["edge"], key, c["port"], swap=c["swap"],
                                 invert_scroll=c["invert_scroll"], log=self.log, recv_dir=RECV_DIR,
                                 lock_sync=c["lock_sync"], layout=c["layout"], drag_share=c["drag_share"],
                                 on_window=lambda msg: self.events.put(("window", msg)),
                                 on_layout=lambda lay: self.events.put(("layout", lay)),
                                 on_arrive=lambda: self.events.put(("arrive", None)))
        else:
            if self.finder is None and not c["host"]:
                self.finder = Finder()
            self.engine = Client(self.plat, c["host"], c["port"], key, log=self.log,
                                 server_name=c["server_name"] or None, recv_dir=RECV_DIR,
                                 finder=self.finder, lock_sync=c["lock_sync"],
                                 on_arrive=lambda: self.events.put(("arrive", None)),
                                 on_window=lambda msg: self.events.put(("window", msg)),
                                 on_connected=lambda n, ip: self.events.put(("connected", (n, ip))))
            self.log(T("Zoekt %s...") % (c["host"] or c["server_name"] or T("de computer met de muis")))
        engine = self.engine

        def run():
            error = None
            try:
                engine.run()
            except Exception as e:  # shown to the user, details in the log file
                import traceback
                traceback.print_exc()
                error = str(e)
            self.events.put(("stopped", error))

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self._set_running(True)
        if not c.get("active", True):
            c["active"] = True
            save_config(c)
        self.book.select(0)

    def stop(self, wait=False):
        engine, thread = self.engine, self.thread
        if engine:
            engine.stop()
            if wait and thread:
                thread.join(3)

    # ------------------------------------------------------------ window
    def show(self):
        if self.tray:
            self.tray.set_dock_visible(True)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        if self.tray and not sys.platform.startswith("linux"):  # many Linux desktops hide tray icons
            self.root.withdraw()
            self.tray.set_dock_visible(False)  # Mac: only the menu bar icon stays
        else:
            self.root.iconify()

    def on_close(self):
        if self.engine:
            self.hide()  # keep sharing in the background
        else:
            self.quit()

    def quit(self):
        if self.ring and hasattr(self.ring, "stop"):
            self.ring.stop()
        self.stop(wait=True)
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def _instance_listener(self, sock):
        """A second launch of the app connects here: show this window instead."""
        while True:
            try:
                conn, _ = sock.accept()
                try:
                    conn.sendall(INSTANCE_HELLO)  # "I am alive": the new launch can quit
                except OSError:
                    pass
                conn.close()
                self.events.put(("show", None))
            except OSError:
                return


LAYOUT_W, LAYOUT_H = 520, 236


def _bind_instance(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", port))
        s.listen(2)
        return s
    except OSError:
        s.close()
        return None


def _wake(port, timeout=2.0):
    """Asks the copy on that port to show its window. True if it answered."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
            c.settimeout(timeout)
            return c.recv(len(INSTANCE_HELLO)) == INSTANCE_HELLO
    except OSError:
        return False


def acquire_single_instance():
    """(lock socket, None) when this copy may run; (None, True) when a running
    copy was asked to show itself; (None, False) if none of the ports is usable.
    A copy that holds a port but does not answer (hung, or stuck in a session
    that was left open) no longer blocks starting."""
    for port in INSTANCE_PORTS:
        s = _bind_instance(port)
        if s is not None:
            return s, None
        if _wake(port):
            return None, True
    return None, False


def windows_elevated_handoff(lock):
    """Windows: when admin mode is on, a normal start hands over to the
    elevated copy (started without a UAC prompt). True = this copy should quit."""
    if not (elevate.available() and FROZEN) or "--elevated" in sys.argv or elevate.is_admin():
        return False
    if not elevate.task_exists():
        return False
    mode = "login" if "--autostart" in sys.argv else "resume" if "--resume" in sys.argv else None
    if mode:
        with open(AUTOSTART_FLAG, "w") as f:  # the task can't pass arguments: leave a note
            f.write(mode)
    lock.close()
    if elevate.run_task():
        return True
    return False


def main():
    if sys.platform == "win32":
        import plat_win  # noqa: F401  (sets DPI awareness: must happen before the first window)
    if "--ring-helper" in sys.argv:  # Mac: draws the arrival ring (see highlight.py)
        highlight.run_mac_helper()
        return
    if "--install-task" in sys.argv:  # the installer, or the app through UAC
        ok, msg = elevate.install_task()
        print("beheertaak aanmaken:", "gelukt" if ok else "mislukt", msg)
        sys.exit(0 if ok else 1)
    if "--remove-task" in sys.argv:
        if elevate.task_exists(elevate.LOGON_TASK):
            elevate.remove_task(elevate.LOGON_TASK)
            Autostart.set(True)  # back to the normal way of starting at login
        sys.exit(0 if elevate.remove_task() else 1)
    i18n.set_language(load_config().get("language", "auto"))
    if "--smoke-test" in sys.argv:  # used by the build scripts
        root = tk.Tk()
        app = App(root, autostart_launch=False, with_tray=False, first_run_prompt=False)
        if "--tab" in sys.argv:
            app.book.select(int(sys.argv[sys.argv.index("--tab") + 1]))
        root.update()
        if "--screenshot" in sys.argv:
            path = sys.argv[sys.argv.index("--screenshot") + 1]
            root.lift()
            root.attributes("-topmost", True)
            for _ in range(20):
                root.update()
                time.sleep(0.05)
            try:
                from PIL import ImageGrab
                x, y = root.winfo_rootx(), root.winfo_rooty()
                ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(path)
                print("schermafbeelding:", path)
            except Exception as e:
                print("schermafbeelding mislukt: %r" % e)
            if sys.platform != "darwin":  # the arrival ring, mid-animation
                try:
                    root.event_generate("<Motion>", warp=True, x=40, y=40)
                    ring = highlight.create(root)
                    ring.show()
                    for _ in range(8):
                        root.update()
                        time.sleep(0.016)
                    px, py = root.winfo_pointerxy()
                    ImageGrab.grab((px - 90, py - 90, px + 90, py + 90)).save(path.replace(".png", "-ring.png"))
                except Exception as e:
                    print("ring-schermafbeelding mislukt: %r" % e)
        # dragged windows: make a frame (Windows: of our own window) and show it
        import base64
        import io as _io
        from PIL import Image
        from mirror import MirrorViewer
        if sys.platform == "win32":
            import win_drag
            jpg, _rect = win_drag.capture(int(root.wm_frame(), 16))
        else:
            b = _io.BytesIO()
            Image.new("RGB", (64, 48), (20, 120, 200)).save(b, "JPEG")
            jpg = b.getvalue()
        viewer = MirrorViewer(root, lambda m: None)
        viewer.handle({"t": "win_open", "id": "smoke", "title": "test", "x": 50, "y": 50})
        viewer.handle({"t": "win_frame", "id": "smoke", "jpg": base64.b64encode(jpg).decode()})
        for _ in range(5):
            root.update()
        print("venster slepen: beeld", viewer.wins["smoke"]["size"])
        viewer.close_all()
        tray = create_tray(resource_dir(), lambda: None, lambda: None, lambda: None)
        print("tray:", type(tray).__name__ if tray else "GEEN")
        if tray:
            tray.set_status("test", False, False)
            time.sleep(1)
            tray.stop()
        root.destroy()
        print("updates:", "met sleutel" if updater.TOKEN else "zonder sleutel (openbare repository)")
        print("smoke test ok")
        return
    lock, woke = acquire_single_instance()
    if woke:
        return  # the running copy shows its window
    if lock is not None and windows_elevated_handoff(lock):
        return
    if lock is not None and lock.fileno() == -1:  # handed over, but starting the task failed
        lock, woke = acquire_single_instance()
        if woke:
            return
    root = tk.Tk()
    if lock is None:
        root.withdraw()
        messagebox.showinfo(APP_NAME, T("mouseshare draait al. Kijk in de menubalk of het systeemvak."))
        return
    autostart = "login" if "--autostart" in sys.argv else "resume" if "--resume" in sys.argv else False
    if os.path.exists(AUTOSTART_FLAG):
        try:
            with open(AUTOSTART_FLAG) as f:
                autostart = "resume" if f.read().strip() == "resume" else "login"
            os.remove(AUTOSTART_FLAG)
        except OSError:
            autostart = "login"
    App(root, autostart_launch=autostart, instance_sock=lock)
    root.mainloop()


if __name__ == "__main__":
    main()
