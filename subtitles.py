"""Speech to subtitles for the editor: the microphone and Discord tracks are recognised separately with
the model chosen in Settings > Advanced (MODELS: Whisper via faster-whisper on the GPU with a CPU fallback,
or GigaAM / NVIDIA Parakeet via sherpa-onnx on the CPU), all local, and burned into the export with
ffmpeg's subtitles filter (libass).

Recognition runs in a separate Python process (this file with --worker), so a CUDA/cuDNN failure can never
take the program down, the GPU memory is freed when it ends and Cancel simply kills it. The worker writes
one JSON object per line to stdout.

The speech packages (~1.2 GB with the CUDA libraries) and the model (~1.6 GB) are downloaded on first use,
after the user agrees, into the program's .venv and ./models
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

# installed build: the program folder is next to Screen Replay.exe; the worker runs this file from the bundle
# under the downloaded runtime Python and gets the folder in SCREEN_REPLAY_DIR
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = (Path(os.environ["SCREEN_REPLAY_DIR"]) if os.environ.get("SCREEN_REPLAY_DIR")
           else Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent)
MODELS_DIR = APP_DIR / "models"
SUBS_DIR = APP_DIR / "cache" / "subs"
FONTS_DIR = Path(__file__).resolve().parent / "gui" / "fonts"  # in the bundle when installed
# Recognition models the user can pick (Settings > Advanced > Speech recognition, gui.subs_model).
# bytes = download size, pkg = size of the engine's packages when they are not installed yet.
# SuperWhisper s1-mini was considered (user asked): English only and Transformers/GGUF weights, no
# Russian, so it is not offered
_GIGAAM4 = "https://huggingface.co/ai-babai/gigaam-v4-onnx/resolve/d39e2a200f596315acef7003d246b65a73e9a327/ctc-e2e/"
_SHERPA_REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
MODELS: dict[str, dict] = {
    "large-v3-turbo": {"title": "Whisper large-v3-turbo", "by": "OpenAI", "engine": "whisper",
                       "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                       "bytes": 1_620_000_000, "langs": "99", "check": ["model.bin"]},
    "large-v3": {"title": "Whisper large-v3", "by": "OpenAI", "engine": "whisper",
                 "repo": "Systran/faster-whisper-large-v3",
                 "bytes": 3_090_000_000, "langs": "99", "check": ["model.bin"]},
    "gigaam-v4": {"title": "GigaAM v4", "by": "Sber", "engine": "sherpa", "kind": "ctc", "feature_dim": 64,
                  "bytes": 242_000_000, "langs": "ru en",
                  "files": {"model.int8.onnx": _GIGAAM4 + "model.int8.onnx", "tokens.txt": _GIGAAM4 + "tokens.txt"},
                  "check": ["model.int8.onnx", "tokens.txt"]},
    "parakeet-v3": {"title": "Parakeet TDT 0.6B v3", "by": "NVIDIA", "engine": "sherpa", "kind": "transducer",
                    "bytes": 488_000_000, "langs": "25",
                    "tar": _SHERPA_REL + "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
                    "check": ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"]},
}
DEFAULT_MODEL = "large-v3-turbo"
ENGINE_BYTES = {"whisper": 1_200_000_000, "sherpa": 40_000_000}  # pip packages (whisper: with CUDA libs)
SHERPA_PACKAGES = ["sherpa-onnx>=2.0", "numpy"]
_model = DEFAULT_MODEL


def set_model(key: str | None) -> None:
    """The model used by the next recognition (from gui.subs_model)"""
    global _model
    _model = key if key in MODELS else DEFAULT_MODEL


def current_model() -> str:
    return _model


def engine(key: str | None = None) -> str:
    return MODELS[key or _model]["engine"]


def model_dir(key: str | None = None) -> Path:
    return MODELS_DIR / (key or _model)
SAMPLE_RATE = 16000
CACHE_VERSION = 1
# faster-whisper is installed with --no-deps: its onnxruntime dependency (only for the Silero VAD) has no build
# for new Python versions (3.15), so it is tried separately and an energy VAD is used without it
PACKAGES = ["ctranslate2>=4.9.1",  # 4.9.1 = first build with RTX 50 (Blackwell) kernels
            "huggingface-hub>=0.21", "tokenizers>=0.13,<1", "av>=11", "tqdm"]
OPTIONAL_PACKAGES = ["onnxruntime>=1.14,<2"]
CUDA_PACKAGES = ["nvidia-cublas-cu12", "nvidia-cudnn-cu12>=9,<10"]
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# speaker of each track: the subtitle style and the colour of the line
SPEAKERS = ("mic", "discord", "system")
COLORS = {"mic": "#FFFFFF", "discord": "#B9C3FF", "system": "#FFE08A"}
# each group has its own subtitle area on the video: the voices (mic + Discord) and the system sound
GROUPS = {"mic": "voice", "discord": "voice", "system": "system"}
# Drop system lines that repeat Discord speech (Discord is heard in the system sound too).
# Off for now (user asked 2026-12-11).
DROP_ECHO = False

# Whisper "hears" these in silence and noise (mostly from YouTube credits in its training data)
_HALLUCINATIONS = re.compile(
    r"субтитр|dimatorzok|продолжение следует|спасибо за просмотр|подписывайтесь на канал|редактор субтитров|"
    r"корректор|amara\.org|thanks for watching|thank you for watching|please subscribe|like and subscribe|"
    r"www\.|\.com\b|\.ru\b",
    re.IGNORECASE)

log = logging.getLogger("screen_replay.subtitles")


class SubtitlesError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Cue:
    start: float
    end: float
    text: str
    who: str  # "mic" | "discord"


# ---------------------------------------------------------------------------
# installation
# ---------------------------------------------------------------------------
def installed(key: str | None = None) -> bool:
    """The packages of the model's engine are importable"""
    importlib.invalidate_caches()
    mods = ("sherpa_onnx", "numpy") if engine(key) == "sherpa" else ("faster_whisper", "ctranslate2")
    if FROZEN:  # the packages live in the runtime Python, not in this process
        site = RUNTIME_DIR / "Lib" / "site-packages"
        return (RUNTIME_DIR / "python.exe").exists() and all((site / m).is_dir() for m in mods)
    return all(importlib.util.find_spec(m) is not None for m in mods)


