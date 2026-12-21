"""Times GPU-decode vs CPU-decode export on the newest recorded clip. Run from the project root:
.venv\\Scripts\\python tools\\bench_gpu_export.py"""
import logging, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import media
import obs_controller as oc

logging.basicConfig(level=logging.INFO, format="%(message)s")
rec = oc.resolve_path(oc.load_config()["replay"]["clips_dir"])
clips = sorted(Path(rec).glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True) if Path(rec).exists() else []
if not clips:
    clips = sorted(Path.home().joinpath("Videos", "REPLAY").rglob("*.mp4"), key=lambda p: p.stat().st_size, reverse=True)
src = clips[0]
info = media.probe(src)
print("ffmpeg:", media.ffmpeg_exe())
print("clip:", src.name, info.resolution, info.vcodec, f"{info.duration:.0f}s")
end = min(info.duration, 60)
out = Path(rec).parent / "_bench"
for preset in ("1080p", "original"):
    for gpu in (False, True):
        media.GPU_DECODE = gpu
        dst = out / f"bench_{preset}_{'gpu' if gpu else 'cpu'}.mp4"
        t = time.perf_counter()
        media.export_clip(src, dst, 0, end, precise=True, preset=preset, src_kbps=info.bitrate_kbps)
        print(f"{preset:9} {'GPU' if gpu else 'CPU'}: {time.perf_counter() - t:6.1f} s  {media.human_size(dst.stat().st_size)}")
