"""Saving the last N seconds of the screen from the OBS replay buffer

Public API (independent of the GUI, can be called from a voice module):

    import obs_controller, replay
    obs_controller.get_controller().start()   # once at program start
    path = replay.save_last(300)              # last 5 minutes -> path to mp4

save_last_ex() returns a detailed SaveResult (including whether the buffer was shorter than requested)
"""
from __future__ import annotations

import itertools
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import naming
import obs_controller as oc

log = logging.getLogger("screen_replay.replay")


class ReplayError(RuntimeError):
    pass


class ReplayBusyError(ReplayError):
    pass


@dataclass
class SaveResult:
    path: Path
    requested_seconds: float
    saved_seconds: float
    truncated: bool  # True if the buffer held less than requested
    message: str


_save_lock = threading.Lock()
_ffmpeg_cache: str | None = None
PART = ".part"  # a clip gets its real name only when it is complete, so the gallery never shows a half-written one
_raw_files: list[Path] = []  # full buffer files in work: the gallery must not open them, or they cannot be deleted


def in_progress(path: Path) -> bool:
    return path in _raw_files


def save_last(seconds: float, *, controller: oc.ObsController | None = None) -> str:
    """Saves the last `seconds` seconds and returns the path to the finished mp4"""
    return str(save_last_ex(seconds, controller=controller).path)


def save_last_ex(seconds: float, *, controller: oc.ObsController | None = None) -> SaveResult:
    seconds = float(seconds)
    if seconds <= 0:
        raise ValueError("Duration must be greater than zero")
    ctrl = controller or oc.get_controller()
    rp = ctrl.cfg["replay"]

    if str(rp.get("on_busy", "reject")).lower() == "queue":
        acquired = _save_lock.acquire(timeout=float(rp.get("queue_timeout", 300)))
    else:
        acquired = _save_lock.acquire(blocking=False)
    if not acquired:
        raise ReplayBusyError("A clip is already being saved. Wait for it to finish and try again")
    try:
        return _do_save(ctrl, seconds)
    finally:
        _save_lock.release()


def _do_save(ctrl: oc.ObsController, seconds: float) -> SaveResult:
    timeout = float(ctrl.cfg["replay"].get("save_timeout", 30))
    started = datetime.now()

    try:
        ctrl.ensure_connected()
        if not ctrl.replay_buffer_active():
            raise ReplayError("Replay buffer is not active - nothing to save")
        if not ctrl.clips_dir.is_dir():  # deleted, or its drive was unplugged: OBS could not write the file
            ctrl.set_output_dir(oc.clips_dir(ctrl.cfg))
        prev = ctrl.last_replay_path()
        ctrl.replay_saved.clear()
        ctrl.last_saved_event_path = None
        log.info("Saving OBS replay buffer ...")
        ctrl.save_replay_buffer()
        raw = _wait_for_replay_file(ctrl, prev, timeout, started.timestamp())
    except (oc.ObsError, oc.OBSSDKRequestError) as e:
        raise ReplayError(str(e)) from e

    _raw_files.append(raw)
    try:
        return _cut(ctrl, raw, seconds, started, timeout)
    finally:
        _raw_files.remove(raw)


def _cut(ctrl: oc.ObsController, raw: Path, seconds: float, started: datetime, timeout: float) -> SaveResult:
    """The clip out of the full buffer file written by OBS"""
    rp = ctrl.cfg["replay"]
    _wait_file_stable(raw, timeout)
    ffmpeg = find_ffmpeg(ctrl.cfg)
    duration = probe_duration(ffmpeg, raw)
    keep_full = bool(rp.get("keep_full_replay", False))

    take_all = duration is not None and seconds >= duration - 1.0
    truncated = duration is not None and seconds > duration + 1.0
    saved = duration if take_all and duration else seconds

    # OBS may still write to another folder (see set_output_dir), the clip goes to the one from Settings
    try:
        out_dir = oc.clips_dir(ctrl.cfg)
    except OSError:
        out_dir = raw.parent
    name = naming.render(ctrl.cfg.get("naming", {}).get("clip", naming.DEFAULT_CLIP), started, saved)
    out = _unique(out_dir / f"{name}.mp4")
    part = out.with_name(out.name + PART)

    try:
        if not (take_all and not keep_full and _rename(raw, out)):
            if take_all:
                shutil.copy2(raw, part)
            else:
                _trim(ffmpeg, raw, part, seconds)
            publish(part, out)
            if not keep_full:
                _delete(raw)
    except OSError as e:
        raise ReplayError(f"Could not write the clip to {out_dir} ({e}). Full buffer: {raw}") from e
    finally:
        try:
            part.unlink(missing_ok=True)  # what a failed attempt left
        except OSError as e:
            log.warning("Could not delete %s: %s", part, e)

    if truncated:
        msg = (f"Requested {_fmt_duration(seconds)}, but the buffer only had {_fmt_duration(saved)} - "
               f"saved everything available: {out.name}")
        log.warning(msg)
    else:
        msg = f"Saved {_fmt_duration(saved)}: {out.name}"
        log.info(msg)
    return SaveResult(path=out, requested_seconds=seconds, saved_seconds=saved, truncated=truncated, message=msg)


def _rename(raw: Path, out: Path) -> bool:
    """False: the file has to be copied (the clips folder is on another drive, or another program holds the file)"""
    for left in range(9, -1, -1):
        try:
            os.replace(raw, out)
            return True
        except PermissionError:  # an antivirus looks at the new file
            if not left:
                return False
            time.sleep(0.3)
        except OSError:
            return False
    return False


