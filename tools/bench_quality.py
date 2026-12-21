"""Compares old (p5) vs new (p7 + multipass + AQ) H.264 NVENC at the same bitrate: size and SSIM.
Run: .venv\\Scripts\\python tools\\bench_quality.py"""
import re, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import media
import obs_controller as oc

rec = Path(oc.resolve_path(oc.load_config()["replay"]["clips_dir"]))
src = sorted(rec.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[0]
ff = media.ffmpeg_exe()
out = rec.parent / "_bench"
out.mkdir(exist_ok=True)
info = media.probe(src)
print("clip:", src.name, info.resolution, info.vcodec)
sc = min(1.0, 1920 / info.width, 1080 / info.height)
w, h = int(info.width * sc) // 2 * 2, int(info.height * sc) // 2 * 2
ref = out / "ref.mkv"  # lossless scaled reference, 30 s
subprocess.run([ff, "-v", "error", "-y", "-ss", "0", "-t", "30", "-i", str(src), "-an", "-vf", f"scale={w}:{h}",
                "-c:v", "ffv1", str(ref)], check=True)
old = ["-preset", "p5", "-rc", "vbr"]
new = ["-preset", "p7", "-tune", "hq", "-rc", "vbr", "-multipass", "fullres", "-rc-lookahead", "32", "-spatial-aq", "1",
       "-temporal-aq", "1", "-aq-strength", "8", "-bf", "3", "-b_ref_mode", "middle", "-profile:v", "high"]
for k in (2500, 5000, 10000):
    for name, a in (("old", old), ("new", new), ("av1", None)):
        dst = out / f"{name}_{k}.mp4"
        t = time.perf_counter()
        enc = ["-c:v", "h264_nvenc"] + a if a else ["-c:v", "av1_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr",
              "-multipass", "fullres", "-rc-lookahead", "32", "-spatial-aq", "1", "-temporal-aq", "1"]
        r = subprocess.run([ff, "-v", "error", "-y", "-i", str(ref)] + enc +
                           ["-b:v", f"{k}k", "-maxrate", f"{k * 6 // 5}k", "-bufsize", f"{k * 2}k", str(dst)],
                           capture_output=True, text=True)
        el = time.perf_counter() - t
        if r.returncode:
            print(name, k, "FAILED", r.stderr[-300:]); continue
        s = subprocess.run([ff, "-i", str(dst), "-i", str(ref), "-lavfi", "ssim", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
        m = re.search(r"All:([\d.]+) \(([\d.inf]+)\)", s)
        print(f"{k:5} kbit/s {name}: {dst.stat().st_size / 1048576:6.1f} MB  SSIM {m.group(1)} ({m.group(2)} dB)  {el:5.1f} s")
