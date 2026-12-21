"""Renders the program icon (main.app_icon) into a multi-size .ico for the exe and the installer"""
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def main(out: str) -> None:
    app = QApplication([])  # noqa: F841 - QPixmap needs it
    from main import app_icon
    icon = app_icon()
    images = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        icon.pixmap(size, size).toImage().save(buf, "PNG")
        images.append((size, bytes(ba)))
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for size, png in images:
        s = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", s, s, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    Path(out).write_bytes(head + entries + data)
    print("icon:", out)


if __name__ == "__main__":
    main(sys.argv[1])
