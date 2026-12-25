"""Components a fresh copy of the program downloads on request (Settings > Advanced > Components):
portable OBS Studio from its official GitHub release. The speech recognition models live in subtitles.py
"""
from __future__ import annotations

import json
import logging
import os
import sys
import re
import shutil
import stat
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

# installed build (PyInstaller): data lives next to Screen Replay.exe, not in the bundle
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
# The newest stable release is looked up on GitHub at install time (user asked: do not depend on one pinned
# version or link). The pinned version below is only the fallback when GitHub's API cannot be reached or
# the release has no portable Windows x64 zip
OBS_VERSION = "33.0.3"  # fallback, known to work with this program
OBS_BYTES = 235_774_237  # size of the fallback zip, for the progress before the server says it
OBS_LATEST_API = "https://api.github.com/repos/obsproject/obs-studio/releases/latest"
ASSET_RE = re.compile(r"^OBS-Studio-(\d+(?:\.\d+)+)-Windows-x64\.zip$")  # not -PDBs, not arm64


def _zip_name(version: str) -> str:
    return f"OBS-Studio-{version}-Windows-x64.zip"


def _pinned_release() -> tuple[str, str, int]:
    v = OBS_VERSION
    return v, f"https://github.com/obsproject/obs-studio/releases/download/{v}/{_zip_name(v)}", OBS_BYTES


def latest_release() -> tuple[str, str, int]:
    """(version, zip url, size) of the newest stable OBS release with a portable Windows x64 zip"""
    req = urllib.request.Request(OBS_LATEST_API, headers={"User-Agent": "ScreenReplay",
                                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    for a in data.get("assets", []):
        m = ASSET_RE.match(a.get("name", ""))
        if m:
            return m.group(1), a["browser_download_url"], int(a.get("size") or OBS_BYTES)
    raise RuntimeError(f"release {data.get('tag_name')} has no Windows x64 zip")


def _download(url: str, part: Path, size: int, progress, cancel) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "ScreenReplay"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or size)
        n = 0
        while True:
            if cancel and cancel.is_set():
                raise Cancelled()
            buf = r.read(1 << 20)
            if not buf:
                break
            f.write(buf)
            n += len(buf)
            if progress:
                progress(min(0.9, 0.9 * n / total))
        if n < int(r.headers.get("Content-Length") or 0):  # urllib ends quietly when the connection breaks
            raise RuntimeError(f"the download was cut off ({n // 1_000_000} of {total // 1_000_000} MB)")

log = logging.getLogger("screen_replay.components")


class Cancelled(Exception):
    pass


def obs_dir() -> Path | None:
    """The portable OBS next to the program (any folder with bin/64bit/obs64.exe), or None"""
    for exe in sorted(APP_DIR.glob("*/bin/64bit/obs64.exe")):
        d = exe.parent.parent.parent
        if not d.name.endswith(TEMP_SUFFIXES):
            return d
    return None


TEMP_SUFFIXES = (".unpack", ".removing")  # half-unpacked or half-deleted OBS folders, never used


def remove_obs(d: Path | None = None) -> None:
    """Deletes the portable OBS folder completely (Settings > Advanced > Components > Remove), so it can be
    downloaded again. OBS must already be closed. The folder is renamed first: a removal that stops half-way
    never leaves a broken OBS that the program would try to start.
    Only a copy next to the program is deleted, never the user's own OBS that [obs] dir in config.toml points to"""
    if d is None or d.parent != APP_DIR:
        d = obs_dir()
    if d is None:
        return
    for p in APP_DIR.glob(f"*{TEMP_SUFFIXES[1]}"):  # leftovers of an earlier removal
        shutil.rmtree(p, ignore_errors=True)
    trash = d.with_name(f"{d.name}.{int(time.time())}{TEMP_SUFFIXES[1]}")  # a leftover that cannot be deleted is no obstacle
    for attempt in range(10):  # files of a just-killed OBS can stay locked for a moment
        try:
            if d.exists():
                os.replace(d, trash)
            break
        except OSError:
            if attempt == 9:
                raise RuntimeError("OBS files are still in use, close OBS and try again")
            time.sleep(0.5)

    def force(func, path, _exc):  # read-only files
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass
    for attempt in range(5):
        shutil.rmtree(trash, onerror=force)
        if not trash.exists():
            break
        time.sleep(1)
    log.info("OBS removed from %s", d.name)


def obs_version(d: Path | None = None) -> str:
    """Version from the folder name (OBS-Studio-33.0.3-Windows-x64), empty when it has another name"""
    d = d or obs_dir()
    if not d:
        return ""
    parts = d.name.split("-")
    return parts[2] if len(parts) >= 4 and parts[0] == "OBS" else ""


def install_obs(progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> Path:
    """Downloads the newest portable OBS (or the pinned one if that fails) and unpacks it next to the
    program. progress(0..1)"""
    candidates = []
    try:
        candidates.append(latest_release())
    except Exception as e:  # noqa: BLE001 - no API access, rate limit, changed release layout
        log.warning("Could not look up the newest OBS release (%s), using %s", e, OBS_VERSION)
    if not candidates or candidates[0][0] != OBS_VERSION:
        candidates.append(_pinned_release())

    for i, (version, url, size) in enumerate(candidates):
        target = APP_DIR / f"OBS-Studio-{version}-Windows-x64"
        part = APP_DIR / (_zip_name(version) + ".part")
        tmp = target.with_name(target.name + ".unpack")
        log.info("Downloading OBS %s from %s", version, url)
        try:
            try:
                _download(url, part, size, progress, cancel)
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                if i + 1 < len(candidates):
                    log.warning("Download of OBS %s failed (%s), trying %s", version, e, candidates[i + 1][0])
                    continue
                raise
            if progress:
                progress(0.92)
            shutil.rmtree(tmp, ignore_errors=True)
            with zipfile.ZipFile(part) as z:  # bin/, core/, data/ at the root of the zip
                z.extractall(tmp)
            if not (tmp / "bin" / "64bit" / "obs64.exe").exists():
                raise RuntimeError("obs64.exe is not in the downloaded archive")
            (tmp / "portable_mode.txt").write_text("", encoding="utf-8")  # settings stay inside the folder
            if target.exists():
                shutil.rmtree(target)
            os.replace(tmp, target)
        finally:
            part.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)
        if progress:
            progress(1.0)
        log.info("OBS %s installed into %s", version, target.name)
        return target
    raise RuntimeError("no OBS release to download")
