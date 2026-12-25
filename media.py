"""Video helpers built on ffmpeg: metadata, thumbnails, trimming and cropping

Independent of the GUI, like replay.py
"""
from __future__ import annotations

import logging
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import obs_controller as oc
import replay

log = logging.getLogger("screen_replay.media")

VIDEO_EXTS = {".mp4", ".mkv", ".mov"}


@dataclass
class MediaInfo:
    path: Path
    size: int = 0
    mtime: float = 0.0
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    vcodec: str = ""
    acodec: str = ""
    bitrate_kbps: int = 0
    audio_tracks: list = field(default_factory=list)  # titles of audio streams ("" if untitled)
    extra: dict = field(default_factory=dict)

    @property
    def resolution(self) -> str:
        return f"{self.width}x{self.height}" if self.width else ""


def ffmpeg_exe() -> str:
    return replay._ffmpeg_cache or replay.find_ffmpeg(oc.load_config())  # config is read from disk only once


def _communicate(proc: subprocess.Popen, timeout: float) -> tuple[bytes | None, bytes | None]:
    """communicate() that never leaves a hung ffmpeg behind"""
    try:
        return proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise


def _popen(args: list[str], **kw) -> subprocess.Popen:
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, creationflags=oc.CREATE_NO_WINDOW, **kw)
    oc.bind_to_program_lifetime(proc.pid)
    return proc


def probe(path: Path) -> MediaInfo:
    st = path.stat()
    info = MediaInfo(path=path, size=st.st_size, mtime=st.st_mtime)
    proc = _popen([ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    _, err = _communicate(proc, 30)
    text = err.decode("utf-8", errors="ignore")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"bitrate:\s*(\d+)\s*kb/s", text)
    if m:
        info.bitrate_kbps = int(m.group(1))
    in_audio = False
    for line in text.splitlines():
        if line.strip().startswith("Stream #"):
            in_audio = "Audio:" in line
            if in_audio:
                info.audio_tracks.append("")
        elif in_audio and re.match(r"\s+(title|name)\s*:", line):
            info.audio_tracks[-1] = line.split(":", 1)[1].strip()
        if "Video:" in line and not info.vcodec:
            mm = re.search(r"Video:\s*(\w+)", line)
            info.vcodec = mm.group(1) if mm else ""
            mm = re.search(r",\s*(\d{2,5})x(\d{2,5})", line)
            if mm:
                info.width, info.height = int(mm.group(1)), int(mm.group(2))
            mm = re.search(r"([\d.]+)\s*fps", line)
            if mm:
                info.fps = float(mm.group(1))
        elif "Audio:" in line and not info.acodec:
            mm = re.search(r"Audio:\s*(\w+)", line)
            info.acodec = mm.group(1) if mm else ""
    return info


def thumbnail(src: Path, dst: Path, at: float = 1.0, width: int = 480) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(at, 0):.2f}", "-i", str(src),
            "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)]
    proc = _popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    _communicate(proc, 60)
    if not dst.exists() and at > 0:
        return thumbnail(src, dst, 0, width)
    return dst.exists()


def sprite_count(duration: float, frames: int = 24) -> int:
    """How many frames the hover strip has: a short clip gets fewer of them"""
    return max(2, min(frames, int(duration) + 1))