def model_ready(key: str | None = None) -> bool:
    d = model_dir(key)
    return all((d / f).exists() for f in MODELS[key or _model]["check"])


def python_exe() -> str:
    """python.exe of the running interpreter (pythonw.exe has no usable console for pip).
    Installed build: the private runtime Python downloaded for speech recognition"""
    if FROZEN:
        return str(RUNTIME_DIR / "python.exe")
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def _popen(args: list[str], **kw) -> subprocess.Popen:
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, **kw)
    try:
        import obs_controller as oc
        oc.bind_to_program_lifetime(proc.pid)  # dies together with the program
    except Exception:
        pass
    return proc


def _kill_on_cancel(proc: subprocess.Popen, cancel: threading.Event | None,
                    unless: threading.Event | None = None) -> None:
    """Cancel works at once, also while the process says nothing for minutes (pip downloads, a model loads).
    unless: set while the process must not be stopped half-way"""
    def watch():
        while proc.poll() is None:
            if not cancel.wait(0.2):
                continue
            if unless is None or not unless.is_set():
                proc.kill()
                return
            time.sleep(0.2)
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()


_locks = {"pip": threading.Lock(), **{key: threading.Lock() for key in MODELS}}


@contextmanager
def _alone(what: str, cancel: threading.Event | None):
    """One installation, and one download of a model, at a time: Settings and the editor can both ask for it, and two
    at once spoil each other's files"""
    while not _locks[what].acquire(timeout=0.2):
        if cancel and cancel.is_set():
            raise Cancelled()
    try:
        yield
    finally:
        _locks[what].release()


# ---------------------------------------------------------------------------
# installed build: a private Python for the speech engines
# ---------------------------------------------------------------------------
# The installed program is a frozen exe without pip. The speech packages (CUDA libraries, ctranslate2,
# sherpa-onnx) need a real interpreter, so on first use the official embeddable Python of the same version
# is downloaded from python.org into ./runtime, pip is added to it, and the worker runs there
RUNTIME_DIR = APP_DIR / "runtime"
RUNTIME_BYTES = 25_000_000
_PY_VER = "%d.%d.%d" % sys.version_info[:3]
EMBED_URL = f"https://www.python.org/ftp/python/{_PY_VER}/python-{_PY_VER}-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"


def _fetch_file(url: str, dst: Path, cancel) -> None:
    import urllib.request
    tmp = dst.with_name(dst.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "ScreenReplay"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 16):
            if cancel and cancel.is_set():
                raise Cancelled()
            f.write(chunk)
    os.replace(tmp, dst)


def _runtime_unpacked() -> bool:
    """python.exe alone may be left by an unpacking that was interrupted: the ._pth file is changed at the end"""
    return (RUNTIME_DIR / "python.exe").exists() and any(
        "import site" in p.read_text(encoding="utf-8").splitlines() for p in RUNTIME_DIR.glob("python*._pth"))


def ensure_runtime(status=None, cancel=None) -> None:
    """./runtime/python.exe with pip (embeddable Python from python.org)"""
    import zipfile
    py = RUNTIME_DIR / "python.exe"
    if _runtime_unpacked() and (RUNTIME_DIR / "Lib" / "site-packages" / "pip").is_dir():
        return
    log.info("Preparing the runtime Python %s for speech recognition", _PY_VER)
    if status:
        status("Python " + _PY_VER)
    if not _runtime_unpacked():
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        zpath = RUNTIME_DIR / "python-embed.zip"
        try:
            _fetch_file(EMBED_URL, zpath, cancel)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            raise SubtitlesError(f"Could not download Python {_PY_VER}: {e}") from e
        with zipfile.ZipFile(zpath) as z:
            z.extractall(RUNTIME_DIR)
        zpath.unlink(missing_ok=True)
        # the ._pth file locks sys.path: enable site and the site-packages folder pip installs into
        for pth in RUNTIME_DIR.glob("python*._pth"):
            lines = [ln for ln in pth.read_text(encoding="utf-8").splitlines() if ln.strip() != "#import site"]
            pth.write_text("\n".join(lines + ["Lib\\site-packages", "import site"]) + "\n", encoding="utf-8")
    (RUNTIME_DIR / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    getpip = RUNTIME_DIR / "get-pip.py"
    try:
        _fetch_file(GET_PIP_URL, getpip, cancel)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001
        raise SubtitlesError(f"Could not download pip: {e}") from e
    if status:
        status("pip")
    proc = _popen([str(py), str(getpip), "--no-warn-script-location", "--disable-pip-version-check"],
                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(RUNTIME_DIR))
    _kill_on_cancel(proc, cancel)
    out = proc.communicate()[0].decode("utf-8", errors="ignore")
    getpip.unlink(missing_ok=True)
    if cancel and cancel.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        raise SubtitlesError("pip install failed:\n" + "\n".join(out.strip().splitlines()[-15:]))
    log.info("Runtime Python ready")


def install(status: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
            key: str | None = None) -> None:
    """pip install of the packages of the model's engine into the program's environment"""
    with _alone("pip", cancel):
        if not installed(key):  # else another job has just done it
            _install(status, cancel, key)


def _install(status, cancel, key) -> None:
    if FROZEN:
        ensure_runtime(status, cancel)
    if engine(key) == "sherpa":
        _pip(SHERPA_PACKAGES, status, cancel)
        if not installed(key):
            raise SubtitlesError("pip finished, but sherpa-onnx still cannot be imported")
        log.info("sherpa-onnx installed")
        return
    pkgs = PACKAGES + (CUDA_PACKAGES if os.name == "nt" else [])
    _pip(pkgs, status, cancel)
    _pip(["--no-deps", "faster-whisper>=1.2"], status, cancel)
    try:
        _pip(OPTIONAL_PACKAGES, status, cancel)
    except SubtitlesError as e:
        log.info("onnxruntime is not available for this Python, using the built-in voice detection (%s)",
                 str(e).splitlines()[-1] if str(e) else "")
    if not installed(key):
        raise SubtitlesError("pip finished, but faster-whisper still cannot be imported")
    log.info("Speech recognition installed")


def _pip(pkgs: list[str], status, cancel) -> None:
    args = [python_exe(), "-m", "pip", "install", "--disable-pip-version-check", "--progress-bar", "off",
            "--upgrade-strategy", "only-if-needed"] + pkgs
    log.info("pip install %s", " ".join(pkgs))
    proc = _popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    writing = threading.Event()  # half of a package would look installed and never work
    _kill_on_cancel(proc, cancel, unless=writing)
    tail: list[str] = []
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="ignore").rstrip()
        if not line:
            continue
        tail = (tail + [line])[-15:]
        if line.startswith("Installing collected packages"):
            writing.set()
        m = re.match(r"\s*(Collecting|Downloading|Installing collected packages)\s*:?\s*(\S+)?", line)
        if m and status:
            status(m.group(2) or m.group(1))
        log.debug("pip: %s", line)
    proc.wait()
    if cancel and cancel.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        raise SubtitlesError("pip install failed:\n" + "\n".join(tail))