def publish(part: Path, out: Path) -> None:
    """A complete clip gets its real name. If an antivirus holds the new file for long, it is copied"""
    if not _rename(part, out):
        shutil.copyfile(part, out)


def _delete(raw: Path) -> None:
    """The full buffer is up to several GB, so it must not stay when another program holds it for a moment"""
    def tries(n: int) -> OSError | None:
        for left in range(n - 1, -1, -1):
            try:
                raw.unlink(missing_ok=True)
                return None
            except OSError as e:
                if not left:
                    return e
                time.sleep(1)
        return None

    def later():
        error = tries(60)
        _raw_files.remove(raw)
        if error is not None:
            log.warning("Could not delete the full buffer file %s: %s", raw, error)

    if tries(1) is not None:
        _raw_files.append(raw)
        threading.Thread(target=later, name="delete-raw", daemon=True).start()


def _written_since(folder: Path, since: float) -> int:
    """Size of the buffer files OBS has written to the folder since that moment (it names them "Replay ...")"""
    size = 0
    try:
        for p in folder.glob("Replay*"):
            st = p.stat()  # not DirEntry.stat(): Windows updates the folder's own data only when the file is closed
            if max(st.st_mtime, st.st_ctime) >= since - 2:
                size += st.st_size
    except OSError:
        pass
    return size


def _wait_for_replay_file(ctrl: oc.ObsController, prev: str | None, timeout: float, since: float) -> Path:
    """OBS reports the file only after writing all of it. A long buffer on a hard disk takes minutes, so the timeout
    counts from the moment the file stopped growing"""
    deadline = time.monotonic() + timeout
    size, look_at = 0, 0.0
    while time.monotonic() < deadline:
        if time.monotonic() >= look_at:
            look_at = time.monotonic() + 2
            now = _written_since(ctrl.clips_dir, since)
            if now > size:
                size, deadline = now, time.monotonic() + timeout
        if ctrl.replay_saved.is_set() and ctrl.last_saved_event_path:
            p = Path(ctrl.last_saved_event_path)
            if str(p) != prev and p.exists():
                return p
        p_str = ctrl.last_replay_path()
        if p_str and p_str != prev and Path(p_str).exists():
            return Path(p_str)
        time.sleep(0.25)
    raise ReplayError(f"OBS did not report the saved file within {timeout:.0f} s")


def _wait_file_stable(path: Path, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last, stable = -1, 0
    while time.monotonic() < deadline:
        try:
            size = path.stat().st_size
        except OSError:
            size = -1
        if size > 0 and size == last:
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
        last = size
        time.sleep(0.5)
    log.warning("File %s is still growing, continuing anyway", path.name)


def find_ffmpeg(cfg: dict) -> str:
    global _ffmpeg_cache
    if _ffmpeg_cache:
        return _ffmpeg_cache
    local = oc.resolve_path(cfg["replay"].get("ffmpeg_path", "ffmpeg/ffmpeg.exe"))
    if local.exists():
        _ffmpeg_cache = str(local)
    else:
        try:
            import imageio_ffmpeg
            _ffmpeg_cache = imageio_ffmpeg.get_ffmpeg_exe()
            log.info("Using ffmpeg from imageio-ffmpeg")
        except Exception:
            _ffmpeg_cache = shutil.which("ffmpeg")
    if not _ffmpeg_cache:
        raise ReplayError("ffmpeg not found: put ffmpeg.exe into ./ffmpeg/ or install imageio-ffmpeg")
    return _ffmpeg_cache


FFMPEG_TIMEOUT = 300  # s: a hung ffmpeg must not hold the save lock forever
SLOW_DISK = 8_000_000  # bytes/s: cutting reads and writes the clip twice, so big files get more time than that


def _run(args: list[str], timeout: float = FFMPEG_TIMEOUT) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=oc.CREATE_NO_WINDOW)
    oc.bind_to_program_lifetime(proc.pid)  # ffmpeg dies together with the program
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise ReplayError(f"ffmpeg did not finish within {timeout:.0f} s and was stopped") from None
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def probe_duration(ffmpeg: str, path: Path) -> float | None:
    res = _run([ffmpeg, "-hide_banner", "-i", str(path)])
    text = res.stderr.decode("utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        log.warning("Could not determine the duration of %s", path.name)
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _trim(ffmpeg: str, src: Path, dst: Path, seconds: float) -> None:
    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-sseof", f"-{seconds:.3f}", "-i", str(src),
        "-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero",
        "-movflags", "+faststart", "-f", "mp4", str(dst),
    ]
    log.info("Trimming to the last %s without re-encoding ...", _fmt_duration(seconds))
    res = _run(args, max(FFMPEG_TIMEOUT, src.stat().st_size / SLOW_DISK))
    if res.returncode != 0 or not dst.exists():
        tail = res.stderr.decode("utf-8", errors="ignore").strip()[-800:]
        raise ReplayError(f"ffmpeg failed to trim the file (code {res.returncode}). Full buffer: {src}\n{tail}")


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in itertools.count(2):
        p = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not p.exists():
            return p
    return path


def _fmt_minutes(m: float) -> str:
    r = round(m)
    if abs(m - r) < 0.05:
        return str(int(r))
    return f"{m:.1f}"


def _fmt_duration(sec: float) -> str:
    sec = int(round(sec))
    m, s = divmod(sec, 60)
    if m and s:
        return f"{m} min {s} s"
    if m:
        return f"{m} min"
    return f"{s} s"
