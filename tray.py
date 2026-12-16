"""Menu bar icon (Mac) / system tray icon (Windows).

Callbacks may arrive on another thread (Windows); the app forwards them to
the Tk thread itself. Every method here must be called from the Tk thread.
"""

import sys
import threading

from i18n import T


def create_tray(icon_dir, on_show, on_toggle, on_quit, on_update=None):
    """Returns a tray object, or None if this system has none available."""
    try:
        if sys.platform == "darwin":
            return MacTray(icon_dir, on_show, on_toggle, on_quit, on_update)
        return PystrayTray(icon_dir, on_show, on_toggle, on_quit, on_update)  # Windows, Linux
    except Exception:
        import traceback
        traceback.print_exc()
    return None


class MacTray:
    def __init__(self, icon_dir, on_show, on_toggle, on_quit, on_update=None):
        import os

        import AppKit
        from Foundation import NSObject

        self.ak = AppKit

        class Target(NSObject):
            def show_(self, sender):
                on_show()

            def toggle_(self, sender):
                on_toggle()

            def quit_(self, sender):
                on_quit()

            def update_(self, sender):
                if on_update:
                    on_update()

        self.target = Target.alloc().init()
        bar = AppKit.NSStatusBar.systemStatusBar()
        self.item = bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        image = AppKit.NSImage.alloc().initWithContentsOfFile_(os.path.join(icon_dir, "menubar.png"))
        image.setSize_((22, 22))
        image.setTemplate_(True)  # macOS colours it for light/dark menu bars
        self.item.button().setImage_(image)
        self.item.button().setToolTip_("mouseshare")

        menu = AppKit.NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        self.status_item = self._add(menu, T("Gestopt"), None)
        self.status_item.setEnabled_(False)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        self._add(menu, T("Venster tonen…"), "show:")
        self.toggle_item = self._add(menu, T("Start"), "toggle:")
        if on_update:
            self._add(menu, T("Zoeken naar updates…"), "update:")
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        self._add(menu, T("mouseshare afsluiten"), "quit:", key="q")
        self.item.setMenu_(menu)

    def _add(self, menu, title, action, key=""):
        item = self.ak.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
        if action:
            item.setTarget_(self.target)
        menu.addItem_(item)
        return item

    def set_status(self, text, running, connected):
        self.status_item.setTitle_(_short(text, 60))
        self.toggle_item.setTitle_(T("Stop") if running else T("Start"))
        self.item.button().setAppearsDisabled_(not connected)
        self.item.button().setToolTip_("mouseshare: " + text)

    def notify(self, title, text):
        try:
            import UserNotifications as UN
            center = UN.UNUserNotificationCenter.currentNotificationCenter()
            if not getattr(self, "_asked", False):
                self._asked = True  # macOS asks the user once whether mouseshare may notify
                center.requestAuthorizationWithOptions_completionHandler_(
                    UN.UNAuthorizationOptionAlert | UN.UNAuthorizationOptionSound, lambda ok, err: None)
            content = UN.UNMutableNotificationContent.alloc().init()
            content.setTitle_(title)
            content.setBody_(text)
            import uuid
            req = UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(uuid.uuid4().hex, content, None)
            center.addNotificationRequest_withCompletionHandler_(req, None)
        except Exception:
            import subprocess
            script = 'display notification %s with title %s' % (_applescript_str(text), _applescript_str(title))
            subprocess.Popen(["osascript", "-e", script])

    def set_dock_visible(self, visible):
        app = self.ak.NSApplication.sharedApplication()
        app.setActivationPolicy_(
            self.ak.NSApplicationActivationPolicyRegular if visible
            else self.ak.NSApplicationActivationPolicyAccessory)
        if visible:
            app.activateIgnoringOtherApps_(True)

    def stop(self):
        self.ak.NSStatusBar.systemStatusBar().removeStatusItem_(self.item)


class PystrayTray:
    def __init__(self, icon_dir, on_show, on_toggle, on_quit, on_update=None):
        import os

        import pystray
        from PIL import Image, ImageEnhance

        base = Image.open(os.path.join(icon_dir, "icon.png")).convert("RGBA").resize((64, 64), Image.LANCZOS)
        grey = ImageEnhance.Color(base).enhance(0.0)
        grey.putalpha(base.getchannel("A").point(lambda a: a * 0.6))
        self.images = {True: base, False: grey}
        self.status = T("Gestopt")
        self.running = False
        item = pystray.MenuItem
        items = [
            item(lambda i: _short(self.status, 60), None, enabled=False),
            pystray.Menu.SEPARATOR,
            item(T("Venster tonen"), lambda: on_show(), default=True),
            item(lambda i: T("Stop") if self.running else T("Start"), lambda: on_toggle()),
        ]
        if on_update:
            items.append(item(T("Zoeken naar updates…"), lambda: on_update()))
        items += [pystray.Menu.SEPARATOR, item(T("mouseshare afsluiten"), lambda: on_quit())]
        menu = pystray.Menu(*items)
        self.icon = pystray.Icon("mouseshare", grey, "mouseshare", menu)
        threading.Thread(target=self.icon.run, daemon=True).start()

    def set_status(self, text, running, connected):
        self.status = text
        self.running = running
        self.icon.icon = self.images[connected]
        self.icon.title = _short("mouseshare: " + text, 120)  # Windows limit is 127
        self.icon.update_menu()

    def notify(self, title, text):
        try:
            self.icon.notify(text, title)
        except Exception:
            import traceback
            traceback.print_exc()

    def set_dock_visible(self, visible):
        pass  # the window shows in the taskbar by itself

    def stop(self):
        self.icon.stop()


def _applescript_str(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _short(text, n):
    return text if len(text) <= n else text[: n - 1] + "…"
