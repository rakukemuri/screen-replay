"""Launching, pre-configuring and setting up portable OBS Studio via obs-websocket v5

The module does not depend on the GUI. Typical usage:

    import obs_controller
    ctrl = obs_controller.get_controller()
    ctrl.start()          # write configs, launch OBS, configure it, start the buffer
"""
from __future__ import annotations

import configparser
import copy
import ctypes
import io
import json
import logging
import math
import os
import sys
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import tomllib
import uuid
from pathlib import Path
from typing import Any

import obsws_python as obsws
from obsws_python.error import OBSSDKRequestError

log = logging.getLogger("screen_replay.obs")
# obsws-python logs a traceback on every failed attempt, we do not need that
logging.getLogger("obsws_python").setLevel(logging.CRITICAL)

# installed build (PyInstaller): data lives next to Screen Replay.exe, not in the bundle
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
OBS_EXE_NAME = "obs64.exe"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# default folders: "SCREEN REPLAY" in the Videos folder of the current Windows user (see resolve_path)
DEFAULT_CLIPS_DIR = "%VIDEOS%/SCREEN REPLAY/Recordings"
DEFAULT_EDITS_DIR = "%VIDEOS%/SCREEN REPLAY/Edited"
USER_SETTINGS = APP_DIR / "settings.json"  # values changed from the GUI, applied on top of config.toml
DISPLAY_SOURCE = "Replay Display"
DESKTOP_AUDIO_SOURCE = "Replay Desktop Audio"
MIC_SOURCE = "Replay Microphone"
PROBE_SOURCE = "Replay Device Probe"
DISCORD_SOURCE = "Replay Discord"
DISCORD_WINDOW = "Discord:Chrome_WidgetWin_1:Discord.exe"  # matched by exe name (priority 2)

# Audio tracks in every recording: 1 = full mix (what normal players play), then each source separately,
# so the editor can change their volumes after the fact
TRACK_MIX, TRACK_SYSTEM, TRACK_MIC, TRACK_DISCORD = 1, 2, 3, 4
TRACK_NAMES = {TRACK_MIX: "Mix", TRACK_SYSTEM: "System", TRACK_MIC: "Microphone", TRACK_DISCORD: "Discord"}
AUDIO_KBPS = 160

# The password shipped in config.toml is the same in every copy of the program, and obs-websocket accepts
# connections from the local network too. It is replaced by a random one on the first start (settings.json)
PUBLIC_PASSWORD = "ChangeMe_Replay_4455"
config_error = ""  # why config.toml could not be read at the last load_config() ("" = it was fine)

DEFAULT_CONFIG: dict[str, Any] = {
    "obs": {
        "dir": "obs",
        "profile": "ReplayCapture",
        "collection": "ReplayCapture",
        "scene": "Replay",
        "connect_timeout": 30,
    },
    "websocket": {"host": "127.0.0.1", "port": 4465, "password": PUBLIC_PASSWORD},
    "capture": {"monitor": 0, "monitor_id": "", "method": "wgc", "capture_cursor": True, "desktop_audio": True,
                "microphone": False,
                "desktop_device": "default", "mic_device": "default",
                "discord": True, "discord_app": DISCORD_WINDOW,  # the app recorded on its own track
                "system_volume": 100, "mic_volume": 100, "discord_volume": 100},
    "video": {"fps": 60, "output_width": 1920, "output_height": 1080, "scale_filter": "bilinear"},
    "encoder": {
        "codec": "h264",
        "rate_control": "VBR",
        "quality": "",          # "mbps40" etc., written by Settings > Quality; empty = never chosen
        "cqp": 23,              # only for rate_control = "CQP"
        "preset": "p2",
        "bitrate_kbps": 0,      # 0 = by the size of the recorded picture, see record_kbps()
        "keyframe_sec": 1,
        "x264_preset": "ultrafast",
    },
    "replay": {
        "buffer_seconds": 1200,
        "ram_safety_factor": 1.3,
        "clips_dir": DEFAULT_CLIPS_DIR,
        "keep_full_replay": False,
        "on_busy": "reject",
        "queue_timeout": 300,
        "save_timeout": 30,
        "ffmpeg_path": "ffmpeg/ffmpeg.exe",
    },
    "naming": {"clip": "{YYYY}.{MM}.{DD}_{hh}-{mm}_clip", "edited": "{YYYY}.{MM}.{DD}_{hh}-{mm}_edited"},
    "gui": {"default_minutes": 5, "edits_dir": DEFAULT_EDITS_DIR, "hotkey": "alt+f10", "theme": "dark",
            "precise_cut": True},
}

# NVENC candidates in order of preference: new texture encoders first (OBS 31+),
# then jim_nvenc (OBS 27-30, also texture-based), then CUDA and the old ffmpeg variant
NVENC_CANDIDATES: dict[str, list[str]] = {
    "h264": ["obs_nvenc_h264_tex", "jim_nvenc", "obs_nvenc_h264_cuda", "ffmpeg_nvenc"],
    "hevc": ["obs_nvenc_hevc_tex", "jim_hevc_nvenc", "obs_nvenc_hevc_cuda", "ffmpeg_hevc_nvenc"],
    "av1": ["obs_nvenc_av1_tex", "jim_av1_nvenc", "obs_nvenc_av1_cuda"],
}
X264_ID = "obs_x264"

# frame rates offered in Settings, limited by the refresh rate of the display (GitHub issue 2)
FPS_CHOICES = (30, 60, 75, 120, 144, 165, 240)

# "Generic PnP Monitor: 2560x1440 @ 0,0" (how OBS labels monitors in its list)
MONITOR_RE = re.compile(r"(\d+)\s*x\s*(\d+)\s*@\s*(-?\d+)\s*,\s*(-?\d+)")


class ObsError(RuntimeError):
    pass


class ObsNotConnected(ObsError):
    pass


class ObsSafeMode(ObsError):
    """OBS started in Safe Mode (or is waiting on its "unclean shutdown" prompt): websocket is off"""
    pass


# OBS 30+ marks every run with a file in config/obs-studio/.sentinel and deletes it on a clean exit.
# A leftover file (OBS was killed or crashed) makes the next start ask "Launch in Safe Mode?", and Safe
# Mode disables obs-websocket. OBS 33 ignores --disable-shutdown-check, so the files are removed by us
SENTINEL_DIR = ".sentinel"
SENTINEL_PREFIX = "run_"
SAFE_MODE_RESTARTS = 2
SAFE_MODE_PROMPT_WAIT = 4.0  # s: if the prompt is still open after this, OBS is restarted


# ---------------------------------------------------------------------------
# Program config
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, override: dict) -> dict:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: str | os.PathLike | None = None) -> dict:
    path = Path(path) if path else APP_DIR / "config.toml"
    global config_error
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    config_error = ""
    if path.exists():
        try:
            with open(path, "rb") as f:
                _deep_merge(cfg, tomllib.load(f))
        except (OSError, ValueError) as e:  # a typo in config.toml must not keep the program from starting
            config_error = f"{path.name}: {e}"
            log.warning("Could not read %s, using default settings: %s", path.name, e)
    else:
        log.warning("File %s not found, using default settings", path)
    try:
        _deep_merge(cfg, _read_user_settings())
    except OSError as e:
        log.warning("Could not read %s: %s", USER_SETTINGS.name, e)
    _keep_old_folders(cfg)
    _own_password(cfg)
    return cfg


def _keep_old_folders(cfg: dict) -> None:
    """Up to 1.0.3 the default folders were inside the program folder. If clips are already there and the
    folders were never changed, they stay in use, so an update does not empty the gallery"""
    old = {("replay", "clips_dir"): (DEFAULT_CLIPS_DIR, "Recordings"),
           ("gui", "edits_dir"): (DEFAULT_EDITS_DIR, "Edited")}
    if not any((APP_DIR / name).is_dir() and any((APP_DIR / name).iterdir()) for _, name in old.values()):
        return
    for (section, key), (default, name) in old.items():
        if cfg[section][key] == default:
            cfg[section][key] = name


_session_password = ""  # generated in this run: load_config() is called many times and must always give the same one


def _own_password(cfg: dict) -> None:
    """Replaces the public placeholder password by a random one, kept in settings.json. OBS gets it from
    prepare_configs() at its next start (a leftover copy of our OBS is always restarted)"""
    global _session_password
    ws = cfg.get("websocket")
    if not isinstance(ws, dict) or ws.get("password") != PUBLIC_PASSWORD:
        return
    with _settings_lock:
        if not _session_password:
            _session_password = secrets.token_urlsafe(18)
            try:
                save_user_settings({"websocket": {"password": _session_password}})
                log.info("Generated a private obs-websocket password (saved in %s)", USER_SETTINGS.name)
            except OSError as e:
                log.warning("Could not save the new obs-websocket password, it works until the program is closed: %s", e)
        ws["password"] = _session_password


_settings_lock = threading.RLock()  # settings.json is read and written from several threads
_settings_kept = False              # the copy of the last good settings.json is made once per run


def _beside_settings(suffix: str) -> Path:
    return USER_SETTINGS.with_name(USER_SETTINGS.name + suffix)


def replace_file(src: Path, dst: Path) -> None:
    """os.replace() that waits a little while another program (antivirus, backup) holds dst"""
    for left in range(9, -1, -1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.05)


def _read_user_settings() -> dict:
    """settings.json, {} if there is none. A damaged one (power loss, a typo made by hand) is put aside as
    settings.json.broken and the last good copy takes its place. OSError: the file is there but cannot be read
    now, so it must not be overwritten either"""
    with _settings_lock:
        for left in range(4, -1, -1):
            try:
                raw = USER_SETTINGS.read_bytes()
                break
            except FileNotFoundError:
                return {}
            except OSError:
                if not left:
                    raise
                time.sleep(0.05)
        try:
            return _settings_dict(raw)
        except ValueError as e:
            log.warning("%s is damaged (%s), using its last good copy", USER_SETTINGS.name, e)
        good, data = _beside_settings(".bak"), {}
        try:
            data = _settings_dict(good.read_bytes())
        except (OSError, ValueError) as e:
            log.warning("There is no good copy of %s, default settings are used: %s", USER_SETTINGS.name, e)
        try:
            replace_file(USER_SETTINGS, _beside_settings(".broken"))
            if data:
                shutil.copyfile(good, USER_SETTINGS)
        except OSError as e:
            log.warning("Could not put the damaged %s aside: %s", USER_SETTINGS.name, e)
        return data


