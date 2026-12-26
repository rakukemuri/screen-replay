"""About page: version, updates from GitHub, change history"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

import updates
from i18n import tr, tr_error

from . import theme as th
from .pages import card
from .widgets import PageHeader, run_bg

log = logging.getLogger("screen_replay")

LOGO = 56


def _bullets(lines: list[str]) -> QLabel:
    lab = QLabel("\n".join(f"•  {s}" for s in lines))
    lab.setTextFormat(Qt.PlainText)  # release notes come from the network
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


class AboutPage(QWidget):
    installRequested = Signal(object, object)  # installer file, updates.Release: the main window closes the program
    _progress = Signal(float)

    def __init__(self, icon: QIcon):
        super().__init__()
        self.release: updates.Release | None = None
        self.installer: Path | None = None
        self._cancel: threading.Event | None = None
        self.state = "idle"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 20)
        lay.setSpacing(16)
        site = QPushButton("GitHub")
        site.setCursor(Qt.PointingHandCursor)
        th.theme.set_icon(site, "open")
        site.clicked.connect(lambda: self._browse(updates.REPO_URL))
        lay.addWidget(PageHeader(QLabel(tr("About")), None, (site,)))

        # version and the update button
        f, box = card()
        row = QHBoxLayout()
        row.setSpacing(16)
        logo = QLabel()
        logo.setFixedSize(LOGO, LOGO)
        logo.setPixmap(icon.pixmap(LOGO, LOGO))
        row.addWidget(logo, 0, Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(tr("Version {v}").format(v=updates.__version__))
        name.setObjectName("sectionTitle")
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        text.addStretch(1)
        text.addWidget(name)
        text.addWidget(self.status)
        manual = QPushButton(tr("Download manually from GitHub"))
        manual.setObjectName("ghost")
        manual.setCursor(Qt.PointingHandCursor)
        manual.setToolTip(updates.RELEASES_URL)
        th.theme.set_icon(manual, "open")
        manual.clicked.connect(lambda: self._browse(updates.RELEASES_URL))
        text.addStretch(1)
        row.addLayout(text, 1)
        self.btn = QPushButton()
        self.btn.setObjectName("primary")
        self.btn.setMinimumWidth(190)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self._clicked)
        side = QVBoxLayout()
        side.setSpacing(6)
        side.addWidget(self.btn)
        side.addWidget(manual)
        row.addLayout(side)
        box.addLayout(row)
        lay.addWidget(f)

        # what the new version brings, shown once one is found
        self.news, nb = card()
        self.news_title = QLabel()
        self.news_title.setObjectName("sectionTitle")
        nb.addWidget(self.news_title)
        self.news_text = _bullets([])
        nb.addWidget(self.news_text)
        self.news.hide()
        lay.addWidget(self.news)

        f, box = card()
        title = QLabel(tr("Change history"))
        title.setObjectName("sectionTitle")
        box.addWidget(title)
        items = updates.history()
        for i, (version, lines) in enumerate(items):
            if i:
                line = QFrame()
                line.setObjectName("sideSep")
                line.setFixedHeight(1)
                box.addWidget(line)
            head = QLabel(version + ("  ·  " + tr("installed") if version == updates.__version__ else ""))
            head.setObjectName("muted")
            box.addWidget(head)
            box.addWidget(_bullets(lines))
        if not items:
            box.addWidget(QLabel(tr("The change history was not found")))
        lay.addWidget(f)
        lay.addStretch(1)

        self._progress.connect(self._show_progress)
        self._set("idle", tr("Updates are downloaded from GitHub"))
        QTimer.singleShot(60_000, self._clean)  # the installer that has just updated the program may still be ending

    # ---------- state ----------
    def _set(self, state: str, text: str):
        """idle -> checking -> idle (up to date) or found -> downloading -> installing. One click checks, the second
        one confirms the whole update. ready: downloaded, but a clip was being saved at that moment"""
        self.state = state
        label, icon = {
            "found": (tr("Update"), "save") if self._can_install() else (tr("Open on GitHub"), "open"),
            "downloading": (tr("Cancel"), "close"),
            "ready": (tr("Install"), "check"),
        }.get(state, (tr("Check for updates"), "refresh"))
        self.btn.setText(label)
        th.theme.set_icon(self.btn, icon, "accent_text", 16)
        self.btn.setEnabled(state not in ("checking", "installing"))
        self.status.setText(text)

    def _can_install(self) -> bool:
        return updates.CAN_INSTALL and self.release is not None and bool(self.release.url)

    def _clicked(self):
        if self.state == "idle":
            self.check()
        elif self.state == "found":
            if self._can_install():
                self._download()
            else:
                self._browse(self.release.page)
        elif self.state == "downloading":
            self._cancel.set()
            self.btn.setEnabled(False)
        elif self.state == "ready":
            self.installRequested.emit(self.installer, self.release)

    def check(self):
        self._set("checking", tr("Checking for updates…"))
        self.news.hide()

        def done(rel: updates.Release):
            if not updates.is_newer(rel.version):
                self._set("idle", tr("You have the latest version"))
                return
            self.release = rel
            self._set_found()
            lines = updates.note_lines(rel.notes)
            self.news_title.setText(tr("What's new in {v}").format(v=rel.version))
            self.news_text.setText("\n".join(f"•  {s}" for s in lines))
            self.news.setVisible(bool(lines))

        def failed(msg):
            log.warning("Update check failed: %s", msg)
            self._set("idle", tr("Could not check for updates: {msg}").format(msg=tr_error(msg)))

        run_bg(updates.latest, on_done=done, on_error=failed)

    def _set_found(self):
        text = tr("Version {v} is available").format(v=self.release.version)
        if self._can_install():
            text += ". " + tr("The program will close, update and open again. The replay buffer starts from zero, "
                              "saved clips stay")
        self._set("found", text)

    def _download(self):
        self._cancel = ev = threading.Event()
        self._set("downloading", "")
        self._show_progress(0.0)

        def done(path):
            self.installer = path
            self._set("ready", tr("Version {v} is downloaded").format(v=self.release.version))
            if not ev.is_set():  # cancelled at the very last moment: wait for another click
                self.installRequested.emit(path, self.release)

        def failed(msg):
            self._set_found()
            if not ev.is_set():
                log.warning("Update download failed: %s", msg)
                self.status.setText(tr("Could not download the update: {msg}").format(msg=tr_error(msg)))

        run_bg(updates.download, self.release, self._progress.emit, ev, on_done=done, on_error=failed)

    def _show_progress(self, f: float):
        if self.state == "downloading":
            self.status.setText(tr("Downloading {p}%").format(p=int(f * 100)))

    def installing(self):
        self._set("installing", tr("Installing the update…"))

    def install_failed(self, msg: str):
        """The file is gone or changed: back to the download"""
        self.installer = None
        self._set_found()
        self.status.setText(tr("Could not start the update: {msg}").format(msg=tr_error(msg)))

    def _clean(self):
        if self.state not in ("downloading", "ready", "installing"):
            run_bg(updates.clean)

    @staticmethod
    def _browse(url: str):
        QDesktopServices.openUrl(QUrl(url))
