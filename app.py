"""mouseshare desktop app: settings window + background engine.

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
VERSION = "1.0.0"
FROZEN = getattr(sys, "frozen", False)
INSTANCE_PORT = 24851  # localhost-only lock so the app runs once


def data_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.expanduser("~/Library/Application Support")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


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

from mouseshare import Client, Server, load_platform, local_ip  # noqa: E402
from net import DEFAULT_PORT, derive_key  # noqa: E402

CONFIG_PATH = os.path.join(data_dir(), "config.json")
EDGES = [("rechts", "right"), ("links", "left"), ("boven", "top"), ("onder", "bottom")]
DEFAULTS = {"role": "server", "edge": "right", "host": "", "swap": True,
            "invert_scroll": False, "key": "", "port": DEFAULT_PORT}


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
    def __init__(self, root, autostart_launch):
        self.root = root
        self.plat = load_platform()
        self.cfg = load_config()
        self.engine = None
        self.thread = None
        self.events = queue.Queue()

        root.title(APP_NAME)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::ReopenApplication", self.show)
            root.createcommand("::tk::mac::Quit", self.quit)
        elif FROZEN:
            try:
                root.iconbitmap(os.path.join(sys._MEIPASS, "assets", "icon.ico"))
            except (tk.TclError, AttributeError):
                pass

        self._build()
        self._on_role()
        root.after(100, self._poll)

        if autostart_launch and self.cfg["key"]:
            self.start()
            root.after(300, root.iconify)

    # ---- layout ----
    def _build(self):
        c = self.cfg
        f = ttk.Frame(self.root, padding=18)
        f.grid(sticky="nsew")
        f.columnconfigure(1, weight=1)
        row = 0

        ttk.Label(f, text="mouseshare", font=("", 18, "bold")).grid(row=row, column=0, columnspan=2, sticky="w")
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
        ttk.Label(s, text="De andere computer staat:").grid(row=0, column=0, sticky="w")
        self.edge = tk.StringVar(value=dict((v, k) for k, v in EDGES)[c["edge"]])
        ttk.Combobox(s, textvariable=self.edge, values=[k for k, _ in EDGES], state="readonly",
                     width=10).grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(s, text="Vul op de andere computer dit IP-adres in:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ip = ttk.Entry(s, width=16, font=("", 13, "bold"))
        ip.insert(0, local_ip())
        ip.configure(state="readonly")
        ip.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0))
        self.swap = tk.BooleanVar(value=c["swap"])
        ttk.Checkbutton(s, text="Cmd en Ctrl omwisselen tussen Mac en Windows",
                        variable=self.swap).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.invert = tk.BooleanVar(value=c["invert_scroll"])
        ttk.Checkbutton(s, text="Scrollrichting omdraaien op de andere computer",
                        variable=self.invert).grid(row=3, column=0, columnspan=2, sticky="w")

        # client options
        self.client_box = cl = ttk.Frame(f, padding=(0, 12, 0, 0))
        cl.grid(row=row, column=0, columnspan=2, sticky="ew")
        ttk.Label(cl, text="IP-adres van de computer met de muis:").grid(row=0, column=0, sticky="w")
        self.host = tk.StringVar(value=c["host"])
        ttk.Entry(cl, textvariable=self.host, width=18).grid(row=0, column=1, sticky="w", padx=(8, 0))
        row += 1

        ttk.Label(f, text="Wachtwoord (hetzelfde op beide computers):").grid(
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

        buttons = ttk.Frame(f)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.start_btn = ttk.Button(buttons, text="Start", command=self.toggle)
        self.start_btn.pack(side="left")
        ttk.Button(buttons, text="Afsluiten", command=self.quit).pack(side="right")
        row += 1

        self.status = tk.StringVar(value="Gestopt.")
        ttk.Label(f, textvariable=self.status, wraplength=420, font=("", 11, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(12, 4))
        row += 1
        self.log_box = tk.Text(f, height=6, width=60, state="disabled", relief="flat",
                               font=("Menlo" if sys.platform == "darwin" else "Consolas", 10))
        self.log_box.grid(row=row, column=0, columnspan=2, sticky="ew")
        row += 1
        ttk.Label(f, foreground="gray",
                  text="Sneltoets Ctrl+Alt+Shift+L: direct naar het andere scherm en terug.").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.inputs = [child for frame in (box, s, cl) for child in frame.winfo_children()]

    def _on_role(self):
        if self.role.get() == "server":
            self.client_box.grid_remove()
            self.server_box.grid()
        else:
            self.server_box.grid_remove()
            self.client_box.grid()

    def _on_autostart(self):
        try:
            Autostart.set(self.autostart.get())
        except OSError as e:
            messagebox.showerror(APP_NAME, "Automatisch starten instellen lukte niet:\n%s" % e)

    # ---- log / status (engine threads -> Tk thread) ----
    def log(self, text):
        self.events.put(("log", text))

    def _poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self.status.set(data)
                    self.log_box.configure(state="normal")
                    self.log_box.insert("end", time.strftime("%H:%M:%S ") + data + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                    print(data)
                elif kind == "stopped":
                    self.engine = self.thread = None
                    self._set_running(False)
                    if data:
                        self.status.set(data)
                        messagebox.showerror(APP_NAME, data)
                    else:
                        self.status.set("Gestopt.")
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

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

    def start(self):
        c = self.cfg
        c["role"] = self.role.get()
        c["edge"] = dict(EDGES)[self.edge.get()]
        c["host"] = self.host.get().strip()
        c["swap"] = self.swap.get()
        c["invert_scroll"] = self.invert.get()
        pw = self.password.get()
        if pw:
            if len(pw) < 8:
                messagebox.showwarning(APP_NAME, "Kies een wachtwoord van minstens 8 tekens.")
                return
            c["key"] = derive_key(pw).hex()
            self.password.set("")
            self.pw_hint.configure(text="opgeslagen; leeg laten = zo houden")
        if not c["key"]:
            messagebox.showwarning(APP_NAME, "Vul een wachtwoord in (hetzelfde op beide computers).")
            return
        if c["role"] == "client" and not c["host"]:
            messagebox.showwarning(APP_NAME, "Vul het IP-adres van de computer met de muis in.")
            return
        save_config(c)

        missing = self.plat.ensure_permissions(capture=c["role"] == "server")
        if missing:
            messagebox.showinfo(
                APP_NAME,
                "macOS moet mouseshare eerst toestemming geven.\n\n"
                "Zet mouseshare aan bij Systeeminstellingen > Privacy en beveiliging > %s.\n\n"
                "Sluit mouseshare daarna af en open het opnieuw." % " en ".join(missing))
            self.plat.open_permission_settings()
            return

        key = bytes.fromhex(c["key"])
        if c["role"] == "server":
            self.engine = Server(self.plat, c["edge"], key, c["port"], swap=c["swap"],
                                 invert_scroll=c["invert_scroll"], log=self.log)
        else:
            self.engine = Client(self.plat, c["host"], c["port"], key, log=self.log)
            self.log("Zoekt %s..." % c["host"])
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

    def stop(self, wait=False):
        engine, thread = self.engine, self.thread
        if engine:
            engine.stop()
            if wait and thread:
                thread.join(3)

    # ---- window ----
    def show(self):
        self.root.deiconify()
        self.root.lift()

    def on_close(self):
        if self.engine:
            self.root.iconify()  # keep sharing in the background
        else:
            self.quit()

    def quit(self):
        self.stop(wait=True)
        self.root.destroy()


def acquire_single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def main():
    if "--smoke-test" in sys.argv:  # used by the build scripts
        root = tk.Tk()
        App(root, autostart_launch=False)
        root.update()
        root.destroy()
        print("smoke test ok")
        return
    lock = acquire_single_instance()
    root = tk.Tk()
    if lock is None:
        root.withdraw()
        messagebox.showinfo(APP_NAME, "mouseshare draait al. Kijk in het Dock of de taakbalk.")
        return
    App(root, autostart_launch="--autostart" in sys.argv)
    root.mainloop()


if __name__ == "__main__":
    main()
