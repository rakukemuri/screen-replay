"""Program updates and the change history (sidebar > About): looks up the newest release of Screen Replay on GitHub,
downloads its installer and runs it. Only the installed build updates itself; a copy started from the source code
is sent to the release page instead, its files belong to git
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import i18n
from components import APP_DIR, Cancelled
from version import __version__

log = logging.getLogger("screen_replay.updates")

REPO_URL = "https://github.com/rakukemuri/screen-replay"
RELEASES_URL = REPO_URL + "/releases/latest"  # the page for an update by hand
LATEST_API = "https://api.github.com/repos/rakukemuri/screen-replay/releases/latest"  # no drafts, no pre-releases
ASSET_RE = re.compile(r"^ScreenReplay-Setup-\d+(?:\.\d+)+\.exe$")
CHANGELOG = Path(__file__).resolve().with_name("CHANGELOG.md")  # in the bundle when installed
CHANGELOG_RU = CHANGELOG.with_name("CHANGELOG.ru.md")
SPOILER_RE = re.compile(r"<details[^>]*>\s*<summary>.*?</summary>(.*?)(?:</details>|\Z)", re.S | re.I)
UPDATE_DIR = APP_DIR / "cache" / "update"
CAN_INSTALL = bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


@dataclass
class Release:
    version: str
    notes: str
    page: str
    url: str = ""  # the installer, empty when the release has none
    name: str = ""
    size: int = 0
    sha256: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.0.4' -> (1, 0, 4); () when it is not a version"""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(n) for n in m.group(1).split(".")) if m else ()


def is_newer(version: str, than: str = __version__) -> bool:
    a, b = parse_version(version), parse_version(than)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def history() -> list[tuple[str, list[str]]]:
    """The change history in the language of the program, newest first. A version without a translation stays English"""
    items = _read_history(CHANGELOG)
    if i18n.LANG == "ru":
        ru = dict(_read_history(CHANGELOG_RU))
        items = [(v, ru.get(v) or lines) for v, lines in items]
    return items


def _read_history(path: Path) -> list[tuple[str, list[str]]]:
    """A changelog file as [(version, [change, ...]), ...], in the order of the file"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as e:
        log.warning("No change history: %s", e)
        return []
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            out.append((line[3:].strip(), []))
        elif out and line.strip():
            out[-1][1].append(re.sub(r"^\s*[-*]\s+", "", line).strip())
    return out


def note_lines(body: str) -> list[str]:
    """The text of a GitHub release as plain lines: English, or the Russian text from its spoiler
    (.github/release_notes.sh) when the program is in Russian"""
    ru = SPOILER_RE.search(body)
    if ru and i18n.LANG == "ru" and ru.group(1).strip():
        body = ru.group(1)
    else:
        body = SPOILER_RE.sub("", body)
    return [re.sub(r"^\s*[-*]\s+", "", s).strip() for s in body.splitlines() if s.strip()]


def _open(url: str, timeout: float, accept: str = "*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": "ScreenReplay", "Accept": accept})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise RuntimeError("GitHub allows no more requests for now, try again in an hour") from e
        raise RuntimeError(f"GitHub answered with error {e.code}") from e
    except OSError as e:  # URLError too
        raise RuntimeError(f"No connection to GitHub: {getattr(e, 'reason', e)}") from e


def latest() -> Release:
    """The newest published release, whatever version is running"""
    with _open(LATEST_API, 20, "application/vnd.github+json") as r:
        data = json.load(r)
    version = str(data.get("tag_name", "")).removeprefix("v")
    if not parse_version(version):
        raise RuntimeError("GitHub sent an answer the program does not understand")
    rel = Release(version, data.get("body") or "", f"{REPO_URL}/releases/tag/v{version}")
    for a in data.get("assets", []):
        url = str(a.get("browser_download_url", ""))
        if ASSET_RE.match(a.get("name", "")) and url.startswith(REPO_URL + "/releases/download/"):
            kind, _, digest = str(a.get("digest") or "").partition(":")
            rel.url, rel.name, rel.size = url, a["name"], int(a.get("size") or 0)
            rel.sha256 = digest.lower() if kind == "sha256" else ""
            break
    log.info("Newest release on GitHub: %s, running: %s", version, __version__)
    return rel


def _check_file(path: Path, rel: Release) -> None:
    """Only the exact file GitHub has published is ever run"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while buf := f.read(1 << 20):
            h.update(buf)
    if not rel.sha256 or h.hexdigest() != rel.sha256:
        raise RuntimeError("The downloaded installer is damaged, download it again")


def download(rel: Release, progress: Callable[[float], None] | None = None,
             cancel: threading.Event | None = None) -> Path:
    """Downloads the installer of a release into the cache and checks it. progress(0..1)"""
    if not rel.url:
        raise RuntimeError("This release has no installer")
    clean()
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    target = UPDATE_DIR / rel.name
    part = target.with_name(target.name + ".part")
    try:
        with _open(rel.url, 60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or rel.size or 1)
            n = 0
            while True:
                if cancel and cancel.is_set():
                    raise Cancelled()
                try:
                    buf = r.read(1 << 18)
                except OSError as e:
                    raise RuntimeError(f"No connection to GitHub: {e}") from e
                if not buf:
                    break
                f.write(buf)
                n += len(buf)
                if progress:
                    progress(min(1.0, n / total))
        _check_file(part, rel)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    log.info("Update %s downloaded", rel.version)
    return target


def installer_args(path: Path, lang: str) -> list[str]:
    """Silent, but with the progress window. The tasks stay as they are on this PC (shortcut, start with Windows,
    OBS), so an update never brings back what the user has removed. /relaunch is ours, see [Run] in setup.iss"""
    # the mode of this copy, so that setup does not ask: only an install for all users has the folder "uninstall"
    mode = "/ALLUSERS" if (APP_DIR / "uninstall").is_dir() else "/CURRENTUSER"
    return [str(path), "/SILENT", mode, "/NORESTART", f"/DIR={APP_DIR}", f"/LANG={lang}",
            "/MERGETASKS=!obs,!desktopicon,!autostart", "/relaunch=1"]


def start_installer(path: Path, rel: Release) -> None:
    """Runs the downloaded installer. It asks this copy to exit (--quit), waits, replaces the files and starts the
    new version"""
    _check_file(path, rel)
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    # PyInstaller points the DLL search at _internal and child processes inherit that: the installer would load our
    # DLLs and then could not replace them
    k32.SetDllDirectoryW(None)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")  # the new version starts as a program of its own
    try:
        subprocess.Popen(installer_args(path, i18n.LANG), cwd=str(path.parent), env=env, close_fds=True)
    except OSError:
        k32.SetDllDirectoryW(ctypes.c_wchar_p(getattr(sys, "_MEIPASS", None)))
        raise
    log.info("Installer of %s started", rel.version)


def clean() -> None:
    """Removes installers of earlier updates"""
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
