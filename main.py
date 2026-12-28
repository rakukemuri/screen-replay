"""Screen Replay: keeps the last minutes of your screen via portable OBS and saves them on demand"""
from __future__ import annotations

import copy
import faulthandler
import logging
import os
import logging.handlers
import signal
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, Qt, QThreadPool, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import QAction, QCloseEvent, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

import autostart
import components
from gui.obs_steps import ObsStepsDialog
import hotkey as hk
import i18n
from i18n import tr, tr_error
import media
import obs_controller as oc
import replay
import updates
from gui import theme as th
from gui.about import AboutPage
from gui.library import Entry, LibraryPage, LibraryStore
from gui.pages import HomePage, LogPage, SettingsPage
from gui.player import PlayerPage
from gui.widgets import ScreenPreview, StatusCard, Toast, run_bg

log = logging.getLogger("screen_replay")


class LogBridge(QObject, logging.Handler):
    line = Signal(str)

    def __init__(self):
        QObject.__init__(self)
        logging.Handler.__init__(self)
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):  # noqa: A003 - logging.Handler API
        try:
            self.line.emit(self.format(record))
        except RuntimeError:
            pass


def _log_uncaught(exc_type, exc, tb) -> None:
    """Errors in GUI handlers used to go to the console only (nowhere when started without one)"""
    if issubclass(exc_type, KeyboardInterrupt):
        return
    logging.getLogger("screen_replay").error("Unexpected error", exc_info=(exc_type, exc, tb))


def setup_logging() -> LogBridge:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    logs = oc.APP_DIR / "logs"
    logs.mkdir(exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(logs / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    bridge = LogBridge()
    root.addHandler(bridge)
    sys.excepthook = _log_uncaught
    threading.excepthook = lambda a: _log_uncaught(a.exc_type, a.exc_value, a.exc_traceback)
    return bridge


# One brand icon for every style and mode (user asked): white tile, blue-cyan ring, red record dot. No gradients
ICON_TILE, ICON_RING, ICON_DOT = "#ffffff", "#2f6bff", "#e8283c"  # variant 10 (user chose 2026-12-11)


def _paint_icon(p: QPainter, x: float, y: float, s: float) -> None:
    """The icon artwork in the square (x, y, s); the tile corner radius follows the 64 px master"""
    k = s / 64.0
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ICON_TILE))
    p.drawRoundedRect(QRectF(x, y, s, s), 15 * k, 15 * k)
    p.setBrush(QColor(ICON_RING))
    p.drawEllipse(QRectF(x + 8 * k, y + 8 * k, 48 * k, 48 * k))  # ring: 48 wide, 5 thick
    p.setBrush(QColor(ICON_TILE))
    p.drawEllipse(QRectF(x + 13 * k, y + 13 * k, 38 * k, 38 * k))  # white gap: 2
    p.setBrush(QColor(ICON_DOT))
    p.drawEllipse(QRectF(x + 15 * k, y + 15 * k, 34 * k, 34 * k))


def app_icon() -> QIcon:
    """Window / taskbar icon: the same artwork at several sizes, with a thin grey edge so the white tile
    stays visible on a light taskbar"""
    icon = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        _paint_icon(p, 0, 0, size)
        w = 1.0 if size <= 48 else 2.0
        p.setPen(QPen(QColor(0, 0, 0, 40), w))
        p.setBrush(Qt.NoBrush)
        h = w / 2
        p.drawRoundedRect(QRectF(h, h, size - w, size - w), size * 15 / 64 - h, size * 15 / 64 - h)
        p.end()
        icon.addPixmap(pm)
    return icon


LOGO_BOX, LOGO_TILE = 40, 32  # sidebar logo: fixed box, the tile is the same in every style (layout never moves)


