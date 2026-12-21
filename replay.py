"""Saving the last N seconds of the screen from the OBS replay buffer

Public API (independent of the GUI, can be called from a voice module):

    import obs_controller, replay
    obs_controller.get_controller().start()   # once at program start
    path = replay.save_last(300)              # last 5 minutes -> path to mp4

save_last_ex() returns a detailed SaveResult (including whether the buffer was shorter than requested)
"""
from __future__ import annotations

import logging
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
    rp = ctrl.cfg["replay"]
    timeout = float(rp.get("save_timeout", 30))
    started = datetime.now()

    try:
        ctrl.ensure_connected()
        if not ctrl.replay_buffer_active():
            raise ReplayError("Replay buffer is not active - nothing to save")
        prev = ctrl.last_replay_path()
        ctrl.replay_saved.clear()
        ctrl.last_saved_event_path = None
        log.info("Saving OBS replay buffer ...")
        ctrl.save_replay_buffer()
        raw = _wait_for_replay_file(ctrl, prev, timeout)
    except oc.ObsError as e:
        raise ReplayError(str(e)) from e

    _wait_file_stable(raw, timeout)
    ffmpeg = find_ffmpeg(ctrl.cfg)
    duration = probe_duration(ffmpeg, raw)
    keep_full = bool(rp.get("keep_full_replay", False))

    take_all = duration is not None and seconds >= duration - 1.0
    truncated = duration is not None and seconds > duration + 1.0
    saved = duration if take_all and duration else seconds

    # OBS keeps its output folder until the buffer restarts, so a new folder chosen in Settings
    # is applied here without interrupting the recording
    out_dir = oc.resolve_path(rp.get("clips_dir", raw.parent))
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        out_dir = raw.parent
    name = naming.render(ctrl.cfg.get("naming", {}).get("clip", naming.DEFAULT_CLIP), started, saved)
    out = _unique(out_dir / f"{name}.mp4")

    try:
        if take_all:
            if keep_full:
                shutil.copy2(raw, out)
            else:
                shutil.move(str(raw), str(out))  # os.replace fails when the clips folder is on another drive
        else:
            _trim(ffmpeg, raw, out, seconds)
            if not keep_full:
                try:
                    raw.unlink()
                except OSError as e:
                    log.warning("Could not delete the full buffer file %s: %s", raw, e)
    except OSError as e:
        raise ReplayError(f"Could not write the clip to {out_dir} ({e}). Full buffer: {raw}") from e

    if truncated:
        msg = (f"Requested {_fmt_duration(seconds)}, but the buffer only had {_fmt_duration(saved)} - "
               f"saved everything available: {out.name}")
        log.warning(msg)
    else:
        msg = f"Saved {_fmt_duration(saved)}: {out.name}"
        log.info(msg)
    return SaveResult(path=out, requested_seconds=seconds, saved_seconds=saved, truncated=truncated, message=msg)


def _wait_for_replay_file(ctrl: oc.ObsController, prev: str | None, timeout: float) -> Path:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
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
        "-movflags", "+faststart", str(dst),
    ]
    log.info("Trimming to the last %s without re-encoding ...", _fmt_duration(seconds))
    res = _run(args)
    if res.returncode != 0 or not dst.exists():
        tail = res.stderr.decode("utf-8", errors="ignore").strip()[-800:]
        raise ReplayError(f"ffmpeg failed to trim the file (code {res.returncode}). Full buffer: {src}\n{tail}")


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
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
