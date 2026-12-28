"""Home and Settings pages"""
from __future__ import annotations

import copy
import logging
import os

from PySide6.QtCore import QRect, Qt, QThreadPool, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QKeySequenceEdit, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget, QApplication)

import hotkey as hk
import obs_controller as oc

from i18n import tr, tr_count, tr_error

from . import theme as th
from .library import LibraryStore
from PySide6.QtCore import QTimer

import naming
import autostart
import components
import subtitles

from .widgets import PageHeader, HotkeyBadge, HotkeyEdit, LevelSlider, ScreenPreview, Segmented, StatusChip, StatusDot, ToggleSwitch, run_bg

log = logging.getLogger("screen_replay")

COMBO_W = 320  # width of every dropdown on the settings pages
RESOLUTIONS = [("720p", 1280, 720), ("1080p", 1920, 1080), ("1440p", 2560, 1440), ("Native", 7680, 4320)]
# Quality = plain VBR target bitrates (user's choice, no named levels). Old CQP setting shows as an extra "CQ N" item
FIXED_MBPS = (10, 20, 40, 80, 120)  # user asked 2026-12-15
# recommended Mbit/s at 60 fps per codec for 1080p, 1440p, 4K (calm .. fast games), shown under Quality
RECOMMEND = {"h264": ((20, 40), (35, 60), (70, 120)), "hevc": ((12, 25), (20, 40), (40, 80)),
             "av1": ((10, 20), (18, 35), (35, 70))}
CODECS = [("h264", "H.264 (most compatible)"), ("hevc", "HEVC / H.265 (smaller files)"), ("av1", "AV1")]  # no caption on AV1 (user asked)


def card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(12)
    return f, lay