def logo_pixmap(dpr: float = 1.0) -> QPixmap:
    """Sidebar logo: the brand icon plus the active style's own way of lifting it off a light background
    (chrome: hairline border, glass: soft shadow and white rim, clay: soft lifted shadow,
    brutal: black outline and hard offset shadow; the brutal look is kept in dark mode too)"""
    c, kind, light = th.theme.c, th.theme.s.get("kind"), th.theme.name == "light"
    box, t = LOGO_BOX, LOGO_TILE
    pm = QPixmap(int(box * dpr), int(box * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    x = y = (box - t) / 2  # 4 px of room on every side for the decoration
    tile = QRectF(x, y, t, t)
    rad = t * 15 / 64

    def col(hex_: str, a: float) -> QColor:
        q = QColor(hex_)
        q.setAlphaF(a)
        return q

    def stroke(color: QColor, w: float) -> None:
        p.setPen(QPen(color, w))
        p.setBrush(Qt.NoBrush)
        h = w / 2
        p.drawRoundedRect(tile.adjusted(h, h, -h, -h), rad - h, rad - h)

    p.setPen(Qt.NoPen)
    if kind == "brutal":
        p.setBrush(QColor(c["shadow"]))
        p.drawRoundedRect(tile.translated(3, 3), rad, rad)
    elif light and kind in ("glass", "clay"):
        a = 0.07 if kind == "glass" else 0.09
        for i in range(4):
            p.setBrush(col(c["shadow"], a))
            g = 0.5 + i * 0.5
            p.drawRoundedRect(tile.adjusted(-g, -g, g, g).translated(0, 0.75 + i * 0.6), rad + g, rad + g)
    _paint_icon(p, x, y, t)
    if kind == "brutal":
        stroke(QColor(c["border"]), 1.5)
    elif light and kind == "glass":
        stroke(col("#ffffff", 0.95), 1.0)
        p.setPen(QPen(col(c["shadow"], 0.18), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(tile.adjusted(-0.5, -0.5, 0.5, 0.5), rad + 0.5, rad + 0.5)
    elif light and kind == "clay":
        stroke(col(c["lo"], 0.9), 1.0)
    elif light:  # chrome
        stroke(QColor(c["border"]), 1.0)
    p.end()
    return pm


def _dur(sec: float) -> str:
    sec = int(round(sec))
    m, s = divmod(sec, 60)
    if m and s:
        return tr("{m} min {s} s").format(m=m, s=s)
    return tr("{m} min").format(m=m) if m else tr("{s} s").format(s=s)


def save_message(res: replay.SaveResult) -> str:
    """Toast text for a saved clip in the interface language"""
    if res.truncated:
        return tr("Requested {req}, but the buffer only had {got} - saved everything available: {name}").format(
            req=_dur(res.requested_seconds), got=_dur(res.saved_seconds), name=res.path.name)
    return tr("Saved {dur}: {name}").format(dur=_dur(res.saved_seconds), name=res.path.name)


class MainWindow(QMainWindow):
    hotkeyPressed = Signal()
    TROUBLE_DELAY = 10.0  # seconds before a silent or idle OBS gets the Restart button

    def __init__(self, cfg: dict, bridge: LogBridge):
        super().__init__()
        self.cfg = cfg
        self.ctrl = oc.get_controller(cfg)
        self._saves = 0  # clips being saved now
        self._starts = 0  # starts and restarts of OBS in progress
        self.closing = False
        self._restart = False  # start a new copy once this one is closing (language change)
        self.quitting = False  # Quit from the tray menu: the close button only hides the window to the tray
        self._tray_hint_shown = False
        self.instance_server = None  # QLocalServer answering second launches, see main()
        self._status_busy = False
        self._reconnect_at = 0.0
        self._idle_until = 0.0
        self._to_open: Entry | None = None
        # the background tasks mostly wait (ffmpeg, OBS): on a small CPU an export and a recognition must not take all
        # the threads, or saving a clip would wait for them
        pool = QThreadPool.globalInstance()
        pool.setMaxThreadCount(max(16, pool.maxThreadCount()))
        self._trouble_since: float | None = None  # OBS runs but does not answer or record since then
        self._devices_loaded = False
        self.hotkey: hk.GlobalHotkey | None = None

        th.theme.window = self
        self.setWindowTitle("Screen Replay")
        self.setWindowIcon(app_icon())
        self.resize(1240, 820)
        self.setMinimumSize(800, 600)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        # ----- sidebar -----
        side = QFrame()
        self.side = side
        side.setObjectName("sidebar")
        side.setFixedWidth(220)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 18, 14, 16)
        sl.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setFixedSize(LOGO_BOX, LOGO_BOX)
        logo.setContentsMargins(0, 0, 0, 0)
        th.theme.on_change(lambda: logo.setPixmap(logo_pixmap(logo.devicePixelRatioF())))
        t1 = QLabel("Screen Replay")  # one line, no subtitle (user asked), centered on the logo
        t1.setObjectName("appTitle")
        brand.addWidget(logo, 0, Qt.AlignVCenter)
        brand.addWidget(t1, 1, Qt.AlignVCenter)
        sl.addLayout(brand)
        sl.addSpacing(18)
        self.nav = QButtonGroup(self)
        self.nav_btns: dict[str, QPushButton] = {}

        def nav_button(key: str, text: str, icon: str):
            b = QPushButton(f"  {text}")
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            th.theme.set_icon(b, icon, "side_muted", role_on="side_sel_text")
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav.addButton(b)
            self.nav_btns[key] = b
            sl.addWidget(b)

        nav_button("home", tr("Home"), "home")
        nav_button("library", tr("Gallery"), "library")
        for key, text, icon in (("settings:capture", tr("Capture"), "video"),
                                ("settings:storage", tr("Storage"), "folder"),
                                ("settings:hotkeys", tr("Advanced"), "keyboard")):
            nav_button(key, text.replace("&", "&&"), icon)
        th.ICONS.setdefault("log", "\ue8a5")
        nav_button("log", tr("Log"), "log")
        th.ICONS.setdefault("about", "\ue946")
        nav_button("about", tr("About"), "about")
        sl.addStretch(1)
        self.toast = Toast()
        sl.addWidget(self.toast)
        sl.addSpacing(10)
        # live preview of the recorded screen: ~2 fps, small JPEG from OBS, paused while the window is hidden
        self.preview = ScreenPreview()
        sl.addWidget(self.preview)
        # a message takes the room of the preview in a low window, and gives it back when it goes
        self.toast.changed.connect(lambda: QTimer.singleShot(0, self._sync_side_preview))
        sl.addSpacing(8)
        self._preview_busy = False
        self.preview_timer = QTimer(self)
        self.preview_timer.timeout.connect(self._update_preview)
        self.preview_timer.start(500)
        self.side_card = StatusCard()
        self.side_card.set_state(th.theme.c["muted"], tr("Starting…"), "", True)
        sl.addWidget(self.side_card)
        # shown only when OBS is closed, crashed or stuck, see _sync_restart_button
        self.restart_btn = QPushButton("  " + tr("Restart OBS"))
        self.restart_btn.setCursor(Qt.PointingHandCursor)
        th.theme.set_icon(self.restart_btn, "refresh", "text")
        self.restart_btn.clicked.connect(self.restart_obs)
        self.restart_btn.hide()
        sl.addWidget(self.restart_btn)
        sep = QFrame()
        sep.setObjectName("sideSep")
        sep.setFixedHeight(1)
        sl.addSpacing(8)
        sl.addWidget(sep)
        sl.addSpacing(6)
        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("nav")
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.clicked.connect(lambda: self.set_theme("light" if th.theme.name == "dark" else "dark"))
        sl.addWidget(self.theme_btn)
        h.addWidget(side)

        # ----- pages -----
        self.stack = QStackedWidget()
        h.addWidget(self.stack, 1)
        self.store = LibraryStore(cfg)
        self.home = HomePage(self.store, cfg)
        self.library = LibraryPage(self.store)
        self.player = PlayerPage(self.store, self.toast)
        self.settings = SettingsPage(cfg)
        self.logpage = LogPage()
        self.about = AboutPage(app_icon())
        self.pages = {"home": self.home, "library": self.library, "player": self.player, "settings": self.settings,
                      "log": self.logpage, "about": self.about}
        for p in self.pages.values():
            self.stack.addWidget(p)

        self.home.saveRequested.connect(self.save_clip)
        self.home.openRequested.connect(self.open_entry)
        self.home.showLibrary.connect(lambda: self.go("library"))
        self.home.displayChanged.connect(self._quick_display)
        self.library.openRequested.connect(self.open_entry)
        self.player.backRequested.connect(lambda: self.go(self._last_list))
        self.player.openPath.connect(self.open_path)
        self.settings.themeChanged.connect(self.set_theme)
        self.settings.styleChanged.connect(lambda st: self.set_theme(th.theme.name, style=st))
        self.settings.languageChanged.connect(self.set_language)
        self.settings.applyRequested.connect(self.apply_settings)
        self.settings.refreshDevices.connect(lambda: self.load_devices(force=True))
        self.settings.obsInstalled.connect(self._obs_installed)
        self.settings.obsRemoveRequested.connect(self._remove_obs)
        self.about.installRequested.connect(self.install_update)
        names = self.ctrl.audio_inputs()
        self.settings.level_source = lambda role: self.ctrl.level(names[role]) if self.ctrl.connected else None
        self.home.level_source = self.settings.level_source  # live sound level in the Home "Sound" chips
        self.settings.volume_preview = self.ctrl.set_volume
        self.settings.hotkey.recording.connect(self._hotkey_recorded)
        self.hotkeyPressed.connect(self._hotkey_save)
        bridge.line.connect(self.logpage.append_log)
        self._last_list = "library"

        self.set_theme(cfg["gui"].get("theme", "dark"), save=False, style=cfg["gui"].get("style", "chrome"))
        self.go("home")
        self._register_hotkey()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(2000)
        for want, used in zip(self.store.chosen(), self.store.folders()):
            if want != used:
                self.toast.show_message(tr("Folder {folder} is not available now, clips go to {other}")
                                        .format(folder=want, other=used), "warn", ms=15000)
        if oc.config_error:
            self.toast.show_message(tr("config.toml has an error, default settings are used: {msg}")
                                    .format(msg=oc.config_error), "warn", ms=15000)
        self._make_tray()
        self.settings.trayChanged.connect(lambda on: oc.save_user_settings({"gui": {"close_to_tray": on}}))
        self._obs_box = None            # the open "OBS Studio is required" window
        self._obs_steps = None          # the window with the steps to install OBS by hand
        self.settings.obsManualRequested.connect(self._show_obs_steps)
        self._obs_offer_waits = False   # it has to be shown when the window is opened
        self.start_obs()

    @property
    def saving(self) -> bool:
        return self._saves > 0

    @property
    def starting(self) -> bool:
        return self._starts > 0

    # ---------- tray ----------
    def _make_tray(self):
        """Tray icon for the whole life of the program: click shows the window, the menu saves a clip or quits"""
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("Screen Replay")
        menu = QMenu(self)
        a_open = QAction(tr("Open Screen Replay"), menu)
        a_open.triggered.connect(self.show_window)
        a_save = QAction(tr("Save clip"), menu)
        a_save.triggered.connect(self._hotkey_save)
        a_quit = QAction(tr("Quit"), menu)
        a_quit.triggered.connect(self.quit_app)
        menu.addAction(a_open)
        menu.addAction(a_save)
        menu.addSeparator()
        menu.addAction(a_quit)
        menu.setDefaultAction(a_open)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda r: self.show_window()
                               if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        tray.messageClicked.connect(self.show_window)
        tray.show()
        self.tray = tray
        self._tray_menu = menu  # keeps the menu alive

    def show_window(self):
        if self.closing:
            return
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if self._obs_offer_waits:  # OBS was missing at a start hidden in the tray
            QTimer.singleShot(0, self._offer_obs)

    def quit_app(self):
        """Real exit (tray menu): the same path as closing the window without the tray, OBS is closed too"""
        self.quitting = True
        self.closeEvent(QCloseEvent())  # also works while the window is hidden

    def _to_tray(self):
        self.hide()
        if self.player.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.toggle()  # no sound from a hidden window
        if not self._tray_hint_shown and not oc.load_config()["gui"].get("tray_hint_shown"):
            self._tray_hint_shown = True
            oc.save_user_settings({"gui": {"tray_hint_shown": True}})
            self.tray.showMessage("Screen Replay", tr("Still recording in the background. Right-click the tray icon to quit"),
                                  app_icon(), 6000)

    def _notify_hidden(self, text: str, error: bool = False):
        """A save finished while the window is hidden or minimized: the sidebar toast is not visible, use the tray"""
        if self.tray is not None and (not self.isVisible() or self.isMinimized()):
            self.tray.showMessage("Screen Replay", text,
                                  QSystemTrayIcon.Critical if error else QSystemTrayIcon.Information, 4000)

    # ---------- navigation ----------
    def go(self, key: str):
        if key == "settings":
            key = f"settings:{getattr(self.settings, 'tab', 'capture')}"
        page, _, tab = key.partition(":")
        if page in ("home", "library"):
            self._last_list = page
        if self.stack.currentWidget() is self.player and page != "player":
            self.player.unload()
        if page == "settings":
            self.settings.show_tab(tab or "capture")
        self.stack.setCurrentWidget(self.pages[page])
        self._sync_side_preview()
        nav_key = "library" if page == "player" else key
        if nav_key in self.nav_btns:
            self.nav_btns[nav_key].setChecked(True)
        if page == "settings":
            self.load_devices()

    def open_entry(self, e: Entry):
        self._to_open = e

        def opened(info=None):
            if isinstance(info, media.MediaInfo):
                e.info = info
            if self._to_open is e and not self.closing:
                self.go("player")
                self.player.load(e)

        if e.info is None:  # just saved, not read yet: without its tracks it would open as a plain video with one sound
            run_bg(media.probe, e.path, on_done=opened, on_error=lambda _: opened())
        else:
            opened()

    def open_path(self, path: Path):
        self.store.rescan()
        e = self.store.entries.get(str(path))
        if e is None:
            try:
                st = path.stat()
            except OSError:
                self.toast.show_message(tr("{name} is not there any more").format(name=path.name), "warn")
                return
            e = Entry(path, "edit", st.st_size, st.st_mtime)
        self.open_entry(e)

    # ---------- theme ----------
    def set_theme(self, name: str, save: bool = True, style: str | None = None):
        th.theme.apply(name, style)
        dark = th.theme.name == "dark"
        self.theme_btn.setText("  " + (tr("Light mode") if dark else tr("Dark mode")))
        if getattr(self, "_side_state", None):  # recolor the status card for the new theme
            self._show_state(self._side_state)
        th.theme.set_icon(self.theme_btn, "sun" if dark else "moon", "side_muted")
        self.settings.theme_seg.set_value(th.theme.name)
        self.settings.style_seg.set_value(th.theme.style)
        for w in self.findChildren(QWidget):
            w.update()
        if save:
            oc.save_user_settings({"gui": {"theme": th.theme.name, "style": th.theme.style}})
            self.cfg["gui"]["theme"] = th.theme.name
            self.cfg["gui"]["style"] = th.theme.style

    def _sync_side_preview(self):
        """The small sidebar preview shows on every page but Home, and only while the sidebar is tall
        enough for it: in a short window it steps aside instead of covering the status card"""
        want = self.stack.currentWidget() is not self.home
        if want:
            lay = self.side.layout()
            hidden = self.preview.isHidden()
            # the width comes from the sidebar: a preview that was never laid out still reports Qt's 640 px,
            # so it asked for 360 px of height and stayed hidden in every window but a very tall one
            m = lay.contentsMargins()
            width = self.side.width() - m.left() - m.right()
            menu = lay.totalHeightForWidth(self.side.width())  # a message wraps, its height follows the width
            need = max(menu, lay.sizeHint().height()) + (self.preview.heightForWidth(width) + lay.spacing() if hidden else 0)
            want = self.side.height() >= need
        # isHidden, not isVisible: before the window is first shown every widget reports "not visible",
        # so Home at start never hid the preview and it showed up there (user's report)
        if want == self.preview.isHidden():
            self.preview.setVisible(want)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        if hasattr(self, "side"):  # a low window: the menu closes up, so messages under it keep their room
            self.side.layout().setSpacing(4 if self.height() >= 650 else 0)
        if hasattr(self, "stack"):
            self._sync_side_preview()

    def _apply_min_size(self):
        """The window resizes freely in both directions like any tool window; only its minimum follows
        Home's top row of panels (status, video, sound), so they never overlap"""
        self.setMinimumWidth(max(800, 220 + self.home.min_page_width()))

    def set_language(self, lang: str):
        if lang == self.cfg["gui"].get("language", "en"):
            return
        oc.save_user_settings({"gui": {"language": lang}})
        self.cfg["gui"]["language"] = lang
        if lang == i18n.LANG:  # switched back to the language on screen
            return
        # the interface is built once at start, so the new language needs a restart. The close button only hides
        # the window to the tray, so the restart is offered here (GitHub issue 1). Texts are in the new language
        ru = lang == "ru"
        box = QMessageBox(QMessageBox.Question, "Screen Replay",
                          "Чтобы сменить язык, нужно перезапустить программу.\n\nЗапись в буфере при этом очистится. "
                          "Если она нужна, сначала сохраните клип." if ru else
                          "The program has to restart to change the language.\n\nEverything in the replay buffer will be "
                          "cleared. Save a clip first if you need it.", parent=self)
        now = box.addButton("Перезапустить" if ru else "Restart now", QMessageBox.AcceptRole)
        later = box.addButton("Позже" if ru else "Later", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)
        box.exec()
        if box.clickedButton() is now:
            self.restart_app()
            return
        self.toast.show_message("Язык сменится после выхода через значок в трее и нового запуска" if ru else
                                "The language changes after you quit from the tray icon and start again", "ok", ms=8000)

    def restart_app(self):
        """Real exit, then a new copy: it is started from closeEvent and waits there until this one is gone"""
        self._restart = True
        self.quit_app()

    def install_update(self, path: Path, rel: updates.Release):
        """About > Install: the installer waits until this copy has closed OBS and is gone, then starts the new one"""
        if self.saving or self.player.exporting:
            self.about.status.setText(tr("Wait until the clip is saved, then install the update"))
            return
        self.about.installing()
        try:
            updates.start_installer(path, rel)
        except (OSError, RuntimeError) as e:
            log.error("Could not start the update: %s", e)
            self.about.install_failed(str(e))
            return
        self.quit_app()

    def _update_preview(self):
        if (self._preview_busy or self.closing or not self.isVisible() or self.isMinimized()
                or not self.ctrl.connected):
            if not self.ctrl.connected:
                self.preview.set_jpeg(None)
            return
        self._preview_busy = True

        def done(data):
            self._preview_busy = False
            if data:
                target.set_jpeg(data)

        def failed(_):
            self._preview_busy = False

        # on Home the big preview is shown and the small one in the sidebar is hidden
        target = self.home.preview if self.stack.currentWidget() is self.home else self.preview
        w = min(1280, max(192, int(target.width() * self.devicePixelRatioF())))
        run_bg(self.ctrl.preview_jpeg, w, on_done=done, on_error=failed)

    # ---------- OBS lifecycle ----------
    def restart_obs(self):
        """Sidebar button: closes what is left of our OBS (also a hung one) and starts it again"""
        log.info("Restarting OBS from the sidebar")
        self.start_obs(restart=True)

    def start_obs(self, restart: bool = False):
        if self.starting:
            return
        self._starts += 1
        self._show_state("starting")

        def work():
            # a status poll may still be reconnecting to the old OBS, it must not interfere with the new one
            limit = time.monotonic() + 15
            while self._status_busy and time.monotonic() < limit:
                time.sleep(0.1)
            self.ctrl.start()

        def done(_=None):
            self._starts -= 1
            self.poll_status()
            self.load_devices()

        def started(_=None):
            done()
            if restart:
                self.toast.show_message(tr("OBS restarted, the replay buffer is recording"), "ok")

        def failed(msg):
            log.error("Startup error: %s", msg)
            if "OBS is not installed" in str(msg):  # a fresh copy: explain what OBS is for and offer to download it
                self.toast.show_message(tr("OBS is not installed yet. Install it in Settings > Advanced"), "warn",
                                        tr("Open"), self._open_components, ms=15000)
                self._offer_obs()
            else:
                self.toast.show_message(tr("Could not start OBS: {msg}").format(msg=tr_error(msg)), "error", ms=9000)
            done()

        run_bg(work, on_done=started, on_error=failed)

    def _offer_obs(self):
        """No OBS next to the program: says why it is needed, why it is downloaded separately and that the user's own OBS
        is not involved (user asked). Shown at every start until OBS is there: nothing can be recorded without it"""
        self._obs_offer_waits = not self.isVisible()  # hidden in the tray: asked when the window is opened
        if self._obs_offer_waits or self._obs_box is not None or self.closing:
            return
        self.ctrl.refresh_paths()
        if self.ctrl.exe.exists() or self.settings._obs_cancel is not None:  # there already, or being downloaded
            return
        box = self._obs_box = QMessageBox(QMessageBox.Information, "Screen Replay", tr("OBS Studio is required"),
                                          parent=self)
        box.setInformativeText(tr(
            "Screen Replay records the screen with OBS Studio and cannot record without it.\n\n"
            "OBS is a separate free program by other authors with its own license (GNU GPL), so it is not part of "
            "Screen Replay and is downloaded from its official GitHub, about {mb} MB.\n\n"
            "Already have OBS? Nothing happens to it. Screen Replay downloads its own copy into its own folder and uses "
            "only that one. Your OBS, its settings, scenes and recordings are not used or changed, and both can run at "
            "the same time.").format(mb=components.OBS_BYTES // 1_000_000))
        get = box.addButton(tr("Download OBS"), QMessageBox.AcceptRole)
        by_hand = box.addButton(tr("Install it myself"), QMessageBox.ActionRole)
        later = box.addButton(tr("Later"), QMessageBox.RejectRole)
        box.setDefaultButton(get)
        box.setEscapeButton(later)

        def closed(_=0):
            self._obs_box = None
            box.deleteLater()
            if box.clickedButton() is get:
                self._open_components()  # the progress is shown there
                if self.settings._obs_cancel is None and components.obs_dir() is None:
                    self.settings._obs_clicked()
            elif box.clickedButton() is by_hand:
                self._show_obs_steps()

        box.finished.connect(closed)
        box.open()

    def _show_obs_steps(self):
        """How to put OBS into the program folder by hand (user asked)"""
        if self._obs_steps is None:
            self._obs_steps = ObsStepsDialog(self)
            self._obs_steps.found.connect(self._obs_installed)
        self._obs_steps.show()
        self._obs_steps.raise_()

    def _open_components(self):
        self.go("settings:hotkeys")
        QTimer.singleShot(0, lambda: self.settings.focus_widget(self.settings.obs_btn))

    def _obs_installed(self):
        log.info("OBS installed, starting it")
        self.ctrl.refresh_paths()
        self.settings._refresh_components()
        self.toast.show_message(tr("OBS installed, starting the replay buffer"), "ok")
        self.start_obs()

    def _remove_obs(self):
        """Settings > Advanced > Components > Remove: closes OBS and deletes the downloaded copy"""
        ans = QMessageBox.question(
            self, tr("Remove OBS?"),
            tr("OBS will be closed and its folder deleted, together with everything in the replay buffer.\n\n"
               "Saved clips stay. The program cannot record until you install OBS again.\n\nRemove now?"))
        if ans != QMessageBox.Yes:
            return
        btn, state = self.settings.obs_btn, self.settings.obs_state
        btn.setEnabled(False)
        state.setText(tr("Removing…"))
        self._removing_obs = True  # keeps the status poll from reconnecting meanwhile

        def work():
            self._wait_save()
            self.ctrl.kill_portable_obs()
            components.remove_obs(self.ctrl.obs_dir if self.ctrl.obs_dir.exists() else None)

        def done(_=None):
            self._removing_obs = False
            self.ctrl.refresh_paths()
            self.settings._refresh_components()
            self._show_state("stopped")
            self.toast.show_message(tr("OBS removed. Install it again here when you need it"), "ok", ms=8000)

        def failed(msg):
            log.error("Could not remove OBS: %s", msg)
            self._removing_obs = False
            self.ctrl.refresh_paths()
            self.settings._refresh_components()
            self._show_state("stopped")
            self.toast.show_message(tr("Could not remove OBS: {msg}").format(msg=tr_error(msg)), "error", ms=9000)

        run_bg(work, on_done=done, on_error=failed)

    def _tick(self):
        # every look for a closed OBS starts tasklist.exe, so then it is enough once in a while
        if self._side_state != "stopped" or time.monotonic() >= self._idle_until:
            self.poll_status()

    def poll_status(self):
        if self._status_busy or self.closing or getattr(self, "_removing_obs", False):
            return
        if self.starting:
            self._show_state("starting")
            return
        self._status_busy = True

        def work():
            st = self.ctrl.status()
            if st["running"] and not st["connected"] and time.monotonic() >= self._reconnect_at:
                self._reconnect_at = time.monotonic() + 6
                try:
                    self.ctrl.ensure_connected(timeout=3)
                    log.info("Reconnected to OBS")
                    st = self.ctrl.status()
                except Exception:
                    pass
            if st["connected"] and self.ctrl.unfinished:  # it answered only after the start had given up on it
                try:
                    self.ctrl.finish_setup()
                    st = self.ctrl.status()
                except Exception as e:  # noqa: BLE001 - tried again a few times
                    log.warning("Could not complete the setup of OBS: %s", e)
            if st["connected"]:
                try:
                    st["display"] = self.ctrl.follow_display()
                except Exception as e:  # noqa: BLE001 - finish_setup() does the rest
                    log.warning("Could not switch to the chosen display: %s", e)
            return st

        def done(st):
            self._status_busy = False
            if self.starting or self.closing:  # a restart began meanwhile, this answer is outdated
                return
            state = ("recording" if st["buffer"] else "connected" if st["connected"]
                     else "running" if st["running"] else "stopped")
            self._idle_until = time.monotonic() + 6
            self._show_state(state)
            if st.get("display"):
                self._display_back(st["display"])

        def failed(_):
            self._status_busy = False

        run_bg(work, on_done=done, on_error=failed)

    def _display_back(self, name: str):
        log.info("The chosen display is on again and is recorded now: %s", name)
        text, full = tr("The chosen display is on again and is being recorded"), ()
        if self.ctrl.monitor_size != self.ctrl.base_size:
            text += ". " + tr("The size of the picture stays the same until OBS restarts")
            full = (tr("Restart OBS"), self.restart_obs)
        self.toast.show_message(text, "ok", *full, ms=15000)
        self._notify_hidden(text)
        self.load_devices(force=True)

    def _show_state(self, state: str):
        c = th.theme.c
        mins = int(self.ctrl.cfg['replay']['buffer_seconds']) // 60
        color, title, detail, pulse = {
            "starting": (c["muted"], tr("Starting"), tr("Launching OBS…"), True),
            "stopped": (c["danger"], tr("Stopped"), tr("OBS is not running"), False),
            "running": (c["warn"], tr("Connecting"), tr("Waiting for OBS…"), True),
            "connected": (c["warn"], tr("Paused"), tr("Buffer is not recording"), False),
            "recording": (c["ok"], tr("Recording"), tr("Last {mins} min kept").format(mins=mins), True),
        }[state]
        self._side_state = state
        self.side_card.set_state(color, title, detail, pulse)
        self._sync_restart_button(state)
        self.home.set_status(state, self.ctrl)
        QTimer.singleShot(0, self._apply_min_size)  # once the new chips are polished and measured

    def _sync_restart_button(self, state: str):
        """Restart OBS: at once when OBS is closed or crashed; when it runs but does not answer or does not
        record, only after TROUBLE_DELAY, so a short reconnect does not flash the button"""
        now = time.monotonic()
        if state not in ("running", "connected"):
            self._trouble_since = None
        elif self._trouble_since is None:
            self._trouble_since = now
        stuck = self._trouble_since is not None and now - self._trouble_since >= self.TROUBLE_DELAY
        # without an installed OBS there is nothing to restart: Settings > Advanced installs it
        want = (state == "stopped" or stuck) and self.ctrl.exe.exists()
        if want == self.restart_btn.isHidden():
            self.restart_btn.setVisible(want)
            self._sync_side_preview()

    def load_devices(self, force: bool = False):
        if not self.ctrl.connected or (self._devices_loaded and not force):
            return

        def work():
            try:
                apps = self.ctrl.list_audio_apps()
            except Exception as e:  # noqa: BLE001 - the app list is optional, devices still load
                log.warning("Could not list apps: %s", e)
                apps = []
            return (self.ctrl.list_audio_devices(True), self.ctrl.list_audio_devices(False),
                    self.ctrl.list_obs_monitors(), apps)

        try:
            self.settings.set_codecs(self.ctrl.codec_support())
        except Exception as e:  # noqa: BLE001 - only greys out codecs
            log.warning("Could not check codecs: %s", e)

        def done(res):
            outs, ins, mons, apps = res
            self._devices_loaded = True
            self.settings.set_devices(outs, ins)
            self.settings.set_apps(apps)
            self.settings.set_displays(mons or None, int(self.cfg["capture"].get("monitor", 0)))
            self.home.set_obs_displays(mons or None)

        run_bg(work, on_done=done, on_error=lambda m: log.warning("Could not read devices: %s", m))

    # ---------- saving ----------
    def save_clip(self, minutes: float):
        if self.saving and str(self.cfg["replay"].get("on_busy", "reject")).lower() != "queue":
            self.toast.show_message(tr("A clip is already being saved"), "warn")
            return
        self._saves += 1
        self.home.set_saving(True)

        def done(res: replay.SaveResult):
            self._saves -= 1
            self.home.set_saving(self.saving)
            self.store.rescan()
            self.toast.show_message(save_message(res), "warn" if res.truncated else "ok", tr("Open"),
                                    lambda: self.open_path(res.path))
            self._notify_hidden(save_message(res))

        def failed(msg):
            self._saves -= 1
            self.home.set_saving(self.saving)
            log.error("Save failed: %s", msg)
            self.toast.show_message(tr("Save failed: {msg}").format(msg=tr_error(msg)), "error", ms=8000)
            self._notify_hidden(tr("Save failed: {msg}").format(msg=tr_error(msg)), error=True)

        run_bg(replay.save_last_ex, minutes * 60, controller=self.ctrl, on_done=done, on_error=failed)

    def _wait_save(self, limit: float = 600):
        """Background work that closes or restarts OBS: a clip that is being saved must get out of it first"""
        if self.saving:
            log.info("Waiting for the current save to finish…")
        limit += time.monotonic()
        while self.saving and time.monotonic() < limit:
            time.sleep(0.1)

    def _hotkey_save(self):
        self.save_clip(self.home.selected_minutes())

    def _hotkey_recorded(self, on: bool):
        if self.hotkey:  # the keys pressed for a new combination must not save a clip
            self.hotkey.paused = on

    def _register_hotkey(self):
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey = None
        combo = self.cfg["gui"].get("hotkey") or ""
        if combo:
            self.hotkey = hk.GlobalHotkey(combo, self.hotkeyPressed.emit)
            self.hotkey.start()

    # ---------- settings ----------
    REASON_NAMES = {
        "video.fps": "frame rate", "video.output_width": "resolution", "video.output_height": "resolution",
        "video.scale_filter": "scaling", "encoder.codec": "codec", "encoder.cqp": "quality",
        "encoder.rate_control": "rate control", "encoder.preset": "encoder preset",
        "encoder.bitrate_kbps": "bitrate", "encoder.keyframe_sec": "keyframe interval",
        "encoder.x264_preset": "x264 preset", "replay.buffer_seconds": "buffer length",
        "replay.ram_safety_factor": "buffer memory", "capture.monitor (different resolution)":
            "display with a different resolution",
    }

    def apply_settings(self, updates: dict) -> bool:
        display = updates.get("capture", {}).get("monitor")
        if display is not None and display != int(self.cfg["capture"].get("monitor", 0)):
            updates["capture"]["monitor_id"] = self.ctrl.monitor_id(display)
        new_cfg = copy.deepcopy(self.cfg)
        oc._deep_merge(new_cfg, copy.deepcopy(updates))
        for sec, key in (("replay", "clips_dir"), ("gui", "edits_dir")):
            folder = oc.resolve_path(new_cfg[sec][key])
            if folder != oc.resolve_path(self.cfg[sec][key]):
                try:
                    oc.check_folder(folder)
                except OSError as e:
                    self.toast.show_message(tr("Clips cannot be saved to {folder}: {e}").format(folder=folder, e=e),
                                            "error", ms=9000)
                    self.settings._set_dirty(True)
                    return False
        reasons = []
        try:
            reasons = self.ctrl.buffer_restart_reasons(new_cfg)
        except Exception as e:  # noqa: BLE001
            log.debug("Could not check restart reasons: %s", e)
        if reasons and self.ctrl.connected:
            what = ", ".join(dict.fromkeys(tr(self.REASON_NAMES.get(r, r)) for r in reasons))
            buf = int(self.cfg["replay"]["buffer_seconds"]) // 60
            ans = QMessageBox.question(
                self, tr("Restart replay buffer?"),
                tr("Changing the {what} requires restarting the replay buffer.\n\n"
                   "Everything recorded so far (up to {buf} min) will be cleared. Save a clip first if you need it."
                   "\n\nApply now?").format(what=what, buf=buf))
            if ans != QMessageBox.Yes:
                self.settings._set_dirty(True)
                return False

        try:
            oc.save_user_settings(updates)
        except OSError as e:
            log.error("Could not save the settings: %s", e)
            self.toast.show_message(tr("Could not save the settings: {e}").format(e=e), "error", ms=9000)
            self.settings._set_dirty(True)
            return False
        old_hotkey = self.cfg["gui"].get("hotkey")
        self.cfg = oc.load_config()
        self.store.set_config(self.cfg)
        self.home.apply_config(self.cfg)
        self.settings.load(self.cfg)
        if self.cfg["gui"].get("hotkey") != old_hotkey:
            self._register_hotkey()
        restarts = bool(reasons) or not self.ctrl.connected
        if restarts:
            self._starts += 1
            self._show_state("starting")

        def work():
            self._wait_save()
            return self.ctrl.apply_config(self.cfg)

        def done(mode):
            self._starts -= restarts
            self.poll_status()
            msg = {"none": tr("Settings saved"), "live": tr("Settings applied, recording continues"),
                   "restart": tr("Settings applied, replay buffer restarted")}.get(mode, tr("Settings applied"))
            self.toast.show_message(msg, "ok")
            if mode != "none":
                self.load_devices(force=True)

        def failed(msg):
            self._starts -= restarts
            self.poll_status()
            log.error("Could not apply settings: %s", msg)
            self.toast.show_message(tr("Could not apply settings: {msg}").format(msg=tr_error(msg)), "error", ms=9000)

        run_bg(work, on_done=done, on_error=failed)
        return True

    def _quick_display(self, idx: int):
        if idx == int(self.cfg["capture"].get("monitor", 0)):
            return
        if not self.apply_settings({"capture": {"monitor": idx}}):
            self.home.apply_config(self.cfg)  # cancelled: put the old display back in the combo

    # ---------- exit ----------
    def closeEvent(self, e):
        if self.closing:
            e.accept()
            return
        e.ignore()
        if not self.quitting and self.tray is not None and oc.load_config()["gui"].get("close_to_tray", True):
            self._to_tray()
            return
        self.closing = True
        _end_within(780 if self.saving else 240)  # when even the timer below cannot run
        if self.tray is not None:
            self.tray.hide()
        if self.instance_server is not None:  # from now on a new launch waits for our exit instead of waking us
            self.instance_server.close()
        if self._restart:
            _start_new_copy()
        self.timer.stop()
        self.preview_timer.stop()
        self.hide()
        self.player.cancel_export()
        self.player.release()
        if self.hotkey:
            self.hotkey.stop()

        def work():
            try:
                self._wait_save()
                limit = time.monotonic() + 5
                while self.player.exporting and time.monotonic() < limit:  # a cancelled export removes its file
                    time.sleep(0.05)
                self.ctrl.shutdown()
            finally:
                _end_within(15)  # OBS is closed, nothing is left to wait for

        run_bg(work, on_done=lambda _: QApplication.quit(), on_error=lambda _: QApplication.quit())
        # safety net: never stay alive without a window if the shutdown work gets stuck
        QTimer.singleShot((720 if self.saving else 180) * 1000, QApplication.quit)


# ---------- single instance ----------
# A named mutex decides who runs; a local socket lets a second launch bring the running window to the front.
# Without this a second copy would find our OBS running, restart it and break the first copy's buffer.
# A copy that is closing keeps the mutex until OBS is gone (up to ~12 s) but no longer answers on the socket:
# the new launch then waits for it to exit and starts normally
_INSTANCE_ID = "ScreenReplay-%08x" % zlib.crc32(str(Path(__file__).resolve()).lower().encode("utf-8"))
_SERVER_ID = _INSTANCE_ID + "-wake"
_QUIT_ID = _INSTANCE_ID + "-quit"  # "Screen Replay.exe --quit" (installer, uninstaller): the running copy exits, OBS too
QUIT_ARG = "--quit"
INSTALL_OBS_ARG = "--install-obs"  # the installer's "Download OBS Studio" step
_mutex = None  # held (never closed) for the whole life of the running copy


def _acquire_instance() -> bool:
    """True if this process is now the only copy"""
    global _mutex
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.CreateMutexW(None, False, "Local\\" + _INSTANCE_ID)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        k32.CloseHandle(handle)  # an open handle would keep the mutex alive after the other copy exits
        return False
    _mutex = handle
    return True


def _wake_running_copy() -> bool:
    """Asks the running copy to show its window. False: nobody answered (it is closing or still starting)"""
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: the running copy may take the focus
    except Exception:
        pass
    sock = QLocalSocket()
    sock.connectToServer(_SERVER_ID)
    if not sock.waitForConnected(500):
        return False
    ok = sock.waitForReadyRead(3000)  # the running copy answers once its window is shown
    sock.disconnectFromServer()
    return ok


def _wait_for_instance(app: QApplication) -> bool:
    """Called when another copy holds the mutex. True: it has exited and this copy may start.
    False: it is alive and shows its window, or the user closed the waiting window"""
    app.setQuitOnLastWindowClosed(False)  # closing the waiting window must not end the main event loop later
    note = None
    shown_at = time.monotonic() + 0.7  # a short wait needs no window
    try:
        while True:
            if _wake_running_copy():
                return False
            if _acquire_instance():
                return True
            if note is None and time.monotonic() >= shown_at:
                note = QLabel(tr("Finishing the previous session, the program will open in a few seconds…"))
                note.setWindowTitle("Screen Replay")
                note.setAlignment(Qt.AlignCenter)
                note.setContentsMargins(32, 24, 32, 24)
                note.show()
            until = time.monotonic() + 0.25
            while time.monotonic() < until:
                app.processEvents()
                time.sleep(0.02)
            if note is not None and not note.isVisible():
                return False
    finally:
        if note is not None:
            note.hide()
            note.deleteLater()
        app.setQuitOnLastWindowClosed(True)


def _start_new_copy() -> None:
    args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve())]
    # the variable makes the installed build start as a program of its own, not as a child of this copy
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        subprocess.Popen(args, cwd=str(oc.APP_DIR), env=env, close_fds=True)
    except OSError as e:
        log.error("Could not start the program again: %s", e)


def _quit_running_copy() -> int:
    """--quit: asks the running copy to exit the normal way and waits until it is gone (up to 90 s).
    0 = no copy is running any more"""
    if _acquire_instance():
        return 0
    sock = QLocalSocket()
    sock.connectToServer(_QUIT_ID)
    if sock.waitForConnected(2000):
        sock.write(b"q")
        sock.flush()
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
    limit = time.monotonic() + 90
    while time.monotonic() < limit:
        if _acquire_instance():
            return 0
        time.sleep(0.25)
    return 1


def _install_obs_window(app: QApplication) -> int:
    """--install-obs: downloads the portable OBS with a small progress window (called by the installer).
    Same code as Settings > Advanced > Components: the newest release from OBS's GitHub, the pinned one as
    fallback. 0 = OBS is there; a failure only says it can be installed later in Settings"""
    from PySide6.QtWidgets import QProgressDialog
    if components.obs_dir() is not None:
        return 0
    setup_logging()
    dlg = QProgressDialog(tr("Downloading OBS Studio from its official GitHub…"), tr("Cancel"), 0, 1000)
    dlg.setWindowTitle("Screen Replay")
    dlg.setMinimumWidth(420)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.setMinimumDuration(0)
    cancel = threading.Event()
    dlg.canceled.connect(cancel.set)
    state = {"p": 0.0, "done": False, "err": ""}

    def work():
        try:
            components.install_obs(lambda f: state.update(p=f), cancel)
        except components.Cancelled:
            state["err"] = "cancelled"
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.error("OBS download from the installer failed: %s", e)
            state["err"] = str(e) or type(e).__name__
        state["done"] = True

    threading.Thread(target=work, daemon=True).start()
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    while not state["done"]:
        dlg.setValue(int(state["p"] * 1000))
        app.processEvents()
        time.sleep(0.05)
    dlg.hide()
    if state["err"] and state["err"] != "cancelled":
        QMessageBox.warning(None, "Screen Replay",
                            tr("Could not download OBS: {msg}\n\nYou can install it later in Settings > Advanced > "
                               "Components").format(msg=tr_error(state["err"])))
    return 0 if not state["err"] else 1


def _listen_for_quit(win) -> QLocalServer:
    QLocalServer.removeServer(_QUIT_ID)
    server = QLocalServer(win)
    server.listen(_QUIT_ID)

    def quit_now():
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        logging.getLogger("screen_replay").info("Asked to quit by another process (installer)")
        if not win.closing:
            win.quit_app()

    server.newConnection.connect(quit_now)
    return server


def _listen_for_second_launch(win) -> QLocalServer:
    QLocalServer.removeServer(_SERVER_ID)
    server = QLocalServer(win)
    server.listen(_SERVER_ID)

    def bring_to_front():
        conns = []
        while server.hasPendingConnections():
            conns.append(server.nextPendingConnection())
        if win.closing:  # no answer: the new launch waits for our exit
            for conn in conns:
                conn.deleteLater()
            return
        logging.getLogger("screen_replay").info("Second launch detected - showing the running window")
        win.show_window()
        for conn in conns:
            conn.disconnected.connect(conn.deleteLater)
            conn.write(b"ok")
            conn.flush()

    server.newConnection.connect(bring_to_front)
    return server


def _end_within(sec: float) -> None:
    """The process ends after this time at the latest, even when the window thread or Python itself is stuck: a copy that
    never ends keeps the next one waiting for ever. Where it was stuck is written to app.log"""
    stream = next((h.stream for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)), None)
    if stream is not None:
        faulthandler.dump_traceback_later(sec, exit=True, file=stream)


def _end_process(code: int) -> None:
    """os._exit runs the exit code of every loaded DLL after Windows has killed all other threads, and one that waits for
    such a thread never returns. TerminateProcess has no such step (Microsoft's advice for this case)"""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess(k32.GetCurrentProcess(), code)
    os._exit(code)


def main() -> None:
    oc.enable_dpi_awareness()
    if sys.platform == "win32":  # own taskbar entry with our icon instead of the python.exe one
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ScreenReplay.App")
        except Exception:
            pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Screen Replay")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    if autostart.ENABLE_ARG in sys.argv[1:]:  # the installer, as the user who started it
        autostart.set_enabled(True)
        sys.exit(0)
    if QUIT_ARG in sys.argv[1:]:
        sys.exit(_quit_running_copy())
    th.init_theme()
    cfg = oc.load_config()
    i18n.set_language(cfg["gui"].get("language", "en"))
    for a in sys.argv[1:]:
        if a.startswith("--lang="):  # the installer passes the language picked in its wizard
            i18n.set_language(a.split("=", 1)[1])
    if INSTALL_OBS_ARG in sys.argv[1:]:
        sys.exit(_install_obs_window(app))
    if not _acquire_instance():
        # already open: show its window and quit, OBS and the buffer are not touched. Still closing: wait for it
        if not _wait_for_instance(app):
            sys.exit(0)
    bridge = setup_logging()  # only the single running copy writes app.log
    cfg = oc.load_config()  # again: the previous copy may have saved settings while closing; warnings go to the log
    win = MainWindow(cfg, bridge)
    app.setQuitOnLastWindowClosed(False)  # the window hides to the tray; the program ends only via quit_app/close
    autostart.refresh()
    if autostart.TRAY_ARG in sys.argv[1:] and win.tray is not None:
        log.info("Started with Windows: hidden in the tray")
    else:
        win.show()
    win.instance_server = _listen_for_second_launch(win)
    win.quit_server = _listen_for_quit(win)
    # Ctrl+C in the console closes the program the same way as the window close button
    signal.signal(signal.SIGINT, lambda *_: QTimer.singleShot(0, win.close))
    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(250)  # lets Python handle Ctrl+C while Qt runs its event loop
    code = app.exec()
    if not win.closing:  # event loop ended some other way: still clean up
        try:
            oc.get_controller().shutdown()
        except Exception:
            pass
    # Hard exit: OBS is already closed and the log is flushed. A normal interpreter exit waits for every
    # worker (thread pool tasks such as thumbnails / ffmpeg probes, Qt multimedia threads) and an old copy
    # was seen hanging there for hours with the window gone, holding the single-instance mutex
    logging.shutdown()
    _end_process(code)


if __name__ == "__main__":
    main()
