"""Screenshots for README.md: the real window with a fake OBS and demo clips, saved into docs/.

Run from the program folder:  .venv\\Scripts\\python.exe tools\\readme_screenshots.py [style] [theme]
Nothing of the user's own data is touched: demo clips, cache and settings live in a temp folder,
settings.json and app.log are not written, OBS is not started
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
os.chdir(APP)
STYLE = sys.argv[1] if len(sys.argv) > 1 else "chrome"
MODE = sys.argv[2] if len(sys.argv) > 2 else "dark"
OUT = APP / "docs"
OUT.mkdir(exist_ok=True)
TMP = Path(tempfile.gettempdir()) / "screen_replay_readme"
REC, EDT, CACHE = TMP / "Recordings", TMP / "Edited", TMP / "cache"
for d in (REC, EDT, CACHE):
    d.mkdir(parents=True, exist_ok=True)

import imageio_ffmpeg  # noqa: E402

FF = imageio_ffmpeg.get_ffmpeg_exe()
NOWIN = 0x08000000 if sys.platform == "win32" else 0
DEMOS = [  # (folder, name, lavfi video source)
    (REC, "2026.12.20_21-14_clip.mp4", "mandelbrot=s=1920x1080:r=30"),
    (REC, "2026.12.20_21-32_clip.mp4", "life=s=1920x1080:r=30:mold=10:ratio=0.2:death_color=#1b2a49:life_color=#00e5ff"),
    (REC, "2026.12.20_22-05_clip.mp4", "testsrc2=s=1920x1080:r=30"),
    (REC, "2026.12.21_19-47_clip.mp4", "cellauto=s=1920x1080:r=30:rule=110"),
    (REC, "2026.12.21_20-10_clip.mp4", "smptehdbars=s=1920x1080:r=30"),
    (EDT, "2026.12.21_20-31_edited.mp4", "mandelbrot=s=1280x720:r=30:start_scale=0.5"),
]


def make_demo(folder: Path, name: str, src: str) -> None:
    out = folder / name
    if out.exists():
        return
    args = [FF, "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, "-t", "12"]
    for hz in (220, 330, 440, 550):
        args += ["-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=48000", "-t", "12"]
    args += ["-map", "0:v"] + sum((["-map", f"{i}:a"] for i in range(1, 5)), [])
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
             "-c:a", "aac", "-b:a", "96k", "-shortest", str(out)]
    subprocess.run(args, check=True, creationflags=NOWIN)


for f, n, s in DEMOS:
    make_demo(f, n, s)
frame = TMP / "preview.jpg"
subprocess.run([FF, "-y", "-loglevel", "error", "-ss", "4", "-i", str(REC / DEMOS[0][1]), "-frames:v", "1",
                "-q:v", "3", str(frame)], check=True, creationflags=NOWIN)
PREVIEW = frame.read_bytes()

from PySide6.QtCore import Qt, QRectF  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import obs_controller as oc  # noqa: E402

_cfg = oc.load_config()
_cfg["gui"].update(language="en", theme=MODE, style=STYLE, hotkey="alt+f10")
_cfg["replay"]["clips_dir"] = str(REC)
_cfg["gui"]["edits_dir"] = str(EDT)
_cfg["replay"]["buffer_seconds"] = 1200
_cfg["capture"].update(desktop_audio=True, microphone=True, discord=True)
oc.load_config = lambda *a, **k: _cfg
oc.save_user_settings = lambda *a, **k: None


class FakeObs:
    connected = True
    buffer_mb = 3700
    output_size = (1920, 1080)
    obs_dir = APP / "OBS-Studio-demo"

    def __init__(self, cfg):
        self.cfg = cfg

    def status(self):
        return {"running": True, "connected": True, "buffer": True, "ready": True}

    def preview_jpeg(self, width=400):
        return PREVIEW

    def audio_inputs(self):
        return {"system": "a", "mic": "b", "discord": "c"}

    def level(self, n):
        return {"a": 0.55, "b": 0.35, "c": 0.25}.get(n)

    def list_audio_devices(self, output):
        return [("default", "Default")]

    def list_obs_monitors(self):
        return ["Display 1", "Display 2"]

    def list_audio_apps(self):
        return [("Discord", "Discord.exe")]

    def codec_support(self):
        return None

    def buffer_restart_reasons(self, *a, **k):
        return []

    def apply_config(self, *a, **k):
        return []

    def __getattr__(self, n):
        return lambda *a, **k: None


_fake = FakeObs(_cfg)
oc.get_controller = lambda *a, **k: _fake
import gui.library as lib  # noqa: E402

lib.CACHE_DIR, lib.THUMBS, lib.CACHE_FILE = CACHE, CACHE / "thumbs", CACHE / "library.json"
import main as M  # noqa: E402

M.MainWindow.start_obs = lambda self: None
M.MainWindow._register_hotkey = lambda self: None
oc.enable_dpi_awareness()
QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
app = QApplication(sys.argv)
app.setStyle("Fusion")
import gui.theme as th  # noqa: E402
import i18n  # noqa: E402

th.init_theme()
i18n.set_language("en")
win = M.MainWindow(_cfg, M.LogBridge())
win.setAttribute(Qt.WA_DontShowOnScreen, True)  # rendered and grabbed without appearing on the desktop
win.resize(1440, 900)
win.show()
win._show_state("recording")


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def shot(name):
    pump(1.0)
    img = win.grab().toImage()
    img.save(str(OUT / name))
    print("saved", OUT / name, img.width(), "x", img.height())


pump(2.5)
win.go("home")
pump(2.0)
shot("home.png")
win.store.rescan()
win.go("library")
pump(4.0)  # thumbnails are made in the background
shot("library.png")
e = sorted(win.store.entries.values(), key=lambda e: e.path.name)[0]
win.open_entry(e)
pump(4.0)
shot("player.png")

# banner: icon + name + tagline in the theme colors, flat (no gradients)
c = th.theme.c
W, H = 1600, 400
img = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
img.fill(QColor(c["bg"]))
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setPen(Qt.NoPen)
p.setBrush(QColor(c["surface"]))
p.drawRoundedRect(QRectF(24, 24, W - 48, H - 48), 24, 24)
M._paint_icon(p, 150, 120, 160)
p.setPen(QColor(c["text"]))
f = QFont("Exo 2")
f.setPixelSize(96)
f.setWeight(QFont.ExtraBold)
p.setFont(f)
p.drawText(QRectF(360, 100, W - 400, 120), Qt.AlignLeft | Qt.AlignVCenter, "Screen Replay")
f.setPixelSize(36)
f.setWeight(QFont.DemiBold)
p.setFont(f)
p.setPen(QColor(c["accent"]))
p.drawText(QRectF(364, 220, W - 400, 60), Qt.AlignLeft | Qt.AlignVCenter,
           "The last minutes of your screen, one hotkey away")
p.end()
img.save(str(OUT / "banner.png"))
print("saved", OUT / "banner.png")
win.closing = True
os._exit(0)