# ---------------------------------------------------------------------------
# cache: recognised (and edited) cues per clip, so reopening a clip keeps them
# ---------------------------------------------------------------------------
def _cache_path(src: Path) -> Path:
    st = src.stat()
    key = hashlib.sha1(f"{src.resolve()}|{st.st_size}".encode("utf-8")).hexdigest()[:12]
    return SUBS_DIR / f"{src.stem}_{key}.json"


def cache_file(src: Path) -> Path | None:
    """Where the cues of a clip are kept, None if the clip cannot be read"""
    try:
        return _cache_path(src)
    except OSError:
        return None


def load_cached(src: Path) -> tuple[list[Cue], bool] | None:
    """(cues, enabled) or None when the clip was never recognised"""
    try:
        data = json.loads(_cache_path(src).read_text(encoding="utf-8"))
        if data.get("version") != CACHE_VERSION:
            return None
        return [Cue(**c) for c in data["cues"]], bool(data.get("enabled", True))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_cached(src: Path, cues: list[Cue], enabled: bool) -> None:
    try:
        p = _cache_path(src)
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": CACHE_VERSION, "model": _model, "enabled": enabled, "cues": [asdict(c) for c in cues]}
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as e:
        log.warning("Could not save subtitles: %s", e)


# ---------------------------------------------------------------------------
# recognition (client side): runs the worker, GPU first, then CPU
# ---------------------------------------------------------------------------
_cuda_broken = False  # the GPU failed once in this session: go straight to the CPU


def transcribe(src: Path, tracks: dict[str, int], ffmpeg: str, language: str | None = None,
               progress: Callable[[float, str], None] | None = None,
               cancel: threading.Event | None = None) -> list[Cue]:
    """tracks = {speaker: audio stream index}. progress(fraction, stage) with stage in
    download | load | gpu | cpu. Returns cues sorted by start time"""
    global _cuda_broken
    if not tracks:
        return []
    if not model_ready():
        download(_model, progress, cancel)
    devices = ["cpu"] if _cuda_broken or engine() == "sherpa" else ["cuda", "cpu"]
    last_err = ""
    for device in devices:
        try:
            return _run_worker(src, tracks, ffmpeg, language, device, progress, cancel)
        except Cancelled:
            raise
        except SubtitlesError as e:
            last_err = str(e)
            if device != "cuda" or not _gpu_error(e):
                raise
            _cuda_broken = True
            log.warning("Speech recognition on the GPU failed, using the CPU: %s", last_err)
    raise SubtitlesError(last_err)


def _gpu_error(e: "SubtitlesError") -> bool:
    """Only a GPU problem (or a crash without a message) is worth a retry on the CPU"""
    text = str(e).lower()
    if getattr(e, "crashed", False):
        return True
    return any(k in text for k in ("cuda", "cublas", "cudnn", "gpu", "out of memory", ".dll", "device"))


def _run_worker(src, tracks, ffmpeg, language, device, progress, cancel) -> list[Cue]:
    job = {"src": str(src), "tracks": tracks, "ffmpeg": ffmpeg, "language": language or None, "device": device,
           "model": _model}
    cues = [Cue(**m["cue"]) for m in _run_job(job, progress, cancel, device) if "cue" in m]
    cues = polish(cues)
    return drop_echo(cues) if DROP_ECHO else cues


def download(key: str, progress: Callable[[float, str], None] | None = None,
             cancel: threading.Event | None = None) -> None:
    """Downloads a model into ./models (in the worker process, so Cancel can stop it at once)"""
    with _alone(key, cancel):
        if not model_ready(key):  # else another job has just done it
            _run_job({"download": key}, progress, cancel, "download")


def _worker_script() -> Path:
    """This file as source: the installed build ships subtitles.py next to its bundle for the runtime Python"""
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", APP_DIR)) / "subtitles.py"
    return Path(__file__).resolve()


def _run_job(job: dict, progress, cancel, device: str) -> list[dict]:
    """Runs the worker with a job, passes its progress on, returns its other messages"""
    if FROZEN:
        with _alone("pip", cancel):
            ensure_runtime(None, cancel)
    args = [python_exe(), str(_worker_script()), "--worker", json.dumps(job)]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", HF_HUB_DISABLE_TELEMETRY="1",
               HF_HUB_DISABLE_SYMLINKS_WARNING="1", SCREEN_REPLAY_DIR=str(APP_DIR))
    proc = _popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(APP_DIR))
    _kill_on_cancel(proc, cancel)
    err_chunks: list[bytes] = []
    t = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True)
    t.start()
    out: list[dict] = []
    error = ""
    try:
        for raw in proc.stdout:
            if cancel and cancel.is_set():
                raise Cancelled()
            try:
                msg = json.loads(raw.decode("utf-8", errors="ignore"))
            except ValueError:
                continue
            if "error" in msg:
                error = msg["error"]
            elif "cue" in msg:
                out.append(msg)
            elif "progress" in msg and progress:
                progress(float(msg["progress"]), msg.get("stage", device))
            elif "device" in msg:
                log.info("Speech recognition: %s", msg.get("info", msg["device"]))
        proc.wait()
        if cancel and cancel.is_set():
            raise Cancelled()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    t.join(2)
    if proc.returncode != 0 or error:
        tail = b"".join(err_chunks).decode("utf-8", errors="ignore").strip()[-800:]
        err = SubtitlesError(error or tail or f"worker exited with code {proc.returncode}")
        err.crashed = not error  # died without reporting (e.g. a native crash in the CUDA libraries)
        raise err
    return out


