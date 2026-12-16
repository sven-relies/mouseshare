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
VERSION = "1.4.4"
FROZEN = getattr(sys, "frozen", False)
INSTANCE_PORT = 24851  # localhost-only: keeps the app single and lets a 2nd launch show the window
AUTO = "Automatisch zoeken"


def data_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.expanduser("~/Library/Application Support")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def resource_dir():
    if FROZEN:
        return os.path.join(sys._MEIPASS, "assets")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def setup_logging():
    # A windowed app has no console: send output (and crash traces) to a log file.
    if FROZEN or sys.stdout is None:
        path = os.path.join(data_dir(), "mouseshare.log")
        try:
            if os.path.getsize(path) > 1024 * 1024:
                os.replace(path, path + ".old")
        except OSError:
            pass
        f = open(path, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = f
        print("\n=== mouseshare %s gestart %s ===" % (VERSION, time.strftime("%Y-%m-%d %H:%M:%S")))


setup_logging()

import tkinter as tk  # noqa: E402
from tkinter import messagebox, ttk  # noqa: E402

from discovery import Finder  # noqa: E402
from mouseshare import Client, Server, load_platform, local_ip  # noqa: E402
from net import DEFAULT_PORT, derive_key  # noqa: E402
import updater  # noqa: E402
from tray import create_tray  # noqa: E402

CONFIG_PATH = os.path.join(data_dir(), "config.json")
RECV_DIR = os.path.join(data_dir(), "ontvangen")
EDGES = [("rechts", "right"), ("links", "left"), ("boven", "top"), ("onder", "bottom")]
LAYOUT_W, LAYOUT_H = 320, 174
DEFAULTS = {"role": "server", "edge": "right", "host": "", "server_name": "", "swap": True,
            "invert_scroll": False, "hide_cursor": True, "key": "", "port": DEFAULT_PORT,
            "auto_update": True, "notifications": True, "lock_sync": True,
            "layout": {}}
UPDATE_EVERY_MS = 6 * 3600 * 1000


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


# ---------------------------------------------------------------- autostart

class Autostart:
    MAC_PLIST = os.path.expanduser("~/Library/LaunchAgents/local.mouseshare.plist")
    WIN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    @staticmethod
    def available():
        return FROZEN  # only the installed app has a stable path to start

    @classmethod
    def enabled(cls):
        if sys.platform == "win32":
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.WIN_KEY) as k:
                    winreg.QueryValueEx(k, APP_NAME)
                return True
            except OSError:
                return False
        return os.path.exists(cls.MAC_PLIST)

    @classmethod
    def set(cls, on):
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.WIN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on:
                    winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, '"%s" --autostart' % sys.executable)
                else:
                    try:
                        winreg.DeleteValue(k, APP_NAME)
                    except OSError:
                        pass
            return
        if on:
            # sys.executable = .../mouseshare.app/Contents/MacOS/mouseshare
            app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            os.makedirs(os.path.dirname(cls.MAC_PLIST), exist_ok=True)
            with open(cls.MAC_PLIST, "w", encoding="utf-8") as f:
                f.write(MAC_PLIST_TEMPLATE % app)
        elif os.path.exists(cls.MAC_PLIST):
            os.remove(cls.MAC_PLIST)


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
        self.drag = None
        self.finder = None
        self.choice_map = {}

        root.title(APP_NAME)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::ReopenApplication", self.show)
            root.createcommand("::tk::mac::Quit", self.quit)
        else:
            try:
                root.iconbitmap(os.path.join(resource_dir(), "icon.ico"))
            except tk.TclError:
                pass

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

        self._build()
        self._on_role()
        self._update_tray("Gestopt")
        root.after(100, self._poll)
        root.after(500, self._refresh_found)
        self.updating = False
        if updater.available():
            root.after(15000, self._auto_check)

        if autostart_launch and self.cfg["key"]:
            self.start()
            root.after(300, self.hide)
        elif first_run and first_run_prompt:
            root.after(300, self._first_run)

    # ---- layout ----
    def _build(self):
        c = self.cfg
        f = ttk.Frame(self.root, padding=18)
        f.grid(sticky="nsew")
        f.columnconfigure(1, weight=1)
        row = 0

        ttk.Label(f, text="mouseshare", font=("", 18, "bold")).grid(row=row, column=0, sticky="w")
        ttk.Label(f, text="versie " + VERSION, foreground="gray").grid(row=row, column=1, sticky="e")
        row += 1
        ttk.Label(f, text="Eén muis en toetsenbord voor je Mac en Windows-pc.").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 12))
        row += 1

        self.role = tk.StringVar(value=c["role"])
        box = ttk.LabelFrame(f, text="Deze computer", padding=10)
        box.grid(row=row, column=0, columnspan=2, sticky="ew")
        ttk.Radiobutton(box, text="heeft de muis en het toetsenbord", variable=self.role,
                        value="server", command=self._on_role).grid(sticky="w")
        ttk.Radiobutton(box, text="wordt bestuurd vanaf de andere computer", variable=self.role,
                        value="client", command=self._on_role).grid(sticky="w")
        row += 1

        # server options
        self.server_box = s = ttk.Frame(f, padding=(0, 12, 0, 0))
        s.grid(row=row, column=0, columnspan=2, sticky="ew")
        s.columnconfigure(1, weight=1)
        ttk.Label(s, text="Een nieuwe computer komt:").grid(row=0, column=0, sticky="w")
        self.edge = tk.StringVar(value=dict((v, k) for k, v in EDGES)[c["edge"]])
        ttk.Combobox(s, textvariable=self.edge, values=[k for k, _ in EDGES], state="readonly",
                     width=10).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(s, text="Naam van deze computer / IP-adres:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        from discovery import computer_name
        ip = ttk.Entry(s, width=30)
        ip.insert(0, "%s  (%s)" % (computer_name(), local_ip()))
        ip.configure(state="readonly")
        ip.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0))
        self.swap = tk.BooleanVar(value=c["swap"])
        ttk.Checkbutton(s, text="Cmd en Ctrl omwisselen tussen Mac en Windows",
                        variable=self.swap).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.invert = tk.BooleanVar(value=c["invert_scroll"])
        ttk.Checkbutton(s, text="Scrollrichting omdraaien op de andere computer",
                        variable=self.invert).grid(row=3, column=0, columnspan=2, sticky="w")
        self.hide_cursor = tk.BooleanVar(value=c["hide_cursor"])
        ttk.Checkbutton(s, text="Muis op deze computer verbergen als je op de andere werkt",
                        variable=self.hide_cursor).grid(row=4, column=0, columnspan=2, sticky="w")
        lay = ttk.LabelFrame(s, text="Schermindeling", padding=8)
        lay.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.canvas = tk.Canvas(lay, width=LAYOUT_W, height=LAYOUT_H, highlightthickness=0,
                                bg="systemWindowBackgroundColor" if sys.platform == "darwin" else self.root.cget("bg"))
        self.canvas.grid(row=0, column=0)
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        ttk.Label(lay, foreground="gray", justify="left", text=(
            "Sleep een computer naar de kant waar hij echt staat.\n"
            "Er kunnen tot vier computers tegelijk verbonden zijn.")).grid(row=1, column=0, sticky="w")
        self._last_drawn = None

        # client options
        self.client_box = cl = ttk.Frame(f, padding=(0, 12, 0, 0))
        cl.grid(row=row, column=0, columnspan=2, sticky="ew")
        ttk.Label(cl, text="Computer met de muis:").grid(row=0, column=0, sticky="w")
        self.target = tk.StringVar(value=c["host"] or (c["server_name"] or AUTO))
        self.target_box = ttk.Combobox(cl, textvariable=self.target, width=32, values=[AUTO])
        self.target_box.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.found_label = ttk.Label(cl, foreground="gray", text="Zoekt op het netwerk...")
        self.found_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        row += 1

        ttk.Label(f, text="Wachtwoord (hetzelfde op alle computers):").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(12, 0))
        row += 1
        self.password = tk.StringVar()
        ttk.Entry(f, textvariable=self.password, show="•", width=30).grid(row=row, column=0, sticky="w")
        self.pw_hint = ttk.Label(f, foreground="gray",
                                 text="opgeslagen; leeg laten = zo houden" if c["key"] else "minstens 8 tekens")
        self.pw_hint.grid(row=row, column=1, sticky="w", padx=(8, 0))
        row += 1

        self.autostart = tk.BooleanVar(value=Autostart.available() and Autostart.enabled())
        cb = ttk.Checkbutton(f, text="Automatisch starten bij inloggen", variable=self.autostart,
                             command=self._on_autostart)
        cb.grid(row=row, column=0, columnspan=2, sticky="w", pady=(12, 0))
        if not Autostart.available():
            cb.state(["disabled"])
        row += 1

        upd = ttk.Frame(f)
        upd.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.auto_update = tk.BooleanVar(value=c["auto_update"])
        au = ttk.Checkbutton(upd, text="Automatisch op updates controleren", variable=self.auto_update,
                             command=self._on_auto_update)
        au.pack(side="left")
        self.update_btn = ttk.Button(upd, text="Nu controleren", command=lambda: self.check_update(True))
        self.update_btn.pack(side="right")
        if not updater.available():
            au.state(["disabled"])
            self.update_btn.state(["disabled"])
        row += 1

        self.notifications = tk.BooleanVar(value=c["notifications"])
        ttk.Checkbutton(f, text="Meldingen tonen (verbonden, verbinding kwijt, updates)",
                        variable=self.notifications, command=self._on_general).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1
        self.lock_sync = tk.BooleanVar(value=c["lock_sync"])
        self.lock_sync_cb = ttk.Checkbutton(f, text="Samen vergrendelen en wakker worden",
                                            variable=self.lock_sync)
        self.lock_sync_cb.grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        buttons = ttk.Frame(f)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.start_btn = ttk.Button(buttons, text="Start", command=self.toggle)
        self.start_btn.pack(side="left")
        ttk.Button(buttons, text="Afsluiten", command=self.quit).pack(side="right")
        row += 1

        self.status = tk.StringVar(value="Gestopt.")
        ttk.Label(f, textvariable=self.status, wraplength=440, font=("", 11, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(12, 4))
        row += 1
        self.log_box = tk.Text(f, height=6, width=62, state="disabled", relief="flat",
                               font=("Menlo" if sys.platform == "darwin" else "Consolas", 10))
        self.log_box.grid(row=row, column=0, columnspan=2, sticky="ew")
        row += 1
        paste = "Cmd" if sys.platform == "darwin" else "Ctrl"
        ttk.Label(f, foreground="gray", justify="left", text=(
            "Kopieer tekst, afbeeldingen of bestanden en plak ze op de andere computer (%s+V).\n"
            "Sneltoets Ctrl+Alt+Shift+L: langs alle schermen en terug." % paste)).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.inputs = [child for frame in (box, s, cl) for child in frame.winfo_children()]
        self.inputs.append(self.lock_sync_cb)

    def _on_role(self):
        if self.role.get() == "server":
            self.client_box.grid_remove()
            self.server_box.grid()
        else:
            self.server_box.grid_remove()
            self.client_box.grid()
            if self.finder is None:
                try:
                    self.finder = Finder()
                except OSError as e:
                    self.found_label.configure(text="Automatisch zoeken werkt niet: %s" % e)

    def _refresh_found(self):
        if self.finder:
            servers = self.finder.found()
            self.choice_map = {"%s  (%s)" % (s["name"], s["ip"]): s["name"] for s in servers}
            self.target_box.configure(values=[AUTO] + list(self.choice_map))
            if servers:
                names = ", ".join(s["name"] for s in servers)
                self.found_label.configure(text="Gevonden: " + names)
            else:
                self.found_label.configure(text="Nog niets gevonden. Staat mouseshare aan op de computer met de muis?")
        self.root.after(2000, self._refresh_found)

    def _on_auto_update(self):
        self.cfg["auto_update"] = self.auto_update.get()
        save_config(self.cfg)

    def _on_general(self):
        self.cfg["notifications"] = self.notifications.get()
        save_config(self.cfg)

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
            "Welkom bij mouseshare!\n\n"
            "Zitten de muis en het toetsenbord die je wilt delen aan DEZE computer?\n\n"
            "Ja = deze computer deelt zijn muis en toetsenbord.\n"
            "Nee = deze computer wordt bestuurd vanaf de andere.")
        self.role.set("server" if has_mouse else "client")
        self._on_role()
        self.cfg["role"] = self.role.get()
        save_config(self.cfg)
        messagebox.showinfo(
            APP_NAME,
            "Kies nu een wachtwoord en druk op Start.\n\n"
            "Gebruik op de andere computer hetzelfde wachtwoord en kies daar het andere antwoord. "
            "De computers vinden elkaar vanzelf op het netwerk.")

    def _ask_permissions(self, missing):
        """Mac: explain exactly which switch is missing and offer a restart afterwards."""
        self.show()
        steps = "\n".join("  • %s" % m for m in missing)
        messagebox.showinfo(
            APP_NAME,
            "macOS moet mouseshare eerst toestemming geven voor:\n%s\n\n"
            "Er opent nu Systeeminstellingen > Privacy en beveiliging. Zet daar het schakelaartje "
            "bij mouseshare aan (staat mouseshare er niet tussen? Klik dan op + en kies mouseshare "
            "in de map Programma's).\n\n"
            "Staat het al aan maar werkt het toch niet? Zet het uit en weer aan." % steps)
        self.plat.open_permission_settings(missing[0])
        if FROZEN and sys.platform == "darwin" and messagebox.askyesno(
                APP_NAME, "Heb je het aangezet? macOS laat het pas werken na een herstart van "
                          "mouseshare.\n\nNu opnieuw starten?"):
            self.restart()

    def restart(self):
        app = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
        if sys.platform == "darwin" and app.endswith(".app"):
            subprocess.Popen(["/bin/sh", "-c", 'sleep 2; open "$0"', app], start_new_session=True)
        elif sys.platform == "win32":
            subprocess.Popen(["cmd", "/c", "timeout /t 2 >nul & start \"\" \"%s\"" % sys.executable],
                             creationflags=0x08000000)  # CREATE_NO_WINDOW
        self.quit()

    # ---- updates ----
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
            self.status.set("Zoekt naar updates...")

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
                self.status.set("Controleren op updates mislukt.")
                messagebox.showwarning(APP_NAME, "Controleren op updates mislukt: %s." % error)
            return
        if not release:
            if manual:
                self.status.set("Je hebt de nieuwste versie (%s)." % VERSION)
                messagebox.showinfo(APP_NAME, "Je hebt de nieuwste versie (%s)." % VERSION)
            return
        if not manual and self.cfg.get("skip_version") == release["version"]:
            return
        if not manual:
            self.notify("Nieuwe versie %s beschikbaar." % release["version"])
        self.show()
        notes = release["notes"].strip()
        if len(notes) > 900:
            notes = notes[:900] + "…"
        answer = messagebox.askyesnocancel(
            APP_NAME,
            "Er is een nieuwe versie: %s (je hebt %s).\n\n%s\n\nNu bijwerken? mouseshare start daarna "
            "vanzelf opnieuw.\n\n(Nee = deze versie overslaan, Annuleren = later)"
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
        self.status.set("Update downloaden...")

        def progress(done, total):
            self.events.put(("update_progress", int(done * 100 / total)))

        def run():
            try:
                self.events.put(("update_ready", updater.download(release, progress)))
            except updater.UpdateError as e:
                self.events.put(("update_failed", str(e)))
        threading.Thread(target=run, daemon=True).start()

    def _install_update(self, path):
        self.status.set("Update installeren...")
        self.root.update()
        self.stop(wait=True)  # gives the mouse and keyboard back first
        try:
            updater.install(path)
        except updater.UpdateError as e:
            self.updating = False
            self.update_btn.state(["!disabled"])
            messagebox.showerror(APP_NAME, "Bijwerken mislukt: %s." % e)
            return False
        self.quit()
        return True

    def _on_autostart(self):
        try:
            Autostart.set(self.autostart.get())
        except OSError as e:
            messagebox.showerror(APP_NAME, "Automatisch starten instellen lukte niet:\n%s" % e)

    # ---- events from other threads -> Tk thread ----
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
                        self.status.set("Gestopt.")
                    self._update_tray(data or "Gestopt")
                elif kind == "connected":
                    name, ip = data
                    if self.cfg["role"] == "client" and not self.cfg["host"] and name != self.cfg["server_name"]:
                        self.cfg["server_name"] = name  # remember it, so a new IP address is no problem
                        save_config(self.cfg)
                elif kind == "layout":
                    self.cfg["layout"] = data
                    save_config(self.cfg)
                    self._draw_layout()
                elif kind == "check_update":
                    self.check_update(data)
                elif kind == "update_result":
                    self._on_update_result(*data)
                elif kind == "update_progress":
                    self.status.set("Update downloaden... %d%%" % data)
                elif kind == "update_ready":
                    if self._install_update(data):
                        return  # the app is quitting
                elif kind == "update_failed":
                    self.updating = False
                    self.update_btn.state(["!disabled"])
                    self.status.set("Update mislukt.")
                    messagebox.showerror(APP_NAME, "Update downloaden mislukt: %s." % data)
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
                self.notify("Verbonden met %s." % name)
            self.told |= peers
            for name in self.peers - peers:
                self.root.after(5000, self._maybe_notify_lost, name)
            self.peers = peers
            self.connected = bool(peers)
            self._update_tray(self.status.get())
        self._draw_layout()
        self.root.after(100, self._poll)

    def _maybe_notify_lost(self, name):
        if self.engine and name not in self.peers and name in self.told:
            self.notify("Verbinding met %s kwijt. mouseshare probeert het opnieuw." % name)
            self.told.discard(name)

    # ---- screen layout (server) ----
    SLOTS = {"left": (6, 62, 96, 112), "right": (224, 62, 314, 112),
             "top": (115, 6, 205, 52), "bottom": (115, 122, 205, 168)}

    def _placement(self):
        """{edge: (name, connected)}: computers connected now, then remembered ones."""
        out = {}
        for name, edge in sorted(self.cfg.get("layout", {}).items()):
            if edge in self.SLOTS:
                out.setdefault(edge, (name, False))
        if isinstance(self.engine, Server):
            for name, edge in self.engine.placements():
                out[edge] = (name, True)
        return out

    def _draw_layout(self, force=False):
        place = self._placement()
        state = (tuple(sorted(place.items())), self.drag and self.drag[0])
        if state == self._last_drawn and not force:
            return
        self._last_drawn = state
        cv = self.canvas
        cv.delete("all")
        cv.create_rectangle(115, 62, 205, 112, fill="#4a7bd0", outline="")
        cv.create_text(160, 87, text="Deze\ncomputer", fill="white", justify="center")
        for edge, (x0, y0, x1, y1) in self.SLOTS.items():
            who = place.get(edge)
            if not who:
                cv.create_rectangle(x0, y0, x1, y1, outline="#b0b0b0", dash=(3, 3))
                cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=dict((v, k) for k, v in EDGES)[edge],
                               fill="#a0a0a0")
                continue
            name, live = who
            cv.create_rectangle(x0, y0, x1, y1, fill="#5fae5f" if live else "#d0d0d0",
                                outline="", tags=("peer", "edge:" + edge))
            short = name if len(name) <= 13 else name[:12] + "…"
            cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=short + ("" if live else "\n(offline)"),
                           fill="white" if live else "#606060", justify="center",
                           font=("", 10 if live else 9), tags=("peer", "edge:" + edge))

    def _slot_at(self, x, y):
        for edge, (x0, y0, x1, y1) in self.SLOTS.items():
            if x0 - 10 <= x <= x1 + 10 and y0 - 10 <= y <= y1 + 10:
                return edge
        return None

    def _drag_start(self, ev):
        edge = self._slot_at(ev.x, ev.y)
        who = self._placement().get(edge)
        self.drag = (who[0], edge) if who else None
        if self.drag:
            self.canvas.configure(cursor="fleur")

    def _drag_move(self, ev):
        if self.drag:
            self.canvas.delete("ghost")
            self.canvas.create_text(ev.x, ev.y, text=self.drag[0], fill="#202020", tags="ghost")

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

    def _show_log(self, text):
        self.status.set(text)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", time.strftime("%H:%M:%S ") + text + "\n")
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
        self.start_btn.configure(text="Stop" if running else "Start")
        for w in self.inputs:
            try:
                w.state(["disabled"] if running else ["!disabled"])
            except (AttributeError, tk.TclError):
                pass

    # ---- start / stop ----
    def toggle(self):
        if self.engine:
            self.stop()
        else:
            self.start()

    def _read_target(self):
        text = self.target.get().strip()
        if not text or text == AUTO:
            return "", self.cfg["server_name"]
        if text in self.choice_map:
            return "", self.choice_map[text]
        if text == self.cfg["server_name"]:
            return "", text
        return text, self.cfg["server_name"]  # typed by hand: an IP address or computer name

    def start(self):
        c = self.cfg
        c["role"] = self.role.get()
        c["edge"] = dict(EDGES)[self.edge.get()]
        c["host"], c["server_name"] = self._read_target()
        c["swap"] = self.swap.get()
        c["invert_scroll"] = self.invert.get()
        c["hide_cursor"] = self.hide_cursor.get()
        c["notifications"] = self.notifications.get()
        c["lock_sync"] = self.lock_sync.get()
        pw = self.password.get()
        if pw:
            if len(pw) < 8:
                self.show()
                messagebox.showwarning(APP_NAME, "Kies een wachtwoord van minstens 8 tekens.")
                return
            c["key"] = derive_key(pw).hex()
            self.password.set("")
            self.pw_hint.configure(text="opgeslagen; leeg laten = zo houden")
        if not c["key"]:
            self.show()
            messagebox.showwarning(APP_NAME, "Vul een wachtwoord in (hetzelfde op alle computers).")
            return
        save_config(c)

        missing = self.plat.ensure_permissions(capture=c["role"] == "server")
        if missing:
            self._ask_permissions(missing)
            return

        key = bytes.fromhex(c["key"])
        if c["role"] == "server":
            self.plat.hide_cursor = c["hide_cursor"]
            self.engine = Server(self.plat, c["edge"], key, c["port"], swap=c["swap"],
                                 invert_scroll=c["invert_scroll"], log=self.log, recv_dir=RECV_DIR,
                                 lock_sync=c["lock_sync"], layout=c["layout"],
                                 on_layout=lambda lay: self.events.put(("layout", lay)))
        else:
            if self.finder is None and not c["host"]:
                self.finder = Finder()
            self.engine = Client(self.plat, c["host"], c["port"], key, log=self.log,
                                 server_name=c["server_name"] or None, recv_dir=RECV_DIR,
                                 finder=self.finder, lock_sync=c["lock_sync"],
                                 on_connected=lambda n, ip: self.events.put(("connected", (n, ip))))
            self.log("Zoekt %s..." % (c["host"] or c["server_name"] or "de computer met de muis"))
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
        self._update_tray(self.status.get())

    def stop(self, wait=False):
        engine, thread = self.engine, self.thread
        if engine:
            engine.stop()
            if wait and thread:
                thread.join(3)

    # ---- window ----
    def show(self):
        if self.tray:
            self.tray.set_dock_visible(True)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        if self.tray:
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
        self.stop(wait=True)
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def _instance_listener(self, sock):
        """A second launch of the app connects here: show this window instead."""
        while True:
            try:
                conn, _ = sock.accept()
                conn.close()
                self.events.put(("show", None))
            except OSError:
                return


def acquire_single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(2)
        return s
    except OSError:
        s.close()
        return None


def wake_running_instance():
    try:
        socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=2).close()
        return True
    except OSError:
        return False


def main():
    if "--smoke-test" in sys.argv:  # used by the build scripts
        root = tk.Tk()
        App(root, autostart_launch=False, with_tray=False, first_run_prompt=False)
        root.update()
        tray = create_tray(resource_dir(), lambda: None, lambda: None, lambda: None)
        print("tray:", type(tray).__name__ if tray else "GEEN")
        if tray:
            tray.set_status("test", False, False)
            time.sleep(1)
            tray.stop()
        root.destroy()
        print("updates:", "aan" if updater.available() else "uit (geen sleutel)")
        print("smoke test ok")
        return
    lock = acquire_single_instance()
    if lock is None and wake_running_instance():
        return  # the running copy shows its window
    root = tk.Tk()
    if lock is None:
        root.withdraw()
        messagebox.showinfo(APP_NAME, "mouseshare draait al. Kijk in de menubalk of het systeemvak.")
        return
    App(root, autostart_launch="--autostart" in sys.argv, instance_sock=lock)
    root.mainloop()


if __name__ == "__main__":
    main()
