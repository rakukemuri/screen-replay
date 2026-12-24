"""Check of the default clip folders. Run on Windows with .venv python; writes nothing outside a temp folder"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import obs_controller as oc

cfg_file = oc.APP_DIR / "config.toml"
videos = oc.videos_dir()
print("Videos:", videos)
print("user's own settings give:", oc.resolve_path(oc.load_config()["replay"]["clips_dir"]))
with tempfile.TemporaryDirectory() as tmp:
    oc.APP_DIR = Path(tmp).resolve()
    oc.USER_SETTINGS = oc.APP_DIR / "settings.json"

    def dirs():
        c = oc.load_config(cfg_file)
        return oc.resolve_path(c["replay"]["clips_dir"]), oc.resolve_path(c["gui"]["edits_dir"])

    new = (videos / "SCREEN REPLAY" / "Recordings", videos / "SCREEN REPLAY" / "Edited")
    assert dirs() == new, dirs()
    print("fresh install:", *dirs(), sep="\n  ")
    (oc.APP_DIR / "Recordings").mkdir()
    assert dirs() == new  # an empty old folder does not count
    (oc.APP_DIR / "Recordings" / "a.mp4").write_bytes(b"x")
    assert dirs() == (oc.APP_DIR / "Recordings", oc.APP_DIR / "Edited"), dirs()
    oc.save_user_settings({"replay": {"clips_dir": str(oc.APP_DIR / "mine")}})
    assert dirs()[0] == oc.APP_DIR / "mine"
    if os.name == "nt":  # another account name / moved Videos folder: whatever Windows answers is used
        real, oc.videos_dir = oc.videos_dir, lambda: Path("D:/Users/Иван Петров/Видео")
        assert oc.resolve_path(oc.DEFAULT_CLIPS_DIR) == Path("D:/Users/Иван Петров/Видео/SCREEN REPLAY/Recordings")
        oc.videos_dir = real
print("OK")
