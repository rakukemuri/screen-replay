"""Window with the steps to put OBS into the program folder by hand, for those who do not want the program to download it"""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import components
from i18n import tr

OBS_PAGE = "https://github.com/obsproject/obs-studio/releases/latest"


class ObsStepsDialog(QDialog):
    found = Signal()  # OBS is in the program folder now

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Install OBS yourself"))
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        name = components.OBS_VERSION
        path = str(components.APP_DIR / f"OBS-Studio-{name}-Windows-x64" / "bin" / "64bit" / "obs64.exe")
        for text in (
                tr("1. Open the OBS page and download the file OBS-Studio-{v}-Windows-x64.zip, a newer version is fine too. "
                   "Take the ZIP, not the Installer").format(v=name),
                tr("2. Unpack it into its own folder inside the program folder, so that this file is there:"),
                path,
                tr("3. Press Check. The program finds OBS by itself and starts recording"),
                tr("Do not move or copy an OBS you already use here: the program changes the settings of the OBS in its "
                   "folder and can delete it")):
            lab = QLabel(text)
            lab.setTextFormat(Qt.PlainText)
            lab.setWordWrap(True)
            if text == path:
                lab.setText(path.replace("\\", "\\\u200b"))  # a long path may wrap after every folder
                lab.setObjectName("muted")
            lay.addWidget(lab)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.hide()
        lay.addWidget(self.status)
        row = QHBoxLayout()
        page = QPushButton(tr("OBS page"))
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(OBS_PAGE)))
        folder = QPushButton(tr("Program folder"))
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(components.APP_DIR))))
        self.btn_check = QPushButton(tr("Check"))
        self.btn_check.setDefault(True)
        self.btn_check.clicked.connect(self._check)
        row.addWidget(page)
        row.addWidget(folder)
        row.addStretch(1)
        row.addWidget(self.btn_check)
        lay.addLayout(row)

    def showEvent(self, e):
        self.status.hide()
        super().showEvent(e)

    def _check(self):
        if components.obs_dir() is None:
            self.status.setText(tr("OBS is not found. The program folder must contain a folder with bin\\64bit\\obs64.exe in it"))
            self.status.show()
            return
        self.accept()
        self.found.emit()
