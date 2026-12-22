"""Windows: run mouseshare with administrator rights, without a UAC prompt each time.

Windows does not let a normal program send input to, or see input in, windows
that run as administrator (Task Manager, installers, admin consoles). So
mouseshare itself has to run elevated. Asking UAC at every start would be
annoying, so we register a scheduled task once ("run with highest
privileges", started on demand only). Starting that task starts mouseshare
elevated without a prompt; Windows allows that because an administrator
created the task.

Creating the task needs administrator rights: the installer does it (it
already runs elevated), or the app asks UAC once when you switch it on.
"""

import os
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

TASK = "mouseshare"
LOGON_TASK = "mouseshare-logon"  # starts mouseshare elevated right at login (autostart)
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def available():
    return sys.platform == "win32"


def is_admin():
    if sys.platform != "win32":
        return False
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def _schtasks(*args):
    return subprocess.run(["schtasks"] + list(args), capture_output=True, text=True,
                          creationflags=NO_WINDOW)


def task_exists(name=TASK):
    return _schtasks("/Query", "/TN", name).returncode == 0


def task_xml(exe, user, arguments="--elevated", logon=False):
    triggers = ("  <Triggers>\n    <LogonTrigger>\n      <Enabled>true</Enabled>\n      <UserId>%s</UserId>\n"
                "    </LogonTrigger>\n  </Triggers>\n" % escape(user)) if logon else ""
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts mouseshare with administrator rights, so it also works in Task Manager and installers. Started by mouseshare itself; no schedule.</Description>
  </RegistrationInfo>
%s  <Principals>
    <Principal id="Author">
      <UserId>%s</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%s</Command>
      <Arguments>%s</Arguments>
    </Exec>
  </Actions>
</Task>
""" % (triggers, escape(user), escape(exe), escape(arguments))


def current_user():
    domain = os.environ.get("USERDOMAIN", "")
    user = os.environ.get("USERNAME", "")
    return "%s\\%s" % (domain, user) if domain else user


def install_task(exe=None, name=TASK, arguments="--elevated", logon=False):
    """Needs administrator rights. Returns (ok, message)."""
    exe = exe or sys.executable
    fd, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(task_xml(exe, current_user(), arguments, logon))
        r = _schtasks("/Create", "/TN", name, "/XML", path, "/F")
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    finally:
        os.remove(path)


def remove_task(name=TASK):
    r = _schtasks("/Delete", "/TN", name, "/F")
    return r.returncode == 0


def run_task(name=TASK):
    return _schtasks("/Run", "/TN", name).returncode == 0


def run_as_admin(args, wait=True):
    """Starts this program again with UAC ("run as administrator"). Returns the
    exit code, or None if you said no to UAC."""
    exe = sys.executable
    arglist = ",".join("'%s'" % a.replace("'", "''") for a in args) or "''"
    cmd = ("$p = Start-Process -FilePath '%s' -ArgumentList %s -Verb RunAs -PassThru%s; "
           "exit $p.ExitCode" % (exe.replace("'", "''"), arglist, " -Wait" if wait else ""))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0 and "cancel" in (r.stderr or "").lower():
        return None
    return r.returncode
