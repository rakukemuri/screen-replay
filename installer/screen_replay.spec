# PyInstaller spec: one folder build "Screen Replay" (exe + _internal), no Python needed on the user's PC.
# Run through installer/build.ps1. Data the program writes (settings, clips, OBS, models, runtime) lives
# next to the exe, so the installer puts the program into a per-user folder
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from version import __version__  # noqa: E402

datas = [
    (str(ROOT / "gui" / "fonts"), "gui/fonts"),
    (str(ROOT / "subtitles.py"), "."),  # source for the speech worker that runs in the downloaded runtime Python
    (str(ROOT / "CHANGELOG.md"), "."),  # change history on the About page
    (str(ROOT / "CHANGELOG.ru.md"), "."),
]
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")  # ffmpeg.exe for saving and export

# Qt parts the program does not use: keeps the bundle smaller
qt_unused = ["QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick", "QtWebChannel", "QtWebSockets",
             "Qt3DCore", "Qt3DRender", "Qt3DInput", "Qt3DLogic", "Qt3DAnimation", "Qt3DExtras", "QtCharts",
             "QtDataVisualization", "QtGraphs", "QtQuick3D", "QtPdf", "QtPdfWidgets", "QtBluetooth", "QtNfc",
             "QtPositioning", "QtLocation", "QtSensors", "QtSerialPort", "QtSerialBus", "QtTextToSpeech",
             "QtRemoteObjects", "QtScxml", "QtSql", "QtTest", "QtDesigner", "QtHelp", "QtUiTools", "QtSpatialAudio",
             "QtHttpServer", "QtVirtualKeyboard"]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[],
    excludes=["tkinter", "unittest", "pydoc_data", "faster_whisper", "ctranslate2", "sherpa_onnx", "numpy",
              "torch", "onnxruntime"] + [f"PySide6.{m}" for m in qt_unused],
    noarchive=False,
)
# software OpenGL fallback (20 MB), the PDF module and Qt translations other than English/Russian are not used
_DROP = {"opengl32sw.dll", "qt6pdf.dll", "qpdf.dll"}


def _keep(dest: str) -> bool:
    name = Path(dest).name.lower()
    if name in _DROP:
        return False
    if "translations" in Path(dest).parts and name.endswith(".qm"):
        return "_ru" in name or "_en" in name
    return True


a.binaries = [b for b in a.binaries if _keep(b[0])]
a.datas = [d for d in a.datas if _keep(d[0])]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Screen Replay",
    icon=str(ROOT / "installer" / "app.ico"),
    console=False,
    upx=False,
    version=str(ROOT / "installer" / "build" / "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Screen Replay", upx=False)