# ---------------------------------------------------------------------------
# ASS file for ffmpeg's subtitles filter (burn-in)
# ---------------------------------------------------------------------------
# where each group's subtitles sit: a free rectangle in fractions of the picture (the crop frame when
# cropping), placed by the user in the editor like a widget. The text is two lines high, wraps at the width of
# the rectangle and is centered in it both ways; more lines grow up and down evenly (user asked 2026-12-15).
# The last placement is kept in settings
DEFAULT_LAYOUTS = {"voice": {"x": 0.05, "y": 0.844, "w": 0.9, "h": 0.096},
                   "system": {"x": 0.05, "y": 0.04, "w": 0.9, "h": 0.08}}
MIN_W, MIN_H = 0.08, 0.03


def norm_layout(d: dict | None, group: str = "voice") -> dict[str, float]:
    out = dict(DEFAULT_LAYOUTS.get(group, DEFAULT_LAYOUTS["voice"]))
    for k in out:
        try:
            out[k] = float((d or {}).get(k, out[k]))
        except (TypeError, ValueError):
            pass
    out["w"] = min(1.0, max(MIN_W, out["w"]))
    out["h"] = min(1.0, max(MIN_H, out["h"]))
    out["x"] = min(1.0 - out["w"], max(0.0, out["x"]))
    out["y"] = min(1.0 - out["h"], max(0.0, out["y"]))
    return out


def style_metrics(width: float, height: float, layout: dict | None = None, group: str = "voice") -> dict[str, float]:
    """Font size (= line height, as libass counts it), outline and margins in pixels of the output picture.
    The player overlay uses the same numbers, so the preview matches the export"""
    lay = norm_layout(layout, group)
    size = lay["h"] * height / 2
    return {"size": size, "outline": max(1.5, size * 0.09), "margin_v": (1 - lay["y"] - lay["h"]) * height,
            "margin_l": lay["x"] * width, "margin_r": (1 - lay["x"] - lay["w"]) * width}


def wrap_words(text: str, width: float, measure: Callable[[str], float]) -> list[str]:
    """Greedy word wrap at width pixels; measure(text) gives the text width in pixels"""
    lines, cur = [], ""
    for word in text.split():
        cand = f"{cur} {word}" if cur else word
        if cur and measure(cand) > width:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines


def stack_lines(items: list[tuple[str, list[str]]], center_y: float, line_h: float) -> list[tuple[str, str, float]]:
    """items = [(who, wrapped lines)] in start order. The whole block is centered on center_y; an earlier
    line sits below a later one (a second speaker talking at the same time shows above).
    Returns [(who, line, top of the line)]. The editor preview and the export both use it"""
    total = sum(len(lines) for _, lines in items) * line_h
    y = center_y + total / 2
    out = []
    for who, lines in items:
        top = y - line_h * len(lines)
        out += [(who, line, top + i * line_h) for i, line in enumerate(lines)]
        y = top
    return out


def _rough_measure(size: float) -> Callable[[str], float]:
    return lambda text: len(text) * size * 0.37  # Exo 2 Bold average advance, when no real metrics are given


def _ass_color(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def _ass_time(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_text(s: str) -> str:
    s = s.replace("\\", "/").replace("{", "(").replace("}", ")")
    return s.replace("\r", "").replace("\n", "\\N")


def write_ass(cues: list[Cue], dst: Path, width: int, height: int, start: float = 0.0,
              end: float | None = None, layouts: dict | None = None,
              measure: Callable[[str, float], float] | None = None) -> int:
    """Writes the cues inside [start, end] shifted to 0 for an output of width x height.
    layouts = {group: layout}; measure(text, font size) = text width in pixels (the editor passes Qt metrics
    of Exo 2, so the lines wrap exactly like in the preview). Every line is placed by hand (\\pos), centered
    in its group's rectangle like the preview does. Returns the number of events written"""
    styles = []
    metrics = {}
    for who in SPEAKERS:
        group = GROUPS[who]
        lay = norm_layout((layouts or {}).get(group), group)
        m = metrics[group] = style_metrics(width, height, lay, group)
        m["rect"] = (lay["x"] * width, lay["y"] * height, lay["w"] * width, lay["h"] * height)
        styles.append(
            f"Style: {who},Exo 2,{m['size']:.0f},{_ass_color(COLORS[who])},{_ass_color(COLORS[who])},"
            f"&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,{m['outline']:.1f},0,8,0,0,0,1")
    # clip the cues to the export range
    clipped = []
    for c in cues:
        a, b = c.start - start, c.end - start
        if end is not None:
            b = min(b, end - start)
        if b <= 0.05 or (end is not None and a >= end - start) or not c.text.strip():
            continue
        clipped.append((max(0.0, a), b, c.who, c.text.strip()))
    events = []
    for group in dict.fromkeys(GROUPS.values()):
        mine = [c for c in clipped if GROUPS.get(c[2]) == group]
        if not mine:
            continue
        m = metrics[group]
        x, y, w, h = m["rect"]
        fit = measure or (lambda t, size: _rough_measure(size)(t))
        wrapped = {i: wrap_words(c[3], w, lambda t: fit(t, m["size"])) for i, c in enumerate(mine)}
        # between two moments when a line appears or ends the set of shown lines is fixed
        cuts = sorted({t for c in mine for t in (c[0], c[1])})
        open_ev: dict[tuple, list] = {}  # (who, line, top) -> [start, end]
        for t0, t1 in zip(cuts, cuts[1:]):
            shown = [(c[2], wrapped[i]) for i, c in enumerate(mine) if c[0] <= t0 < c[1]]
            placed = {(who, line, round(top, 1)) for who, line, top in stack_lines(shown, y + h / 2, m["size"])}
            for key in list(open_ev):
                if key not in placed:
                    events.append((key, *open_ev.pop(key)))
            for key in placed:
                if key in open_ev and abs(open_ev[key][1] - t0) < 1e-6:
                    open_ev[key][1] = t1
                else:
                    if key in open_ev:
                        events.append((key, *open_ev.pop(key)))
                    open_ev[key] = [t0, t1]
        events += [(key, *v) for key, v in open_ev.items()]
    lines = []
    for (who, line, top), a, b in sorted(events, key=lambda e: (e[1], e[0][2])):
        if b - a < 0.01:
            continue
        cx = metrics[GROUPS[who]]["rect"][0] + metrics[GROUPS[who]]["rect"][2] / 2
        lines.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},{who},,0,0,0,,"
                     f"{{\\an8\\q2\\pos({cx:.1f},{top:.1f})}}{_ass_text(line)}")
    text = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        *styles, "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *lines, ""])
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8-sig")
    return len(lines)