def _settings_dict(raw: bytes) -> dict:
    data = json.loads(raw.decode("utf-8-sig"))  # Notepad may have added a BOM
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


def save_user_settings(updates: dict) -> None:
    """Merges GUI changes into settings.json (config.toml stays untouched). OSError if it cannot be written"""
    global _settings_kept
    with _settings_lock:
        data = _read_user_settings()
        if data and not _settings_kept:
            _beside_settings(".bak").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            _settings_kept = True
        _deep_merge(data, copy.deepcopy(updates))
        tmp = USER_SETTINGS.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())  # otherwise a power loss right after the swap can leave an empty file
        replace_file(tmp, USER_SETTINGS)


def app_exe(window: str) -> str:
    """The exe name of an OBS window id "title:class:exe" (OBS writes ":" inside parts as "#3A")"""
    return window.rsplit(":", 1)[-1].replace("#3A", ":") if window else ""


def app_name(window: str) -> str:
    """The app recorded on its own track, as it is called on the screen"""
    name = re.sub(r"\.exe$", "", app_exe(window), flags=re.IGNORECASE)
    return "Discord" if name.lower() in ("", "discord") else name


def videos_dir() -> Path:
    """The Videos folder of the current user as Windows knows it: any account name, also when the folder was
    moved to another drive or to OneDrive"""
    if os.name == "nt":
        try:
            folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
                uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC").bytes_le)  # FOLDERID_Videos
            get = ctypes.windll.shell32.SHGetKnownFolderPath
            get.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            get.restype = ctypes.c_long
            free = ctypes.windll.ole32.CoTaskMemFree
            free.argtypes, free.restype = [ctypes.c_void_p], None
            out = ctypes.c_void_p()
            hr = get(folder_id, 0, None, ctypes.byref(out))
            path = ctypes.wstring_at(out.value) if hr == 0 and out.value else ""
            free(out)
            if path:
                return Path(path)
        except (OSError, AttributeError) as e:
            log.warning("Could not get the Videos folder from Windows: %s", e)
    return Path.home() / "Videos"


def resolve_path(p: str | os.PathLike) -> Path:
    """Supports ~, %VIDEOS% (the user's Videos folder) and %ENV% / $ENV variables; relative paths are
    relative to the program folder"""
    p = str(p)
    if p.upper().startswith("%VIDEOS%"):
        p = str(videos_dir()) + p[len("%VIDEOS%"):]
    p = Path(os.path.expandvars(os.path.expanduser(p)))
    return p if p.is_absolute() else (APP_DIR / p).resolve()


_bad_dirs: set[str] = set()  # folders already reported to the log


def usable_dir(configured: str | os.PathLike, default: str) -> Path:
    """The folder from the settings, created when needed. While it is not available (an unplugged drive, no rights)
    the default one is used, so the program goes on recording and no clip is lost"""
    error: OSError | None = None
    for p in (configured, default):
        d = resolve_path(p)
        try:
            d.mkdir(parents=True, exist_ok=True)
            _bad_dirs.discard(str(d))
            return d
        except OSError as e:
            error = error or e
            if str(d) not in _bad_dirs:
                _bad_dirs.add(str(d))
                log.warning("Folder %s is not available: %s", d, e)
    raise error


def check_folder(folder: Path) -> None:
    """Raises OSError when files cannot be written to the folder"""
    folder.mkdir(parents=True, exist_ok=True)
    probe = folder / f".screen_replay_{os.getpid()}.tmp"
    probe.touch()
    try:
        probe.unlink()
    except OSError as e:  # an antivirus looks at it: the folder is fine
        log.debug("Could not delete %s: %s", probe, e)


def clips_dir(cfg: dict) -> Path:
    return usable_dir(cfg["replay"]["clips_dir"], DEFAULT_CLIPS_DIR)


def edits_dir(cfg: dict) -> Path:
    return usable_dir(cfg["gui"]["edits_dir"], DEFAULT_EDITS_DIR)


def is_inside(path: str | None, folder: Path) -> bool:
    """A file path is somewhere in the folder ("OBS 2" next to "OBS" is another folder)"""
    root = os.path.normcase(str(folder)).rstrip("\\/") + os.sep
    return bool(path) and os.path.normcase(path).startswith(root)


def find_obs_dir(configured: str | os.PathLike) -> Path:
    """OBS folder from config.toml, or if it has no obs64.exe - the first matching folder next to the program
    (for example an unpacked OBS-Studio-33.0.3-Windows-x64 archive)"""
    p = resolve_path(configured)
    if (p / "bin" / "64bit" / OBS_EXE_NAME).exists():
        return p
    for cand in sorted(APP_DIR.iterdir()):
        if cand.name.endswith((".unpack", ".removing")):  # half-unpacked / half-deleted copies
            continue
        if cand.is_dir() and (cand / "bin" / "64bit" / OBS_EXE_NAME).exists():
            log.info("Folder %s not found, using OBS from %s", p.name, cand.name)
            return cand
    return p


def record_kbps(cfg: dict, screen: tuple[int, int] | None = None) -> int:
    """Bitrate of the recording. Until the user has chosen one: 20 Mbit/s up to Full HD, 40 Mbit/s above.
    It is the recorded picture that counts, not the display. screen = size of the display, if it is known"""
    chosen = int(cfg["encoder"]["bitrate_kbps"])
    if chosen > 0:
        return chosen
    if not screen:
        mon = pick_windows_monitor(int(cfg["capture"]["monitor"]))
        screen = (mon["width"], mon["height"]) if mon else (1920, 1080)
    w, h = compute_output_size(*screen, int(cfg["video"]["output_width"]), int(cfg["video"]["output_height"]))
    return 20000 if w * h <= 1920 * 1080 else 40000


def estimate_buffer_mb(cfg: dict, screen: tuple[int, int] | None = None) -> int:
    """Buffer memory limit in MB: bitrate (video + audio) * duration * safety factor"""
    rp = cfg["replay"]
    kbps = record_kbps(cfg, screen) + AUDIO_KBPS * len(TRACK_NAMES)
    mb = kbps * 1000 / 8 * float(rp["buffer_seconds"]) / (1024 * 1024) * float(rp["ram_safety_factor"])
    return int(math.ceil(mb / 64.0) * 64)


def total_ram_mb() -> int | None:
    """Installed RAM; if the BIOS does not report it, the RAM usable by Windows
    (smaller: without the part reserved for hardware such as an integrated GPU)"""
    if os.name != "nt":
        return None

    kb = ctypes.c_ulonglong()
    if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)) and kb.value:
        return int(kb.value // 1024)

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(st)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return int(st.ullTotalPhys // (1024 * 1024))
    return None


# ---------------------------------------------------------------------------
# Windows: DPI, monitors, processes
# ---------------------------------------------------------------------------

def enable_dpi_awareness() -> None:
    """So that Windows reports real monitor pixels instead of scaled ones"""
    if os.name != "nt":
        return
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def list_monitors() -> list[dict]:
    if os.name != "nt":
        return []
    from ctypes import wintypes

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32),
        ]

    result: list[dict] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                   ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def _cb(hmon, _hdc, _rect, _lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            result.append({
                "name": info.szDevice, "x": r.left, "y": r.top,
                "width": r.right - r.left, "height": r.bottom - r.top,
                "primary": bool(info.dwFlags & 1), "hz": _refresh_rate(info.szDevice),
            })
        return True

    callback = proc_type(_cb)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, callback, 0)
    return result


def screen_names() -> list[str]:
    return sorted(m["name"] for m in list_monitors())


def _refresh_rate(device: str) -> int:
    """Current refresh rate of a display in Hz, 0 if unknown"""
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):  # the display variant of the union
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
            ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG), ("dmDisplayOrientation", wintypes.DWORD),
            ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
            ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
            ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
            ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
        ]

    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(dm)
    if not ctypes.windll.user32.EnumDisplaySettingsW(device, -1, ctypes.byref(dm)):  # -1 = the current mode
        return 0
    return clean_hz(int(dm.dmDisplayFrequency))


def clean_hz(hz: int) -> int:
    """Windows cuts fractional rates down: 59.94 Hz is reported as 59, 143.9 as 143"""
    if hz <= 1:  # 0 and 1 mean "hardware default"
        return 0
    return next((n for n in (*FPS_CHOICES, 100, 180) if n - hz == 1), hz)


def display_hz(index: int, obs_names: list[str] | None = None) -> int:
    """Refresh rate of the display picked in Settings (0 = primary), 0 if unknown. OBS lists displays in its
    own order, so with its names the display is found by position"""
    if index >= 1 and obs_names and index <= len(obs_names):
        m = MONITOR_RE.search(obs_names[index - 1])
        if m:
            pos = (int(m.group(3)), int(m.group(4)))
            hit = next((d for d in list_monitors() if (d["x"], d["y"]) == pos), None)
            if hit:
                return hit["hz"]
    mon = pick_windows_monitor(index)
    return mon["hz"] if mon else 0


def display_size(index: int, obs_names: list[str] | None = None) -> tuple[int, int] | None:
    """Size of the display picked in Settings, None if unknown"""
    if index >= 1 and obs_names and index <= len(obs_names):
        m = MONITOR_RE.search(obs_names[index - 1])
        if m:
            return int(m.group(1)), int(m.group(2))
    mon = pick_windows_monitor(index)
    return (mon["width"], mon["height"]) if mon else None


def fps_choices(hz: int, current: int) -> list[int]:
    """Frame rates offered for a display: 30, 60, the usual ones up to its refresh rate and that rate itself.
    The saved value always stays in the list"""
    return sorted({30, 60, current} | {f for f in FPS_CHOICES if f <= hz} | ({hz} if hz >= 30 else set()))


def wgc_capped() -> bool:
    """Before Windows 11 24H2 (build 26100) Windows Graphics Capture gives about 60 frames per second at most"""
    return os.name == "nt" and sys.getwindowsversion().build < 26100


def pick_windows_monitor(index: int) -> dict | None:
    mons = list_monitors()
    if not mons:
        return None
    if index >= 1 and index <= len(mons):
        return mons[index - 1]
    return next((m for m in mons if m["primary"]), mons[0])


