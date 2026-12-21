"""Writes the Windows version resource (exe Properties > Details) from version.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from version import __version__  # noqa: E402

nums = tuple((list(map(int, __version__.split(".")))[:4] + [0, 0, 0, 0])[:4])
TEMPLATE = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'Screen Replay'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'Screen Replay'),
      StringStruct('OriginalFilename', 'Screen Replay.exe'),
      StringStruct('ProductName', 'Screen Replay'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(TEMPLATE, encoding="utf-8")
print("version info:", out)