def burn_filter(ass: Path) -> tuple[str, str]:
    """(filter text, working directory for ffmpeg). Paths are relative to the working directory, so the
    filter needs no escaping of Windows drive letters"""
    fonts = os.path.relpath(FONTS_DIR, ass.parent).replace("\\", "/")
    return f"subtitles=filename={ass.name}:fontsdir={fonts}", str(ass.parent)


# ---------------------------------------------------------------------------
# worker process
# ---------------------------------------------------------------------------
def _emit(**kw) -> None:
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _add_cuda_dlls() -> None:
    """cuBLAS / cuDNN from the nvidia-* pip packages: CTranslate2 looks for them on PATH"""
    if os.name != "nt":
        return
    import site
    roots = [Path(p) for p in site.getsitepackages()] + [Path(site.getusersitepackages())]
    for root in roots:
        nv = root / "nvidia"
        if not nv.is_dir():
            continue
        for b in nv.glob("*/bin"):
            os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(str(b))
            except OSError:
                pass


def _download_model(key: str, job_progress) -> Path:
    """Model files into models/KEY: Whisper from Hugging Face (faster-whisper), the sherpa-onnx models as
    plain files or a release archive"""
    out = model_dir(key)
    if model_ready(key):
        return out
    m = MODELS[key]
    out.mkdir(parents=True, exist_ok=True)
    if m["engine"] == "whisper":
        # not huggingface_hub: its Xet transfer is known to hang half-way without an error (GitHub issue 1)
        got = 0
        for name in _whisper_files(m["repo"]):
            url = f"https://huggingface.co/{m['repo']}/resolve/main/{name}"
            got += _fetch(url, out / name, lambda n, g=got: job_progress(min(0.99, (g + n) / m["bytes"]), "download"))
        shutil.rmtree(out / ".cache", ignore_errors=True)  # unfinished files of huggingface_hub
    elif "files" in m:
        got = 0
        for name, url in m["files"].items():
            got += _fetch(url, out / name, lambda n, g=got: job_progress(min(0.99, (g + n) / m["bytes"]), "download"))
    else:
        arc = MODELS_DIR / (key + ".tar.bz2")
        _fetch(m["tar"], arc, lambda n: job_progress(min(0.95, n / m["bytes"]), "download"))
        job_progress(0.96, "download")
        _unpack(arc, out)
        arc.unlink(missing_ok=True)
    if not model_ready(key):
        raise SubtitlesError(f"model {key}: files are missing after the download")
    job_progress(1.0, "download")
    return out


def _whisper_files(repo: str) -> list[str]:
    """Files of a faster-whisper model, model.bin last: once it is in place the model counts as ready"""
    import urllib.request
    req = urllib.request.Request(f"https://huggingface.co/api/models/{repo}", headers=_UA)
    for attempt in range(FETCH_TRIES):
        try:
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r:
                names = [f["rfilename"] for f in json.load(r)["siblings"]]
            break
        except OSError as e:
            if attempt == FETCH_TRIES - 1:
                raise _broken(req.full_url, e) from e
            time.sleep(min(10, 2 ** attempt))
    need = ("config.json", "preprocessor_config.json", "tokenizer.json", "model.bin")
    return sorted((n for n in names if n in need or n.startswith("vocabulary.")), key=lambda n: n == "model.bin")


_UA = {"User-Agent": "ScreenReplay"}
FETCH_CONNS = 8            # one connection to Hugging Face is often much slower than the line
FETCH_CHUNK = 16 << 20
FETCH_TIMEOUT = 30         # s without a single byte: the connection is dropped and the chunk is asked again
FETCH_TRIES = 6            # failures of one chunk in a row


def _broken(url: str, e: Exception) -> SubtitlesError:
    from urllib.parse import urlsplit
    return SubtitlesError(f"The connection to {urlsplit(url).netloc} keeps breaking, press Download again to "
                          f"continue: {e}")