def find_obs_pids() -> list[int]:
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {OBS_EXE_NAME}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, errors="ignore", creationflags=CREATE_NO_WINDOW, timeout=10,
        ).stdout
    except Exception as e:
        log.debug("tasklist failed: %s", e)
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == OBS_EXE_NAME and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


# ---------------------------------------------------------------------------
# Job Object: child processes are killed by Windows if this program dies or is killed
# ---------------------------------------------------------------------------

_job_handle = None
_job_lock = threading.Lock()


def _get_job():
    """Creates (once) a job object with KILL_ON_JOB_CLOSE. Its handle lives as long as this
    process, so when Python exits for any reason (crash, Task Manager) Windows kills every
    process assigned to the job"""
    global _job_handle
    if os.name != "nt":
        return None
    with _job_lock:
        if _job_handle is not None:
            return _job_handle
        from ctypes import wintypes

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            log.warning("CreateJobObject failed: %d", ctypes.get_last_error())
            return None
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            log.warning("SetInformationJobObject failed: %d", ctypes.get_last_error())
            return None
        _job_handle = job
        return job


def bind_to_program_lifetime(pid: int) -> bool:
    """Puts a child process (and every process it starts later) into the kill-on-close job"""
    job = _get_job()
    if not job:
        return False
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(0x0100 | 0x0001, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if not h:
        log.debug("OpenProcess(%d) failed: %d", pid, ctypes.get_last_error())
        return False
    try:
        ok = bool(k32.AssignProcessToJobObject(job, h))
        if not ok:
            log.debug("AssignProcessToJobObject(%d) failed: %d", pid, ctypes.get_last_error())
        return ok
    finally:
        k32.CloseHandle(h)


def process_path(pid: int) -> str | None:
    if os.name != "nt":
        return None
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return None
    finally:
        k32.CloseHandle(h)


def _post_close(pid: int) -> int:
    """Posts WM_CLOSE to the main window of a process (OBS's window is hidden while it sits in the tray,
    so hidden windows count too). Returns how many windows got the request"""
    if os.name != "nt":
        return 0
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    found: list[int] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]

    def _cb(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and not user32.GetWindow(hwnd, 4):  # GW_OWNER: top-level, not a dialog of a window
            cls = ctypes.create_unicode_buffer(64)
            title = ctypes.create_unicode_buffer(16)
            user32.GetClassNameW(hwnd, cls, 64)
            user32.GetWindowTextW(hwnd, title, 16)
            if "QWindowIcon" in cls.value and title.value.startswith("OBS"):  # the main window only
                found.append(hwnd)
        return True

    try:
        user32.EnumWindows(proc_type(_cb), 0)
        for hwnd in found:
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    except Exception as e:  # noqa: BLE001 - taskkill is tried right after
        log.debug("Could not post a close request: %s", e)
    return len(found)


def _remove_tray_icon(pid: int) -> bool:
    """Takes the tray icon of a Qt process (OBS) off the taskbar. The process itself does not notice: OBS keeps
    its tray mode, so its window stays hidden. Returns True if an icon was removed"""
    if os.name != "nt":
        return False
    from ctypes import wintypes

    class NOTIFYICONDATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HANDLE),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATA)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    found: list[int] = []

    def _cb(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if "TrayIconMessageWindow" in cls.value:  # Qt's helper window that owns the icon (icon id 0)
                found.append(hwnd)
        return True

    user32.EnumWindows(proc_type(_cb), 0)
    removed = False
    for hwnd in found:
        data = NOTIFYICONDATA(cbSize=ctypes.sizeof(NOTIFYICONDATA), hWnd=hwnd, uID=0)
        removed = bool(shell32.Shell_NotifyIconW(2, ctypes.byref(data))) or removed  # NIM_DELETE
    return removed


def even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def compute_output_size(base_w: int, base_h: int, want_w: int, want_h: int) -> tuple[int, int]:
    """Fits the output resolution into the requested one, keeping the monitor aspect ratio and never upscaling"""
    scale = min(want_w / base_w, want_h / base_h, 1.0)
    return even(base_w * scale), even(base_h * scale)


# ---------------------------------------------------------------------------
# Encoders
# ---------------------------------------------------------------------------

def parse_log_encoders(logs_dir: Path) -> set[str] | None:
    """OBS writes an "Available Encoders" section to its log with the ids of encoders that are actually available"""
    try:
        files = sorted(logs_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    if not files:
        return None
    try:
        text = files[0].read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    i = text.rfind("Available Encoders:")
    if i < 0:
        return None
    section = text[i:]
    j = section.find("Audio Encoders:")
    section = section[:j] if j > 0 else section[:5000]
    found = set(re.findall(r"-\s+([A-Za-z0-9_]+)\s+\(", section))
    return found or None


def guess_encoders(obs_dir: Path) -> set[str]:
    """Guess before OBS starts: based on OBS plugins and the NVIDIA driver being present"""
    found = {X264_ID}
    sysroot = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    if not (sysroot / "System32" / "nvEncodeAPI64.dll").exists():
        return found
    plugins = obs_dir / "obs-plugins" / "64bit"
    # OBS 31-32: obs-plugins/64bit/obs-nvenc.dll, OBS 33+: core/obs-nvenc/obs-nvenc.dll
    if (plugins / "obs-nvenc.dll").exists() or (obs_dir / "core" / "obs-nvenc" / "obs-nvenc.dll").exists():
        found |= {"obs_nvenc_h264_tex", "obs_nvenc_hevc_tex", "obs_nvenc_av1_tex"}
    elif (plugins / "obs-ffmpeg.dll").exists():
        found |= {"jim_nvenc", "jim_hevc_nvenc", "jim_av1_nvenc"}
    return found


# monitor_capture "method": 0 = automatic, 1 = DXGI desktop duplication, 2 = Windows Graphics Capture.
# WGC works when the monitor is attached to another GPU than the one OBS renders on (hybrid / multi-GPU)
# and with HDR monitors, where DXGI only gives a black picture
CAPTURE_METHODS = {"auto": 0, "dxgi": 1, "wgc": 2}


def choose_encoder(available: set[str], codec: str) -> str:
    codec = codec.lower()
    order = [codec] + [c for c in ("h264", "hevc", "av1") if c != codec]
    for c in order:
        for eid in NVENC_CANDIDATES.get(c, []):
            if eid in available:
                if c != codec:
                    log.warning("NVENC for %s not found, using %s (%s)", codec, c, eid)
                return eid
    log.warning("NVENC is not available, falling back to x264 (CPU load will be noticeably higher)")
    return X264_ID


def encoder_codec(enc_id: str) -> str:
    if "av1" in enc_id:
        return "av1"
    if "hevc" in enc_id:
        return "hevc"
    return "h264"


def build_encoder_settings(enc_id: str, cfg: dict, screen: tuple[int, int] | None = None) -> dict:
    e = cfg["encoder"]
    rc = str(e["rate_control"]).upper()
    kbps = record_kbps(cfg, screen)
    keyint = int(e["keyframe_sec"])
    if enc_id == X264_ID:
        return {
            "rate_control": "CRF" if rc == "CQP" else rc,
            "crf": int(e["cqp"]),
            "bitrate": kbps,
            "preset": e.get("x264_preset", "ultrafast"),
            "profile": "high",
            "tune": "",
            "keyint_sec": keyint,
        }
    preset = str(e["preset"]).lower()
    return {
        "rate_control": rc,
        "cqp": int(e["cqp"]),
        "bitrate": kbps,
        "max_bitrate": int(kbps * 1.5),
        # OBS 31+ reads "preset", OBS 27-30 reads "preset2"
        "preset": preset,
        "preset2": preset,
        "tune": "hq",
        "multipass": "disabled",
        "profile": "high" if encoder_codec(enc_id) == "h264" else "main",
        "bf": 0,
        "lookahead": False,
        "psycho_aq": False,
        "adaptive_quantization": False,
        "keyint_sec": keyint,
        "gpu": 0,
    }


# ---------------------------------------------------------------------------
# INI and JSON edited carefully (only the keys we need)
# ---------------------------------------------------------------------------

def _ini_str(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


class _Ini:
    def __init__(self, path: Path):
        self.path = path
        self.cp = self._parser()
        self.bom = True
        self.changed = not path.exists()
        if path.exists():
            raw = path.read_bytes()
            self.bom = raw.startswith(b"\xef\xbb\xbf")
            try:
                self.cp.read_string(raw.decode("utf-8-sig", errors="replace"))
            except configparser.Error as e:  # e.g. zeros after a power loss: OBS could never be started again
                log.warning("%s is damaged and will be created again: %s", path, str(e).splitlines()[0])
                shutil.copyfile(path, path.with_name(path.name + ".broken"))
                self.cp, self.bom, self.changed = self._parser(), True, True

    @staticmethod
    def _parser() -> configparser.ConfigParser:
        cp = configparser.ConfigParser(
            interpolation=None, strict=False, delimiters=("=",), comment_prefixes=(),
            allow_no_value=True, default_section="\x00no-default\x00",
        )
        cp.optionxform = str  # OBS keys are case-sensitive
        return cp

    def set(self, section: str, key: str, value: Any) -> None:
        # OBS reads \r and \n in a value as line breaks (C:\Users\roman, D:\new), so backslashes are doubled, as OBS does
        value = _ini_str(value).replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
        if not self.cp.has_section(section):
            self.cp.add_section(section)
        if self.cp.get(section, key, fallback=None) != value:
            self.cp.set(section, key, value)
            self.changed = True

    def save(self) -> bool:
        if not self.changed:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        self.cp.write(buf, space_around_delimiters=False)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8-sig" if self.bom else "utf-8", newline="\n") as f:
            f.write(buf.getvalue())
        replace_file(tmp, self.path)
        return True


def _update_json(path: Path, updates: dict) -> bool:
    data: dict = {}
    if path.exists():
        try:
            data = _settings_dict(path.read_bytes())
        except (OSError, ValueError):
            log.warning("Could not read %s, the file will be recreated", path)
    new = dict(data)
    new.update(updates)
    if new == data and path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(new, indent=4, ensure_ascii=False), encoding="utf-8")
    replace_file(tmp, path)
    return True


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

def _port_free(port: int) -> bool:
    """Nobody listens on the TCP port. Checks IPv4 and the dual-stack IPv6 socket obs-websocket itself uses:
    Windows lets a plain IPv4 or IPv6-only bind succeed next to somebody's dual-stack listener"""
    for family, addr in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError:  # no IPv6 on this PC
            continue
        with s:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                if family == socket.AF_INET6:
                    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                s.bind((addr, port))
            except OSError:
                return False
    return True


class ObsMissing(ObsError):
    """No portable OBS next to the program yet (a fresh copy): Settings > Advanced installs it"""


class ObsController:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        o = self.cfg["obs"]
        self.profile = o["profile"]
        self.collection = o["collection"]
        self.scene = o["scene"]
        self.refresh_paths()
        self.clips_dir = resolve_path(self.cfg["replay"]["clips_dir"])  # the folder OBS writes the buffer to
        self.buffer_mb = estimate_buffer_mb(self.cfg)

        self.encoder_id: str | None = None
        self.obs_version = ""
        self.base_size: tuple[int, int] | None = None
        self.output_size: tuple[int, int] | None = None
        self.monitor_name = ""
        self.monitor_size: tuple[int, int] | None = None
        self.monitor_ids: list[str] = []  # ids of the displays in list_obs_monitors()
        self._monitor_now: Any = None  # the display OBS records
        self._monitor_guess = False  # the chosen display was off when it was set up, so this one may be another
        self._screens: list[str] = []  # displays that were on at that moment, and at the last look
        self._screens_seen: list[str] = []
        self.launched_by_us = False
        self.ready = False
        # start() or apply_config() stopped half-way, OBS runs without some of the settings: "all" or only the "live" ones
        self.unfinished = ""
        self._finish_left = 0    # how many more times finish_setup() may try
        self.ws_port = int(self.cfg["websocket"]["port"])  # the port of our OBS, see _pick_port()

        self.levels: dict[str, tuple[float, float]] = {}  # input name -> (peak 0..1, monotonic time)
        self.replay_saved = threading.Event()
        self.last_saved_event_path: str | None = None

        self._client: Any = None
        self._events: Any = None
        self._req_lock = threading.RLock()
        self._connect_lock = threading.RLock()  # a save and the status poll may both find the connection lost
        self._start_lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._launch_wall: float | None = None  # time.time() of our last OBS launch (Safe Mode check)
        self._logs_before: set[str] = set()     # OBS log names that existed before that launch

    def refresh_paths(self) -> None:
        """Finds the portable OBS again (also after it was installed from Settings)"""
        self.obs_dir = find_obs_dir(self.cfg["obs"]["dir"])
        self.bin_dir = self.obs_dir / "bin" / "64bit"
        self.exe = self.bin_dir / OBS_EXE_NAME
        self.config_root = self.obs_dir / "config" / "obs-studio"
        self.profile_dir = self.config_root / "basic" / "profiles" / self.profile
        self.scenes_file = self.config_root / "basic" / "scenes" / f"{self.collection}.json"
        self.logs_dir = self.config_root / "logs"

    # ---------- public methods ----------

    def start(self) -> None:
        """Full cycle: configs -> launch OBS -> connect -> configure -> buffer recording"""
        with self._start_lock:
            self.ready = False
            self.refresh_paths()
            if not self.exe.exists():
                raise ObsMissing("OBS is not installed")
            self.clips_dir = clips_dir(self.cfg)
            if self.is_running():
                self.launched_by_us = False
                if self._adopt_running_obs():
                    # a leftover copy of our OBS: start it fresh, so it sees monitors connected since then
                    # (a stale GPU/monitor list gives a black picture) and picks up encoder changes
                    log.info("Leftover portable OBS found - restarting it fresh")
                    self.stop_obs(only_ours=True)
                elif self._websocket_open():
                    # the user's own OBS or another copy of this program: its password and scenes are not ours
                    log.info("Another OBS is running, leaving it alone and starting ours next to it")
                else:
                    # an OBS without a reachable websocket (hung, half-closed, or another installation):
                    # we cannot use it, so clear only what is ours and start our own copy next to it
                    self._clear_unusable_obs()
            self.ws_port = self._pick_port()
            enc = self._pick_encoder(self._offline_encoders())
            self.prepare_configs(enc)
            self.unfinished, self._finish_left = "all", 3
            self._launch_and_connect(multi=self.is_running())
            self.configure()
            self.ready, self.unfinished = True, ""
            log.info("Ready: replay buffer keeps the last %d min", int(self.cfg["replay"]["buffer_seconds"]) // 60)

    def finish_setup(self) -> None:
        """Completes a start (or a change of settings) that stopped half-way, e.g. OBS answered only after
        connect_timeout: its scene is still empty and the buffer would record a black picture"""
        if not self.unfinished or not self._start_lock.acquire(blocking=False):
            return  # nothing to complete, or a start / new settings are in progress
        try:
            if self.unfinished and self.connected and self._finish_left > 0:
                self._finish_left -= 1
                log.info("Completing the setup of OBS that was interrupted")
                if self.unfinished == "all":
                    self.configure()
                else:
                    self._apply_live()
                self.ready, self.unfinished = True, ""
                log.info("OBS is set up")
        finally:
            self._start_lock.release()

    def _pick_port(self) -> int:
        """The configured obs-websocket port, or the next free one when another program (e.g. another OBS) has it"""
        want = int(self.cfg["websocket"]["port"])
        for port in range(want, min(want + 50, 65536)):
            if _port_free(port):
                if port != want:
                    log.info("Port %d is taken by another program, our OBS uses %d", want, port)
                return port
        return want

    def own_running(self) -> bool:
        """Our portable OBS is running (is_running() also counts other OBS installations)"""
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not self.exe.exists():
            return False
        ours = os.path.normcase(str(self.exe))
        return any(os.path.normcase(process_path(p) or "") == ours for p in find_obs_pids())

    def is_running(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        return bool(find_obs_pids())

    @property
    def connected(self) -> bool:
        return self._client is not None

    def status(self) -> dict:
        running = self.own_running()
        connected = self.connected
        buffer = False
        if connected:
            try:
                buffer = self.replay_buffer_active()
            except OBSSDKRequestError as e:  # OBS answers, but has no buffer now (it is loading, or it was turned off in OBS)
                log.debug("No replay buffer: %s", e)
            except ObsError:
                connected = False
        return {"running": running, "connected": connected, "buffer": buffer, "ready": self.ready}

    def ensure_connected(self, timeout: float = 5) -> None:
        if self.connected:
            return
        with self._connect_lock:
            if self.connected:  # another thread has just done it
                return
            if not self.own_running():
                raise ObsNotConnected("OBS is not running. Call obs_controller.get_controller().start() first")
            self.connect(timeout=timeout)

    def replay_buffer_active(self) -> bool:
        return bool((self.req("GetReplayBufferStatus") or {}).get("outputActive", False))

    def save_replay_buffer(self) -> None:
        self.req("SaveReplayBuffer")

    def last_replay_path(self) -> str | None:
        try:
            return (self.req("GetLastReplayBufferReplay") or {}).get("savedReplayPath") or None
        except OBSSDKRequestError:
            return None

    def start_replay_buffer(self) -> None:
        if self.replay_buffer_active():
            return
        self._wait_output_closed()
        self.req("StartReplayBuffer")
        if not self._wait_buffer(True, 10):
            raise ObsError("Replay buffer did not start. Check the OBS log in obs/config/obs-studio/logs")
        log.info("Replay buffer started")

    def stop_replay_buffer(self) -> None:
        if not self.replay_buffer_active():
            return
        self.req("StopReplayBuffer")
        if not self._wait_buffer(False, 10):
            raise ObsError("Could not stop the replay buffer to apply settings")
        self._wait_output_closed()

    def _wait_output_closed(self, timeout: float = 10) -> None:
        """OBS reports the buffer as stopped while its encoder is still closing. A start at this moment is ignored
        without an error, so the buffer would stay off"""
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            try:
                outputs = self.req("GetOutputList").get("outputs") or []
            except OBSSDKRequestError:
                return
            if not any(o.get("outputKind") == "replay_buffer" and o.get("outputActive") for o in outputs):
                return
            time.sleep(0.05)

    def shutdown(self) -> None:
        """Called when the program exits: always closes the portable OBS of this program.
        Another OBS installation that happens to be running is left alone"""
        if self.launched_by_us:
            self.stop_obs(only_ours=True)
        else:
            log.info("Leaving OBS running: it is not the portable OBS of this program")
            self.disconnect()

    # ---------- websocket ----------

    def connect(self, timeout: float | None = None) -> None:
        with self._connect_lock:
            self._connect(timeout)

    def _connect(self, timeout: float | None) -> None:
        timeout = float(timeout or self.cfg["obs"]["connect_timeout"])
        ws = self.cfg["websocket"]
        host, port, password = ws["host"], self.ws_port, ws.get("password") or ""
        self.disconnect()
        deadline = time.monotonic() + timeout
        log.info("Connecting to obs-websocket %s:%d ...", host, port)
        while True:
            try:
                client = obsws.ReqClient(host=host, port=port, password=password, timeout=10)
                break
            except Exception as e:
                if self._proc is not None and self._proc.poll() is not None:
                    raise ObsError(f"OBS exited with code {self._proc.returncode} before connecting") from e
                self._check_safe_mode()
                if time.monotonic() >= deadline:
                    raise ObsNotConnected(
                        f"Could not connect to obs-websocket {host}:{port} within {timeout:.0f} s ({e}). "
                        "Check the port and password in config.toml and that the WebSocket server is enabled in OBS"
                    ) from e
                time.sleep(1)
        with self._req_lock:
            self._client = client
        self._connect_events(host, port, password)
        log.info("Connected to obs-websocket")

    def kill_portable_obs(self, timeout: float = 10) -> None:
        """Force-closes every OBS process started from our portable folder (before deleting it).
        Another OBS installation is not touched"""
        self.disconnect()
        self.ready = False
        pids = [p for p in find_obs_pids() if is_inside(process_path(p), self.obs_dir)]
        if self._proc is not None and self._proc.poll() is None and self._proc.pid not in pids:
            pids.append(self._proc.pid)
        for pid in pids:
            log.info("Closing OBS (pid %d) to remove it", pid)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and set(pids) & set(find_obs_pids()):
            time.sleep(0.3)
        self._proc = None
        self.launched_by_us = False

    def disconnect(self) -> None:
        with self._req_lock:
            client, self._client = self._client, None
            events, self._events = self._events, None
        for c in (events, client):
            if c is not None:
                try:
                    c.disconnect()
                except Exception:
                    pass

    def req(self, name: str, data: dict | None = None) -> dict:
        with self._req_lock:
            if self._client is None:
                raise ObsNotConnected("Not connected to OBS")
            try:
                return self._client.send(name, data, raw=True) or {}
            except OBSSDKRequestError:
                raise
            except Exception as e:
                self.disconnect()  # also closes the socket and the event client's thread
                raise ObsNotConnected(f"Connection to OBS lost ({type(e).__name__}: {e})") from e

    def _connect_events(self, host: str, port: int, password: str) -> None:
        try:
            from obsws_python.subs import Subs
            ev = obsws.EventClient(host=host, port=port, password=password, timeout=10,
                                   subs=Subs.LOW_VOLUME | Subs.INPUTVOLUMEMETERS)
        except Exception as e:
            log.debug("EventClient failed to connect: %s", e)
            return

        def on_replay_buffer_saved(data):
            self.last_saved_event_path = getattr(data, "saved_replay_path", None)
            self.replay_saved.set()

        def on_exit_started(_data):
            log.warning("OBS is shutting down")
            self.ready = False

        def on_input_volume_meters(data):
            now = time.monotonic()
            for item in getattr(data, "inputs", []) or []:
                chans = item.get("inputLevelsMul") or []
                peak = max((ch[1] for ch in chans if len(ch) > 1), default=0.0)
                self.levels[item.get("inputName", "")] = (float(peak), now)

        ev.callback.register([on_replay_buffer_saved, on_exit_started, on_input_volume_meters])
        with self._req_lock:
            self._events = ev

    # ---------- process start and stop ----------

    def _websocket_open(self, wait: float = 3.0) -> bool:
        """True if something accepts connections on the obs-websocket port"""
        ws = self.cfg["websocket"]
        deadline = time.monotonic() + wait
        while True:
            try:
                with socket.create_connection((ws["host"], self.ws_port), timeout=1):
                    return True
            except OSError:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.5)

    def _clear_unusable_obs(self) -> None:
        """Kills hung OBS processes of our portable copy. Every other OBS is left alone, also one whose path Windows
        does not tell: it may be the user's own, and users are promised that it is never touched"""
        for pid in find_obs_pids():
            path = process_path(pid)
            log.info("Running OBS without websocket: pid %d, %s", pid, path or "path unknown")
            if not path or not is_inside(path, self.obs_dir):
                log.info("It is another OBS installation, leaving it alone and starting ours next to it")
                continue
            log.warning("Killing unresponsive OBS (pid %d)", pid)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and any(
                path and is_inside(path, self.obs_dir) for path in map(process_path, find_obs_pids())):
            time.sleep(0.5)

    def _launch_and_connect(self, multi: bool = False) -> None:
        """Launches our OBS and connects. If it comes up in Safe Mode (or stops at the "unclean shutdown"
        prompt) it is closed, the crash marks are cleared and it is started again in normal mode"""
        for attempt in range(SAFE_MODE_RESTARTS + 1):
            if attempt:
                multi = self.is_running()
            self.launch(multi=multi)
            try:
                self.connect()
                return
            except ObsSafeMode as e:
                if attempt >= SAFE_MODE_RESTARTS:
                    raise ObsError(f"{e}. Restarting did not help, close OBS and start the program again") from e
                log.warning("%s - restarting OBS in normal mode (attempt %d of %d)",
                            e, attempt + 1, SAFE_MODE_RESTARTS)
                self._kill_launched_obs()

    def _kill_launched_obs(self) -> None:
        """Force-closes the OBS we just launched (it may hang on a modal prompt, so no graceful close)"""
        self.disconnect()
        self.ready = False
        proc = self._proc
        if proc is not None and proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
            deadline = time.monotonic() + 10
            while proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.3)
        self._proc = None
        self.launched_by_us = False

    def _clear_crash_sentinel(self) -> None:
        """Removes OBS run marks left by a crash or a killed OBS, so the next start does not offer Safe Mode.
        Called only right before we launch our portable OBS (no copy of it is running then)"""
        d = self.config_root / SENTINEL_DIR
        try:
            files = [f for f in d.iterdir() if f.name.startswith(SENTINEL_PREFIX) and f.is_file()]
        except OSError:
            return
        removed = 0
        for f in files:
            try:
                f.unlink()
                removed += 1
            except OSError as e:
                log.debug("Could not remove %s: %s", f, e)
        if removed:
            log.info("Cleared %d OBS crash mark(s): OBS was not closed cleanly last time, "
                     "Safe Mode prompt avoided", removed)

    def _current_log(self) -> Path | None:
        """Log file of the OBS we launched last (created after the launch)"""
        if self._launch_wall is None:
            return None
        try:
            logs = [f for f in self.logs_dir.glob("*.txt") if f.name not in self._logs_before]
            return max(logs, key=lambda f: f.stat().st_mtime, default=None)
        except OSError:
            return None

    def _check_safe_mode(self) -> None:
        """Raises ObsSafeMode if the OBS we launched is in Safe Mode or waits on its crash prompt"""
        if not self.launched_by_us or isinstance(self._proc, _AdoptedProcess):
            return
        path = self._current_log()
        if path is None:
            return
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if "Safe Mode enabled" in text or "Safe mode launch selected" in text:
            raise ObsSafeMode("OBS started in Safe Mode (websocket and plugins are off)")
        if ("Crash or unclean shutdown detected" in text and "[Safe Mode]" not in text
                and time.time() - self._launch_wall > SAFE_MODE_PROMPT_WAIT):
            raise ObsSafeMode("OBS is waiting on its \"Launch in Safe Mode\" prompt")

    def launch(self, multi: bool = False) -> None:
        pm = self.obs_dir / "portable_mode.txt"
        if not pm.exists():
            pm.write_text("", encoding="utf-8")
            log.info("Created %s", pm)
        # our portable OBS has its own config folder, so its marks can be cleared even next to another OBS
        self._clear_crash_sentinel()
        # --disable-shutdown-check is ignored by OBS 33 but kept for older versions.
        # No --startreplaybuffer: OBS starts the buffer 0.2 s after it begins to answer, and refuses the video settings
        # (or even hangs) when they come at this moment. configure() starts the buffer when everything is set up
        args = [
            str(self.exe), "--portable", "--minimize-to-tray", "--disable-shutdown-check", "--disable-updater",
            "--profile", self.profile, "--collection", self.collection,
        ]
        if multi:
            args.append("--multi")  # another OBS is running: skip its "already running" prompt
        log.info("Launching OBS: %s", " ".join(args[1:]))
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        try:
            self._logs_before = {f.name for f in self.logs_dir.glob("*.txt")}
        except OSError:
            self._logs_before = set()
        self._launch_wall = time.time()
        self._proc = subprocess.Popen(
            args, cwd=str(self.bin_dir), creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.launched_by_us = True
        # safety net: if this program crashes or is killed, Windows closes OBS too
        if bind_to_program_lifetime(self._proc.pid):
            log.info("OBS is bound to the program lifetime (closes together with it)")
        self._hide_tray_icon()
        time.sleep(1.5)
        if self._proc.poll() is not None:
            raise ObsError(f"OBS exited immediately with code {self._proc.returncode}")

    def _hide_tray_icon(self) -> None:
        """Keeps the icon of our OBS out of the tray while that OBS runs (user's choice: only the program's own
        icon is shown). Checked often until the icon is gone, then rarely: OBS adds it again when Explorer restarts"""
        proc = self._proc
        if proc is None or os.name != "nt":
            return

        def _watch():
            pause = 0.1
            try:
                while self._proc is proc and proc.poll() is None:
                    if _remove_tray_icon(proc.pid):
                        log.info("OBS icon removed from the tray")
                        pause = 3.0
                    time.sleep(pause)
            except Exception as e:  # noqa: BLE001 - cosmetic only, must never disturb the recording
                log.warning("Could not remove the OBS tray icon: %s", e)

        threading.Thread(target=_watch, name="obs-tray", daemon=True).start()

    def _adopt_running_obs(self) -> bool:
        """If the running OBS is our portable copy (left over, e.g. after a crash), take ownership of it:
        it will be closed on exit and bound to the program lifetime"""
        ours = str(self.exe).lower()
        for pid in find_obs_pids():
            path = process_path(pid)
            if path and os.path.normcase(path) == os.path.normcase(ours):
                self._proc = _AdoptedProcess(pid)
                self.launched_by_us = True
                bind_to_program_lifetime(pid)
                log.info("Running OBS is the portable copy of this program, it will close together with it")
                return True
        return False

    def stop_obs(self, timeout: float = 10, only_ours: bool = False) -> None:
        """Stops the replay buffer, then closes OBS gracefully, and kills it if it hangs.
        only_ours=True touches only the OBS process this program launched"""
        log.info("Closing OBS")
        try:
            if self.connected:
                self.stop_replay_buffer()
        except Exception:
            pass
        self.disconnect()
        self.ready = False
        if only_ours:
            proc = self._proc
            pids = [proc.pid] if proc is not None and proc.poll() is None else []
        else:
            pids = find_obs_pids()

        def alive() -> list[int]:
            running = set(find_obs_pids())
            return [p for p in pids if p in running]

        # first ask OBS's own windows to close (also the one hidden in the tray), then taskkill's close request
        sent = sum(_post_close(pid) for pid in pids)
        soft = time.monotonic() + (min(4.0, timeout / 2) if sent else 0)
        while alive() and time.monotonic() < soft:
            time.sleep(0.25)
        for pid in alive():
            subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, creationflags=CREATE_NO_WINDOW)
        deadline = time.monotonic() + timeout
        while alive() and time.monotonic() < deadline:
            time.sleep(0.25)
        for pid in alive():
            log.warning("OBS did not close by itself, killing it")
            # /T also kills child processes (browser sources, muxer)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        if pids:
            time.sleep(1)
            log.info("OBS closed")
        self._proc = None
        self.launched_by_us = False

    # ---------- configs before OBS starts ----------

    def prepare_configs(self, encoder_id: str) -> None:
        """Writes OBS configs before launch. Existing files are not overwritten, only the needed keys change"""
        root = self.config_root
        root.mkdir(parents=True, exist_ok=True)
        pm = self.obs_dir / "portable_mode.txt"
        if not pm.exists():
            pm.write_text("", encoding="utf-8")
            log.info("Created %s", pm)

        ws = self.cfg["websocket"]
        password = ws.get("password") or ""
        if _update_json(root / "plugin_config" / "obs-websocket" / "config.json", {
            "server_enabled": True,
            "server_port": self.ws_port,
            "server_password": password,
            "auth_required": bool(password),
            "first_load": False,  # otherwise obs-websocket generates its own password
        }):
            log.info("Updated obs-websocket config")

        # global.ini (OBS up to 30) and user.ini (OBS 31+)
        for name in ("global.ini", "user.ini"):
            ini = _Ini(root / name)
            ini.set("General", "FirstRun", True)          # no auto-configuration wizard
            ini.set("General", "EnableAutoUpdates", False)
            ini.set("Basic", "Profile", self.profile)
            ini.set("Basic", "ProfileDir", self.profile)
            ini.set("Basic", "SceneCollection", self.collection)
            ini.set("Basic", "SceneCollectionFile", self.collection)
            ini.set("BasicWindow", "SysTrayEnabled", True)
            if name == "global.ini":  # legacy location of obs-websocket 5.0 settings
                ini.set("OBSWebSocket", "FirstLoad", False)
                ini.set("OBSWebSocket", "ServerEnabled", True)
                ini.set("OBSWebSocket", "ServerPort", self.ws_port)
                ini.set("OBSWebSocket", "AuthRequired", bool(password))
                ini.set("OBSWebSocket", "ServerPassword", password)
            if ini.save():
                log.info("Updated %s", name)

        # profile
        mon = pick_windows_monitor(int(self.cfg["capture"]["monitor"]))
        bw, bh = (mon["width"], mon["height"]) if mon else (1920, 1080)
        v = self.cfg["video"]
        ow, oh = compute_output_size(bw, bh, int(v["output_width"]), int(v["output_height"]))
        fps = int(v["fps"])
        ini = _Ini(self.profile_dir / "basic.ini")
        ini.set("General", "Name", self.profile)
        for section, key, value in self._profile_params(encoder_id):
            ini.set(section, key, value)
        for key, value in (("BaseCX", bw), ("BaseCY", bh), ("OutputCX", ow), ("OutputCY", oh),
                           ("FPSType", 1), ("FPSInt", fps), ("FPSCommon", fps)):
            ini.set("Video", key, value)
        if ini.save():
            log.info("Updated profile %s", self.profile)
        _update_json(self.profile_dir / "recordEncoder.json", build_encoder_settings(encoder_id, self.cfg))

        # scene collection: create a minimal one only if it does not exist
        if not self.scenes_file.exists():
            self.scenes_file.parent.mkdir(parents=True, exist_ok=True)
            self.scenes_file.write_text(json.dumps({
                "name": self.collection,
                "current_scene": self.scene,
                "current_program_scene": self.scene,
                "scene_order": [{"name": self.scene}],
                "sources": [{
                    "id": "scene", "versioned_id": "scene", "name": self.scene,
                    "settings": {"items": [], "id_counter": 0, "custom_size": False},
                    "enabled": True, "flags": 0, "mixers": 0,
                }],
            }, indent=4), encoding="utf-8")
            log.info("Created scene collection %s", self.collection)

    def _profile_params(self, encoder_id: str) -> list[tuple[str, str, str]]:
        rp, v = self.cfg["replay"], self.cfg["video"]
        return [
            ("Output", "Mode", "Advanced"),
            ("AdvOut", "RecType", "Standard"),
            ("AdvOut", "RecFilePath", str(self.clips_dir)),
            ("AdvOut", "RecFormat", "mp4"),
            ("AdvOut", "RecFormat2", "mp4"),
            ("AdvOut", "RecEncoder", encoder_id),
            ("AdvOut", "RecUseRescale", "false"),
            ("AdvOut", "RecTracks", str(sum(1 << (t - 1) for t in TRACK_NAMES))),
            *[("AdvOut", f"Track{t}Name", n) for t, n in TRACK_NAMES.items()],
            *[("AdvOut", f"Track{t}Bitrate", str(AUDIO_KBPS)) for t in TRACK_NAMES],
            ("AdvOut", "RecSplitFile", "false"),
            ("AdvOut", "RecRB", "true"),
            ("AdvOut", "RecRBTime", str(int(rp["buffer_seconds"]))),
            ("AdvOut", "RecRBSize", str(self.buffer_mb)),
            ("AdvOut", "RecRBPrefix", "Replay"),
            ("Video", "ScaleType", str(v.get("scale_filter", "bilinear"))),
        ]

    def _offline_encoders(self) -> set[str]:
        return parse_log_encoders(self.logs_dir) or guess_encoders(self.obs_dir)

    def codec_support(self) -> dict[str, bool] | None:
        """Which codecs this GPU can encode with NVENC, from the OBS log (OBS only lists encoders the GPU
        supports). None while there is no log yet: then nothing is disabled"""
        found = parse_log_encoders(self.logs_dir)
        if not found:
            return None
        return {c: any(e in found for e in ids) for c, ids in NVENC_CANDIDATES.items()}

    def _pick_encoder(self, available: set[str]) -> str:
        return choose_encoder(available, str(self.cfg["encoder"]["codec"]))

    # ---------- setup via websocket ----------

    def _wait_ready(self, timeout: float = 30) -> dict:
        """A just started OBS accepts the websocket before it is loaded and answers 207 "OBS is not ready":
        wait for it instead of failing the whole start"""
        deadline = time.monotonic() + timeout
        while True:
            try:
                ver = self.req("GetVersion")
                self.req("GetSceneList")  # refused with 207 until the scene collection is loaded
                return ver
            except OBSSDKRequestError as e:
                if getattr(e, "code", None) != 207 or time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)

    def configure(self, allow_restart: bool = True) -> None:
        ver = self._wait_ready()
        self.obs_version = ver.get("obsVersion", "")
        log.info("OBS %s, obs-websocket %s", self.obs_version, ver.get("obsWebSocketVersion", "?"))

        self._ensure_profile_and_collection()

        available = parse_log_encoders(self.logs_dir)
        if available:
            log.info("Encoders from the OBS log: %s", ", ".join(sorted(available)))
        else:
            available = guess_encoders(self.obs_dir)
            log.info("Encoder list not found in the log, guessed from plugins: %s", ", ".join(sorted(available)))
        enc = self._pick_encoder(available)
        log.info("Selected encoder: %s", enc)

        # output settings can only be changed while outputs are inactive
        self.stop_replay_buffer()
        prev = {
            "mode": self._get_profile_param("Output", "Mode"),
            "enc": self._get_profile_param("AdvOut", "RecEncoder"),
            "rb": self._get_profile_param("AdvOut", "RecRB"),
        }
        base = self._setup_display()
        self.buffer_mb = estimate_buffer_mb(self.cfg, base)
        for section, key, value in self._profile_params(enc):
            self.req("SetProfileParameter", {
                "parameterCategory": section, "parameterName": key, "parameterValue": value,
            })
        _update_json(self.profile_dir / "recordEncoder.json", build_encoder_settings(enc, self.cfg, base))

        self._apply_video(base)
        self._fit_display()
        self._setup_audio()

        needs_restart = (prev["mode"] != "Advanced" or prev["enc"] != enc
                         or str(prev["rb"]).lower() != "true")
        if needs_restart:
            if allow_restart and self.launched_by_us:
                log.info("Output mode or encoder changed (%s -> %s), restarting OBS to apply",
                         prev["enc"], enc)
                self.stop_obs(only_ours=True)  # never another OBS installation that happens to run
                self.prepare_configs(enc)
                self._launch_and_connect(multi=self.is_running())
                self.configure(allow_restart=False)
                return
            log.warning("Profile updated, but the encoder will only apply after OBS restarts. "
                        "Close OBS and press \"Restart OBS\"")
        self.encoder_id = enc
        self.start_replay_buffer()

    def _get_profile_param(self, section: str, key: str) -> str | None:
        try:
            return self.req("GetProfileParameter", {
                "parameterCategory": section, "parameterName": key,
            }).get("parameterValue")
        except OBSSDKRequestError:
            return None

    def _ensure_profile_and_collection(self) -> None:
        prof = self.req("GetProfileList")
        if prof.get("currentProfileName") != self.profile:
            self.stop_replay_buffer()
            if self.profile in prof.get("profiles", []):
                self.req("SetCurrentProfile", {"profileName": self.profile})
            else:
                self.req("CreateProfile", {"profileName": self.profile})
            log.info("Switched profile to %s", self.profile)
            time.sleep(1)
        col = self.req("GetSceneCollectionList")
        if col.get("currentSceneCollectionName") != self.collection:
            if self.collection in col.get("sceneCollections", []):
                self.req("SetCurrentSceneCollection", {"sceneCollectionName": self.collection})
            else:
                self.req("CreateSceneCollection", {"sceneCollectionName": self.collection})
            log.info("Switched scene collection to %s", self.collection)
            time.sleep(1.5)

    def _input_names(self) -> dict[str, dict]:
        return {i["inputName"]: i for i in self.req("GetInputList").get("inputs", [])}

    def _remove_input(self, name: str) -> None:
        """OBS answers before the source is really gone. Until then its name is taken: a new source under it is refused,
        and a source switched off and on again would be taken for a working one and then disappear"""
        self.req("RemoveInput", {"inputName": name})
        limit = time.monotonic() + 2
        while name in self._input_names() and time.monotonic() < limit:
            time.sleep(0.02)

    def _ensure_input(self, name: str, kind: str, settings: dict) -> None:
        inputs = self._input_names()
        if name in inputs:
            have = inputs[name].get("unversionedInputKind") or inputs[name].get("inputKind")
            if have != kind:
                log.warning("Source %s has kind %s instead of %s", name, have, kind)
            self.req("SetInputSettings", {"inputName": name, "inputSettings": settings, "overlay": True})
            try:
                item_id = self.req("GetSceneItemId", {"sceneName": self.scene, "sourceName": name})["sceneItemId"]
                self.req("SetSceneItemEnabled", {"sceneName": self.scene, "sceneItemId": item_id,
                                                 "sceneItemEnabled": True})
            except OBSSDKRequestError:
                self.req("CreateSceneItem", {"sceneName": self.scene, "sourceName": name,
                                             "sceneItemEnabled": True})
        else:
            self.req("CreateInput", {"sceneName": self.scene, "inputName": name, "inputKind": kind,
                                     "inputSettings": settings, "sceneItemEnabled": True})
            log.info("Created source %s (%s)", name, kind)

    def _setup_display(self) -> tuple[int, int]:
        scenes = [s.get("sceneName") for s in self.req("GetSceneList").get("scenes", [])]
        if self.scene not in scenes:
            self.req("CreateScene", {"sceneName": self.scene})
            log.info("Created scene %s", self.scene)
        self.req("SetCurrentProgramScene", {"sceneName": self.scene})

        cap = self.cfg["capture"]
        settings: dict[str, Any] = {"method": CAPTURE_METHODS.get(str(cap.get("method", "wgc")).lower(), 2),
                                    "capture_cursor": bool(cap["capture_cursor"])}
        self._ensure_input(DISPLAY_SOURCE, "monitor_capture", settings)

        self._screens = self._screens_seen = screen_names()
        self._remember_display()
        key, value, size, name = self._pick_monitor_obs(int(cap["monitor"]))
        if key is not None:
            settings[key] = value
        # always re-applied: an existing source keeps its old capture method otherwise
        self.req("SetInputSettings", {"inputName": DISPLAY_SOURCE, "inputSettings": settings, "overlay": True})
        self.monitor_name, self.monitor_size, self._monitor_now = name, size, value
        log.info("Monitor: %s (%dx%d), method %s", name or "default", *size, cap.get("method", "wgc"))
        return size

    def follow_display(self) -> str:
        """The chosen display was off when OBS was set up, so another one is recorded. Once more displays are on, OBS gets
        the chosen one while the buffer keeps recording (a picture of another size gets black bars until the buffer
        restarts). Returns its name if OBS has been switched to it"""
        if not (self.ready and self._monitor_guess) or not self._start_lock.acquire(blocking=False):
            return ""
        try:
            now = screen_names()
            if not now or now == self._screens or now != self._screens_seen:  # Windows may still be arranging them
                self._screens_seen = now
                return ""
            want, was = self.cfg["capture"].get("monitor_id"), self._monitor_now
            if want and want not in [i.get("itemValue") for i in self._monitor_items()]:
                self._screens = now  # it is still off
                return ""
            self.unfinished, self._finish_left = "live", 3
            self._apply_live()
            self.unfinished = ""
            return self.monitor_name if self._monitor_now != was else ""
        finally:
            self._start_lock.release()

    def _monitor_items(self, prop: str = "monitor_id") -> list[dict]:
        """Displays in the order of OBS. A new source has "[Select a display to capture]" on top (value DUMMY): it is
        not a display, and with it "display 1" meant that line and the picture stayed black"""
        try:
            items = self.req("GetInputPropertiesListPropertyItems", {
                "inputName": DISPLAY_SOURCE, "propertyName": prop}).get("propertyItems", [])
        except OBSSDKRequestError:
            return []
        return [i for i in items if i.get("itemValue") != "DUMMY"]

    @staticmethod
    def _display_place(cap: dict, items: list[dict]) -> int:
        """The number of a display is its place in the list, and Windows changes the order when displays are plugged in
        or out. So the chosen one is found by its id, and by the number only when the id is unknown (0 = the main one)"""
        ids, want = [i.get("itemValue") for i in items], cap.get("monitor_id")
        return ids.index(want) + 1 if want and want in ids else int(cap["monitor"])

    def _remember_display(self) -> None:
        """Keeps the id of the chosen display next to its number, and the number right after the order has changed"""
        cap, items = self.cfg["capture"], self._monitor_items()
        place, want = self._display_place(cap, items), cap.get("monitor_id")
        # the only display connected now says nothing about the one that was chosen by its number among several
        self._monitor_guess = (want not in [i.get("itemValue") for i in items]) if want else (
            len(items) < 2 or place > len(items))
        if not 1 <= place <= len(items) or (len(items) == 1 and not want):
            return
        new = {"monitor": place, "monitor_id": want or items[place - 1].get("itemValue") or ""}
        try:
            if any(cap.get(k) != v for k, v in new.items()) and "monitor" in _read_user_settings().get("capture", {}):
                log.info("The chosen display is number %d (was %s)", place, cap["monitor"])
                cap.update(new)  # a number from config.toml is left alone: the id would win over later edits there
                save_user_settings({"capture": new})
        except OSError as e:
            log.warning("Could not save the chosen display: %s", e)

    def _pick_monitor_obs(self, index: int) -> tuple[str | None, Any, tuple[int, int], str]:
        items: list[dict] = []
        key = None
        for prop in ("monitor_id", "monitor"):
            items = self._monitor_items(prop)
            if items:
                key = prop
                break

        parsed = [(it, MONITOR_RE.search(str(it.get("itemName", "")))) for it in items]
        choice = None
        if index >= 1:
            if index <= len(parsed):
                choice = parsed[index - 1]
            else:
                log.warning("Monitor #%d does not exist (found %d), using the primary one", index, len(parsed))
        if choice is None:
            choice = next((p for p in parsed if p[1] and p[1].group(3) == "0" and p[1].group(4) == "0"), None)
        if choice is None and parsed:
            choice = parsed[0]

        if choice and choice[1]:
            m = choice[1]
            return key, choice[0].get("itemValue"), (int(m.group(1)), int(m.group(2))), str(choice[0].get("itemName"))

        mon = pick_windows_monitor(index)
        size = (mon["width"], mon["height"]) if mon else (1920, 1080)
        if choice:
            return key, choice[0].get("itemValue"), size, str(choice[0].get("itemName"))
        return None, None, size, mon["name"] if mon else ""

    def _apply_video(self, base: tuple[int, int]) -> None:
        v = self.cfg["video"]
        bw, bh = base
        ow, oh = compute_output_size(bw, bh, int(v["output_width"]), int(v["output_height"]))
        fps = int(v["fps"])
        want = {"fpsNumerator": fps, "fpsDenominator": 1, "baseWidth": bw, "baseHeight": bh,
                "outputWidth": ow, "outputHeight": oh}
        cur = self.req("GetVideoSettings")
        if any(cur.get(k) != val for k, val in want.items()):
            self.req("SetVideoSettings", want)
            log.info("Video: base %dx%d, output %dx%d, %d FPS, scaling %s", bw, bh, ow, oh, fps,
                     v.get("scale_filter", "bilinear"))
        self.base_size, self.output_size = (bw, bh), (ow, oh)

    def _fit_display(self) -> None:
        base = self.base_size  # the frame of the video: a display that is changed while recording can have another size
        try:
            item_id = self.req("GetSceneItemId", {"sceneName": self.scene,
                                                  "sourceName": DISPLAY_SOURCE})["sceneItemId"]
            self.req("SetSceneItemTransform", {
                "sceneName": self.scene, "sceneItemId": item_id,
                "sceneItemTransform": {
                    "positionX": 0, "positionY": 0, "rotation": 0, "alignment": 5,
                    # keep the picture's own aspect ratio: a game running in a 16:9 fullscreen
                    # mode on a 21:9 monitor gets black bars like on the screen, not a stretch
                    "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
                    "boundsWidth": float(base[0]), "boundsHeight": float(base[1]),
                    "cropLeft": 0, "cropRight": 0, "cropTop": 0, "cropBottom": 0,
                },
            })
        except OBSSDKRequestError as e:
            log.warning("Could not fit the capture to the canvas: %s", e)

    def _setup_audio(self) -> None:
        cap = self.cfg["capture"]
        special = self.req("GetSpecialInputs")
        # global OBS audio sources are always muted: our own inputs let us pick the device
        for key in ("desktop1", "desktop2", "mic1", "mic2", "mic3", "mic4"):
            if special.get(key):
                self._mute(special[key], True)
        self._audio(DESKTOP_AUDIO_SOURCE, "wasapi_output_capture", bool(cap["desktop_audio"]),
                    str(cap.get("desktop_device") or "default"), "Desktop audio", remove_when_off=False)
        # the microphone input is removed when off, so Windows does not show the "mic in use" icon
        self._audio(MIC_SOURCE, "wasapi_input_capture", bool(cap["microphone"]),
                    str(cap.get("mic_device") or "default"), "Microphone", remove_when_off=True)
        want_discord = bool(cap.get("discord", True))
        if want_discord:
            # the app whose sound gets its own track: Discord by default, any app the user picked otherwise
            self._ensure_input(DISCORD_SOURCE, "wasapi_process_output_capture",
                               {"window": str(cap.get("discord_app") or DISCORD_WINDOW), "priority": 2})
            self._mute(DISCORD_SOURCE, False)
        elif DISCORD_SOURCE in self._input_names():
            self._remove_input(DISCORD_SOURCE)
        log.info("Separate app (%s): %s", app_exe(str(cap.get("discord_app") or DISCORD_WINDOW)),
                 "separate track" if want_discord else "off")
        # Discord is already part of the system sound, so it stays out of the full mix (no double sound)
        routing = {
            DESKTOP_AUDIO_SOURCE: {TRACK_MIX, TRACK_SYSTEM},
            MIC_SOURCE: {TRACK_MIX, TRACK_MIC},
            DISCORD_SOURCE: {TRACK_DISCORD},
        }
        names = self._input_names()
        for name, tracks in routing.items():
            if name in names:
                try:
                    self.req("SetInputAudioTracks", {"inputName": name, "inputAudioTracks": {
                        str(t): (t in tracks) for t in range(1, 7)}})
                except OBSSDKRequestError as e:
                    log.warning("Could not set audio tracks for %s: %s", name, e)
        for role in ("system", "mic", "discord"):
            self.set_volume(role, int(cap.get(f"{role}_volume", 100)))

    def audio_inputs(self) -> dict[str, str]:
        """role -> OBS input name, for level meters"""
        return {"system": DESKTOP_AUDIO_SOURCE, "mic": MIC_SOURCE, "discord": DISCORD_SOURCE}

    def set_volume(self, role: str, percent: int) -> None:
        """Recording volume of a source (100 = unchanged, up to 200), applied live"""
        name = self.audio_inputs().get(role)
        if not name or not self.connected:
            return
        try:
            if name in self._input_names():
                self.req("SetInputVolume", {"inputName": name, "inputVolumeMul": max(0.0, percent / 100)})
        except Exception as e:  # noqa: BLE001
            log.warning("Could not set volume for %s: %s", name, e)

    def preview_jpeg(self, width: int = 400) -> bytes | None:
        """Small JPEG of what is being recorded (the program scene), for the sidebar preview"""
        if not self.connected:
            return None
        import base64
        try:
            r = self.req("GetSourceScreenshot", {"sourceName": self.scene, "imageFormat": "jpg",
                                                 "imageWidth": int(width), "imageCompressionQuality": 70})
        except Exception:  # noqa: BLE001 - a missed frame is not worth logging every 0.5 s
            return None
        data = r.get("imageData") or ""
        if "," in data:
            data = data.split(",", 1)[1]
        try:
            return base64.b64decode(data) if data else None
        except Exception:  # noqa: BLE001
            return None

    def level(self, input_name: str) -> float | None:
        """Latest peak level 0..1 of an input, None if no data for >1 s"""
        v = self.levels.get(input_name)
        if not v or time.monotonic() - v[1] > 1.0:
            return None
        return v[0]

    def _audio(self, own: str, kind: str, want: bool, device: str, title: str, remove_when_off: bool) -> None:
        exists = own in self._input_names()
        if want:
            self._ensure_input(own, kind, {"device_id": device})
            self._mute(own, False)
        elif exists:
            if remove_when_off:
                self._remove_input(own)
            else:
                self._mute(own, True)
        log.info("%s: %s%s", title, "on" if want else "off", f" ({device})" if want and device != "default" else "")

    def list_audio_devices(self, output: bool) -> list[tuple[str, str]]:
        """[(name, device_id)] for speakers/headphones (output=True) or microphones (output=False)"""
        kind = "wasapi_output_capture" if output else "wasapi_input_capture"
        own = DESKTOP_AUDIO_SOURCE if output else MIC_SOURCE
        name = own if own in self._input_names() else None
        temp = False
        if name is None:
            name, temp = PROBE_SOURCE, True
            if PROBE_SOURCE in self._input_names():
                self._remove_input(PROBE_SOURCE)
            self.req("CreateInput", {"sceneName": self.scene, "inputName": PROBE_SOURCE, "inputKind": kind,
                                     "inputSettings": {}, "sceneItemEnabled": False})
        try:
            items = self.req("GetInputPropertiesListPropertyItems", {
                "inputName": name, "propertyName": "device_id"}).get("propertyItems", [])
        finally:
            if temp:
                try:
                    self._remove_input(PROBE_SOURCE)
                except OBSSDKRequestError:
                    pass
        return [(str(i.get("itemName")), str(i.get("itemValue"))) for i in items if i.get("itemEnabled", True)]

    def list_audio_apps(self) -> list[tuple[str, str]]:
        """[(name, window)] of the running apps OBS can capture the sound of (application audio capture)"""
        kind = "wasapi_process_output_capture"
        name = DISCORD_SOURCE if DISCORD_SOURCE in self._input_names() else None
        temp = False
        if name is None:
            name, temp = PROBE_SOURCE, True
            if PROBE_SOURCE in self._input_names():
                self._remove_input(PROBE_SOURCE)
            self.req("CreateInput", {"sceneName": self.scene, "inputName": PROBE_SOURCE, "inputKind": kind,
                                     "inputSettings": {}, "sceneItemEnabled": False})
        try:
            items = self.req("GetInputPropertiesListPropertyItems", {
                "inputName": name, "propertyName": "window"}).get("propertyItems", [])
        finally:
            if temp:
                try:
                    self._remove_input(PROBE_SOURCE)
                except OBSSDKRequestError:
                    pass
        return [(str(i.get("itemName")), str(i.get("itemValue"))) for i in items
                if i.get("itemEnabled", True) and i.get("itemValue")]

    def list_obs_monitors(self) -> list[str]:
        items = self._monitor_items()
        self.monitor_ids = [str(i.get("itemValue")) for i in items]
        return [str(i.get("itemName")) for i in items]

    def monitor_id(self, index: int) -> str:
        """Id of a display from the last list_obs_monitors(), "" if it is not known"""
        return self.monitor_ids[index - 1] if 1 <= index <= len(self.monitor_ids) else ""

    # settings that change the encoder, video or buffer itself: OBS only accepts them while the buffer is stopped
    RESTART_KEYS = {
        "video": ("fps", "output_width", "output_height", "scale_filter"),
        "encoder": ("codec", "rate_control", "cqp", "preset", "bitrate_kbps", "keyframe_sec", "x264_preset"),
        "replay": ("buffer_seconds", "ram_safety_factor"),
    }
    LIVE_KEYS = {"capture": None}  # sources and audio devices can be swapped while recording

    @staticmethod
    def _changed(old: dict, new: dict, groups: dict) -> list[str]:
        out = []
        for sec, keys in groups.items():
            o, n = old.get(sec, {}), new.get(sec, {})
            for k in (keys or set(o) | set(n)):
                if o.get(k) != n.get(k):
                    out.append(f"{sec}.{k}")
        return out

    def _monitor_size(self, cap: dict) -> tuple[int, int] | None:
        try:
            items = self._monitor_items()
        except ObsError:
            return None
        index = self._display_place(cap, items)
        parsed = [MONITOR_RE.search(str(i.get("itemName"))) for i in items]
        m = None
        if index >= 1 and index <= len(parsed):
            m = parsed[index - 1]
        else:
            m = next((p for p in parsed if p and p.group(3) == "0" and p.group(4) == "0"), None)
        return (int(m.group(1)), int(m.group(2))) if m else None

    def buffer_restart_reasons(self, cfg: dict) -> list[str]:
        """What in cfg would interrupt the replay buffer if applied now (empty = applies seamlessly)"""
        reasons = self._changed(self.cfg, cfg, self.RESTART_KEYS)
        old_mon = int(self.cfg["capture"].get("monitor", 0))
        new_mon = int(cfg["capture"].get("monitor", 0))
        if old_mon != new_mon and self.connected and self.base_size:
            size = self._monitor_size(cfg["capture"])
            if size and size != tuple(self.base_size):
                reasons.append("capture.monitor (different resolution)")
        return reasons

    def apply_config(self, cfg: dict) -> str:
        """Applies a changed config with the least disruption:
        - names, folders, GUI options: nothing is sent to OBS
        - display, cursor, audio devices, Discord: sources are updated live, the buffer keeps recording
        - video, encoder, buffer length: the buffer has to restart (OBS rule), the old buffer is lost
        Returns "none", "live" or "restart" """
        with self._start_lock:
            old = self.cfg
            # status() asks OBS, so a connection that broke a moment ago is noticed here and not half-way.
            # A short drop is no reason to restart OBS and lose the buffer
            if not self.status()["connected"]:
                try:
                    self.ensure_connected(timeout=3)
                except ObsError as e:
                    log.info("Applying settings without a connection to OBS: %s", e)
            restart = self.buffer_restart_reasons(cfg)
            live = self._changed(old, cfg, self.LIVE_KEYS)
            left = ["a change that did not go through before"] if self.unfinished else []
            if self.unfinished == "all":
                restart = restart or left
            else:
                live = live or left
            folder = clips_dir(cfg)
            self.cfg = cfg
            self.buffer_mb = estimate_buffer_mb(cfg, self.base_size)
            if self.connected and not restart and folder != self.clips_dir:
                self.set_output_dir(folder)
            if not self.connected:
                if not self.exe.exists() or not (restart or live):
                    log.info("Settings saved, OBS gets them at its next start")
                    return "none"
                mode = "start"
            elif restart:
                log.info("Restarting the replay buffer to apply: %s", ", ".join(restart))
                self.clips_dir = folder
                self.ready, self.unfinished, self._finish_left = False, "all", 3
                self.configure()
                self.ready, self.unfinished = True, ""
                log.info("Settings applied")
                return "restart"
            elif live:
                log.info("Applying live, the buffer keeps recording: %s", ", ".join(live))
                self.unfinished, self._finish_left = "live", 3
                self._apply_live()
                self.unfinished = ""
                log.info("Settings applied")
                return "live"
            else:
                log.info("Settings saved (nothing to change in OBS)")
                return "none"
        if mode == "start":
            self.start()
        return "restart"

    def _apply_live(self) -> None:
        """Display, cursor and sound: OBS takes them while the buffer is recording"""
        self._setup_display()
        self._fit_display()
        self._setup_audio()

    def set_output_dir(self, folder: Path) -> None:
        """Another folder for clips while the buffer is recording. The replay buffer looks up its folder at every save,
        so it gets the new one without a restart, and the profile keeps it for the next start. If OBS refuses, it
        goes on writing to the old folder and replay.py moves the clips from there"""
        try:
            for out in self.req("GetOutputList").get("outputs", []):
                if out.get("outputKind") == "replay_buffer":
                    self.req("SetOutputSettings", {"outputName": out["outputName"],
                                                   "outputSettings": {"directory": str(folder)}})
            self.req("SetProfileParameter", {"parameterCategory": "AdvOut", "parameterName": "RecFilePath",
                                             "parameterValue": str(folder)})
            self.clips_dir = folder
            log.info("OBS writes to %s now", folder)
        except OBSSDKRequestError as e:
            log.info("OBS keeps its folder until the buffer restarts, clips are moved from it: %s", e)

    def _mute(self, name: str, muted: bool) -> None:
        try:
            self.req("SetInputMute", {"inputName": name, "inputMuted": muted})
        except OBSSDKRequestError as e:
            log.warning("Could not change audio for %s: %s", name, e)

    def _wait_buffer(self, active: bool, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.replay_buffer_active() == active:
                return True
            time.sleep(0.3)
        return False


class _AdoptedProcess:
    """Minimal Popen-like wrapper for an OBS process this program did not start itself"""

    def __init__(self, pid: int):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return None if self.pid in find_obs_pids() else 0


_controller: ObsController | None = None
_controller_lock = threading.Lock()


def get_controller(cfg: dict | None = None) -> ObsController:
    """Shared controller instance for the GUI, replay.py and a future voice module"""
    global _controller
    with _controller_lock:
        if _controller is None:
            _controller = ObsController(cfg)
        return _controller