def _keyframe_gap(src: Path, at: float) -> float:
    """Seconds between `at` and the keyframe before it"""
    proc = _popen([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-noaccurate_seek", "-ss", f"{at:.2f}",
                   "-i", str(src), "-map", "0:v:0", "-c", "copy", "-frames:v", "1", "-f", "framecrc", "-"],
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out, _ = _communicate(proc, 30)
    m = re.search(rb"#tb 0: (\d+)/(\d+).*\n0,\s*-?\d+,\s*(-?\d+),", out, re.DOTALL)
    return -int(m.group(3)) * int(m.group(1)) / int(m.group(2)) if m else at


def sprite(src: Path, dst: Path, duration: float, frames: int = 24, width: int = 320, exact: bool = False) -> bool:
    """Horizontal strip of `frames` evenly spaced frames for hover scrubbing in the gallery.
    One ffmpeg process with a fast seek per frame, so it does not decode the whole video"""
    if duration <= 0:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    frames = sprite_count(duration, frames)
    # every input has a decoder of its own: with all CPU threads in each, a 4K clip took gigabytes of memory.
    # In a long clip the keyframe before the moment is close enough, and only that one frame is decoded
    step = duration / frames
    quick = not exact and step >= 5 and _keyframe_gap(src, duration * 0.9) <= step
    decode = ["-threads", "1"] + (["-skip_frame", "nokey", "-noaccurate_seek"] if quick else [])
    args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y"]
    for i in range(frames):
        t = min(duration - 0.3, (i + 0.5) * duration / frames)
        args += [*decode, "-ss", f"{max(t, 0):.2f}", "-i", str(src)]
    chains = [f"[{i}:v:0]trim=end_frame=1,setpts=0,scale={width}:-2,setsar=1,format=yuvj420p[f{i}]"
              for i in range(frames)]
    chains.append("".join(f"[f{i}]" for i in range(frames)) + f"hstack=inputs={frames}[out]")
    args += ["-filter_complex", ";".join(chains), "-map", "[out]", "-frames:v", "1", "-q:v", "5", str(dst)]
    proc = _popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    _, err = _communicate(proc, 180)
    if proc.returncode != 0:
        log.debug("sprite failed for %s: %s", src.name, err.decode("utf-8", "ignore")[-300:])
    if quick and not dst.exists():
        return sprite(src, dst, duration, frames, width, exact=True)
    return dst.exists()


@dataclass
class Crop:
    x: int
    y: int
    w: int
    h: int

    def even(self) -> "Crop":
        e = lambda v: max(2, int(v) // 2 * 2)
        return Crop(e(self.x) if self.x > 1 else 0, e(self.y) if self.y > 1 else 0, e(self.w), e(self.h))


class ExportCancelled(Exception):
    pass


EXPORT_PRESETS = ("original", "1080p", "720p", "discord")
DISCORD_LIMIT = int(19.5 * 1024 * 1024)  # user: Discord 20 MB, aim at 19.5 to be sure
_AUDIO_KBPS = {"1080p": 160, "720p": 160, "discord": 128}
_VIDEO_KBPS = {"1080p": 10000, "720p": 5000}  # user's bitrates
_HEIGHT = {"1080p": 1080, "720p": 720}
GPU_DECODE = True  # NVDEC decode + scale_cuda before the CPU path (user asked); False = CPU decode only


def discord_kbps(duration: float, src_kbps: int = 0, limit: int = DISCORD_LIMIT) -> int:
    """Video bitrate (kbit/s) that fits the clip into limit bytes with 4 % headroom for the container;
    never above the source's own bitrate (more would only grow the file)"""
    k = int(limit * 8 * 0.96 / 1000 / max(0.5, duration)) - _AUDIO_KBPS["discord"]
    return min(k, src_kbps) if src_kbps else k


# Discord: the biggest picture that still gets enough bits. Bits per pixel per frame (bpp) for H.264 with the
# p7 / multipass / AQ settings: >= 0.07 looks clean on game footage, 0.05 is the lowest still acceptable
# (only for the last step); less = blocky mush, then the export is refused
DISCORD_LADDER = ((1080, 60), (1080, 30), (720, 60), (720, 30), (540, 30), (480, 30))
BPP_GOOD, BPP_MIN = 0.07, 0.05


def fit_size(w: int, h: int, height: int) -> tuple[int, int]:
    """w x h fitted into a 16:9 box of that height (ultrawide is limited by width), no upscale, even sizes"""
    bw = height * 16 // 9
    sc = min(1.0, bw / w, height / h)
    return max(2, round(w * sc / 2) * 2), max(2, round(h * sc / 2) * 2)


def discord_plan(kbps: int, w: int, h: int, fps: float) -> tuple[int, int, int] | None:
    """(width, height, fps) for the Discord export at that video bitrate, None if even 480p30 would look bad"""
    w, h, fps = w or 1920, h or 1080, round(fps) or 60
    best = None
    for height, f in DISCORD_LADDER:
        ow, oh = fit_size(w, h, height)
        f = min(f, fps)
        bpp = kbps * 1000 / (ow * oh * f)
        if bpp >= BPP_GOOD:
            return ow, oh, f
        best = (ow, oh, f) if bpp >= BPP_MIN else None
    return best


def video_kbps(preset: str, duration: float, src_kbps: int = 0) -> int:
    if preset == "discord":
        return discord_kbps(duration, src_kbps)
    return min(_VIDEO_KBPS[preset], src_kbps or _VIDEO_KBPS[preset])


def estimate_size(preset: str, duration: float, src_size: int, src_duration: float) -> int:
    """Approximate output size in bytes for the menu"""
    if src_duration <= 0:
        return 0
    if preset == "original":
        return int(src_size * duration / src_duration)
    src_kbps = int(src_size * 8 / 1000 / src_duration)
    kb = video_kbps(preset, duration, src_kbps) + _AUDIO_KBPS[preset]
    return int(kb * 1000 / 8 * duration * 1.01)


def export_clip(src: Path, dst: Path, start: float, end: float, crop: Crop | None = None,
                precise: bool = False, progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None, mix: dict[int, float] | None = None,
                subs: Path | None = None, preset: str = "original", src_kbps: int = 0) -> Path:
    """preset: "original" (quality of the recording), "1080p" / "720p" (height capped, no upscale, 10 / 5 Mbit/s)
    or "discord" (fits DISCORD_LIMIT: bitrate from the duration, re-encoded smaller if it still comes out bigger).
    src_kbps = the source's bitrate: the bitrate is never raised above it"""
    dst = Path(dst)
    part = dst.with_name(dst.name + replay.PART)  # the gallery never shows a half-written clip
    try:
        kbps = 0 if preset == "original" else video_kbps(preset, end - start, src_kbps)
        args = (src, part, start, end, crop, precise, progress, cancel, mix, subs, preset, kbps)
        if preset == "discord":
            _export_discord(*args, src_kbps)
        else:
            _export(*args)
        replay.publish(part, dst)
    finally:
        _unlink(part)  # failed or cancelled
    return dst


def _export_discord(src: Path, dst: Path, start: float, end: float, crop: Crop | None, precise: bool,
                    progress: Callable[[float], None] | None, cancel: threading.Event | None,
                    mix: dict[int, float] | None, subs: Path | None, preset: str, kbps: int, src_kbps: int) -> None:
    info = probe(src)
    w, h = (crop.even().w, crop.even().h) if crop else (info.width, info.height)
    grown = False
    for _ in range(4):
        plan = discord_plan(kbps, w, h, info.fps)
        if plan is None:
            raise RuntimeError("clip too long for Discord: the quality would be too low")
        log.info("Discord export: %d kbit/s, %dx%d %d fps", kbps, *plan)
        _export(src, dst, start, end, crop, precise, progress, cancel, mix, subs, preset, kbps, plan)
        size = dst.stat().st_size
        if size > DISCORD_LIMIT:
            log.info("Discord export is %s, re-encoding smaller", human_size(size))
            kbps = int(kbps * DISCORD_LIMIT / size * 0.95)
            continue
        # came out clearly smaller than allowed (static picture): one more pass with the spare bits
        if not grown and size < DISCORD_LIMIT * 0.85 and (not src_kbps or kbps < src_kbps * 0.9):
            grown = True
            more = int(kbps * DISCORD_LIMIT / size * 0.92)
            kbps = min(more, src_kbps) if src_kbps else more
            log.info("Discord export is only %s, re-encoding at %d kbit/s", human_size(size), kbps)
            keep, fits = dst.with_name(dst.name + ".keep"), False
            oc.replace_file(dst, keep)
            try:
                plan = discord_plan(kbps, w, h, info.fps)
                _export(src, dst, start, end, crop, precise, progress, cancel, mix, subs, preset, kbps, plan)
                fits = dst.stat().st_size <= DISCORD_LIMIT
            except ExportCancelled:
                _unlink(keep)  # cancelled means no file, also not the one from the first pass
                raise
            except Exception as e:  # noqa: BLE001
                log.info("Bigger Discord pass failed: %s", e)
            if fits:
                _unlink(keep)
            else:
                oc.replace_file(keep, dst)
        return
    raise RuntimeError("Discord export stays over the size limit")


def _scale_h(h: int) -> str:
    """Height h (keeps the aspect ratio, also for ultrawide), never upscales, even sizes"""
    return f"scale=-2:'min({h},ih)',scale=trunc(iw/2)*2:trunc(ih/2)*2"


def _scale_box(w: int, h: int) -> str:
    """Fits the picture into w x h without upscaling, even sizes"""
    return (f"scale=w='min({w},iw)':h='min({h},ih)':force_original_aspect_ratio=decrease,"
            "scale=trunc(iw/2)*2:trunc(ih/2)*2")


def _export(src: Path, dst: Path, start: float, end: float, crop: Crop | None = None,
            precise: bool = False, progress: Callable[[float], None] | None = None,
            cancel: threading.Event | None = None, mix: dict[int, float] | None = None,
            subs: Path | None = None, preset: str = "original", kbps: int = 0,
            plan: tuple[int, int, int] | None = None) -> Path:
    """Cuts [start, end] seconds out of src.
    Without crop, mix and precise=False: stream copy (instant, starts at the nearest keyframe, ~1 s precision).
    With crop or precise=True: re-encode with NVENC (h264_nvenc), falling back to libx264.
    mix = {audio stream index: volume (1.0 = unchanged)}: those streams are mixed into one new audio track.
    subs = an .ass file (times relative to start, sized for the output picture) burned into the video"""
    src, dst = Path(src).absolute(), Path(dst).absolute()  # ffmpeg may run in another folder (subtitles)
    dst.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.05, end - start)
    run = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-nostats", "-progress", "pipe:1"]
    def mkbase(hw: list[str] = ()) -> list[str]:
        return [*run, *hw, "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{duration:.3f}"]
    base = mkbase()
    cwd = None
    if crop is None and not precise and not mix and subs is None and preset == "original":
        attempts = [base + ["-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero",
                            "-movflags", "+faststart", "-f", "mp4", str(dst)]]
    else:
        graph = []
        vmap, amap = "0:v:0", "0:a?"
        vf = []
        if crop is not None:
            c = crop.even()
            vf.append(f"crop={c.w}:{c.h}:{c.x}:{c.y}")
        if subs is not None:
            import subtitles
            flt, cwd = subtitles.burn_filter(subs)
            vf.append(flt)
        box = None
        if preset in _HEIGHT:  # fits into 1920x1080 / 1280x720: ultrawide is limited by its width
            box = (_HEIGHT[preset] * 16 // 9, _HEIGHT[preset])
        elif preset == "discord" and plan:
            box = (plan[0], plan[1])
        cpu_only = bool(vf)  # crop / subtitles are CPU filters: then the GPU only decodes
        if box:  # exact size (the decrease-and-round scale gave 1916 instead of 1920 for ultrawide)
            if crop is not None:
                iw, ih = crop.even().w, crop.even().h
            else:
                pi = probe(src)
                iw, ih = pi.width, pi.height
            if iw and ih:
                sc = min(1.0, box[0] / iw, box[1] / ih)
                ow, oh = max(2, round(iw * sc / 2) * 2), max(2, round(ih * sc / 2) * 2)
                if (ow, oh) != (iw, ih):
                    vf.append(f"scale={ow}:{oh}")
            else:
                vf.append(_scale_box(*box))
        rfps = plan[2] if preset == "discord" and plan else 0
        if preset in _HEIGHT and probe(src).fps > 61:  # their bitrate is meant for 60 fps
            rfps = 60
        if rfps:
            vf.append(f"fps={rfps}")
        if preset != "original":
            vf.append("format=yuv420p")
            if not mix:
                amap = "0:a:0?"  # track 1 = the full mix; one track is what sites and messengers play
        if vf:
            graph.append(f"[0:v:0]{','.join(vf)}[v]")
            vmap = "[v]"
        if mix:
            labels = []
            for i, vol in sorted(mix.items()):
                graph.append(f"[0:a:{i}]volume={max(0.0, vol):.3f}[a{i}]")
                labels.append(f"[a{i}]")
            if len(labels) == 1:
                graph.append(f"{labels[0]}anull[aout]")
            else:
                graph.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest[aout]")
            amap = "[aout]"
        common = (["-filter_complex", ";".join(graph)] if graph else []) + ["-map", vmap, "-map", amap]
        if mix:
            common += ["-metadata:s:a:0", "title=Mix"]
        tail = ["-c:a", "aac", "-b:a", f"{_AUDIO_KBPS.get(preset, 192)}k", "-movflags", "+faststart",
                "-f", "mp4", str(dst)]
        if preset in _HEIGHT or preset == "discord":
            # user: best quality per MB, speed matters less -> slowest NVENC preset, two passes, look-ahead,
            # adaptive quantization and B-frames as references (all plain H.264 High, plays everywhere)
            k = kbps if preset in _HEIGHT else max(100, kbps)
            peak = k * 6 // 5 if preset in _HEIGHT else k * 3 // 2
            rate = ["-b:v", f"{k}k", "-maxrate", f"{peak}k", "-bufsize", f"{k * 2}k"]
            nv = (["-preset", "p7", "-tune", "hq", "-rc", "vbr", "-multipass", "fullres", "-rc-lookahead", "32",
                   "-spatial-aq", "1", "-temporal-aq", "1", "-aq-strength", "8", "-bf", "3", "-b_ref_mode", "middle",
                   "-profile:v", "high"] + rate)
            x = ["-preset", "slow", "-profile:v", "high"] + rate
        else:
            nv = ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0"]
            x = ["-preset", "veryfast", "-crf", "20"]
        attempts = [
            base + common + ["-c:v", "h264_nvenc"] + nv + tail,
            base + common + ["-c:v", "libx264"] + x + tail,
        ]
        # "Original quality" keeps the codec of the recording (HEVC / AV1 stay what they were);
        # H.264 above remains the fallback when that encoder is missing
        same = {"hevc": ["-c:v", "hevc_nvenc", *nv, "-tag:v", "hvc1"],
                "av1": ["-c:v", "av1_nvenc", *nv]}.get(probe(src).vcodec.lower()) if preset == "original" else None
        if same:
            attempts.insert(0, base + common + same + tail)
        # first try: decode on the GPU (NVDEC) and, without CPU filters, scale there too (scale_cuda), so the
        # frames never leave the GPU; any failure (old ffmpeg, 10-bit source, no NVIDIA) falls back to the above
        agraph = [g for g in graph if not g.startswith("[0:v:0]")]
        if cpu_only:
            gpu = mkbase(["-hwaccel", "cuda"]) + common
        else:
            gv, gmap = [], "0:v:0"
            if box:
                info = probe(src)
                if info.width and info.height:
                    sc = min(1.0, box[0] / info.width, box[1] / info.height)
                    w, h = max(2, round(info.width * sc / 2) * 2), max(2, round(info.height * sc / 2) * 2)
                    if (w, h) != (info.width, info.height):
                        gv.append(f"[0:v:0]scale_cuda={w}:{h}[v]")
                        gmap = "[v]"
            g = gv + agraph
            gpu = (mkbase(["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"])
                   + (["-filter_complex", ";".join(g)] if g else []) + ["-map", gmap, "-map", amap]
                   + (["-metadata:s:a:0", "title=Mix"] if mix else []) + (["-r", str(rfps)] if rfps else []))
        if GPU_DECODE:
            attempts.insert(0, gpu + (same or ["-c:v", "h264_nvenc"] + nv) + tail)
        if mix and crop is None and subs is None and not precise and preset == "original":
            # only the sound is new: the picture is copied from the keyframe on. The sound has its own input, so that
            # it also starts at the keyframe and ends together with the picture
            seek = ["-noaccurate_seek", "-ss", f"{start:.3f}"]
            sound = ";".join(graph).replace("[0:a:", "[1:a:").replace("[aout]", f",atrim=end={duration:.3f}[aout]")
            attempts.insert(0, [*run, *seek, "-t", f"{duration:.3f}", "-i", str(src), *seek, "-i", str(src),
                                "-filter_complex", sound, "-map", "0:v:0", "-map", "[aout]", "-metadata:s:a:0", "title=Mix",
                                "-c:v", "copy", "-avoid_negative_ts", "make_zero", *tail])
    last_err = ""
    for i, args in enumerate(attempts):
        if cancel and cancel.is_set():
            raise ExportCancelled()
        proc = _popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
        err_chunks: list[bytes] = []
        t = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True)
        t.start()
        for raw in proc.stdout:
            if cancel and cancel.is_set():
                proc.kill()
                proc.wait()
                _unlink(dst)
                raise ExportCancelled()
            line = raw.decode("ascii", errors="ignore").strip()
            if line.startswith(("out_time_us=", "out_time_ms=")) and progress:
                try:
                    progress(min(1.0, int(line.split("=", 1)[1]) / 1e6 / duration))
                except ValueError:
                    pass
        proc.wait()
        t.join(2)
        if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
            if progress:
                progress(1.0)
            return dst
        last_err = b"".join(err_chunks).decode("utf-8", errors="ignore").strip()[-600:]
        _unlink(dst)
        if i + 1 < len(attempts):
            log.info("Export attempt %d of %d failed (%s), trying the next encoder", i + 1, len(attempts),
                     last_err[-160:])
    raise RuntimeError(f"ffmpeg export failed: {last_err}")


def _unlink(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


def unique_path(path: Path) -> Path:
    return replay._unique(path)


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_time(sec: float, with_ms: bool = False) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    base = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    if with_ms:
        base += f".{int((sec - int(sec)) * 10)}"
    return base
