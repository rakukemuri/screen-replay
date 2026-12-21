"""Start with Windows: a value in HKCU\\...\\Run that launches the program hidden in the tray (--tray).
The registry is the only source of truth, so the setting follows what the user sees in Task Manager > Startup"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger("screen_replay")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Screen Replay"
TRAY_ARG = "--tray"


def command() -> str:
    """What Windows runs at sign-in: the installed exe, or pythonw.exe main.py when run from source"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}" {TRAY_ARG}'
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"  # no console window at sign-in
    main = Path(__file__).resolve().with_name("main.py")
    return f'"{exe}" "{main}" {TRAY_ARG}'


def is_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, VALUE)
        return bool(val)
    except OSError:
        return False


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
    log.info("Start with Windows: %s", "on" if on else "off")


def refresh() -> None:
    """Keeps the command up to date if the program was moved or reinstalled to another folder"""
    try:
        if is_enabled():
            set_enabled(True)
    except OSError as e:
        log.warning("Could not update the startup entry: %s", e)
