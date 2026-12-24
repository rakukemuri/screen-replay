"""Check on Windows: the OBS tray icon is removed and OBS's window stays hidden. Does not touch a running OBS.
Starts a throwaway copy of the portable OBS from %TEMP% (no replay buffer, no websocket), then closes it.
Run: .venv\\Scripts\\python.exe tools\\check_tray_icon.py"""
import ctypes
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import obs_controller as oc  # noqa: E402

user32 = ctypes.WinDLL("user32")


def windows(pid):
    out = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(owner))
        if owner.value == pid:
            cls, title = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wintypes.HWND(h), cls, 128)
            user32.GetWindowTextW(wintypes.HWND(h), title, 64)
            out.append((cls.value, title.value, bool(user32.IsWindowVisible(wintypes.HWND(h)))))
        return True

    user32.EnumWindows(proto(cb), 0)
    return out


src = next(Path(oc.APP_DIR).glob("*/bin/64bit/obs64.exe")).parents[2]
tmp = Path(tempfile.mkdtemp(prefix="sr_tray_"))
proc = None
try:
    for d in ("bin", "data", "core", "obs-plugins"):
        if (src / d).is_dir():
            shutil.copytree(src / d, tmp / d)
    (tmp / "portable_mode.txt").write_text("")
    cfg = tmp / "config" / "obs-studio"
    cfg.mkdir(parents=True)
    for n in ("global.ini", "user.ini"):
        (cfg / n).write_text("[General]\nFirstRun=true\nEnableAutoUpdates=false\n[BasicWindow]\nSysTrayEnabled=true\n")
    exe = tmp / "bin" / "64bit" / "obs64.exe"
    proc = subprocess.Popen([str(exe), "--portable", "--multi", "--minimize-to-tray", "--disable-updater"],
                            cwd=str(exe.parent))
    t0, removed, seen = time.monotonic(), [], set()
    while time.monotonic() - t0 < 25 and proc.poll() is None:
        if oc._remove_tray_icon(proc.pid):
            removed.append(round(time.monotonic() - t0, 2))
        seen |= {w for w in windows(proc.pid) if w[2]}
        time.sleep(0.1)
    print("alive after 25 s:", proc.poll() is None)
    print("icon removed at, s:", removed, "(expected: exactly one)")
    print("visible windows seen:", seen or "none", "(expected: none)")
    print("tray helper window:", [w for w in windows(proc.pid) if "Tray" in w[0]])
    print("close requests accepted:", oc._post_close(proc.pid))
    try:
        proc.wait(15)
        print("closed by itself, code", proc.returncode)
    except subprocess.TimeoutExpired:
        print("did NOT close by itself")
finally:
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait(10)
    shutil.rmtree(tmp, ignore_errors=True)