def chip(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("chip")
    return lab


def display_items(ctrl: oc.ObsController | None, obs_names: list[str] | None) -> list[tuple[int, str]]:
    items = [(0, tr("Primary display"))]
    if obs_names:
        items += [(i + 1, f"{i + 1}.  {n}") for i, n in enumerate(obs_names)]
    else:
        for i, m in enumerate(oc.list_monitors()):
            items.append((i + 1, f"{i + 1}.  {m['width']}x{m['height']}" + ("  " + tr("(primary)") if m['primary'] else "")))
    return items


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------


class HomePage(QWidget):
    saveRequested = Signal(float)
    openRequested = Signal(object)
    showLibrary = Signal()
    displayChanged = Signal(int)
    _chips_now: list | None = None  # what the status chips show

    def __init__(self, store: LibraryStore, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.level_chips: dict = {}
        self.level_source = None  # callable(role) -> float | None, set by the main window
        self.level_timer = QTimer(self)
        self.level_timer.timeout.connect(self._update_levels)
        self.composed = False
        self.min_page_width = lambda: 0
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self._holder = QWidget(self)  # keeps the persistent widgets while a composition is rebuilt
        self._holder.hide()

        # persistent parts: every composition arranges the same widgets differently
        self.page_title = QLabel(tr("Home"))
        self.page_title.setObjectName("pageTitle")
        self.preview = ScreenPreview(fill=True)
        self.dot = StatusDot(12)
        self.hero_title = QLabel(tr("Starting…"))
        self.hero_title.setObjectName("heroTitle")
        self.hero_sub = QLabel()
        self.hero_sub.setObjectName("muted")
        # status chips in two sets: video (resolution, fps; no encoder chip, user asked) and audio sources, each on its own HUD panel
        self.chips_box = QWidget()
        self.chips = QHBoxLayout(self.chips_box)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(6)
        self.audio_box = QWidget()
        self.audio_chips = QHBoxLayout(self.audio_box)
        self.audio_chips.setContentsMargins(0, 0, 0, 0)
        self.audio_chips.setSpacing(6)
        self.save_label = QLabel(tr("Save the last"))
        self.save_label.setObjectName("sectionTitle")
        self.big_min = QLabel("5")
        self.big_min.setObjectName("bigNumber")
        self.big_unit = QLabel(tr("min"))
        self.big_unit.setObjectName("bigUnit")
        self.minute_group = QButtonGroup(self)
        # presets (user's choice): 1 min, 5 min and the whole buffer; the last one's value follows buffer length
        self.minute_btns: dict[str, QPushButton] = {}
        self._btn_minutes: dict[str, int] = {"1": 1, "5": 5, "max": 5}
        for slot in ("1", "5", "max"):
            b = QPushButton(tr("{m} min").format(m=self._btn_minutes[slot]))
            b.setObjectName("minuteChip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, s=slot: self.minutes.setValue(self._btn_minutes[s]))
            self.minute_group.addButton(b)
            self.minute_btns[slot] = b
        self.minute_btns["max"].setToolTip(tr("Whole buffer"))
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 60)
        self.minutes.setSuffix(tr(" min"))
        self.minutes.setFixedWidth(96)
        self.minutes.valueChanged.connect(self._sync_chips)
        self.save_btn = QPushButton(tr("Save clip"))
        self.save_btn.setObjectName("big")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        th.theme.set_icon(self.save_btn, "save", "cta_text", 20)
        self.save_btn.clicked.connect(lambda: self.saveRequested.emit(float(self.minutes.value())))
        self.hotkey_hint = QLabel()
        self.hotkey_hint.setObjectName("muted")
        self.hotkey_badge = HotkeyBadge()
        # the display is chosen in Settings -> Capture; the combo stays as a hidden helper for its API
        self.display = QComboBox(self)
        self.display.hide()
        self._parts = [self.page_title, self.preview, self.dot, self.hero_title, self.hero_sub, self.chips_box, self.audio_box,
                       self.save_label, self.big_min, self.big_unit, *self.minute_btns.values(), self.minutes,
                       self.save_btn, self.hotkey_hint, self.hotkey_badge]

        self._fill_displays(None)
        self.display.currentIndexChanged.connect(self._display_picked)
        self.compose()
        self.apply_config(cfg)

    # ---------- compositions ----------
    def compose(self):
        """Builds Home: HUD panels at the picture's corners, never over it. Nothing scrolls:
        the preview takes the space that is left, so the page always fits the window"""
        from .compose import clear_layout, detach, restore
        vis = detach(self._parts, self._holder)
        vis[self.big_min] = vis[self.big_unit] = False
        vis[self.page_title] = False
        vis[self.hotkey_hint] = not self._hotkey_set()
        vis[self.hotkey_badge] = self._hotkey_set()
        vis[self.save_label] = False
        vis[self.minutes] = False  # no custom length on Home (user's choice): presets only
        self.hotkey_badge.show_action(False)
        clear_layout(self.root)
        self.composed = True
        th.theme.set_icon(self.save_btn, "save", "cta_text", 20)
        for lab in (self.hero_sub, self.hotkey_hint):  # reset what a previous composition changed
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lab.setWordWrap(False)
        body = self._compose_corners()
        self.root.addWidget(body)
        restore(vis)

    @staticmethod
    def _restyle(w: QWidget, object_name: str):
        w.setObjectName(object_name)
        w.style().unpolish(w)
        w.style().polish(w)

    def _pill(self, obj: str = "pill") -> QFrame:
        f = QFrame()
        f.setObjectName(obj)
        h = QHBoxLayout(f)
        h.setContentsMargins(12, 0, 16, 0)
        h.setSpacing(4)
        h.addWidget(self.dot)
        h.addWidget(self.hero_title)
        f.setFixedHeight(th.H)
        self._restyle(self.hero_title, "pillTitle")
        self.hero_title.setWordWrap(False)
        return f

    def _minutes_row(self) -> QHBoxLayout:
        """Preset buttons only: the spin box stays hidden and just holds the chosen value"""
        row = QHBoxLayout()
        row.setSpacing(6)
        for b in self.minute_btns.values():
            row.addWidget(b)
        return row

    def _body(self, margins=(28, 20, 28, 18), spacing=12, kind=QVBoxLayout):
        body = QWidget()
        lay = kind(body)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return body, lay

    # Every composition puts the preview on a Stage: the picture is fitted into the space the stage leaves
    # (its margins reserve room for the HUD panels) and each panel is placed relative to the picture's own
    # rectangle, OUTSIDE it, so nothing covers the picture and the group stays one centered unit.

    def _hotkey_set(self) -> bool:
        return bool(self.cfg["gui"].get("hotkey"))

    def _stage(self, margins) -> "Stage":
        from .compose import Stage
        self.preview.set_frame("brackets")
        return Stage(self.preview, self.preview.image_rect, margins=margins)

    @staticmethod
    def _panel(kind=QHBoxLayout, margins=(14, 10, 12, 10), spacing=th.GAP):
        f = QFrame()
        f.setObjectName("hudPanel")
        lay = kind(f)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return f, lay

    def _status_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.dot)
        self._restyle(self.hero_title, "pillTitle")
        row.addWidget(self.hero_title)
        return row

    def _hotkey_widget(self):
        return self.hotkey_badge if self._hotkey_set() else self.hotkey_hint

    # 3. corners: four HUD clusters sit outside the picture's corners like camera telemetry:
    #    status top-left, sources top-right, hotkey bottom-left, save bottom-right
    def _compose_corners(self) -> QWidget:
        from .compose import hint_h, hint_w, hud_caption
        # P: room for the panels' shadows inside the stage (a widget can not paint outside its parent).
        # The page margins shrink by the same amount, so nothing moves on screen
        P = th.SHADOW_PAD
        # the panels fill the same area as the content of every other page (user asked): sides 28, top 24 like
        # the page headers, bottom 16 like the Settings apply bar; they no longer follow the picture's width
        F = 12  # the picture sits 12 px inside the preview widget (brackets frame pad): widen the stage by it
        body, v = self._body(margins=(28 - P - F, 24 - P, 28 - P - F, 16 - P))  # so the picture edges line up with the panels (user asked)
        G = 20
        # all five panels form one grid: the same paddings and the same height (the tallest wins);
        # the left column (status, quick save) shares one width, and the bottom-right save panel starts
        # where the video panel starts, so the edges line up above and below the picture
        M, GAP = (14, 9, 14, 11), 10
        stage = self._stage((P, P + 80 + G - 12, P, P + 80 + G - 12))
        from .compose import as_caption
        tl, tll = self._panel(QVBoxLayout, M, 6)
        row = self._status_row()
        as_caption(self.hero_title)  # the buffer state is the panel's caption
        # every panel caption sits on the same line (user asked): the status dot is no taller than a caption,
        # so the status row is exactly as tall as the "Video" / "Sound" captions
        cap_h = hud_caption("X").sizeHint().height()
        self.dot._size = min(12, cap_h - 2)
        self.dot.setFixedHeight(cap_h)
        self.hero_title.setFixedHeight(cap_h)
        tll.addLayout(row)
        tll.addWidget(self.hero_sub)
        tll.addStretch(1)
        vp, vl = self._panel(QVBoxLayout, M, 6)
        vl.addWidget(hud_caption(tr("Video")))
        vl.addWidget(self.chips_box)
        vl.addStretch(1)
        ap, al = self._panel(QVBoxLayout, M, 6)
        al.addWidget(hud_caption(tr("Sound")))
        al.addWidget(self.audio_box)
        al.addStretch(1)
        br, brl = self._panel(QHBoxLayout, M, 10)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(hud_caption(tr("Save the last")))
        left.addLayout(self._minutes_row())
        left.addStretch(1)  # caption at the top like on the other panels, not centered by the taller save button
        brl.addLayout(left)
        brl.addStretch(1)
        brl.addWidget(self.save_btn, 0, Qt.AlignVCenter)
        # bottom panels as compact as the top ones: minute buttons as tall as the chips (H_IN),
        # the save button as tall as the caption + buttons block
        for b in self.minute_btns.values():
            b.setProperty("fill", True)
            b.setFixedHeight(th.H_IN)
        self.save_btn.setProperty("fill", True)
        self.save_btn.setFixedHeight(th.H_IN + 18)
        bl, bll = self._panel(QVBoxLayout, M, 6)
        bll.addWidget(hud_caption(tr("Quick save")))
        if not self._hotkey_set():
            self.hotkey_hint.setWordWrap(True)
            self.hotkey_hint.setMinimumWidth(200)
        bll.addWidget(self._hotkey_widget())
        bll.addStretch(1)
        self.hero_sub.setWordWrap(True)  # two fixed lines; wraps further only if the panel has to give way

        # Adaptive like a normal tool window; nothing resizes the window itself:
        #  - the top panels stick to the top of the page, the bottom ones to the bottom, the picture takes
        #    the space between them and stays centered in it
        #  - wide: one row on each side, as wide as the picture (edges line up with its brackets) or as
        #    wide as the row needs, up to the page width
        #  - narrow: the rows wrap (status / video + sound / ...), every panel gets the full width
        #  - all panels share one height, so the rows read as a grid
        def tl_min():  # the status panel can wrap its memory line, but never cut its title
            return max(hint_w(bl), self.dot.sizeHint().width() + 6 + self.hero_title.sizeHint().width()
                       + M[0] + M[2] + 24)  # + slack: spaced caps measure a bit short

        def tl_want():  # the status panel's width with each memory line on one row
            fm = self.hero_sub.fontMetrics()
            sub = max(fm.horizontalAdvance(line) for line in self.hero_sub.text().split("\n")) + M[0] + M[2] + 6
            return max(hint_w(tl), sub)

        def row_min():  # one top row: status, video, sound side by side
            return tl_min() + GAP + hint_w(vp) + GAP + hint_w(ap)

        def need_w():  # the narrowest page: the widest single panel (the window's minimum follows it)
            return 28 + 28 + max(tl_min(), hint_w(vp), hint_w(ap), hint_w(br), hint_w(bl))
        self.min_page_width = need_w

        cache = {}

        def plan(t):
            """Rectangles of all five panels plus the room the rows take above / below the picture"""
            # the key holds the panels' own size hints too: chips and texts arrive after start, and a stale
            # plan left the panels misplaced until the window was resized (user's report)
            key = (t.x(), t.y(), t.width(), t.height(), stage.width(), stage.height(), self.hero_sub.text(),
                   self.hero_title.text(), tuple((hint_w(p), p.sizeHint().height(), p.isHidden())
                                                 for p in (tl, vp, ap, bl, br)))
            if cache.get("key") == key:
                return cache["plan"]
            W = stage.width() - 2 * (P + F)
            w, x0 = W, P + F  # the rows span the page, whatever the picture's width is
            top_rows, bot_rows = [], []  # each row: [(panel, x, width), ...]
            if w >= row_min():
                vx = x0 + w - hint_w(ap) - GAP - hint_w(vp)
                left = max(tl_min(), min(max(tl_want(), hint_w(bl)), vx - GAP - x0))
                top_rows.append([(tl, x0, left), (vp, vx, hint_w(vp)), (ap, x0 + w - hint_w(ap), hint_w(ap))])
            else:
                left = None
                top_rows.append([(tl, x0, w)])
                if hint_w(vp) + GAP + hint_w(ap) <= w:
                    top_rows.append([(vp, x0, w - GAP - hint_w(ap)), (ap, x0 + w - hint_w(ap), hint_w(ap))])
                else:
                    top_rows += [[(vp, x0, w)], [(ap, x0, w)]]
            bl_w = left if left is not None else hint_w(bl)
            if bl_w + GAP + hint_w(br) <= w:
                bx = x0 + bl_w + GAP
                if left is not None:  # line the save panel up under the video panel when it fits
                    bx = max(bx, min(top_rows[0][1][1], x0 + w - hint_w(br)))
                bot_rows.append([(bl, x0, bx - GAP - x0 if left is None else left), (br, bx, x0 + w - bx)])
            else:
                bot_rows += [[(bl, x0, w)], [(br, x0, w)]]
            h = max(hint_h(p, pw) for row in top_rows + bot_rows for p, _, pw in row)
            rects, y = {}, P
            for row in top_rows:
                for p, px, pw in row:
                    rects[p] = QRect(px, y, pw, h)
                y += h + GAP
            top_room = y - GAP - P
            y = stage.height() - P - h
            for row in reversed(bot_rows):
                for p, px, pw in row:
                    rects[p] = QRect(px, y, pw, h)
                y -= h + GAP
            bot_room = stage.height() - P - (y + h + GAP)
            result = (rects, top_room, bot_room)
            cache["key"], cache["plan"] = key, result
            return result

        def reserve():  # room for the rows above and below the picture
            lay = stage.layout()
            if lay is None:
                return
            _, top_room, bot_room = plan(QRect(self.preview.mapTo(stage, self.preview.image_rect().topLeft()),
                                               self.preview.image_rect().size()))
            m = (P, P + G + top_room - 12, P, P + G + bot_room - 12)
            c = lay.contentsMargins()
            if (c.left(), c.top(), c.right(), c.bottom()) != m:
                lay.setContentsMargins(*m)

        def geo(p):
            def f(t, w):
                rects, top_room, bot_room = plan(t)
                c = stage.layout().contentsMargins() if stage.layout() is not None else None
                if c is not None and (c.top() != P + G + top_room - 12 or c.bottom() != P + G + bot_room - 12):
                    QTimer.singleShot(0, reserve)  # the rows wrapped / got taller: re-reserve the room
                return rects[p]
            return f
        for p in (tl, vp, ap, bl, br):
            stage.add(p, geo=geo(p))
        QTimer.singleShot(0, reserve)
        v.addWidget(stage, 1)
        return body

    # ---------- api ----------
    def apply_config(self, cfg: dict):
        self.cfg = cfg
        buf = max(1, int(cfg["replay"]["buffer_seconds"]) // 60)
        picked = self.minutes.value() if self.minutes.property("touched") else int(cfg["gui"].get("default_minutes", 5))
        if self.minutes.property("touched") and picked == self._btn_minutes["max"]:
            picked = buf  # "whole buffer" stays the whole buffer
        self.minutes.blockSignals(True)  # only a click of the user counts as a pick
        self.minutes.setMaximum(buf)
        self.minutes.setValue(min(buf, picked))
        self.minutes.blockSignals(False)
        self._btn_minutes["max"] = buf
        self.minute_btns["max"].setText(tr("{m} min").format(m=buf))
        for slot in ("1", "5"):
            self.minute_btns[slot].setVisible(self._btn_minutes[slot] < buf)  # no duplicate of the max button
        self._sync_chips(self.minutes.value(), touch=False)
        key = cfg["gui"].get("hotkey") or ""
        self.hotkey_badge.set_hotkey(hk.pretty_hotkey(key) if key else "", tr("saves the clip from anywhere"))
        if self.composed and getattr(self, "_hk_shown", None) not in (None, bool(key)):
            self.compose()  # the hotkey was set or cleared: swap the badge and the hint
        self._hk_shown = bool(key)
        self.hotkey_hint.setText(tr("Hotkey: {key}  ·  saves the selected length from anywhere").format(key=hk.pretty_hotkey(key))
                                 if key else tr("No hotkey set (Advanced → Save hotkey)"))
        self._select_display(int(cfg["capture"].get("monitor", 0)))

    def _sync_chips(self, v, touch=True):
        if touch:
            self.minutes.setProperty("touched", True)
        self.big_min.setText(str(v))
        self.minute_group.setExclusive(False)  # or the last button cannot be unchecked when none fits the length
        for slot, b in self.minute_btns.items():
            b.setChecked(self._btn_minutes[slot] == v and (slot == "max" or v < self._btn_minutes["max"]))
        self.minute_group.setExclusive(True)

    def selected_minutes(self) -> float:
        return float(self.minutes.value())

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.level_timer.start(50)

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self.level_timer.stop()

    def _update_levels(self):
        for role, chip in list(self.level_chips.items()):
            try:
                chip.set_level(self.level_source(role) if self.level_source else None)
            except RuntimeError:  # the chip was replaced by a new status
                self.level_chips.pop(role, None)

    def set_saving(self, saving: bool):
        self.save_btn.setEnabled(not saving)
        self.save_btn.setText(tr("Saving…") if saving else tr("Save clip"))

    def set_status(self, state: str, ctrl: oc.ObsController):
        c = th.theme.c
        color, text, pulse = {
            "starting": (c["muted"], tr("Starting OBS…"), True),
            "stopped": (c["danger"], tr("OBS is not running"), False),
            "running": (c["warn"], tr("OBS is running, connecting…"), True),
            "connected": (c["warn"], tr("Connected, replay buffer is paused"), False),
            "recording": (c["ok"], tr("Replay buffer"), True),
        }[state]
        self.dot.set_color(color, pulse)
        self.hero_title.setText(text)
        cfg = ctrl.cfg
        buf = int(cfg["replay"]["buffer_seconds"]) // 60
        ram = oc.total_ram_mb()
        # two lines: what is kept, then what it costs in memory
        # wording chosen by the user: "Keep 20 min" / "RAM ≈ 4 GB of 50 GB" (whole GB)
        gb = ctrl.buffer_mb / 1024
        gb_s = f"{gb:.0f}" if gb >= 1 else f"{gb:.1f}"
        line2 = (tr("RAM ≈ {gb} GB of {ram} GB").format(gb=gb_s, ram=f"{ram / 1024:.0f}") if ram
                 else tr("RAM ≈ {gb} GB").format(gb=gb_s))
        self.hero_sub.setText(tr("Keep {buf} min").format(buf=buf) + "\n" + line2)
        cap = cfg["capture"]
        chips = []  # (kind, icon, text, tooltip): on = recorded (green), off = not recorded (dashed, muted)
        if ctrl.output_size:
            chips.append(("info", "screen", f"{ctrl.output_size[0]} × {ctrl.output_size[1]}", tr("Output resolution")))
        chips.append(("info", "fps", f"{int(cfg['video']['fps'])} FPS", tr("Frame rate")))
        sysa, mic, disc = bool(cap["desktop_audio"]), bool(cap["microphone"]), bool(cap.get("discord", True))
        chips.append(("on" if sysa else "off", "volume" if sysa else "mute", tr("System"),
                      tr("Desktop audio on") if sysa else tr("Desktop audio off")))
        chips.append(("on" if mic else "off", "mic" if mic else "mic_off", tr("Mic"),
                      tr("Mic on") if mic else tr("Mic off")))
        app = oc.app_name(str(cap.get("discord_app") or oc.DISCORD_WINDOW))
        tip = tr("Discord on its own track") if disc else tr("Discord is not recorded separately")
        chips.append(("on" if disc else "off", "discord", app, tip.replace("Discord", app)))
        if chips == self._chips_now:
            return
        self._chips_now = chips
        for lay in (self.chips, self.audio_chips):
            while lay.count():
                w = lay.takeAt(0).widget()
                if w:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
        audio = []
        roles = iter(("system", "mic", "discord"))
        self.level_chips = {}  # role -> chip, its fill shows the live sound level of the source
        for kind, icon, text, tip in chips:
            w = StatusChip(kind, icon, text, tip)
            (self.chips if kind == "info" else self.audio_chips).addWidget(w)
            if kind != "info":
                audio.append(w)
                self.level_chips[next(roles)] = w
        for lay in (self.chips, self.audio_chips):
            lay.addStretch(1)  # chips keep their size when a panel gets the full width (narrow window)
        # the audio source chips (System, Mic, Discord) share one width, set by the widest of them
        if audio:
            width = max(w.sizeHint().width() for w in audio)
            for w in audio:
                w.setFixedWidth(width)

    def set_obs_displays(self, names: list[str]):
        self._fill_displays(names)

    # ---------- internals ----------
    def _fill_displays(self, names):
        self.display.blockSignals(True)
        self.display.clear()
        for idx, text in display_items(None, names):
            self.display.addItem(text, idx)
        self.display.blockSignals(False)
        self._select_display(int(self.cfg["capture"].get("monitor", 0)))

    def _select_display(self, idx: int):
        self.display.blockSignals(True)
        i = self.display.findData(idx)
        self.display.setCurrentIndex(i if i >= 0 else 0)
        self.display.blockSignals(False)

    def _display_picked(self, _):
        self.displayChanged.emit(int(self.display.currentData()))




# ---------------------------------------------------------------------------
# Log
# ---------------------------------------------------------------------------


class LogPage(QWidget):
    """Live program log (what used to be "Activity" on the Home page)"""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        lay.setSpacing(16)
        t = QLabel(tr("Log"))
        copy_btn = QPushButton(tr("Copy"))
        th.theme.set_icon(copy_btn, "rename")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.log.toPlainText()))
        clear_btn = QPushButton(tr("Clear"))
        th.theme.set_icon(clear_btn, "delete")
        clear_btn.clicked.connect(lambda: self.log.clear())
        folder_btn = QPushButton(tr("Open log folder"))
        th.theme.set_icon(folder_btn, "folder")
        folder_btn.clicked.connect(lambda: os.startfile(str(oc.APP_DIR / "logs")) if hasattr(os, "startfile") else None)
        for b in (copy_btn, clear_btn, folder_btn):
            b.setCursor(Qt.PointingHandCursor)
        lay.addWidget(PageHeader(t, None, (copy_btn, clear_btn, folder_btn)))
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        lay.addWidget(self.log, 1)

    def append_log(self, line: str):
        bar = self.log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self.log.appendPlainText(line)
        if at_end:
            bar.setValue(bar.maximum())


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class SettingsPage(QWidget):
    applyRequested = Signal(dict)
    themeChanged = Signal(str)
    styleChanged = Signal(str)
    languageChanged = Signal(str)
    refreshDevices = Signal()
    obsInstalled = Signal()
    trayChanged = Signal(bool)  # close button hides to the tray (saved at once, no Apply)
    obsRemoveRequested = Signal()
    obsManualRequested = Signal()  # show the steps to install OBS by hand
    _obs_progress = Signal(float, str)          # fraction (-1 = busy), error text: from the download thread
    _model_progress = Signal(str, float, str)   # model, fraction (-1 = installing packages), error / "done"

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = copy.deepcopy(cfg)
        self._loading = False
        self._baseline: dict | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll, 1)
        body = QWidget()
        scroll.setWidget(body)
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(28, 24, 28, 20)
        self.lay.setSpacing(16)
        # the sections are split into separate sidebar items (Capture, Storage, Appearance, Hotkeys);
        # one page keeps them so Apply / Discard work across all of them
        self.page_title = QLabel(tr("Settings"))
        self.lay.addWidget(PageHeader(self.page_title))  # same header as Gallery and Log
        self._tabs: dict[str, list[QWidget]] = {}
        # capture
        self._cur_tab = "capture"
        g = self._section(tr("Capture"))
        self.display = QComboBox()
        self.display.setMinimumWidth(280)
        self._row(g, tr("Display"), tr("Which monitor is recorded"), self.display)
        self.method = QComboBox()
        self.method.addItem(tr("Windows Graphics Capture"), "wgc")
        self.method.addItem(tr("DXGI duplication"), "dxgi")
        self.method.addItem(tr("Automatic (OBS decides)"), "auto")
        self._row(g, tr("Capture method"), tr("WGC works with HDR and any GPU. DXGI is lighter, but may give a black screen"), self.method)
        self.fps = QComboBox()
        self._obs_displays: list[str] | None = None
        self._quality_auto = False  # the user has not chosen a bitrate, the default is shown
        self.fps_hint = self._row(g, tr("Frame rate"), " ", self.fps)  # filled by _fill_fps and _fps_note
        self.res = QComboBox()
        for name, w, h in RESOLUTIONS:
            self.res.addItem(tr(name) if name == "Native" else f"{name}  ({w}x{h})", (w, h))
        self._row(g, tr("Output resolution"), tr("Downscaled with bilinear filter, aspect ratio is kept"), self.res)
        self.cursor = ToggleSwitch()
        self._row(g, tr("Show mouse cursor"), "", self.cursor)

        # audio
        g = self._section(tr("Sound"), tr("Each source is recorded separately, its volume can be changed later in the editor"))
        # recording volume per source with the live level inside the slider (same widget as in the editor)
        self.meters: dict[str, LevelSlider] = {r: LevelSlider(100, 200) for r in ("system", "mic", "discord")}
        self.level_source = None  # callable(role) -> float | None, set by the main window
        self.volume_preview = None  # callable(role, percent), set by the main window: changes OBS volume live
        self._volume_pool = QThreadPool(self)  # one at a time: the last position of the slider must win
        self._volume_pool.setMaxThreadCount(1)
        self.vol_labels: dict[str, QLabel] = {}
        for role, sl in self.meters.items():
            sl.setToolTip(tr("Recording volume, 0–200 %. The bar inside shows the live level. Double-click resets"))
            lab = QLabel("100%")
            lab.setObjectName("muted")
            lab.setFixedWidth(38)
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.vol_labels[role] = lab
            sl.valueChanged.connect(lambda v, r=role: self._volume_changed(r, v))
        self.desk_on = ToggleSwitch()
        self.desk_dev = QComboBox()
        self.desk_dev.setMinimumWidth(280)
        # no hints under these three labels (user asked); the label sits on the line of its switch
        self._row(g, tr("Record system sound"), "",
                  self._meter_pair(self._pair(self.desk_on, self.desk_dev), self.meters["system"]), top=True)
        self.mic_on = ToggleSwitch()
        self.mic_dev = QComboBox()
        self.mic_dev.setMinimumWidth(280)
        self._row(g, tr("Record microphone"), "",
                  self._meter_pair(self._pair(self.mic_on, self.mic_dev), self.meters["mic"]), top=True)
        self.discord_on = ToggleSwitch()
        # which app goes to its own track: Discord by default, any running app can be picked (user asked)
        self.app_dev = QComboBox()
        self.app_dev.setMinimumWidth(280)
        self.app_dev.setToolTip(tr("The app whose sound is recorded on its own track (Discord by default)"))
        self._row(g, tr("Record an app separately"), "",
                  self._meter_pair(self._pair(self.discord_on, self.app_dev), self.meters["discord"]), top=True)
        rb = QPushButton(tr("Refresh devices"))
        th.theme.set_icon(rb, "refresh")
        rb.clicked.connect(self.refreshDevices)
        self._row(g, "", "", rb)

        # file names
        self._cur_tab = "storage"
        g = self._section(tr("File names"), tr("Tokens: {tokens}. If a name exists, _2, _3… is added").format(
            tokens=naming.TOKENS_HELP))
        self.name_clip = QLineEdit()
        self.name_clip.setMinimumWidth(320)
        self.name_clip_prev = QLabel()
        self.name_clip_prev.setObjectName("muted")
        self._row(g, tr("Saved clips"), "", self._stack(self.name_clip, self.name_clip_prev))
        self.name_edit = QLineEdit()
        self.name_edit.setMinimumWidth(320)
        self.name_edit_prev = QLabel()
        self.name_edit_prev.setObjectName("muted")
        self._row(g, tr("Edited clips"), "", self._stack(self.name_edit, self.name_edit_prev))
        self.name_clip.textChanged.connect(self._name_preview)
        self.name_edit.textChanged.connect(self._name_preview)

        # storage
        g = self._section(tr("Folders"))
        self.clips_dir = QLineEdit()
        self._row(g, tr("Recordings folder"), tr("Where saved replays go"), self._folder(self.clips_dir))
        self.edits_dir = QLineEdit()
        self._row(g, tr("Edited clips folder"), tr("Where trimmed and cropped clips go"), self._folder(self.edits_dir))
        self.precise_cut = ToggleSwitch()
        self._row(g, tr("Precise cut in the editor"),
                  tr("Off: the cut snaps to the nearest keyframe (up to 1 s)"), self.precise_cut)
        self.keep_full = ToggleSwitch()
        self._row(g, tr("Keep full buffer file"), tr("Also keep the whole buffer next to every clip"), self.keep_full)

        # buffer and quality
        self._cur_tab = "capture"
        g = self._section(tr("Replay buffer and quality"))
        self.buffer = QSpinBox()
        self.buffer.setRange(1, 60)
        self.buffer.setSuffix(tr(" min"))
        self.buffer.setFixedWidth(100)
        self.ram = QLabel()
        self.ram.setObjectName("muted")
        self._row(g, tr("Buffer length"), tr("How far back you can save"), self._pair(self.buffer, self.ram))
        self.codec = QComboBox()
        for k, t in CODECS:
            self.codec.addItem(tr(t), k)
        self._row(g, tr("Codec"), tr("Encoded on the GPU with NVENC"), self.codec)
        self.quality = QComboBox()
        for n in FIXED_MBPS:
            self.quality.addItem(tr("{mbps} Mbit/s").format(mbps=n), f"mbps{n}")
        self.quality_hint = self._row(g, tr("Quality"), " ", self.quality)  # text set by _relabel_quality

        # controls
        self._cur_tab = "hotkeys"
        g = self._section(tr("Saving clips"))
        self.hotkey = HotkeyEdit()
        clear = QPushButton(tr("Clear"))
        clear.setObjectName("ghost")
        clear.clicked.connect(self.hotkey.clear)
        # the field sits at the right edge and is as small as the other fields of this page (user asked);
        # it only grows for a long combination, so the text is never cut

        def fit_hotkey(_=None):
            self.hotkey.setFixedWidth(max(100, self.hotkey.fontMetrics().horizontalAdvance(self.hotkey.text()) + 32))
        self.hotkey.textChanged.connect(fit_hotkey)
        fit_hotkey()
        self._row(g, tr("Save hotkey"), tr("Works system-wide, even in fullscreen games"), self._pair(clear, self.hotkey))
        self.def_min = QSpinBox()
        self.def_min.setRange(1, 60)
        self.def_min.setSuffix(tr(" min"))
        self.def_min.setFixedWidth(100)
        self._row(g, tr("Default clip length"), "", self.def_min)

        # Windows integration (user asked 2026-12-19): tray and start with Windows, both apply at once
        g = self._section(tr("Windows"))
        self.autostart_sw = ToggleSwitch()
        self.autostart_sw.setChecked(autostart.is_enabled())
        self.autostart_sw.toggled.connect(self._autostart_toggled)
        self._row(g, tr("Start with Windows"), tr("Starts hidden in the tray and keeps the buffer ready"), self.autostart_sw)
        self.tray_sw = ToggleSwitch()
        self.tray_sw.setChecked(bool(oc.load_config()["gui"].get("close_to_tray", True)))
        self.tray_sw.toggled.connect(self.trayChanged)
        self._row(g, tr("Keep running in the tray"),
                  tr("The close button hides the window, recording goes on. Quit from the tray icon menu"), self.tray_sw)

        # appearance
        # (moved here from its own sidebar item, user asked: a section of Advanced with its own heading)
        g = self._section(tr("Appearance"))
        self.theme_seg = Segmented([("dark", tr("Dark")), ("light", tr("Light"))])
        self.theme_seg.changed.connect(self.themeChanged)
        self._row(g, tr("Theme"), tr("Switches instantly"), self.theme_seg)
        self.style_seg = Segmented([(k, th.STYLES[k]["label"]) for k in th.STYLE_ORDER])
        self.style_seg.changed.connect(self.styleChanged)
        self._row(g, tr("Style"), tr("Changes only colors and the look of panels and buttons, the layout stays the same"),
                  self.style_seg)
        self.lang_seg = Segmented([("en", tr("English")), ("ru", "Русский")])
        self.lang_seg.changed.connect(self.languageChanged)
        self._row(g, tr("Language"), tr("Applies after restarting the app"), self.lang_seg)

        # components a fresh copy of the program downloads (user asked): portable OBS, the speech models
        g = self._section(tr("Components"), tr("Downloaded once into the program folder"))
        self.obs_state = QLabel()
        self.obs_state.setObjectName("muted")
        self.obs_btn = QPushButton(tr("Install"))
        self.obs_btn.setMinimumWidth(130)
        self.obs_btn.clicked.connect(self._obs_clicked)
        self.obs_manual_btn = QPushButton(tr("Install it myself"))  # only while there is no OBS
        self.obs_manual_btn.clicked.connect(self.obsManualRequested)
        self._row(g, "OBS Studio", tr("Records the screen in the background. The newest portable version from the official "
                                    "GitHub, about {mb} MB").format(mb=components.OBS_BYTES // 1_000_000),
                  self._pair(self.obs_state, self.obs_manual_btn, self.obs_btn))
        self._obs_cancel = None
        self._obs_progress.connect(self._obs_update)

        g = self._section(tr("Speech recognition"),
                          tr("The model for subtitles in the editor. Runs on this PC, nothing is sent anywhere"))
        # publisher first, size in the name, only the number of languages under it (user asked); GigaAM on top
        descs = {"gigaam-v4": tr("Recommended for Russian, English is supported"),
                 "large-v3-turbo": tr("99 languages"),
                 "large-v3": tr("99 languages"),
                 "parakeet-v3": tr("25 languages")}
        order = ["gigaam-v4"] + [k for k in subtitles.MODELS if k != "gigaam-v4"]
        self.model_rows: dict[str, tuple] = {}
        self._model_jobs: dict = {}  # model -> cancel Event of a running download
        for key in order:
            m = subtitles.MODELS[key]
            state = QLabel()
            state.setObjectName("muted")
            btn = QPushButton()
            btn.setMinimumWidth(130)
            btn.clicked.connect(lambda _=False, k=key: self._model_clicked(k))
            hint = self._row(g, f"{tr(m['by'])}  ·  {m['title']}  ·  {self._gb(m['bytes'])}", descs.get(key, ""),
                             self._pair(state, btn))
            self.model_rows[key] = (state, btn, hint, descs.get(key, ""))
        self._model_progress.connect(self._model_update)
        self._refresh_components()

        self.show_tab("capture")
        self.lay.addStretch(1)

        # footer
        foot = QFrame()
        foot.setObjectName("card")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(20, 10, 20, 10)
        self.dirty_label = QLabel("")
        self.dirty_label.setObjectName("muted")
        self.btn_discard = QPushButton(tr("Discard"))
        # from the file: the theme, the style and the language are saved at once, without Apply
        self.btn_discard.clicked.connect(lambda: self.load(oc.load_config()))
        self.btn_apply = QPushButton(tr("Apply"))
        self.btn_apply.setObjectName("primary")
        self.btn_apply.setMinimumWidth(110)
        self.btn_discard.setMinimumWidth(100)
        th.theme.set_icon(self.btn_apply, "check", "accent_text", 16)
        self.btn_apply.clicked.connect(self._apply)
        self.saved_icon = QLabel()
        fl.addWidget(self.saved_icon)
        fl.addWidget(self.dirty_label, 1)
        fl.addWidget(self.btn_discard)
        fl.addWidget(self.btn_apply)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(28, 12, 28, 16)  # a gap between the scrolling page and the bar (user asked)
        wrap.addWidget(foot)
        outer.addLayout(wrap)

        self.quality.currentIndexChanged.connect(self._quality_picked)  # before _dirty
        for w in (self.display, self.method, self.fps, self.res, self.desk_dev, self.mic_dev, self.app_dev,
                  self.codec, self.quality):
            w.currentIndexChanged.connect(self._dirty)
        for w in (self.name_clip, self.name_edit):
            w.textChanged.connect(self._dirty)
        for w in (self.cursor, self.desk_on, self.mic_on, self.keep_full, self.discord_on,
                  self.precise_cut):
            w.toggled.connect(self._dirty)
        for w in (self.clips_dir, self.edits_dir):
            w.textChanged.connect(self._dirty)
        for w in (self.buffer, self.def_min):
            w.valueChanged.connect(self._dirty)
        self.hotkey.changed.connect(self._dirty)
        self.desk_on.toggled.connect(self.desk_dev.setEnabled)
        self.mic_on.toggled.connect(self.mic_dev.setEnabled)
        self.desk_on.toggled.connect(self.meters["system"].setEnabled)
        self.mic_on.toggled.connect(self.meters["mic"].setEnabled)
        self.discord_on.toggled.connect(self.meters["discord"].setEnabled)
        self.discord_on.toggled.connect(self.app_dev.setEnabled)
        # every dropdown has the same width, so their right and left edges line up; long device names are
        # shortened in the box and shown in full in the open list
        for combo in (self.display, self.method, self.fps, self.res, self.desk_dev, self.mic_dev, self.app_dev,
                      self.codec, self.quality):
            combo.setFixedWidth(COMBO_W)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.view().setMinimumWidth(COMBO_W)
            combo.view().setTextElideMode(Qt.ElideNone)
            combo.currentTextChanged.connect(lambda t, c=combo: c.setToolTip(t))
        self.display.currentIndexChanged.connect(lambda _: None if self._loading else self._fill_fps())
        for w in (self.fps, self.method):
            w.currentIndexChanged.connect(lambda _: None if self._loading else self._fps_note())
        self.load(cfg)
        th.theme.on_change(lambda: self._set_dirty(self.btn_apply.isEnabled()))
        self.meter_timer = QTimer(self)
        self.meter_timer.timeout.connect(self._update_meters)

    def showEvent(self, e):
        super().showEvent(e)
        self.meter_timer.start(50)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.meter_timer.stop()

    def _update_meters(self):
        for role, m in self.meters.items():
            m.set_level(self.level_source(role) if self.level_source else None)

    def _meter_pair(self, w: QWidget, meter: LevelSlider) -> QWidget:
        box = QWidget()
        l = QVBoxLayout(box)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(4)
        l.addWidget(w, 0, Qt.AlignRight)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        meter.setFixedWidth(COMBO_W - 44)  # + the % label = the width of a dropdown
        rl.addWidget(meter)
        role = next(r for r, m in self.meters.items() if m is meter)
        rl.addWidget(self.vol_labels[role])
        l.addWidget(row, 0, Qt.AlignRight)
        return box

    def _volume_changed(self, role: str, v: int):
        self.vol_labels[role].setText(f"{v}%")
        if self.volume_preview and not self._loading:
            run_bg(self.volume_preview, role, v, pool=self._volume_pool)
        self._dirty()

    def _stack(self, a: QWidget, b: QWidget) -> QWidget:
        box = QWidget()
        l = QVBoxLayout(box)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(4)
        l.addWidget(a)
        l.addWidget(b)
        return box

    def _name_preview(self, *_):
        from datetime import datetime
        now = datetime.now()
        clip = naming.render(self.name_clip.text(), now, 300, fallback=naming.DEFAULT_CLIP)
        edit = naming.render(self.name_edit.text(), now, 42, clip, fallback=naming.DEFAULT_EDIT)
        self.name_clip_prev.setText(tr("Example: {name}").format(name=f"{clip}.mp4"))
        self.name_edit_prev.setText(tr("Example: {name}").format(name=f"{edit}.mp4"))

    def _autostart_toggled(self, on: bool):
        try:
            autostart.set_enabled(on)
        except OSError as e:
            log.warning("Could not change start with Windows: %s", e)
            self.autostart_sw.blockSignals(True)
            self.autostart_sw.setChecked(autostart.is_enabled())
            self.autostart_sw.blockSignals(False)

    # ---------- layout helpers ----------
    def _section(self, title: str, subtitle: str = "") -> QGridLayout:
        f, lay = card()
        if title:
            t = QLabel(title)
            t.setObjectName("sectionTitle")
            lay.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("muted")
            s.setWordWrap(True)
            lay.addWidget(s)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(14)
        grid.setColumnStretch(0, 1)
        lay.addLayout(grid)
        self.lay.addWidget(f)
        self._tabs.setdefault(self._cur_tab, []).append(f)
        return grid

    TAB_TITLES = {"capture": "Capture", "storage": "Storage", "hotkeys": "Advanced"}

    def show_tab(self, key: str):
        """Shows one settings group (picked in the sidebar)"""
        key = key if key in self._tabs else "capture"
        self.tab = key
        for tab, frames in self._tabs.items():
            for f in frames:
                f.setVisible(tab == key)
        self.page_title.setText(tr(self.TAB_TITLES[key]))
        if key == "hotkeys":
            self._refresh_models()  # the model can also be changed in the editor's subtitles menu

    def _row(self, grid: QGridLayout, label: str, hint: str, widget: QWidget, top: bool = False):
        """top: the label lines up with the first line of a two-line control (switch + slider under it)"""
        r = grid.rowCount()
        h = None
        box = QVBoxLayout()
        box.setSpacing(1)
        if label:
            lab = QLabel(label)
            box.addWidget(lab)
            if top:
                lab.setFixedHeight(th.H)
                box.addStretch(1)
        if hint:
            h = QLabel(hint)
            h.setObjectName("muted")
            h.setWordWrap(True)
            h.setMaximumWidth(460)
            box.addWidget(h)
        grid.addLayout(box, r, 0)
        grid.addWidget(widget, r, 1, Qt.AlignRight)
        return h

    def _pair(self, *widgets: QWidget) -> QWidget:
        w = QWidget()
        l = QHBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(10)
        for x in widgets:
            l.addWidget(x)
        return w

    def _folder(self, edit: QLineEdit) -> QWidget:
        edit.setMinimumWidth(320)
        b = QPushButton(tr("Browse"))
        th.theme.set_icon(b, "folder")

        def pick():
            d = QFileDialog.getExistingDirectory(self, tr("Choose folder"), str(oc.resolve_path(edit.text() or ".")))
            if d:
                edit.setText(os.path.normpath(d))
        b.clicked.connect(pick)
        return self._pair(edit, b)

    # ---------- data ----------
    def load(self, cfg: dict):
        self._loading = True
        self.cfg = copy.deepcopy(cfg)
        cap, v, e, rp, gui = cfg["capture"], cfg["video"], cfg["encoder"], cfg["replay"], cfg["gui"]
        self.theme_seg.set_value(gui.get("theme", "dark"))
        self.style_seg.set_value(gui.get("style", "chrome"))
        self.lang_seg.set_value(gui.get("language", "en"))
        if self.display.count() == 0:
            self.set_displays(None)
        self._ensure_display(int(cap.get("monitor", 0)))
        self._select(self.method, str(cap.get("method", "wgc")).lower())
        self._fill_fps(int(v["fps"]))
        want = (int(v["output_width"]), int(v["output_height"]))
        i = next((k for k, (_, w, h) in enumerate(RESOLUTIONS) if (w, h) == want), len(RESOLUTIONS))
        self.res.removeItem(len(RESOLUTIONS))
        if i == len(RESOLUTIONS):  # another size from config.toml stays until a new one is picked
            self.res.addItem(f"{want[0]}x{want[1]}", want)
        self.res.setCurrentIndex(i)
        self.cursor.setChecked(bool(cap["capture_cursor"]))
        self.desk_on.setChecked(bool(cap["desktop_audio"]))
        self.mic_on.setChecked(bool(cap["microphone"]))
        self.desk_dev.setEnabled(self.desk_on.isChecked())
        self.mic_dev.setEnabled(self.mic_on.isChecked())
        self.meters["system"].setEnabled(self.desk_on.isChecked())
        self.meters["mic"].setEnabled(self.mic_on.isChecked())
        self._ensure_device(self.desk_dev, str(cap.get("desktop_device", "default")))
        self._ensure_device(self.mic_dev, str(cap.get("mic_device", "default")))
        self.clips_dir.setText(str(oc.resolve_path(rp["clips_dir"])))
        self.edits_dir.setText(str(oc.resolve_path(gui["edits_dir"])))
        self.keep_full.setChecked(bool(rp["keep_full_replay"]))
        self.buffer.setValue(max(1, int(rp["buffer_seconds"]) // 60))
        self._select(self.codec, str(e["codec"]))
        # an old setting (CQP, or a bitrate no longer in the list, e.g. 50) stays as an extra item until another
        # one is picked, so applying unrelated settings does not restart the buffer
        fixed = {f"mbps{n}" for n in FIXED_MBPS}
        for i in reversed(range(self.quality.count())):
            if self.quality.itemData(i) not in fixed:
                self.quality.removeItem(i)
        self._quality_auto = int(e.get("bitrate_kbps", 0)) <= 0
        if str(e.get("rate_control", "")).upper() == "CQP":
            self.quality.insertItem(0, tr("CQ {q} (old setting)").format(q=int(e.get("cqp", 23))), "cq")
            lvl, self._quality_auto = "cq", False
        else:
            kb = max(1, self._default_kbps() if self._quality_auto else int(e["bitrate_kbps"])) // 1000
            lvl = f"mbps{kb}"
            if kb not in FIXED_MBPS:
                pos = sum(1 for n in FIXED_MBPS if n < kb)
                self.quality.insertItem(pos, tr("{mbps} Mbit/s").format(mbps=kb), lvl)
        self._select(self.quality, lvl)
        self.hotkey.set_combo(gui.get("hotkey", ""))
        self.def_min.setValue(int(gui.get("default_minutes", 5)))
        self.precise_cut.setChecked(bool(gui.get("precise_cut", True)))
        self.discord_on.setChecked(bool(cap.get("discord", True)))
        self.meters["discord"].setEnabled(self.discord_on.isChecked())
        self.app_dev.setEnabled(self.discord_on.isChecked())
        self._ensure_app(str(cap.get("discord_app") or oc.DISCORD_WINDOW))
        for role, sl in self.meters.items():
            sl.setValue(int(cap.get(f"{role}_volume", 100)))
            self.vol_labels[role].setText(f"{sl.value()}%")
            if self.volume_preview:  # discard puts OBS back to the saved volume
                run_bg(self.volume_preview, role, sl.value(), pool=self._volume_pool)
        nm = cfg.get("naming", {})
        self.name_clip.setText(nm.get("clip", naming.DEFAULT_CLIP))
        self.name_edit.setText(nm.get("edited", naming.DEFAULT_EDIT))
        self._name_preview()
        self._loading = False
        self._update_ram()  # also fills the quality hint for the loaded codec and fps
        self._baseline = self._collect()
        self._update_ram()
        self._set_dirty(False)

    def _select(self, combo: QComboBox, data):
        i = combo.findData(data)
        if i >= 0:
            combo.setCurrentIndex(i)

    def _ensure_display(self, idx: int):
        """A display that is switched off now stays selected: Apply must not quietly change it to the main one"""
        if self.display.findData(idx) < 0:
            self.display.addItem(tr("{n}.  not connected").format(n=idx), idx)
        self._select(self.display, idx)

    def _ensure_device(self, combo: QComboBox, dev_id: str):
        if combo.findData(dev_id) < 0:
            combo.addItem(tr("Default") if dev_id == "default" else dev_id, dev_id)
        self._select(combo, dev_id)

    def set_devices(self, outputs: list[tuple[str, str]], inputs: list[tuple[str, str]]):
        was = self._loading
        self._loading = True
        for combo, items, key in ((self.desk_dev, outputs, "desktop_device"), (self.mic_dev, inputs, "mic_device")):
            cur = combo.currentData() or self.cfg["capture"].get(key, "default")
            combo.clear()
            seen = set()
            if not any(v == "default" for _, v in items):
                combo.addItem(tr("Default"), "default")
                seen.add("default")
            for name, val in items:
                if val not in seen:
                    combo.addItem(name, val)
                    seen.add(val)
            self._ensure_device(combo, cur)
            combo.view().setMinimumWidth(max(COMBO_W, combo.view().sizeHintForColumn(0) + 32))
        self._loading = was

    def _ensure_app(self, window: str):
        """Discord is always the first item; a saved app that is not running now is still listed by its exe"""
        if self.app_dev.findData(oc.DISCORD_WINDOW) < 0:
            self.app_dev.insertItem(0, tr("Discord (default)"), oc.DISCORD_WINDOW)
        if self.app_dev.findData(window) < 0:
            self.app_dev.addItem(oc.app_exe(window) or window, window)
        self._select(self.app_dev, window)

    def set_apps(self, items: list[tuple[str, str]]):
        """Running apps from OBS. Discord.exe entries are folded into the default Discord item"""
        was = self._loading
        self._loading = True
        cur = self.app_dev.currentData() or self.cfg["capture"].get("discord_app") or oc.DISCORD_WINDOW
        if oc.app_exe(cur).lower() == "discord.exe":
            cur = oc.DISCORD_WINDOW
        self.app_dev.clear()
        self.app_dev.addItem(tr("Discord (default)"), oc.DISCORD_WINDOW)
        seen = {"discord.exe"}
        for name, val in sorted(items, key=lambda t: oc.app_exe(t[1]).lower()):
            exe = oc.app_exe(val)
            if exe.lower() == "discord.exe" or (exe.lower() in seen and val != cur):
                continue
            seen.add(exe.lower())
            self.app_dev.addItem(name, val)
        self._ensure_app(cur)
        self.app_dev.view().setMinimumWidth(max(COMBO_W, self.app_dev.view().sizeHintForColumn(0) + 32))
        self._loading = was

    # ---------- components: OBS and the speech models ----------
    @staticmethod
    def _gb(n: int) -> str:
        return tr("{gb} GB").format(gb=f"{n / 1e9:.1f}") if n >= 1e9 else tr("{mb} MB").format(mb=round(n / 1e6))

    def focus_widget(self, w: QWidget):
        """Scrolls the page so the widget is visible (Install OBS from the startup message)"""
        from PySide6.QtWidgets import QScrollArea
        for sa in self.findChildren(QScrollArea):
            sa.ensureWidgetVisible(w, 40, 120)
        w.setFocus()

    def _refresh_components(self):
        if self._obs_cancel is None:
            d = components.obs_dir()
            if d:
                v = components.obs_version(d)
                self.obs_state.setText(tr("Installed, {v}").format(v=v) if v else tr("Installed"))
            else:
                self.obs_state.setText(tr("Not installed"))
            # once installed the button removes OBS completely, so it can be downloaded again (user asked)
            self.obs_btn.setText(tr("Install") if d is None else tr("Remove"))
            self.obs_btn.setToolTip("" if d is None else
                                    tr("Closes OBS and deletes the downloaded OBS folder. You can install it again"))
            self.obs_btn.setEnabled(True)
            self.obs_btn.setVisible(True)
            self.obs_manual_btn.setVisible(d is None)
        self._refresh_models()

    def _refresh_models(self):
        cur = oc.load_config().get("gui", {}).get("subs_model", subtitles.DEFAULT_MODEL)  # saved at once, not via Apply
        cur = cur if cur in subtitles.MODELS else subtitles.DEFAULT_MODEL
        for key, (state, btn, hint, desc) in self.model_rows.items():
            m = subtitles.MODELS[key]
            if hint is not None:
                extra = "" if subtitles.installed(key) else ", " + tr("+ components {extra}").format(
                    extra=self._gb(subtitles.ENGINE_BYTES[m["engine"]]))
                hint.setText(desc + extra)
            if key in self._model_jobs:
                continue  # its progress is shown by _model_update
            ready = subtitles.model_ready(key) and subtitles.installed(key)
            btn.setEnabled(True)
            if key == cur and ready:
                state.setText(tr("Selected"))
                btn.setText(tr("Selected"))
                btn.setEnabled(False)
            elif ready:
                state.setText(tr("Installed"))
                btn.setText(tr("Select"))
            else:
                state.setText(tr("Selected, not downloaded") if key == cur else tr("Not downloaded"))
                btn.setText(tr("Download"))

    def _obs_clicked(self):
        if self._obs_cancel is not None:
            self._obs_cancel.set()
            return
        if components.obs_dir() is not None:
            self.obsRemoveRequested.emit()  # the main window asks, closes OBS and deletes it
            return
        import threading
        self._obs_cancel = ev = threading.Event()
        self.obs_btn.setText(tr("Cancel"))
        self.obs_manual_btn.hide()
        self._obs_update(0.0, "")
        emit = self._obs_progress.emit

        def job():
            components.install_obs(lambda f: emit(f, ""), ev)

        def failed(msg):
            emit(-2.0, "" if ev.is_set() else tr_error(msg))
        run_bg(job, on_done=lambda _=None: emit(2.0, ""), on_error=failed)

    def _obs_update(self, frac: float, err: str):
        if frac >= 0 and frac <= 1:
            self.obs_state.setText(tr("Downloading {p}%").format(p=int(frac * 100)) if frac < 0.92
                                   else tr("Unpacking…"))
            return
        self._obs_cancel = None
        self._refresh_components()
        if err:
            self.obs_state.setText(tr("Could not install"))
            self.obs_state.setToolTip(err)
        if frac == 2.0:
            self.obsInstalled.emit()

    def _model_clicked(self, key: str):
        if key in self._model_jobs:
            self._model_jobs[key].set()
            return
        if subtitles.model_ready(key) and subtitles.installed(key):
            self._select_model(key)
            return
        import threading
        ev = threading.Event()
        self._model_jobs[key] = ev
        state, btn = self.model_rows[key][:2]
        btn.setText(tr("Cancel"))
        btn.setEnabled(True)
        emit = self._model_progress.emit

        def job():
            if not subtitles.installed(key):
                emit(key, -1.0, "")
                subtitles.install(cancel=ev, key=key)
            emit(key, 0.0, "")
            subtitles.download(key, progress=lambda f, _st: emit(key, f, ""), cancel=ev)

        def failed(msg):
            emit(key, -2.0, "" if ev.is_set() else tr_error(msg))
        run_bg(job, on_done=lambda _=None: emit(key, 2.0, "done"), on_error=failed)
        self._model_update(key, -1.0 if not subtitles.installed(key) else 0.0, "")

    def _model_update(self, key: str, frac: float, err: str):
        state = self.model_rows[key][0]
        if -1.0 <= frac <= 1.0:
            state.setText(tr("Installing components…") if frac < 0 else tr("Downloading {p}%").format(p=int(frac * 100)))
            return
        self._model_jobs.pop(key, None)
        if err == "done":
            self._select_model(key)  # a downloaded model is the one the user wants
            return
        self._refresh_components()
        if err:
            state.setText(tr("Could not download"))
            state.setToolTip(err)

    def _select_model(self, key: str):
        oc.save_user_settings({"gui": {"subs_model": key}})  # applies at once, no Apply needed
        self._refresh_components()

    def set_codecs(self, support: dict[str, bool] | None):
        """Greys out codecs the GPU cannot encode (user asked: AV1 on cards without AV1 NVENC)"""
        model = self.codec.model()
        for i in range(self.codec.count()):
            ok = True if support is None else support.get(self.codec.itemData(i), True)
            it = model.item(i)
            if it is not None:
                it.setEnabled(ok)
                it.setToolTip("" if ok else tr("Your graphics card cannot encode this format"))

    def _fill_fps(self, current: int | None = None):
        """Frame rates of the chosen display. current = the value to select (default: keep the selected one)"""
        was = self._loading
        self._loading = True
        cur = int(current or self.fps.currentData() or 60)
        hz = oc.display_hz(int(self.display.currentData() or 0), self._obs_displays)
        self.fps.clear()
        for f in reversed(oc.fps_choices(hz, cur)):
            self.fps.addItem(tr("{n} fps (as the display)" if f == hz else "{n} fps").format(n=f), f)
        self._select(self.fps, cur)
        self._loading = was
        self._fps_note()

    def _fps_note(self):
        high = int(self.fps.currentData() or 60) > 60
        if high and oc.wgc_capped() and self.method.currentData() != "dxgi":
            text = tr("On this version of Windows only DXGI duplication gives more than 60 fps")
        elif high:
            text = tr("Above 60 fps loads the graphics card more and needs a higher bitrate")
        else:
            text = tr("The list follows the refresh rate of the display")
        self.fps_hint.setText(text)

    def set_displays(self, names: list[str] | None, place: int | None = None):
        """place = number of the saved display in this list, when the displays have changed places it is another one"""
        was = self._loading
        self._loading = True
        self._obs_displays = names
        cur, saved = self.display.currentData(), int(self.cfg["capture"].get("monitor", 0))
        if place is not None and place != saved:
            self.cfg["capture"]["monitor"] = self._baseline["capture"]["monitor"] = place
            cur = place if cur == saved else cur
        self.display.clear()
        for idx, text in display_items(None, names):
            self.display.addItem(text, idx)
        self._ensure_display(cur if cur is not None else int(self.cfg["capture"].get("monitor", 0)))
        self._fill_fps()
        self._loading = was

    def _relabel_quality(self):
        """Hint under Quality: recommended ranges for the chosen codec and fps"""
        codec, fps = self.codec.currentData() or "h264", int(self.fps.currentData() or 60)
        k = (fps / 60) ** 0.6  # twice the frames need about 1.5 times the bitrate
        r = ["{}-{}".format(*(int(5 * round(v * k / 5)) if v * k >= 20 else int(round(v * k)) for v in p))
             for p in RECOMMEND.get(codec, RECOMMEND["h264"])]
        self.quality_hint.setText(tr("{codec}, {fps} fps: Full HD {a}, 1440p {b}, 4K {c} Mbit/s").format(
            codec={"h264": "H.264", "hevc": "HEVC", "av1": "AV1"}.get(codec, codec), fps=fps, a=r[0], b=r[1], c=r[2]))

    def _collect_encoder(self) -> dict:
        enc = {"codec": self.codec.currentData()}
        lvl = str(self.quality.currentData() or "mbps20")
        if lvl == "cq" or self._quality_auto:
            return enc  # nothing chosen, or an old CQ setting untouched: no buffer restart for nothing
        enc.update(quality=lvl, rate_control="VBR", bitrate_kbps=int(lvl[4:]) * 1000)
        return enc

    def _default_kbps(self) -> int:
        """Bitrate for the resolution and the display selected now, while the user has not chosen any"""
        w, h = self.res.currentData() or (1920, 1080)
        screen = oc.display_size(int(self.display.currentData() or 0), self._obs_displays)
        return oc.record_kbps({"encoder": {"bitrate_kbps": 0}, "capture": {"monitor": 0},
                               "video": {"output_width": w, "output_height": h}}, screen)

    def _quality_picked(self, *_):
        if not self._loading:
            self._quality_auto = False

    def _update_ram(self):
        if self._quality_auto:  # the default follows the resolution
            was, self._loading = self._loading, True
            self._select(self.quality, f"mbps{self._default_kbps() // 1000}")
            self._loading = was
        self._relabel_quality()
        tmp = copy.deepcopy(self.cfg)
        tmp["replay"]["buffer_seconds"] = self.buffer.value() * 60
        tmp["encoder"].update(self._collect_encoder())
        if self._quality_auto:
            tmp["encoder"]["bitrate_kbps"] = self._default_kbps()
        self.ram.setText(tr("RAM up to ≈ {gb:.1f} GB").format(gb=oc.estimate_buffer_mb(tmp) / 1024))

    def _dirty(self, *_):
        self._update_ram()
        if not self._loading:
            # Apply is only offered when something really differs from the saved settings:
            # toggling a switch on and back off leaves nothing to apply
            self._set_dirty(self._baseline is None or self._collect() != self._baseline)

    def _set_dirty(self, d: bool):
        self.btn_apply.setEnabled(d)
        self.btn_discard.setEnabled(d)
        self.dirty_label.setText(tr("You have unsaved changes") if d else tr("All changes saved"))
        self.saved_icon.setPixmap(th.theme.icon("check" if not d else "rename", "ok" if not d else "warn", 16).pixmap(16, 16))

    @staticmethod
    def _folder_text(edit: QLineEdit, saved: str, default: str) -> str:
        """The same folder keeps its saved form (%VIDEOS% follows the Videos folder when it is moved)"""
        text = edit.text().strip()
        if not text:
            return default
        return str(saved) if text == str(oc.resolve_path(saved)) else text

    def _hotkey_text(self) -> str:
        return self.hotkey.combo

    def _collect(self) -> dict:
        """Current values of all controls, in the shape applyRequested sends"""
        w, h = self.res.currentData() or (0, 0)
        hot = self._hotkey_text()
        return {
            "capture": {
                "monitor": int(self.display.currentData() or 0),
                "method": self.method.currentData() or "wgc",
                "capture_cursor": self.cursor.isChecked(),
                "desktop_audio": self.desk_on.isChecked(),
                "microphone": self.mic_on.isChecked(),
                "desktop_device": self.desk_dev.currentData() or "default",
                "mic_device": self.mic_dev.currentData() or "default",
                "discord": self.discord_on.isChecked(),
                "discord_app": self.app_dev.currentData() or oc.DISCORD_WINDOW,
                **{f"{r}_volume": sl.value() for r, sl in self.meters.items()},
            },
            "naming": {"clip": self.name_clip.text().strip() or naming.DEFAULT_CLIP,
                       "edited": self.name_edit.text().strip() or naming.DEFAULT_EDIT},
            "video": {"fps": int(self.fps.currentData()), "output_width": w, "output_height": h},
            "encoder": self._collect_encoder(),
            "replay": {"clips_dir": self._folder_text(self.clips_dir, self.cfg["replay"]["clips_dir"], oc.DEFAULT_CLIPS_DIR),
                       "buffer_seconds": self.buffer.value() * 60,
                       "keep_full_replay": self.keep_full.isChecked()},
            "gui": {"edits_dir": self._folder_text(self.edits_dir, self.cfg["gui"]["edits_dir"], oc.DEFAULT_EDITS_DIR),
                    "hotkey": hot,
                    "default_minutes": self.def_min.value(), "precise_cut": self.precise_cut.isChecked()},
        }

    def _apply(self):
        hot = self._hotkey_text()
        if hot:
            try:
                hk.parse_hotkey(hot)
            except ValueError as e:
                self.dirty_label.setText(tr("Hotkey not supported: {e}").format(e=tr_error(e)))
                return
        updates = self._collect()
        self.applyRequested.emit(updates)  # on success the main window reloads the page (clears "unsaved")
