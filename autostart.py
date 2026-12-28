"""Start with Windows: a value in HKCU\\...\\Run that launches the program hidden in the tray (--tray).
The registry is the only source of truth, so the setting follows what the user sees in Task Manager > Startup"""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

log = logging.getLogger("screen_replay")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # Task Manager's switch
VALUE = "Screen Replay"
TRAY_ARG = "--tray"
ENABLE_ARG = "--enable-autostart"  # the installer's checkbox: switches it on and exits


def command() -> str:
    """What Windows runs at sign-in: the installed exe, or pythonw.exe main.py when run from source"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" {TRAY_ARG}'
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"  # no console window at sign-in
    main = Path(__file__).resolve().with_name("main.py")
    return f'"{exe}" "{main}" {TRAY_ARG}'


def _read(key: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, VALUE)[0]
    except OSError:
        return None


def is_enabled() -> bool:
    if sys.platform != "win32" or not _read(RUN_KEY):
        return False
    mark = _read(APPROVED_KEY)  # Task Manager leaves the entry in place and marks it: odd first byte = disabled
    return not (isinstance(mark, bytes) and mark and mark[0] % 2)


def set_enabled(on: bool) -> None:
    if sys.platform != "win32":
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, VALUE)
            except FileNotFoundError:
                pass
    if on and not is_enabled():  # it was switched off in Task Manager
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
    log.info("Start with Windows: %s", "on" if on else "off")


def refresh() -> None:
    """Keeps the command up to date if the program was moved or reinstalled to another folder. While the copy in the
    command is still there it stays: starting a second copy must not take its place"""
    try:
        if is_enabled() and not all(Path(p).exists() for p in re.findall(r'"([^"]+)"', str(_read(RUN_KEY)))):
            set_enabled(True)
    except OSError as e:
        log.warning("Could not update the startup entry: %s", e)