def _fetch(url: str, dst: Path, on_bytes) -> int:
    """Downloads url to dst; on_bytes(downloaded bytes). Returns the size.
    Big files go in chunks over several connections into a .part file; finished chunks are listed in .part.json,
    so a broken or cancelled download continues where it stopped"""
    import http.client
    import urllib.error
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    part, state = dst.with_name(dst.name + ".part"), dst.with_name(dst.name + ".part.json")
    lock, stop = threading.Lock(), threading.Event()
    errors = (OSError, http.client.HTTPException)  # URLError and timeouts are OSError

    def attempts(work):
        for attempt in range(FETCH_TRIES):
            try:
                return work()
            except errors as e:
                gone = isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404, 410)
                if isinstance(e, OSError) and e.errno == 28:  # disk full: trying again does not help
                    raise
                if gone or attempt == FETCH_TRIES - 1:
                    raise _broken(url, e) from e
                if stop.wait(min(10, 2 ** attempt)):
                    raise

    def probe():
        req = urllib.request.Request(url, headers={**_UA, "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r:
            rng = r.headers.get("Content-Range", "")
            size = int(rng.rsplit("/", 1)[1]) if r.status == 206 and rng.rsplit("/", 1)[-1].isdigit() else 0
            return size, r.headers.get("ETag", "")

    try:
        total, etag = attempts(probe)
    except SubtitlesError as e:
        if not (isinstance(e.__cause__, urllib.error.HTTPError) and e.__cause__.code == 416):  # an empty file
            raise
        total, etag = 0, ""

    if not total:  # the server cannot send parts
        def whole():
            n = 0
            with urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=FETCH_TIMEOUT) as r, \
                    open(part, "wb") as f:
                want = int(r.headers.get("Content-Length") or 0)
                while buf := r.read(1 << 20):
                    f.write(buf)
                    n += len(buf)
                    on_bytes(n)
            if want and n != want:
                raise ConnectionError(f"got {n} of {want} bytes")
            return n
        n = attempts(whole)
        os.replace(part, dst)
        return n

    ident = {"size": total, "etag": etag, "chunk": FETCH_CHUNK}
    done: set[int] = set()
    try:
        saved = json.loads(state.read_text(encoding="utf-8"))
        if part.stat().st_size == total and all(saved.get(k) == v for k, v in ident.items()):
            done = set(saved["done"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if not done:
        with open(part, "wb") as f:
            f.truncate(total)
    count = (total + FETCH_CHUNK - 1) // FETCH_CHUNK

    def span(i: int) -> tuple[int, int]:
        return i * FETCH_CHUNK, min(total, (i + 1) * FETCH_CHUNK)
    got = {i: span(i)[1] - span(i)[0] for i in done}  # chunk -> bytes received

    def chunk(i: int) -> None:
        first, end = span(i)

        def work():
            if stop.is_set():
                return
            pos = first
            req = urllib.request.Request(url, headers={**_UA, "Range": f"bytes={first}-{end - 1}"})
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r, open(part, "r+b") as f:
                if r.status != 206:
                    raise ConnectionError(f"unexpected answer {r.status}")
                f.seek(first)
                while pos < end and not stop.is_set():
                    buf = r.read(min(1 << 18, end - pos))
                    if not buf:
                        raise ConnectionError("the connection was closed early")
                    f.write(buf)
                    pos += len(buf)
                    with lock:
                        got[i] = pos - first
                        on_bytes(sum(got.values()))
            if pos < end:
                return
            with lock:
                done.add(i)
                tmp = state.with_name(state.name + ".tmp")
                tmp.write_text(json.dumps({**ident, "done": sorted(done)}), encoding="utf-8")
                os.replace(tmp, state)
        try:
            attempts(work)
        except BaseException:
            stop.set()  # the other connections stop too, their finished chunks are kept
            raise

    with ThreadPoolExecutor(FETCH_CONNS) as pool:
        jobs = [pool.submit(chunk, i) for i in range(count) if i not in done]
    failed = [e for e in (j.exception() for j in jobs) if e is not None]
    if failed:
        raise next((e for e in failed if isinstance(e, SubtitlesError)), failed[0])
    os.replace(part, dst)
    state.unlink(missing_ok=True)
    return total


def _unpack(arc: Path, out: Path) -> None:
    """A sherpa-onnx release archive: its single top folder's files go straight into out"""
    import shutil
    import tarfile
    tmp = out.with_name(out.name + ".unpack")
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(arc, "r:bz2") as t:
        t.extractall(tmp, filter="data")
    tops = [p for p in tmp.iterdir()]
    src = tops[0] if len(tops) == 1 and tops[0].is_dir() else tmp
    for p in src.iterdir():
        if p.name == "test_wavs":
            continue
        target = out / p.name
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        shutil.move(str(p), str(target))
    shutil.rmtree(tmp, ignore_errors=True)


def _decode(ffmpeg: str, src: str, stream: int):
    import numpy as np
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", src, "-map", f"0:a:{stream}",
            "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise SubtitlesError(f"ffmpeg could not read audio track {stream}: "
                             + proc.stderr.decode("utf-8", errors="ignore")[-300:])
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def _has_onnxruntime() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


def energy_vad(audio, frame: float = 0.03, min_gap: float = 0.5, pad: float = 0.2,
               min_speech: float = 0.25) -> list[tuple[float, float]]:
    """Speech regions in seconds by loudness against the track's own noise floor. Used instead of the Silero
    VAD when onnxruntime is missing: the mic and Discord tracks are mostly silence between phrases"""
    import numpy as np
    n = int(SAMPLE_RATE * frame)
    k = len(audio) // n
    if k == 0:
        return []
    rms = np.sqrt(np.mean(audio[:k * n].reshape(k, n) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    floor = float(np.percentile(db, 20))
    # the floor is the quietest 20 %: with sound that never pauses (game audio) it is the signal itself and
    # floor + 12 dB sat above everything, so nothing was found. Speech is never required to be louder than -35 dB
    thr = min(max(floor + 12.0, -50.0), -35.0)
    speech = db > thr
    regions: list[list[float]] = []
    i = 0
    while i < k:
        if speech[i]:
            j = i
            while j < k and speech[j]:
                j += 1
            a, b = i * frame, j * frame
            if regions and a - regions[-1][1] < min_gap:
                regions[-1][1] = b
            else:
                regions.append([a, b])
            i = j
        else:
            i += 1
    total = k * frame
    out = []
    for a, b in regions:
        if b - a >= min_speech:
            a, b = max(0.0, a - pad), min(total, b + pad)
            if out and a <= out[-1][1]:
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
    return out


def _good(seg) -> bool:
    text = seg.text.strip()
    if not text or (len(text) <= 100 and _HALLUCINATIONS.search(text)):  # a long one is checked line by line
        return False
    if seg.no_speech_prob > 0.6 and seg.avg_logprob < -0.8:
        return False
    if seg.compression_ratio > 2.6:  # "ага ага ага ага ..." loops
        return False
    return True


def split_words(words: list[tuple[float, float, str]], who: str, max_chars: int = 80,
                max_dur: float = 6.0, gap: float = 0.8) -> list[Cue]:
    """Groups recognised words into short subtitle lines (Whisper's own segments are up to 30 s long)"""
    cues: list[Cue] = []
    cur: list[tuple[float, float, str]] = []

    def flush():
        if cur:
            text = "".join(w for _, _, w in cur).strip()
            if text:
                cues.append(Cue(round(cur[0][0], 3), round(cur[-1][1], 3), text, who))
            cur.clear()
    for w in words:
        if cur:
            text_len = len("".join(x for _, _, x in cur))
            sentence_end = cur[-1][2].rstrip().endswith((".", "!", "?", "…"))
            if (w[0] - cur[-1][1] > gap or text_len + len(w[2]) > max_chars or w[1] - cur[0][0] > max_dur
                    or (sentence_end and text_len > 35)):
                flush()
        cur.append(w)
    flush()
    return cues


def _norm_text(t: str) -> str:
    return re.sub(r"[^\w ]+", "", t.lower()).strip()


def drop_echo(cues: list[Cue]) -> list[Cue]:
    """Discord is also heard on the system track: a system line that repeats a Discord line said at the same
    time is dropped"""
    import difflib
    discord = [c for c in cues if c.who == "discord"]
    if not discord:
        return cues
    out = []
    for c in cues:
        if c.who == "system":
            a = _norm_text(c.text)
            echo = any(d.start < c.end + 1 and c.start < d.end + 1 and a and
                       (difflib.SequenceMatcher(None, a, _norm_text(d.text)).ratio() > 0.6
                        or a in _norm_text(d.text)) for d in discord)
            if echo:
                continue
        out.append(c)
    return out


def polish(cues: list[Cue]) -> list[Cue]:
    """Keeps short lines on screen a little longer, without running into the next line of the same speaker"""
    cues = sorted(cues, key=lambda c: (c.start, c.who))
    for who in SPEAKERS:
        mine = [c for c in cues if c.who == who]
        for i, c in enumerate(mine):
            nxt = mine[i + 1].start if i + 1 < len(mine) else c.end + 10
            c.end = round(min(max(c.end + 0.3, c.start + 1.0), max(c.end, nxt - 0.05)), 3)
    return cues


def _sherpa_words(rec, audio, regions, on_part) -> list[tuple[float, float, str]]:
    """Recognises the speech regions with a sherpa-onnx recognizer, pieces of up to 20 s, and turns its
    tokens (with start times) into words: a token starting with a space or "▁" starts a new word"""
    pieces = []
    for a, b in regions:
        t = a
        while t < b - 0.05:
            pieces.append((t, min(b, t + 20.0)))
            t += 20.0
    words: list[list] = []
    for i, (a, b) in enumerate(pieces):
        s = rec.create_stream()
        s.accept_waveform(SAMPLE_RATE, audio[int(a * SAMPLE_RATE):int(b * SAMPLE_RATE)])
        rec.decode_stream(s)
        r = s.result
        toks, ts = list(r.tokens or []), list(r.timestamps or [])
        mine: list[list] = []
        if toks and len(ts) == len(toks):
            for tok, t0 in zip(toks, ts):
                tok = tok.replace("\u2581", " ")
                if not mine or tok.startswith(" "):
                    mine.append([a + t0, a + t0, tok if tok.startswith(" ") else " " + tok])
                else:
                    mine[-1][2] += tok
                mine[-1][1] = a + t0
        elif r.text.strip():
            mine = [[a, b, " " + r.text.strip()]]
        for j, w in enumerate(mine):  # a word lasts until the next one starts (at most 1.5 s), or the piece ends
            nxt = mine[j + 1][0] if j + 1 < len(mine) else b
            w[1] = min(max(w[1] + 0.08, min(nxt, w[0] + 1.5)), b)
        words += [w for w in mine if w[2].strip()]
        on_part((i + 1) / len(pieces))
    return [(round(a, 3), round(b, 3), t) for a, b, t in words]


def _sherpa_recognizer(key: str):
    import sherpa_onnx
    d, m = model_dir(key), MODELS[key]
    threads = max(1, min(8, (os.cpu_count() or 4) - 2))
    if m["kind"] == "ctc":
        return sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            model=str(d / "model.int8.onnx"), tokens=str(d / "tokens.txt"), num_threads=threads,
            feature_dim=m.get("feature_dim", 80))
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
        joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"), num_threads=threads,
        model_type="nemo_transducer")


def _worker_sherpa(job: dict, key: str) -> int:
    tracks: dict[str, int] = job["tracks"]
    n = len(tracks)
    _emit(progress=0.0, stage="load")
    rec = _sherpa_recognizer(key)
    _emit(device="cpu", info=f"model {key} on cpu (sherpa-onnx)")
    for k, (who, stream) in enumerate(tracks.items()):
        audio = _decode(job["ffmpeg"], job["src"], int(stream))
        if len(audio) == 0 or float(abs(audio).max()) < 0.003:  # silent track
            _emit(progress=(k + 1) / n, stage="cpu")
            continue
        regions = energy_vad(audio)
        if regions:
            words = _sherpa_words(rec, audio, regions, lambda f, k=k: _emit(progress=(k + f) / n, stage="cpu"))
            for c in split_words(words, who):
                if not _HALLUCINATIONS.search(c.text):
                    _emit(cue=asdict(c))
        _emit(progress=(k + 1) / n, stage="cpu")
    return 0


# ---------------------------------------------------------------------------
# language of a track ("Detect automatically", Whisper). Whisper itself listens only to the first 30 s: with music
# or game noise there it says "English" and writes Russian speech as English text (GitHub issue 3)
# ---------------------------------------------------------------------------
LANG_WINDOW = 30           # s, what Whisper hears at once
LANG_WINDOWS = {"cuda": 12, "cpu": 5}  # pieces of a track that are listened to
LANG_NOISE = {"nn"}        # Whisper's usual answer to plain noise


def lang_windows(regions: list[tuple[float, float]], limit: int) -> list[float]:
    """Starts of the pieces to listen to: they cover the loud regions, spread evenly when there are too many"""
    starts: list[float] = []
    for a, b in regions:
        t = max(a, starts[-1] + LANG_WINDOW) if starts else a
        while t < b:
            starts.append(t)
            t += LANG_WINDOW
    if len(starts) > limit:
        starts = [starts[round(i * (len(starts) - 1) / (limit - 1))] for i in range(limit)]
    return starts


def pick_languages(heard: dict[str, list[dict[str, float]]]) -> dict[str, str | None]:
    """heard = {track: [{language: probability} per piece]} -> {track: language}, None = nothing heard.
    Speech gives a sure answer (0.97 and more), music an unsure one (0.8), so sure pieces weigh much more. People in
    one clip mostly speak one language: another track gets a language of its own only when it is clear there"""
    votes: dict[str, dict[str, float]] = {}
    for who, pieces in heard.items():
        v: dict[str, float] = {}
        for probs in pieces:
            for lang, p in probs.items():
                if lang not in LANG_NOISE:
                    v[lang] = v.get(lang, 0.0) + p ** 4 * (10 if p >= 0.9 else 1)
        votes[who] = v

    def best(who: str) -> tuple[str | None, float, float]:  # language, its votes, its share of all votes
        v = votes[who]
        if not v:
            return None, 0.0, 0.0
        lang = max(v, key=v.get)
        return lang, v[lang], v[lang] / (sum(v.values()) or 1.0)

    sure = [w for w in heard if best(w)[1] >= 0.8 and best(w)[2] >= 0.7]
    main = "mic" if "mic" in sure else max(sure, key=lambda w: best(w)[1], default=None)
    common = best(main)[0] if main else None
    out: dict[str, str | None] = {}
    for who, pieces in heard.items():
        lang = best(who)[0]
        if common and lang != common:
            spoken = any(p.get(common, 0.0) >= 0.5 for p in pieces)  # the common language is heard here too
            if who not in sure or spoken:
                lang = common
        out[who] = lang
    return out


def _hear_languages(model, audio, regions, limit: int) -> list[dict[str, float]]:
    out = []
    for t in lang_windows(regions, limit):
        piece = audio[int(t * SAMPLE_RATE):int((t + LANG_WINDOW) * SAMPLE_RATE)]
        if len(piece) < SAMPLE_RATE:  # under a second says nothing
            continue
        _, _, probs = model.detect_language(audio=piece)
        out.append(dict(probs[:5]))
    return out


def _worker(job: dict) -> int:
    key = job.get("download") or job.get("model") or DEFAULT_MODEL
    if key not in MODELS:
        key = DEFAULT_MODEL
    set_model(key)
    if job.get("download"):
        try:
            _download_model(key, lambda f, st: _emit(progress=f, stage=st))
            return 0
        except Exception as e:  # noqa: BLE001 - reported to the client
            _emit(error=f"{type(e).__name__}: {e}")
            return 1
    device = job["device"]
    tracks: dict[str, int] = job["tracks"]
    n = len(tracks)
    try:
        path = _download_model(key, lambda f, st: _emit(progress=f, stage=st))
        if engine(key) == "sherpa":
            return _worker_sherpa(job, key)
        _add_cuda_dlls()
        _emit(progress=0.0, stage="load")
        from faster_whisper import WhisperModel
        model = WhisperModel(str(path), device=device, compute_type="float16" if device == "cuda" else "int8",
                             cpu_threads=max(1, (os.cpu_count() or 4) - 2))
        _emit(device=device, info=f"model {key} on {device}")
        langs: dict[str, str | None] = {}
        if not job.get("language"):
            heard = {}
            for who, stream in tracks.items():
                audio = _decode(job["ffmpeg"], job["src"], int(stream))
                loud = len(audio) > 0 and float(abs(audio).max()) >= 0.003
                heard[who] = _hear_languages(model, audio, energy_vad(audio), LANG_WINDOWS[device]) if loud else []
            langs = pick_languages(heard)
            _emit(device=device, info="language " + ", ".join(f"{w}: {v or '-'}" for w, v in langs.items()))
        for k, (who, stream) in enumerate(tracks.items()):
            audio = _decode(job["ffmpeg"], job["src"], int(stream))
            total = max(0.1, len(audio) / SAMPLE_RATE)
            if len(audio) == 0 or float(abs(audio).max()) < 0.003:  # silent track (muted mic, Discord off)
                _emit(progress=(k + 1) / n, stage=device)
                continue
            opts = dict(language=job.get("language") or langs.get(who), beam_size=5, word_timestamps=True,
                        condition_on_previous_text=False, temperature=[0.0, 0.2, 0.4])
            if _has_onnxruntime():
                opts.update(vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200})
            else:
                regions = energy_vad(audio)
                if not regions:
                    _emit(progress=(k + 1) / n, stage=device)
                    continue
                opts["clip_timestamps"] = [t for r in regions for t in r]
            segments, info = model.transcribe(audio, **opts)
            for seg in segments:
                _emit(progress=(k + min(1.0, seg.end / total)) / n, stage=device)
                if not _good(seg):
                    continue
                words = [(w.start, w.end, w.word) for w in (seg.words or [])]
                if not words:
                    words = [(seg.start, seg.end, " " + seg.text.strip())]
                for c in split_words(words, who):
                    if not _HALLUCINATIONS.search(c.text):
                        _emit(cue=asdict(c))
            _emit(progress=(k + 1) / n, stage=device)
        return 0
    except Exception as e:  # reported to the client, which falls back to the CPU
        _emit(error=f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__" and len(sys.argv) >= 3 and sys.argv[1] == "--worker":
    sys.exit(_worker(json.loads(sys.argv[2])))
