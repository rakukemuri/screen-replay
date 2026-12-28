"""Built-in player with trimming (in/out marks) and frame cropping"""
from __future__ import annotations

import logging
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QPoint, QPointF, QRect, QRegularExpression, QRectF, QSize, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QFontMetricsF, QIcon, QPixmap, QPainter, QPainterPath,
                           QKeySequence, QPen, QRegularExpressionValidator, QShortcut)
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFrame, QGraphicsItem, QGraphicsObject,
                               QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSlider, QStyle, QStyleOptionSlider,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QGridLayout, QWidget)

import media
import naming
import obs_controller as oc
import subtitles

from i18n import tr, tr_count, tr_error

from . import theme as th
from .library import Entry, LibraryStore, delete_entries, open_in_explorer, size_text, when_text
from .widgets import LevelSlider, TrimTimeline, run_bg

log = logging.getLogger("screen_replay.player")

# crop presets: aspect None = crop off, 0.0 = free, a number = fixed width/height ratio while dragging
ASPECTS = [("off", "No crop", None), ("free", "Free", 0.0), ("16:9", "16:9", 16 / 9), ("21:9", "21:9", 21 / 9),
           ("1:1", "1:1 (square)", 1.0), ("9:16", "9:16 (vertical)", 9 / 16), ("4:3", "4:3", 4 / 3),
           ("4:5", "4:5", 4 / 5)]


class CropItem(QGraphicsObject):
    """Crop frame drawn on top of the video in video pixel coordinates"""
    HANDLE_PX = 14
    on_change = None  # called when the frame moves (the subtitle preview follows it)

    def __init__(self, bounds: QRectF):
        super().__init__()
        self.bounds = QRectF(bounds)
        self.rect = QRectF(bounds)
        self.aspect = 0.0
        self._mode = None
        self._anchor = QPointF()
        self._start = QPointF()
        self._start_rect = QRectF()
        self.setAcceptHoverEvents(True)
        self.setZValue(10)

    def boundingRect(self):
        return self.bounds

    def set_bounds(self, b: QRectF):
        self.prepareGeometryChange()
        self.bounds = QRectF(b)
        self.set_aspect(self.aspect)

    def set_aspect(self, aspect: float):
        self.aspect = aspect or 0.0
        b = self.bounds
        if self.aspect:
            w = b.width()
            h = w / self.aspect
            if h > b.height():
                h = b.height()
                w = h * self.aspect
        else:
            w, h = b.width(), b.height()
        # the whole picture, or its largest part with the preset's aspect (user asked), centered
        self.rect = QRectF(b.center().x() - w / 2, b.center().y() - h / 2, w, h)
        self.update()
        if self.on_change:
            self.on_change()

    def _scale(self) -> float:
        views = self.scene().views() if self.scene() else []
        return views[0].transform().m11() if views else 1.0

    def _corner(self, pos: QPointF) -> str | None:
        tol = self.HANDLE_PX / max(0.01, self._scale())
        r = self.rect
        for name, pt in (("tl", r.topLeft()), ("tr", r.topRight()), ("bl", r.bottomLeft()), ("br", r.bottomRight())):
            if abs(pos.x() - pt.x()) <= tol and abs(pos.y() - pt.y()) <= tol:
                return name
        return None

    def paint(self, p: QPainter, *_):
        p.setRenderHint(QPainter.Antialiasing)
        b, r0, shade = self.bounds, self.rect, QColor(0, 0, 0, 150)
        p.fillRect(QRectF(b.left(), b.top(), b.width(), r0.top() - b.top()), shade)
        p.fillRect(QRectF(b.left(), r0.bottom(), b.width(), b.bottom() - r0.bottom()), shade)
        p.fillRect(QRectF(b.left(), r0.top(), r0.left() - b.left(), r0.height()), shade)
        p.fillRect(QRectF(r0.right(), r0.top(), b.right() - r0.right(), r0.height()), shade)
        s = max(0.01, self._scale())
        thin = QPen(QColor(255, 255, 255, 70), 1 / s)
        p.setPen(thin)
        r = self.rect
        for i in (1, 2):
            p.drawLine(QPointF(r.left() + r.width() * i / 3, r.top()), QPointF(r.left() + r.width() * i / 3, r.bottom()))
            p.drawLine(QPointF(r.left(), r.top() + r.height() * i / 3), QPointF(r.right(), r.top() + r.height() * i / 3))
        p.setPen(QPen(QColor("#ffffff"), 2 / s))
        p.drawRect(r)
        L = 18 / s
        p.setPen(QPen(QColor("#ffffff"), 4 / s))
        for pt, dx, dy in ((r.topLeft(), 1, 1), (r.topRight(), -1, 1), (r.bottomLeft(), 1, -1), (r.bottomRight(), -1, -1)):
            p.drawLine(pt, QPointF(pt.x() + dx * L, pt.y()))
            p.drawLine(pt, QPointF(pt.x(), pt.y() + dy * L))

    def hoverMoveEvent(self, e):
        c = self._corner(e.pos())
        if c in ("tl", "br"):
            self.setCursor(Qt.SizeFDiagCursor)
        elif c in ("tr", "bl"):
            self.setCursor(Qt.SizeBDiagCursor)
        elif self.rect.contains(e.pos()):
            self.setCursor(Qt.SizeAllCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, e):
        c = self._corner(e.pos())
        if c:
            self._mode = c
            r = self.rect
            self._anchor = {"tl": r.bottomRight(), "tr": r.bottomLeft(), "bl": r.topRight(), "br": r.topLeft()}[c]
        elif self.rect.contains(e.pos()):
            self._mode = "move"
            self._start = e.pos()
            self._start_rect = QRectF(self.rect)
        else:
            self._mode = None
            e.ignore()

    def mouseMoveEvent(self, e):
        b = self.bounds
        pos = QPointF(min(max(e.pos().x(), b.left()), b.right()), min(max(e.pos().y(), b.top()), b.bottom()))
        if self._mode == "move":
            d = pos - self._start
            r = QRectF(self._start_rect).translated(d)
            r.moveLeft(min(max(r.left(), b.left()), b.right() - r.width()))
            r.moveTop(min(max(r.top(), b.top()), b.bottom() - r.height()))
            self.rect = r
        elif self._mode:
            a = self._anchor
            w, h = abs(pos.x() - a.x()), abs(pos.y() - a.y())
            if self.aspect:
                if w / max(h, 1) > self.aspect:
                    w = h * self.aspect
                else:
                    h = w / self.aspect
            w, h = max(w, 32), max(h, 32)
            sx = 1 if pos.x() >= a.x() else -1
            sy = 1 if pos.y() >= a.y() else -1
            r = QRectF(a, QPointF(a.x() + sx * w, a.y() + sy * h)).normalized()
            self.rect = r.intersected(b)
        self.update()
        if self.on_change:
            self.on_change()

    def mouseReleaseEvent(self, _):
        self._mode = None

    def crop(self) -> media.Crop:
        r = self.rect.intersected(self.bounds)
        return media.Crop(int(r.left()), int(r.top()), int(r.width()), int(r.height()))


def wrap_text(text: str, fm: QFontMetricsF, width: float) -> list[str]:
    return subtitles.wrap_words(text, width, fm.horizontalAdvance)


EXO_CELL, EXO_ASC = 1.469, 1.158  # Exo 2 Bold: (winAscent + winDescent) / em and winAscent / em


def subs_font(size: float) -> QFont:
    """Exo 2 Bold as libass draws an ASS font size: libass counts the size as the line height
    (winAscent + winDescent = 1.469 em), Qt's pixel size is the em"""
    font = QFont("Exo 2")
    font.setPixelSize(max(4, round(size / EXO_CELL)))
    font.setWeight(QFont.Bold)
    return font


def subs_measure(text: str, size: float) -> float:
    """Text width in output pixels for subtitles.write_ass, the same metrics as the preview"""
    return QFontMetricsF(subs_font(size)).horizontalAdvance(text)


class SubtitleItem(QGraphicsObject):
    """Preview of one group's burned-in subtitles (the voices, or the system sound) over the video, in video
    pixels and with the same metrics as the export (subtitles.style_metrics), inside the crop frame when
    cropping is on. Earlier lines sit at the bottom, a second speaker talking at the same time goes above,
    and the whole block is centered in the area both ways (user asked 2026-12-15).

    The area is placed like a text box in design tools (user asked): drag inside (the body) to move it, its
    horizontal center snaps to the picture center; drag a side to change the line width, drag a corner to
    scale the text proportionally. Resizing keeps the center in place, every side moves evenly (user asked),
    unless the box hits the picture edge. Its height is always two lines of text. Double-click resets it.
    The frame shows on hover; with no line at the playhead a sample line shows"""
    SNAP_PX = 12
    HANDLE_PX = 10

    def __init__(self, group: str, area_fn):
        super().__init__()
        self.group = group
        self.area_fn = area_fn
        self.bounds = QRectF(0, 0, 1920, 1080)
        self.cues: list[subtitles.Cue] = []
        self.t = 0.0
        self._shown: list = []
        self.layout = subtitles.norm_layout(None, group)
        self.on_layout = None  # called with (group, layout) after the user moved or resized the area
        self._hover = False
        self._mode = None
        self._start = QPointF()
        self._start_rect = QRectF()
        self._snapped = False
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(20 if group == "voice" else 19)  # over the crop frame; shape() is only the area
        self.setToolTip(tr("Subtitles: drag the area to move it (it snaps to the center), drag a corner to "
                           "resize the text, drag a side to change the line width, double-click to reset"))

    def boundingRect(self):
        m = max(self.bounds.width(), self.bounds.height()) * 0.05  # room for the frame and handles
        return self.bounds.adjusted(-m, -m, m, m)

    def set_bounds(self, b: QRectF):
        self.prepareGeometryChange()
        self.bounds = QRectF(b)

    def set_layout(self, layout: dict | None):
        self.prepareGeometryChange()
        self.layout = subtitles.norm_layout(layout, self.group)
        self.update()

    def set_cues(self, cues: list):
        self.cues = [c for c in cues if subtitles.GROUPS.get(c.who) == self.group]
        self.set_time(self.t, force=True)

    def set_time(self, t: float, force: bool = False):
        self.t = t
        shown = [c for c in self.cues if c.start <= t < c.end and c.text.strip()]
        if force or shown != self._shown:
            self._shown = shown
            self.update()

    # ---------- geometry ----------
    def _area(self) -> QRectF:
        return QRectF(self.area_fn())

    def _rect(self) -> QRectF:
        a, l = self._area(), self.layout
        return QRectF(a.left() + l["x"] * a.width(), a.top() + l["y"] * a.height(),
                      l["w"] * a.width(), l["h"] * a.height())

    def _tol(self) -> float:
        views = self.scene().views() if self.scene() else []
        k = views[0].transform().m11() if views else 1.0
        return self.HANDLE_PX / max(0.01, k)

    def shape(self):
        path = QPainterPath()
        t = self._tol()
        path.addRect(self._rect().adjusted(-t, -t, t, t))
        return path

    def _handle(self, pos: QPointF) -> str | None:
        """Corners scale, left/right sides change the width, the rest moves. A thin box keeps a movable
        middle: the grab zones never take more than a third of the box each way"""
        r, t = self._rect(), self._tol()
        if not r.adjusted(-t, -t, t, t).contains(pos):
            return None
        tx, ty = min(t, r.width() / 3), min(t, r.height() / 3)
        left = pos.x() <= r.left() + tx
        right = pos.x() >= r.right() - tx
        top = pos.y() <= r.top() + ty
        bottom = pos.y() >= r.bottom() - ty
        if (left or right) and (top or bottom):
            return ("t" if top else "b") + ("l" if left else "r")
        if left:
            return "l"
        if right:
            return "r"
        return "move"

    # ---------- painting ----------
    def paint(self, p: QPainter, *_):
        area = self._area()
        if area.isEmpty():
            return
        rect = self._rect()
        m = subtitles.style_metrics(area.width(), area.height(), self.layout, self.group)
        # libass treats the ASS font size as the line height (OS/2 winAscent + winDescent), which for Exo 2 is
        # 1.469 em; Qt's pixel size is the em, so the preview converts to look exactly like the export
        font = subs_font(m["size"])
        fm = QFontMetricsF(font)
        items = [(c.who, c.text) for c in self._shown]
        if not items and (self._hover or self._mode):
            items = [("sample", tr("Speech subtitles") if self.group == "voice" else tr("System sound subtitles"))]
        p.setRenderHint(QPainter.Antialiasing)
        line_h, asc = m["size"], m["size"] * EXO_ASC / EXO_CELL
        blocks = [(who, wrap_text(text, fm, rect.width())) for who, text in items]
        # the same placement as the export (subtitles.write_ass): the block centered in the area
        for who, line, top in subtitles.stack_lines(blocks, rect.center().y(), line_h):
            p.setOpacity(0.55 if who == "sample" else 1.0)
            x = rect.center().x() - fm.horizontalAdvance(line) / 2
            path = QPainterPath()
            path.addText(QPointF(x, top + asc), font, line)
            path.setFillRule(Qt.WindingFill)  # Exo 2 glyphs have overlapping contours
            p.strokePath(path, QPen(QColor(0, 0, 0), m["outline"] * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, QColor(subtitles.COLORS.get(who, "#ffffff")))
        p.setOpacity(1.0)
        if self._mode == "move" and self._snapped:  # the center guide while the area sticks to it
            k = self._tol() / self.HANDLE_PX
            cx = area.center().x()
            p.setPen(QPen(QColor(0, 0, 0, 140), 3 * k))
            p.drawLine(QPointF(cx, area.top()), QPointF(cx, area.bottom()))
            p.setPen(QPen(QColor("#ff3df0"), 1.4 * k))
            p.drawLine(QPointF(cx, area.top()), QPointF(cx, area.bottom()))
        if self._hover or self._mode:
            k = self._tol() / self.HANDLE_PX  # scene units per screen pixel
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(0, 0, 0, 160), 3 * k))
            p.drawRect(rect)
            p.setPen(QPen(QColor("#ffffff"), 1.4 * k, Qt.DashLine))
            p.drawRect(rect)
            s = 8 * k
            p.setPen(QPen(QColor(0, 0, 0, 200), 1.2 * k))
            p.setBrush(QColor("#ffffff"))
            c = rect.center()
            for pt in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
                p.drawRect(QRectF(pt.x() - s / 2, pt.y() - s / 2, s, s))
            # side handles are tall pills: they only change the line width
            sh = min(rect.height() * 0.6, 18 * k)
            for x in (rect.left(), rect.right()):
                p.drawRoundedRect(QRectF(x - s / 3, c.y() - sh / 2, s * 2 / 3, sh), s / 3, s / 3)

    # ---------- interaction ----------
    _CURSORS = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor,
                "bl": Qt.SizeBDiagCursor, "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                "move": Qt.SizeAllCursor}

    def hoverEnterEvent(self, e):
        self._hover = True
        self.update()

    def hoverMoveEvent(self, e):
        self.setCursor(self._CURSORS.get(self._handle(e.pos()), Qt.ArrowCursor))

    def hoverLeaveEvent(self, e):
        self._hover = False
        self.unsetCursor()
        self.update()

    def mousePressEvent(self, e):
        self._mode = self._handle(e.pos())
        if not self._mode:
            e.ignore()
            return
        self._start = e.pos()
        self._start_rect = self._rect()

    def mouseMoveEvent(self, e):
        if not self._mode:
            return
        a = self._area()
        if a.isEmpty():
            return
        d = e.pos() - self._start
        r = QRectF(self._start_rect)
        min_w, min_h = subtitles.MIN_W * a.width(), subtitles.MIN_H * a.height()
        c0 = self._start_rect.center()
        if self._mode == "move":
            r.translate(d)
            # sticks to the horizontal center of the picture
            self._snapped = abs(r.center().x() - a.center().x()) <= self.SNAP_PX * self._tol() / self.HANDLE_PX
            if self._snapped:
                r.moveCenter(QPointF(a.center().x(), r.center().y()))
        else:
            if self._mode in ("l", "r"):  # sides: only the line width, the text size stays
                sx = 1 if self._mode == "r" else -1
                w, h = min(a.width(), max(min_w, r.width() + 2 * sx * d.x())), r.height()
            else:  # corners: proportional scale, the text size follows the height
                sx = 1 if "r" in self._mode else -1
                sy = 1 if "b" in self._mode else -1
                hw, hh = r.width() / 2, r.height() / 2
                # how far the mouse went along the half diagonal from the center to the grabbed corner
                f = 1 + (sx * d.x() * hw + sy * d.y() * hh) / max(1e-6, hw * hw + hh * hh)
                f = max(f, min_w / r.width(), min_h / r.height())
                f = min(f, a.width() / r.width(), a.height() / r.height())
                w, h = r.width() * f, r.height() * f
            r = QRectF(0, 0, w, h)
            r.moveCenter(c0)  # every side moves evenly around the center
        # keep the whole area on the picture (near an edge the box slides away from it)
        r.moveLeft(min(max(r.left(), a.left()), a.right() - r.width()))
        r.moveTop(min(max(r.top(), a.top()), a.bottom() - r.height()))
        self.set_layout({"x": (r.left() - a.left()) / a.width(), "y": (r.top() - a.top()) / a.height(),
                         "w": r.width() / a.width(), "h": r.height() / a.height()})

    def mouseReleaseEvent(self, e):
        if self._mode and self.on_layout:
            self.on_layout(self.group, dict(self.layout))
        self._mode = None
        self._snapped = False
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self._handle(e.pos()):
            self.set_layout(None)
            if self.on_layout:
                self.on_layout(self.group, dict(self.layout))
        else:
            e.ignore()


class SubtitleLayer:
    """The subtitle areas of all groups, driven together"""

    def __init__(self, scene, area_fn):
        self.items = {g: SubtitleItem(g, area_fn) for g in ("voice", "system")}
        for it in self.items.values():
            it.setVisible(False)
            scene.addItem(it)

    def set_bounds(self, b):
        for it in self.items.values():
            it.set_bounds(b)

    def set_cues(self, cues):
        for it in self.items.values():
            it.set_cues(cues)

    def set_time(self, t, force=False):
        for it in self.items.values():
            it.set_time(t, force)

    def setVisible(self, on: bool):
        for it in self.items.values():
            it.setVisible(on and bool(it.cues))

    def update(self):
        for it in self.items.values():
            it.update()

    @property
    def layouts(self) -> dict:
        return {g: dict(it.layout) for g, it in self.items.items()}

    def set_layouts(self, layouts: dict | None):
        for g, it in self.items.items():
            it.set_layout((layouts or {}).get(g))

    def set_on_layout(self, fn):
        for it in self.items.values():
            it.on_layout = fn


class VideoView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setObjectName("videoView")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setFrameShape(QFrame.NoFrame)
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.video = QGraphicsVideoItem()
        self.scene_.addItem(self.video)
        self.crop = CropItem(QRectF(0, 0, 1920, 1080))
        self.crop.setVisible(False)
        self.scene_.addItem(self.crop)
        self.subs = SubtitleLayer(self.scene_, lambda: self.crop.rect if self.crop.isVisible() else self.scene_.sceneRect())
        # the whole picture is repainted every frame anyway; this also leaves no traces of the subtitle frame
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.crop.on_change = self.subs.update
        self.video.nativeSizeChanged.connect(self._native)
        self.setMinimumHeight(160)

    def _native(self, size: QSizeF):
        if size.isEmpty():
            return
        self.video.setSize(size)
        rect = QRectF(QPointF(0, 0), size)
        self.scene_.setSceneRect(rect)
        self.crop.set_bounds(rect)
        self.subs.set_bounds(rect)
        self.fit()

    frame = "plain"  # outline drawn around the picture itself (compose.paint_frame), set per composition

    def set_frame(self, style: str):
        self.frame = style
        self.fit()
        self.viewport().update()

    def fit(self):
        """Scales the video to fit, leaving room around it for the frame"""
        from PySide6.QtGui import QTransform
        from .compose import FRAME_PAD
        sr = self.scene_.sceneRect()
        if sr.isEmpty():
            return
        pad = max(FRAME_PAD.get(self.frame, FRAME_PAD["plain"])) + 2
        vw, vh = max(1, self.viewport().width() - 2 * pad), max(1, self.viewport().height() - 2 * pad)
        k = min(vw / sr.width(), vh / sr.height())
        self.setTransform(QTransform.fromScale(k, k))
        self.centerOn(sr.center())

    def video_rect(self):
        """The picture's rectangle in this widget's coordinates"""
        sr = self.scene_.sceneRect()
        if sr.isEmpty():  # nothing loaded yet: a 16:9 placeholder in the middle
            from PySide6.QtCore import QRect
            w = min(self.width() - 24, (self.height() - 24) * 16 / 9)
            h = w * 9 / 16
            return QRect(int((self.width() - w) / 2), int((self.height() - h) / 2), int(w), int(h))
        return self.mapFromScene(sr).boundingRect().adjusted(0, 0, -1, -1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def drawBackground(self, p, rect):
        # the view itself is transparent; only the picture area gets the frame and a dark fill
        from .compose import paint_frame
        p.save()
        p.resetTransform()
        r = QRectF(self.video_rect())
        radius = th.theme.s["r_card"] - 2
        paint_frame(p, r, self.frame, radius)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(th.theme.c["video_bg"]))
        p.drawRoundedRect(r, 3, 3)
        p.restore()


# ---------------------------------------------------------------------------
# vector icons of the editor: drawn from SVG, so they look the same on every Windows version
# (24x24 grid, 2 px rounded strokes; "F:" marks filled shapes)
# ---------------------------------------------------------------------------
_SVG = {
    "play": "F:M7 4.8v14.4a1.2 1.2 0 0 0 1.8 1l11.4-7.2a1.2 1.2 0 0 0 0-2L8.8 3.8A1.2 1.2 0 0 0 7 4.8z",
    "pause": "F:M6 4.5h4v15H6z M14 4.5h4v15h-4z",
    "back": "M19 12H5 M11 18l-6-6 6-6",
    "folder": "M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.5h7.5A2.5 2.5 0 0 1 21 10v7.5a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z",
    "copy": "M10.5 8.5h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-8a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2z "
            "M15.5 8.5v-3a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h3",
    "edit": "M4 20l1-4.5L16.5 4a2.1 2.1 0 0 1 3 0l.5.5a2.1 2.1 0 0 1 0 3L8.5 19z M14.5 6l3.5 3.5",
    "delete": "M4 7h16 M9 7V4.5h6V7 M6 7l1 13h10l1-13 M10 11v5 M14 11v5",
    "volume": "M11 5L6.5 9H3v6h3.5l4.5 4z M15.5 9a4.5 4.5 0 0 1 0 6 M18.5 6a8.5 8.5 0 0 1 0 12",
    "mute": "M11 5L6.5 9H3v6h3.5l4.5 4z M16 9.5l5 5 M21 9.5l-5 5",
    "speaker": "M7 3h10a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z "
               "M12 10.5a3.5 3.5 0 1 1 0 7a3.5 3.5 0 1 1 0-7z M12 6.5v.01",
    "mic": "M12 3a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3z M5.5 11a6.5 6.5 0 0 0 13 0 M12 17.5V21 M8.5 21h7",
    "discord": "F:M19.3 5.4A16.4 16.4 0 0 0 15.2 4.1l-.5 1.1a15.2 15.2 0 0 0-5.4 0l-.5-1.1a16.4 16.4 0 0 0-4.1 1.3"
               "C2.1 9.3 1.4 13.1 1.8 16.9a16.6 16.6 0 0 0 5 2.5l1.1-1.7c-.6-.2-1.2-.5-1.7-.9l.4-.3a11.8 11.8 0 0 0 "
               "10.8 0l.4.3c-.5.4-1.1.7-1.7.9l1.1 1.7a16.6 16.6 0 0 0 5-2.5c.5-4.4-.8-8.2-2.9-11.5z "
               "M8.7 14.7c-1 0-1.8-.9-1.8-2s.8-2 1.8-2 1.8.9 1.8 2-.8 2-1.8 2z "
               "M15.3 14.7c-1 0-1.8-.9-1.8-2s.8-2 1.8-2 1.8.9 1.8 2-.8 2-1.8 2z",
    "crop": "M6 2.5V16a2 2 0 0 0 2 2h13.5 M18 21.5V8a2 2 0 0 0-2-2H2.5",
    "cut": "M6 3.5a2.5 2.5 0 1 1 0 5a2.5 2.5 0 1 1 0-5z M6 15.5a2.5 2.5 0 1 1 0 5a2.5 2.5 0 1 1 0-5z "
           "M20 4.5L8.2 16.3 M14.5 14.5L20 19.5 M8.2 7.7L12 11.5",
    "undo": "M4 8v5h5 M20 17a8 8 0 0 0-14.3-5L4 13",
    "export": "M12 15V3.5 M7.5 8L12 3.5 16.5 8 M5 13.5V18a2.5 2.5 0 0 0 2.5 2.5h9A2.5 2.5 0 0 0 19 18v-4.5",
    "start": "M8 4H5v16h3 M20 12H10 M13.5 8.5L10 12l3.5 3.5",
    "end": "M16 4h3v16h-3 M4 12h10 M10.5 8.5L14 12l-3.5 3.5",
    "mic_off": "M15 10.5V6a3 3 0 0 0-5.7-1.3 M9 9v3a3 3 0 0 0 4.6 2.5 M5.5 11a6.5 6.5 0 0 0 10.6 5 "
               "M18.5 11a6.4 6.4 0 0 1-.6 2.7 M12 17.5V21 M8.5 21h7 M3.5 3.5l17 17",
    "chip": "M7 7h10v10H7z M10 10h4v4h-4z M9.5 3.5V7 M14.5 3.5V7 M9.5 17v3.5 M14.5 17v3.5 M3.5 9.5H7 M3.5 14.5H7 "
            "M17 9.5h3.5 M17 14.5h3.5",
    "fps": "M4.5 17.5a8 8 0 1 1 15 0 M12 16.5l3.5-5 M12 16.5h0.01 M7 11.5l1 0.6 M17 11.5l-1 0.6 M12 7.5v1.2",
    "chevron": "M7 10l5 5 5-5",
    "cc": "M4.5 5h15A2.5 2.5 0 0 1 22 7.5v9a2.5 2.5 0 0 1-2.5 2.5h-15A2.5 2.5 0 0 1 2 16.5v-9A2.5 2.5 0 0 1 4.5 5z "
          "M10.5 10a2 2 0 1 0 0 4 M17 10a2 2 0 1 0 0 4",
    "screen": "M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z M9 21h6 M12 17v4",
}


def _svg_doc(name: str, color: str) -> bytes:
    d = _SVG.get(name, "M12 12m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0")
    if d.startswith("F:"):
        body = f'<path d="{d[2:]}" fill="{color}" fill-rule="evenodd"/>'
    else:
        body = (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2" '
                'stroke-linecap="round" stroke-linejoin="round"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'.encode()


def svg_icon(name: str, role: str = "text", size: int = 18) -> QIcon:
    icon = QIcon()
    for mode, color in ((QIcon.Normal, th.theme.c[role]), (QIcon.Disabled, th.theme.c["muted"])):
        r = QSvgRenderer(QByteArray(_svg_doc(name, color)))
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(2)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if mode == QIcon.Disabled:
            p.setOpacity(0.45)
        r.render(p, QRectF(0, 0, size, size))
        p.end()
        icon.addPixmap(pm, mode)
    return icon


_svg_buttons: list = []


def set_svg_icon(button, name: str, role: str = "text", size: int = 18) -> None:
    """Like theme.set_icon, but with the editor's vector icons; recolored when the theme changes"""
    import weakref
    button.setIcon(svg_icon(name, role, size))
    button.setIconSize(QSize(size, size))
    global _svg_buttons
    _svg_buttons = [b for b in _svg_buttons if b[0]() is not None and b[0]() is not button]
    _svg_buttons.append((weakref.ref(button), name, role, size))


def _recolor_svg_buttons():
    for ref, name, role, size in list(_svg_buttons):
        b = ref()
        if b is not None:
            try:
                b.setIcon(svg_icon(name, role, size))
            except RuntimeError:
                pass


def editor_css(c: dict) -> str:
    """Styles local to the player/editor page, re-applied on theme change. Sizes follow the size system
    in theme.py: groups are th.H high with th.H_IN controls inside"""
    s = th.theme.s
    r, r_in = s["r"], max(4, s["r"] - 4)
    accent = th.glossy(c["accent"]) if s.get("gloss") else c["accent"]
    accent_h = th.glossy(c["accent_hover"]) if s.get("gloss") else c["accent_hover"]
    return f"""
QPushButton#playBtn {{ background: {accent}; border: none; border-radius: {th.H // 2}px; padding: 0; }}
QPushButton#playBtn:hover {{ background: {accent_h}; }}
QPushButton#iconBtn {{ background: transparent; border: 1px solid transparent; border-radius: {r}px; padding: 0; }}
#toolGroup QPushButton#iconBtn, #mixSource QPushButton#iconBtn {{ border-radius: {r_in}px; }}
QPushButton#iconBtn:hover {{ background: {c['surface3']}; }}
QPushButton#iconBtn:pressed {{ background: {c['border']}; }}
QPushButton#iconBtn:disabled {{ background: transparent; }}
QPushButton#iconBtn:checked {{ background: {accent}; }}
QPushButton#iconBtn::menu-indicator {{ image: none; width: 0; }}
QPushButton#toolBtn:checked {{ background: {accent}; border-color: {c['accent']}; color: {c['accent_text']}; }}
QPushButton#toolBtn::menu-indicator {{ image: none; width: 0; }}
#toolGroup {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {r}px; }}
#toolGroup QComboBox {{ background: transparent; border: none; padding: 0 6px; min-width: 96px; }}
#toolGroup QComboBox:hover {{ background: {c['surface3']}; border-radius: {r_in}px; }}
#rangeLabel {{ font-weight: 700; padding: 0 4px; }}
#timeLabel {{ font-weight: 800; }}
QPushButton#chip {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {r}px; padding: 0 14px; color: {c['muted']}; }}
QPushButton#chip:hover {{ background: {c['surface3']}; color: {c['text']}; }}
QPushButton#chip:checked {{ background: {accent}; border-color: {c['accent']}; color: {c['accent_text']}; }}
#mixRow {{ border-top: 1px solid {c['border']}; }}
#toolsBar {{ background: transparent; border: none; }}
#mixSource {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {r}px; }}
#mixValue {{ color: {c['muted']}; font-size: 9pt; font-weight: 700; }}
#vsep {{ background: {c['border']}; }}
QLineEdit#timeEdit {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_in}px; padding: 0 8px; font-weight: 700; }}
QLineEdit#timeEdit:hover {{ border-color: {c['muted']}; }}
QLineEdit#timeEdit:focus {{ border-color: {c['accent']}; }}
""" + th.editor_qss(c)


ENV_STEP_MS = 50  # one level value per 50 ms


class EnvelopeJob:
    """The ffmpeg processes that read the sound of the open clip. stop() ends them at once: they go through the whole
    file, and until then Windows does not let it be deleted or renamed"""

    def __init__(self):
        self._lock = threading.Lock()
        self._procs: list[subprocess.Popen] = []
        self._stopped = False

    def run(self, args: list[str]) -> bytes:
        with self._lock:
            if self._stopped:
                return b""
            proc = media._popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self._procs.append(proc)
        out, _ = media._communicate(proc, 300)
        return b"" if self._stopped else out

    def stop(self):
        with self._lock:
            self._stopped = True
            for p in self._procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()


def track_envelope(job: EnvelopeJob, src: Path, stream: int) -> list[float]:
    """Peak level (0..1) of one audio stream per ENV_STEP_MS, for the meters inside the mix sliders"""
    import array
    rate = 8000
    n = rate * ENV_STEP_MS // 1000
    args = [media.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(src), "-map", f"0:a:{stream}",
            "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    out = job.run(args)
    pcm = array.array("h")
    pcm.frombytes(out[: len(out) // 2 * 2])
    return [max(max(pcm[i:i + n], default=0), -min(pcm[i:i + n], default=0)) / 32768
            for i in range(0, len(pcm), n)]


def fmt_time(sec: float) -> str:
    """0:03.25 / 1:02:03.25 (hundredths of a second)"""
    cs = int(round(max(0.0, sec) * 100))
    s, cs = divmod(cs, 100)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return (f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}") + f".{cs:02d}"


def parse_time(text: str) -> float | None:
    """Accepts 75, 75.5, 1:15, 1:15.5, 0:01:15.25 (comma works as a decimal point too)"""
    text = text.strip().replace(",", ".")
    if not text:
        return None
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        return None
    if len(parts) > 3 or any(p < 0 for p in parts):
        return None
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


class TimeEdit(QLineEdit):
    """Editable time field: Enter applies, Esc reverts, Up/Down nudge 0.1 s (Shift: 1 s)"""
    committed = Signal(float)
    left = Signal()  # Enter or Esc: the keys belong to the player again

    def __init__(self, tip: str):
        super().__init__()
        self.setObjectName("timeEdit")
        self.setToolTip(tip)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedWidth(86)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(r"[0-9:.,]{0,12}"), self))
        self._value = 0.0
        self.editingFinished.connect(self._commit)

    def set_value(self, sec: float):
        self._value = sec
        if not self.hasFocus():
            self.setText(fmt_time(sec))

    def _commit(self):
        v = parse_time(self.text())
        if v is None:
            self.setText(fmt_time(self._value))
            return
        self.committed.emit(v)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.setText(fmt_time(self._value))
            self.left.emit()
            return
        if k in (Qt.Key_Up, Qt.Key_Down):
            step = 1.0 if e.modifiers() & Qt.ShiftModifier else 0.1
            cur = parse_time(self.text())
            cur = self._value if cur is None else cur
            self.committed.emit(max(0.0, cur + (step if k == Qt.Key_Up else -step)))
            self.setText(fmt_time(self._value))
            return
        super().keyPressEvent(e)
        if k in (Qt.Key_Return, Qt.Key_Enter):
            self.left.emit()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.setText(fmt_time(self._value))


class ClipTimeline(TrimTimeline):
    """Slim timeline: dimmed outside the selection, pill trim handles and a time tooltip on hover"""
    HANDLE_W = 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(40)
        self.setFixedHeight(40)

    def _track(self) -> QRectF:
        return QRectF(self.HANDLE_W, 9, max(1, self.width() - 2 * self.HANDLE_W), self.height() - 18)

    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self._track()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["surface3"]))
        p.drawRoundedRect(t, 7, 7)
        if not self.duration:
            return
        xi, xo, xp = self._x(self.in_ms), self._x(self.out_ms), self._x(self.position)
        sel = QRectF(xi, t.top(), xo - xi, t.height())
        fill = QColor(c["accent"])
        fill.setAlphaF(0.16)
        p.setBrush(fill)
        p.drawRect(sel)
        if xp > xi:  # played part of the selection
            played = QColor(c["accent"])
            played.setAlphaF(0.34)
            p.setBrush(played)
            p.drawRect(QRectF(xi, t.top(), min(xp, xo) - xi, t.height()))
        # top / bottom edges of the selection
        p.setBrush(QColor(c["accent"]))
        p.drawRect(QRectF(xi, t.top(), xo - xi, 2))
        p.drawRect(QRectF(xi, t.bottom() - 2, xo - xi, 2))
        # handles
        for x, left in ((xi, True), (xo, False)):
            r = QRectF(x - self.HANDLE_W if left else x, t.top(), self.HANDLE_W, t.height())
            path = QPainterPath()
            path.addRoundedRect(r, 4, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["accent"]))
            p.drawPath(path)
            p.setPen(QPen(QColor(c["accent_text"]), 1.4))
            p.drawLine(QPointF(r.center().x(), r.top() + 7), QPointF(r.center().x(), r.bottom() - 7))
        if self._hover_x is not None and self._drag is None:
            g = QColor(c["text"])
            g.setAlphaF(0.3)
            p.setPen(QPen(g, 1))
            p.drawLine(QPointF(self._hover_x, t.top()), QPointF(self._hover_x, t.bottom()))
        # playhead
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["text"]))
        p.drawRoundedRect(QRectF(xp - 1.5, 2, 3, self.height() - 4), 1.5, 1.5)

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        if self.duration:
            x = e.position().x()
            QToolTip.showText(e.globalPosition().toPoint() + QPoint(0, -36),
                              media.human_time(self._ms(x) / 1000, True), self)

    def mouseReleaseEvent(self, e):  # noqa: N802
        # the playhead may be dragged anywhere while the button is held (to look around), but on release it
        # snaps back into the selection: to its start if let go on the left, to its end if on the right (user asked)
        if self._drag == "seek" and self.duration and e.button() == Qt.LeftButton:
            ms = self._ms(e.position().x())
            if ms < self.in_ms:
                self.seekRequested.emit(self.in_ms)
            elif ms > self.out_ms:
                self.seekRequested.emit(self.out_ms)
        super().mouseReleaseEvent(e)

    def leaveEvent(self, e):
        QToolTip.hideText()
        super().leaveEvent(e)


def _icon_button(icon: str, tip: str, role: str = "text", size: int = 18, box: int = th.H) -> QPushButton:
    b = QPushButton()
    b.setObjectName("iconBtn")
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(box, box)
    set_svg_icon(b, icon, role, size)
    return b


class ArrowButton(QPushButton):
    """A button with its menu arrow drawn INSIDE it, on the right (user asked): a click on the label does the
    action, a click on the arrow part emits arrowClicked (opens the options). The frame is the current style's
    own button, so it looks right in every style"""
    arrowClicked = Signal()
    A = 26  # width of the arrow part

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._arrow_down = False
        self._progress = -1.0  # 0..1 while a job runs: drawn as a fill inside the button (user asked)

    def set_progress(self, f: float):
        self._progress = f
        self.update()

    def sizeHint(self):  # noqa: N802
        h = super().sizeHint()
        return QSize(h.width() + self.A, h.height())

    def minimumSizeHint(self):  # noqa: N802
        h = super().minimumSizeHint()
        return QSize(h.width() + self.A, h.height())

    def _in_arrow(self, pos) -> bool:
        return pos.x() >= self.width() - self.A

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton and self._in_arrow(e.position().toPoint()):
            self._arrow_down = True
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._arrow_down:
            self._arrow_down = False
            if self.isEnabled() and self.rect().contains(e.position().toPoint()):
                self.arrowClicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, _):  # noqa: N802
        from PySide6.QtWidgets import QStyleOptionButton, QStylePainter
        p = QStylePainter(self)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        p.drawControl(QStyle.CE_PushButtonBevel, opt)
        if self._progress >= 0:
            fill = QColor(th.theme.c.get("accent_text", "#000000"))
            fill.setAlphaF(0.22)
            r = opt.rect.adjusted(3, 3, -self.A - 2, -3)
            r.setWidth(int(r.width() * min(1.0, self._progress)))
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(r), 3, 3)
            p.restore()
        lab = QStyleOptionButton(opt)
        lab.rect = opt.rect.adjusted(0, 0, -self.A, 0)
        p.drawControl(QStyle.CE_PushButtonLabel, lab)
        # a thin divider and the chevron, in the label's color
        col = QColor(self.palette().buttonText().color())
        c = th.theme.c
        if self.isChecked() or self.objectName() == "primary":
            col = QColor(c.get("accent_text", col.name()))
        if not self.isEnabled():
            col = QColor(c.get("muted", col.name()))
        x = self.width() - self.A
        div = QColor(col)
        div.setAlphaF(0.35)
        p.setPen(div)
        p.drawLine(x, int(self.height() * 0.28), x, int(self.height() * 0.72))
        pen = QPainter.pen(p)
        pen.setColor(col)
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = x + self.A / 2, self.height() / 2
        p.drawPolyline([QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2)])


def _tool_button(icon: str, text: str, tip: str, role: str = "text", name: str = "toolBtn",
                 arrow: bool = False) -> QPushButton:
    """Outlined button with an icon and a short label (user asked: no bare icons in the editor). Its frame is
    the current style's regular button, so it matches the other buttons in every style and theme"""
    b = QPushButton(text) if not arrow else ArrowButton(text)
    b.setObjectName(name)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    set_svg_icon(b, icon, role, 18)
    return b


def _vsep() -> QFrame:
    f = QFrame()
    f.setObjectName("vsep")
    f.setFixedSize(1, 22)
    return f


class ToolsBar(QFrame):
    """The editing tools under the transport bar, without a frame of their own (user asked):
        line 1: trim (start - end, length), crop, subtitles   ...   export
        line 2: the audio mix sources side by side, stretched over the width
    In a narrow page the tools wrap to more lines (export stays at the right of the first one); the mix
    sources first drop their names (icon + slider, user asked), then stack in a column. A tuple in tools is a group that wraps as one (Crop + Subtitles, user asked),
    split only when even a line of its own is too narrow for it. Controls are never squeezed below their own size: the bar adds lines instead"""

    GAP = 12

    def __init__(self, tools: list, mix: QWidget, tail: list, mix_dir, parent=None):
        super().__init__(parent)
        self.setObjectName("toolsBar")  # transparent: no panel, no outline (see editor_css)
        self.units = [list(t) if isinstance(t, (tuple, list)) else [t] for t in tools]
        tools = [w for u in self.units for w in u]
        self.tools, self.mix, self.tail, self.mix_dir = tools, mix, tail, mix_dir
        self.key = None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        for w in (*tools, mix, *tail):
            w.setParent(self)
        # names: their own width in a row, one shared width when stacked (the sliders then line up)
        self.names = {n: n.minimumWidth() for n in
                      (b.layout().itemAt(1).widget() for b in mix.findChildren(QFrame, "mixSource"))}
        self._arrange(*self._plan(10 ** 6))

    @staticmethod
    def _w(w: QWidget) -> int:
        return max(w.sizeHint().width(), w.minimumSizeHint().width(), w.minimumWidth())

    def _row_w(self, widgets) -> int:
        ws = [self._w(w) for w in widgets if not w.isHidden()]
        return sum(ws) + self.GAP * max(0, len(ws) - 1)

    SLIDER = 110  # narrowest volume slider that can still be dragged comfortably

    def _box_min(self, box, named: bool = True) -> int:
        """A source's width with a draggable slider: with its name at its own width, or icon + slider only"""
        lay = box.layout()
        name, sl = lay.itemAt(1).widget(), lay.itemAt(2).widget()
        base = box.minimumSizeHint().width() - sl.minimumWidth()
        if not name.isHidden():
            base -= name.minimumWidth() + lay.spacing()
        if named:
            base += self.names.get(name, name.minimumWidth()) + lay.spacing()
        return base + self.SLIDER

    def _mix_w(self, mode: str) -> int:
        """mode: row (names shown), compact (a row without names: icon + slider) or column"""
        if self.mix.isHidden():
            return 0
        boxes = [b for b in self.mix.findChildren(QFrame, "mixSource") if not b.isHidden()]
        ws = [self._box_min(b, mode != "compact") for b in boxes]
        if not ws:
            return 0
        return max(ws) if mode == "column" else sum(ws) + 8 * (len(ws) - 1)

    def _plan(self, width: int):
        """-> (lines of tools, export on the first line or on its own line, mix "row" / "column")"""
        tail = self._row_w(self.tail)
        units = []
        for u in self.units:
            u = [w for w in u if not w.isHidden()]
            if not u:
                continue
            if len(u) > 1 and self._row_w(u) > width:  # a group wider than a whole line: split it
                units += [[w] for w in u]
            else:
                units.append(u)
        lines, cur, left = [], [], width - tail - self.GAP
        for u in units:
            need = self._row_w(u) + (self.GAP if cur else 0)
            if cur and need > left:
                lines.append(cur)
                cur, left, need = [], width, self._row_w(u)
            cur.extend(u)
            left -= need
        lines.append(cur)
        tail_first = bool(lines[0]) and self._row_w(lines[0]) + self.GAP + tail <= width
        # names give way first (user asked): a row without names before the sources stack in a column
        mix = "row" if self._mix_w("row") <= width else "compact" if self._mix_w("compact") <= width else "column"
        return lines, tail_first, mix

    def _min_w(self) -> int:
        return max(max((self._w(w) for w in self.tools), default=0), self._row_w(self.tail), self._mix_w("column"))

    def _arrange(self, lines, tail_first, mix):
        key = (tuple(tuple(id(w) for w in ln) for ln in lines), tail_first, mix)
        if key == self.key:
            return
        self.key = key
        _clear_box(self.lay)

        def line(widgets, tail=False):
            r = QHBoxLayout()
            r.setContentsMargins(0, 0, 0, 0)
            r.setSpacing(self.GAP)
            for w in widgets:
                r.addWidget(w)
            r.addStretch(1)
            if tail:
                for w in self.tail:
                    r.addWidget(w)
            self.lay.addLayout(r)
        for n, ln in enumerate(lines):
            line(ln, tail_first and n == 0)
        if not tail_first:
            line([], True)
        self.mix_dir("column" if mix == "column" else "inline")
        shared = max(self.names.values(), default=0)
        for n, own in self.names.items():
            n.setMinimumWidth(shared if mix == "column" else own)
            n.setMaximumWidth(shared if mix == "column" else 16777215)
            n.setVisible(mix != "compact")
        r = QHBoxLayout()
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(self.mix, 1)
        self.lay.addLayout(r)
        self.updateGeometry()

    def _sync(self):
        self._arrange(*self._plan(self.width()))

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._sync()

    def event(self, e):
        # a control changed its size (the mix or the progress bar shown / hidden)
        if e.type() == QEvent.LayoutRequest:
            self._sync()
        return super().event(e)

    def minimumSizeHint(self):  # noqa: N802
        # the narrowest arrangement, not the current one: the bar must let the page shrink, then it re-arranges
        return QSize(self._min_w(), self.lay.totalMinimumSize().height())

    def sizeHint(self):  # noqa: N802
        return QSize(self._min_w(), self.lay.totalSizeHint().height())


def _clear_box(lay):
    """Takes all items out of a layout (nested layouts too) without deleting the widgets"""
    while lay.count():
        it = lay.takeAt(0)
        sub = it.layout()
        if sub is not None:
            _clear_box(sub)
            sub.deleteLater()


class PlayerPage(QWidget):
    backRequested = Signal()
    openPath = Signal(object)
    exportProgress = Signal(float)
    subsProgress = Signal(float, str)

    def __init__(self, store: LibraryStore, toast):
        super().__init__()
        self.store = store
        self.toast = toast
        self.entry: Entry | None = None
        self._cancel: threading.Event | None = None
        self.exporting = False
        self.setFocusPolicy(Qt.StrongFocus)
        self._env_job = EnvelopeJob()
        self._trim_kept: tuple[Path, int, int] | None = None  # marks of the clip that was open last
        self.setStyleSheet(editor_css(th.theme.c))
        th.theme.on_change(lambda: self.setStyleSheet(editor_css(th.theme.c)))
        th.theme.on_change(_recolor_svg_buttons)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(12)
        self.root = lay

        # header: back, title + meta, icon actions
        head = QHBoxLayout()
        head.setSpacing(6)
        self.btn_back = _icon_button("back", tr("Back to gallery (Esc)"))
        self.btn_back.clicked.connect(self._back)
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        self.meta = QLabel()
        self.meta.setObjectName("muted")
        tl = QVBoxLayout()
        tl.setSpacing(0)
        tl.addWidget(self.title)
        tl.addWidget(self.meta)
        self.btn_show = _tool_button("folder", tr("Folder"), tr("Show in folder"))
        self.btn_show.clicked.connect(lambda: self.entry and open_in_explorer(self.entry.path))
        self.btn_del = _tool_button("delete", tr("Delete"), tr("Delete clip"), "danger", "danger")
        self.btn_del.clicked.connect(self._delete)
        head.addWidget(self.btn_back)
        head.addSpacing(6)
        head.addLayout(tl, 1)
        head.addWidget(self.btn_show)
        head.addWidget(self.btn_del)
        lay.addLayout(head)

        # video
        self.view = VideoView()
        lay.addWidget(self.view, 1)
        self.error = QLabel()
        self.error.setObjectName("muted")
        self.error.hide()
        lay.addWidget(self.error)

        bar = QFrame()
        bar.setObjectName("playerBar")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(12)

        # row 1: play, time, timeline, volume
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_play = QPushButton()
        self.btn_play.setObjectName("playBtn")
        self.btn_play.setFixedSize(th.H, th.H)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setToolTip(tr("Play / pause (Space)"))
        set_svg_icon(self.btn_play, "play", "accent_text", 18)
        self.btn_play.clicked.connect(self.toggle)
        self.time = QLabel("0:00 / 0:00")
        self.time.setObjectName("timeLabel")
        self.time.setMinimumWidth(86)
        self.time.setToolTip(tr("←/→ seek 5 s, Shift+←/→ 1 s"))
        self.timeline = ClipTimeline()
        self.timeline.setToolTip("")
        self.timeline.seekRequested.connect(self._seek)
        self.timeline.rangeChanged.connect(self._range_changed)
        self.btn_mute = _icon_button("volume", tr("Mute"))
        self.btn_mute.clicked.connect(self._toggle_mute)
        self.volume = LevelSlider(80, 100)
        self.volume.setFixedWidth(110)
        self.volume.setToolTip(tr("Preview volume"))
        row.addWidget(self.btn_play)
        row.addWidget(self.time)
        row.addWidget(self.timeline, 1)
        row.addWidget(self.btn_mute)
        row.addWidget(self.volume)
        bl.addLayout(row)

        # row 2: trim group, crop, reset, export
        er = QHBoxLayout()
        er.setSpacing(th.GAP)
        trim = QFrame()
        self.trim = trim
        trim.setObjectName("toolGroup")
        tg = QHBoxLayout(trim)
        tg.setContentsMargins(3, 3, 3, 3)
        tg.setSpacing(2)
        self.btn_in = _icon_button("start", tr("Set start at the playhead (I)"), box=th.H_IN)
        self.btn_in.clicked.connect(self.mark_in)
        self.btn_out = _icon_button("end", tr("Set end at the playhead (O)"), box=th.H_IN)
        self.btn_out.clicked.connect(self.mark_out)
        self.edit_in = TimeEdit(tr("Start. Type a time (e.g. 1:05.5) and press Enter, Up/Down nudge 0.1 s"))
        self.edit_in.committed.connect(self._set_in_sec)
        self.edit_in.left.connect(self.setFocus)
        self.edit_out = TimeEdit(tr("End. Type a time (e.g. 1:05.5) and press Enter, Up/Down nudge 0.1 s"))
        self.edit_out.committed.connect(self._set_out_sec)
        self.edit_out.left.connect(self.setFocus)
        self.sel_len = QLabel()
        self.sel_len.setObjectName("muted")
        self.sel_len.setToolTip(tr("Length of the selected part"))
        tg.addWidget(self.btn_in)
        tg.addWidget(self.edit_in)
        dash = QLabel("–")
        dash.setObjectName("muted")
        tg.addWidget(dash)
        tg.addWidget(self.edit_out)
        tg.addWidget(self.btn_out)
        tg.addSpacing(4)
        tg.addWidget(self.sel_len)
        tg.addSpacing(6)
        er.addWidget(trim)

        # crop: icon button with a menu of aspect presets (the combo box only keeps the state)
        self.crop_box = QComboBox()
        for key, text, _ in ASPECTS:
            self.crop_box.addItem(tr(text), key)
        self.crop_box.hide()
        self.btn_crop = _tool_button("crop", tr("Crop"), tr("Crop"), arrow=True)
        self.btn_crop.setCheckable(True)
        # (user asked) a click on the button turns cropping on / off: on = Free over the whole picture, or the
        # crop that was set before it was turned off; the arrow inside the button lists the presets
        self.crop_menu = QMenu(self.btn_crop)
        self.crop_group = QActionGroup(self.crop_menu)
        self.crop_actions = []
        for i, (_key, text, _a) in enumerate(ASPECTS):
            act = QAction(tr(text), self.crop_menu)
            act.setCheckable(True)
            act.setChecked(i == 0)
            self.crop_group.addAction(act)
            act.triggered.connect(lambda _=False, i=i: self.crop_box.setCurrentIndex(i))
            self.crop_actions.append(act)
        for act in self.crop_actions[1:]:
            self.crop_menu.addAction(act)
        self.crop_menu.addSeparator()
        self.crop_menu.addAction(self.crop_actions[0])
        self._crop_saved = None  # (preset index, rect) of the crop that was turned off, restored on the next click
        self._crop_restoring = False
        self.btn_crop.clicked.connect(self._crop_clicked)
        self.btn_crop.arrowClicked.connect(self._crop_open_menu)
        self.crop_box.currentIndexChanged.connect(self._crop_changed)
        self._crop_tip()
        er.addWidget(self.btn_crop)

        # subtitles from speech (mic + Discord tracks): a click drops the menu, like crop
        # a click shows / hides the subtitles (recognises first when there are none yet); the arrow next to it
        # opens the options
        self.btn_subs = _tool_button("cc", tr("Subtitles"), tr("Subtitles from speech"), arrow=True)
        self.btn_subs.arrowClicked.connect(self._subs_open_menu)
        self.btn_subs.setCheckable(True)
        self.btn_subs.clicked.connect(self._subs_clicked)
        self.btn_subs_more = _icon_button("chevron", tr("Subtitle options"))
        self.btn_subs_more.clicked.connect(self._subs_open_menu)
        self.subs_box = QWidget()
        sb = QHBoxLayout(self.subs_box)
        sb.setContentsMargins(0, 0, 0, 0)
        sb.setSpacing(2)
        sb.addWidget(self.btn_subs)
        sb.addWidget(self.btn_subs_more)
        self.btn_subs_more.hide()  # the arrow is inside the button now
        self.subs_menu = QMenu(self.btn_subs)
        self.subs_menu.setToolTipsVisible(True)
        self.subs_cues: list[subtitles.Cue] = []
        self.subs_on = False
        self.subs_busy = False
        self._subs_src: Path | None = None
        self._subs_cancel: threading.Event | None = None
        self._subs_stage = ""
        er.addWidget(self.subs_box)

        # a small icon next to the trim times (user asked: minimal reset button)
        self.btn_reset = _icon_button("undo", tr("Reset trim, crop and audio mix"))
        self.btn_reset.hide()  # removed from the editor (user asked 2026-12-15)
        self.btn_reset.clicked.connect(self._reset)
        er.addWidget(self.btn_reset)
        er.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(140)
        self.progress.setRange(0, 1000)
        self.progress.hide()
        self.btn_export = ArrowButton(tr("Export"))
        self.btn_export.arrowClicked.connect(lambda: None if self.exporting else self._export_open_menu())
        self.btn_export.setObjectName("primary")
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setToolTip(tr("Save the selected part as a new clip"))
        set_svg_icon(self.btn_export, "export", "accent_text")
        self.btn_export.clicked.connect(self._export_or_cancel)
        # the arrow next to Export picks the quality: original / for the web / Discord 10 MB (kept in settings)
        self.btn_export_more = _icon_button("chevron", tr("Export quality"))
        self.btn_export_more.clicked.connect(self._export_open_menu)
        self.export_menu = QMenu(self.btn_export_more)
        self.export_box = QWidget()
        xb = QHBoxLayout(self.export_box)
        xb.setContentsMargins(0, 0, 0, 0)
        xb.setSpacing(2)
        xb.addWidget(self.btn_export)
        xb.addWidget(self.btn_export_more)
        self.btn_export_more.hide()  # the arrow is inside the button now
        self.export_preset = str(oc.load_config()["gui"].get("export_preset", "original"))
        self.export_preset = {"web": "1080p"}.get(self.export_preset, self.export_preset)
        if self.export_preset not in media.EXPORT_PRESETS:
            self.export_preset = "original"
        self._export_label()
        er.addWidget(self.progress)
        er.addWidget(self.export_box)
        bl.addLayout(er)

        # row 3: per-source audio mix (only for clips recorded with separate audio tracks)
        self.mix_row = QFrame()
        self.mix_row.setObjectName("mixRow")
        mr = QHBoxLayout(self.mix_row)
        mr.setContentsMargins(0, 10, 0, 0)
        mr.setSpacing(8)
        self.mix_lay = mr
        self.mix_sliders: dict[str, QSlider] = {}
        self.mix_labels: dict[str, QLabel] = {}
        self._mix_before_mute: dict[str, int] = {}
        for role, text, icon in (("system", tr("System"), "speaker"), ("mic", tr("Mic"), "mic"),
                                 ("discord", tr("Discord"), "discord")):
            box = QFrame()
            box.setObjectName("mixSource")
            b2 = QHBoxLayout(box)
            b2.setContentsMargins(3, 3, 10, 3)
            b2.setSpacing(6)
            ic = _icon_button(icon, tr("{name}: click to mute / unmute in the export").format(name=text), "muted", 16, th.H_IN)
            ic.clicked.connect(lambda _=False, r=role: self._mix_mute(r))
            name = QLabel(text)
            name.setMinimumWidth(name.sizeHint().width() + 12)  # the slider gives way, the name is never cut
            sl = LevelSlider(100, 200)
            sl.setMinimumWidth(60)
            sl.setToolTip(tr("{name} volume, 0–200 %. Click anywhere to jump, double-click to reset. "
                             "Preview plays up to 100 %, the export applies the full value").format(name=text))
            val = QLabel("100%")
            val.setObjectName("mixValue")
            val.setFixedWidth(36)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setToolTip(tr("Double-click to reset to 100 %"))
            val.mouseDoubleClickEvent = lambda _e, sl=sl: sl.setValue(100)
            sl.valueChanged.connect(lambda v, r=role: self._mix_changed(r, v))
            b2.addWidget(ic)
            b2.addWidget(name)
            b2.addWidget(sl, 1)
            b2.addWidget(val)
            mr.addWidget(box, 1)
            self.mix_sliders[role] = sl
            self.mix_labels[role] = val
            setattr(self, f"_mixbox_{role}", box)
        bl.addWidget(self.mix_row)
        self.mix_row.hide()
        lay.addWidget(bar)

        # media
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.view.video)
        self.player.durationChanged.connect(self._duration)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(self._error)
        self.volume.valueChanged.connect(lambda _v: self._apply_volumes())
        self.player.tracksChanged.connect(self._tracks_ready)
        self.player.playbackStateChanged.connect(self._mirror_state)
        self.track_map: dict[str, int] = {}  # role -> audio stream index in the file
        self.extra: dict[str, tuple[QMediaPlayer, QAudioOutput]] = {}
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self._sync_extras)
        self.sync_timer.start(400)
        self.exportProgress.connect(self._export_progress)
        self.subsProgress.connect(self._subs_progress)
        self.envelopes: dict[str, list[float]] = {}
        self.meter_timer = QTimer(self)
        self.meter_timer.timeout.connect(self._update_meters)
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._follow_output)
        self._update_sel()
        self.compose()
        # a click on a control leaves the focus on the page (Tab still reaches them), so Space always plays and the
        # arrows always seek
        for w in (*self.findChildren(QPushButton), *self.findChildren(QSlider)):
            w.setFocusPolicy(Qt.TabFocus)
        self.view.setFocusPolicy(Qt.NoFocus)

    # ---------- compositions ----------
    def _parts(self) -> list[QWidget]:
        return [self.btn_back, self.title, self.meta, self.btn_show, self.btn_del, self.view, self.error,
                self.btn_play, self.time, self.timeline, self.btn_mute, self.volume, self.trim, self.btn_crop,
                self.subs_box, self.progress, self.export_box, self.mix_row]

    def compose(self):
        """Builds the page (HUD bars under the picture); playback is not touched"""
        from .compose import clear_layout, detach, restore
        if not hasattr(self, "_holder"):
            self._holder = QWidget(self)
            self._holder.hide()
        parts = self._parts()
        vis = detach(parts, self._holder)
        clear_layout(self.root)
        self._restyle(self.time, "timeLabel")
        self.timeline.setFixedHeight(40)
        cta = False
        self._restyle(self.btn_export, "big" if cta else "primary")
        set_svg_icon(self.btn_export, "export", "cta_text" if cta else "accent_text", 20 if cta else 18)
        self.btn_export.setProperty("fill", cta)
        if cta:
            self.btn_export.setMinimumHeight(th.H_LG)
            self.btn_export.setMaximumHeight(16777215)
        else:
            th.size_widget(self.btn_export)
        P = th.SHADOW_PAD  # the stage inside keeps this room for the bars' shadows, so nothing moves
        self.root.setContentsMargins(24 - P, 16, 24 - P, 16 - P)
        self.root.addWidget(self._compose_bars(), 1)
        restore(vis)
        self.view.fit()

    @staticmethod
    def _restyle(w: QWidget, obj: str):
        w.setObjectName(obj)
        w.style().unpolish(w)
        w.style().polish(w)

    def _mix_dir(self, mode: str):
        """mode: row (under a bar, with a top rule), inline (no rule) or column (stacked)"""
        from PySide6.QtWidgets import QBoxLayout
        self.mix_lay.setDirection(QBoxLayout.TopToBottom if mode == "column" else QBoxLayout.LeftToRight)
        self.mix_lay.setContentsMargins(0, 10 if mode == "row" else 0, 0, 0)
        self._restyle(self.mix_row, "mixRow" if mode == "row" else "mixInline")

    def _header(self, with_time: bool = False) -> QHBoxLayout:
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.btn_back)
        head.addSpacing(6)
        if with_time:
            head.addWidget(self.time)
            head.addSpacing(14)
        tl = QVBoxLayout()
        tl.setSpacing(0)
        tl.addWidget(self.title)
        tl.addWidget(self.meta)
        head.addLayout(tl, 1)
        head.addWidget(self.btn_show)
        head.addWidget(self.btn_del)
        return head

    def _transport(self, with_time: bool = True) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.btn_play)
        if with_time:
            row.addWidget(self.time)
        row.addWidget(self.timeline, 1)
        row.addWidget(self.btn_mute)
        row.addWidget(self.volume)
        return row

    def _tools(self, with_export: bool = True) -> QHBoxLayout:
        er = QHBoxLayout()
        er.setSpacing(th.GAP)
        er.addWidget(self.trim)
        er.addWidget(self.btn_crop)
        er.addWidget(self.subs_box)
        er.addWidget(self.btn_reset)
        er.addStretch(1)
        if with_export:
            er.addWidget(self.progress)
            er.addWidget(self.export_box)
        return er

    def _box(self, obj: str, margins=(16, 12, 16, 12), spacing=12, kind=QVBoxLayout):
        f = QFrame()
        f.setObjectName(obj)
        lay = kind(f)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return f, lay

    # All three compositions keep the picture clean: the video sits in viewfinder brackets and every
    # control lives on HUD panels placed outside it, locked to the picture's edges.

    def _panel(self, kind=QHBoxLayout, margins=(14, 10, 14, 10), spacing=10):
        return self._box("hudPanel", margins, spacing, kind)

    def _stage(self, margins):
        from .compose import Stage
        self.view.set_frame("brackets")
        return Stage(self.view, self.view.video_rect, margins=margins)

    # Layout (rebuilt from scratch, user asked): plain rows, nothing is positioned by hand.
    #   header            - back, title, Folder / Delete
    #   picture           - takes all the height that is left, the video is centered in it
    #   transport bar     - stuck to the bottom, full page width
    #   tools bar         - stuck to the bottom, full page width; when the page gets narrow its controls
    #                       move to more lines instead of being squeezed or cut (see ToolsBar)
    def _compose_bars(self) -> QWidget:
        body = QWidget()
        v = QVBoxLayout(body)
        P = th.SHADOW_PAD  # the page margin is P smaller, the room is kept here for the bars' shadows
        v.setContentsMargins(P, 0, P, P)
        v.setSpacing(10)
        v.addLayout(self._header())
        self.view.set_frame("brackets")
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        v.addWidget(self.view, 1)
        v.addWidget(self.error)
        tp, tl = self._panel(margins=(10, 8, 14, 8))
        tl.addLayout(self._transport())
        v.addWidget(tp)
        self._mix_dir("inline")
        self.progress.setFixedWidth(140)
        self.tools_bar = ToolsBar([self.trim, (self.btn_crop, self.subs_box)], self.mix_row, [self.progress, self.export_box], self._mix_dir)
        v.addWidget(self.tools_bar)
        return body

    # ---------- loading ----------
    def load(self, entry: Entry):
        if self.subs_busy and self._subs_src != entry.path:
            self._subs_stop()
        self.entry = entry
        self.error.hide()
        self.title.setText(entry.path.name)
        info = entry.info
        bits = [when_text(entry.mtime), size_text(entry.size)]
        if info:
            bits += [b for b in (media.human_time(info.duration), info.resolution,
                                 f"{info.fps:g} fps" if info.fps else "",
                                 f"{info.vcodec.upper()} {info.bitrate_kbps // 1000 if info.bitrate_kbps >= 1000 else info.bitrate_kbps}"
                                 f"{' Mbps' if info.bitrate_kbps >= 1000 else ' kbps'}" if info.vcodec else "") if b]
        self.meta.setText("  ·  ".join(bits))
        self._crop_saved = None
        self.crop_box.setCurrentIndex(0)
        self._env_job.stop()
        self._env_job = EnvelopeJob()
        self._clear_extras()
        self.track_map = self._detect_tracks(info)
        for sl in self.mix_sliders.values():
            sl.blockSignals(True)
            sl.setValue(100)
            sl.blockSignals(False)
        for lab in self.mix_labels.values():
            lab.setText("100%")
        multi = bool(self.track_map)
        self.mix_row.setVisible(multi)
        for role in self.mix_sliders:
            getattr(self, f"_mixbox_{role}").setVisible(role in self.track_map)
        self._mix_before_mute = {}
        self._subs_load(entry)
        url = QUrl.fromLocalFile(str(entry.path))
        if self.player.source() != url:
            self.timeline.set_duration(0)  # until the length of this clip is known
        self.player.setSource(url)
        for role, idx in self.track_map.items():
            if role == "system":
                continue
            out = QAudioOutput(self)
            pl = QMediaPlayer(self)
            pl.setAudioOutput(out)
            pl.setSource(url)
            pl.tracksChanged.connect(lambda pl=pl, idx=idx: self._set_track(pl, idx))
            self.extra[role] = (pl, out)
        self._follow_output()
        self._apply_volumes()
        self.envelopes = {}
        for role, idx in self.track_map.items():
            run_bg(track_envelope, self._env_job, entry.path, idx,
                   on_done=lambda env, role=role, path=entry.path: self._envelope_ready(path, role, env),
                   on_error=lambda msg: log.debug("Level envelope failed: %s", msg))
        self.player.play()
        self.setFocus()

    # ---------- multi-track audio ----------
    @staticmethod
    def _detect_tracks(info) -> dict[str, int]:
        """Recordings have: 0 = mix, 1 = system, 2 = microphone, 3 = Discord"""
        if not info or len(info.audio_tracks) < 3:
            return {}
        titles = [t.lower() for t in info.audio_tracks]
        roles: dict[str, int] = {}
        for idx, t in enumerate(titles):
            if t.startswith("system"):
                roles["system"] = idx
            elif t.startswith("mic"):
                roles["mic"] = idx
            elif t.startswith("discord"):
                roles["discord"] = idx
        if "system" not in roles:  # untitled tracks: use the fixed layout
            roles = {"system": 1, "mic": 2}
            if len(titles) >= 4:
                roles["discord"] = 3
        return roles

    def _follow_output(self):
        """The sound goes to the device that is the default one now, not to the one from the start of the program"""
        dev = QMediaDevices.defaultAudioOutput()
        for out in (self.audio, *(o for _, o in self.extra.values())):
            if out.device() != dev:
                out.setDevice(dev)

    def _set_track(self, pl: QMediaPlayer, idx: int):
        if idx < len(pl.audioTracks()):
            pl.setActiveAudioTrack(idx)

    def _tracks_ready(self):
        if "system" in self.track_map:
            self._set_track(self.player, self.track_map["system"])

    def _mix_changed(self, role: str, v: int):
        self.mix_labels[role].setText(f"{v}%")
        self._apply_volumes()

    def _envelope_ready(self, path: Path, role: str, env: list[float]):
        if env and self.entry and self.entry.path == path:
            self.envelopes[role] = env

    def _update_meters(self):
        playing = self.player.playbackState() == QMediaPlayer.PlayingState
        i = self.player.position() // ENV_STEP_MS
        master = 0.0
        for role, sl in self.mix_sliders.items():
            env = self.envelopes.get(role)
            if env is None:
                sl.set_level(None)
                continue
            v = env[i] * sl.value() / 100 if playing and 0 <= i < len(env) else 0.0
            master = max(master, v)
            sl.set_level(v)
        if self.envelopes:
            self.volume.set_level(0.0 if self.audio.isMuted() else master * self.volume.value() / 100)

    def showEvent(self, e):
        super().showEvent(e)
        self.meter_timer.start(50)
        self._fix_tool_widths()

    def _fix_tool_widths(self):
        """Crop and Subtitles get one width up front (the longest Subtitles label, its progress included), so
        they never change size when a mode is picked or recognition runs (user asked)"""
        crop = [tr("Crop")]
        subs = [tr("Subtitles"), f"{tr('Subtitles')} · 100%"]
        w = 0
        for b, texts in ((self.btn_crop, crop), (self.btn_subs, subs)):
            cur = b.text()
            for t in texts:
                b.setText(t)
                w = max(w, b.sizeHint().width())
            b.setText(cur)
        for b in (self.btn_crop, self.btn_subs):  # one width for both, the line reads as a pair
            b.setFixedWidth(w)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.meter_timer.stop()

    def _mix_mute(self, role: str):
        sl = self.mix_sliders[role]
        if sl.value() > 0:
            self._mix_before_mute[role] = sl.value()
            sl.setValue(0)
        else:
            sl.setValue(self._mix_before_mute.pop(role, 100) or 100)

    def _apply_volumes(self):
        master = self.volume.value() / 100
        if self.track_map:
            self.audio.setVolume(min(1.0, master * self.mix_sliders["system"].value() / 100))
        else:
            self.audio.setVolume(master)
        for role, (_pl, out) in self.extra.items():
            out.setVolume(min(1.0, master * self.mix_sliders[role].value() / 100))
            out.setMuted(self.audio.isMuted())

    def _mirror_state(self, st):
        for pl, _ in self.extra.values():
            if st == QMediaPlayer.PlayingState:
                pl.setPosition(self.player.position())
                pl.play()
            elif st == QMediaPlayer.PausedState:
                pl.pause()
            else:
                pl.stop()

    def _sync_extras(self):
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        pos = self.player.position()
        for pl, _ in self.extra.values():
            if abs(pl.position() - pos) > 150:
                pl.setPosition(pos)

    def _set_pos(self, ms: int):
        self.player.setPosition(ms)
        for pl, _ in self.extra.values():
            pl.setPosition(ms)

    def _clear_extras(self):
        for pl, out in self.extra.values():
            pl.stop()
            pl.setSource(QUrl())
            pl.deleteLater()
            out.deleteLater()
        self.extra = {}

    def _mix_values(self) -> dict[int, float] | None:
        if not self.track_map:
            return None
        """Always the separate tracks (system + mic + Discord), the same sum the editor plays: track 1 (the OBS
        mix) has no Discord, so exporting it silently dropped Discord (user report 2026-12-17)"""
        vols = {role: self.mix_sliders[role].value() / 100 for role in self.track_map}
        return {self.track_map[r]: v for r, v in vols.items()}

    def _mix_changed_by_user(self) -> bool:
        return any(self.mix_sliders[r].value() != 100 for r in self.track_map)

    def unload(self):
        """Stops playback and frees the file, or Windows does not let it be renamed or deleted from the gallery.
        A running recognition goes on, the marks come back when the same clip is opened again"""
        if self.entry and self.timeline.duration:
            self._trim_kept = (self.entry.path, self.timeline.in_ms, self.timeline.out_ms)
        self.timeline.set_duration(0)
        self._env_job.stop()
        self._clear_extras()
        self.player.stop()
        self.player.setSource(QUrl())

    def release(self):
        """The same before deleting the clip and on exit: nothing may read the file any more"""
        self._subs_stop()
        self.unload()

    def _back(self):
        self.player.pause()
        self.backRequested.emit()

    # ---------- transport ----------
    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.timeline.is_trimmed() and not (self.timeline.in_ms <= self.player.position() < self.timeline.out_ms - 100):
                self._set_pos(self.timeline.in_ms)
            self.player.play()

    def _seek(self, ms: int):
        self._set_pos(ms)

    def _duration(self, ms: int):
        self.timeline.set_duration(ms)
        if ms and self._trim_kept and self.entry and self._trim_kept[0] == self.entry.path:
            self.timeline.set_range(*self._trim_kept[1:])
        self._update_sel()
        self._position(self.player.position())

    def _position(self, ms: int):
        self.timeline.set_position(ms)
        self.view.subs.set_time(ms / 1000)
        self.time.setText(f"{media.human_time(ms / 1000)} / {media.human_time(self.player.duration() / 1000)}")
        if (self.timeline.is_trimmed() and self.player.playbackState() == QMediaPlayer.PlayingState
                and ms >= self.timeline.out_ms):
            self._set_pos(self.timeline.in_ms)  # loop the selection while previewing

    def _state(self, st):
        set_svg_icon(self.btn_play, "pause" if st == QMediaPlayer.PlayingState else "play", "accent_text", 18)

    def _error(self, _err, text):
        self.error.setText(tr("Cannot play this file: {e}").format(e=text))
        self.error.show()
        if not self.timeline.duration and self.entry and self.entry.info:
            self._duration(int(self.entry.info.duration * 1000))  # ffmpeg can still cut and convert it

    def _toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self._apply_volumes()
        set_svg_icon(self.btn_mute, "mute" if self.audio.isMuted() else "volume")
        self.btn_mute.setToolTip(tr("Unmute") if self.audio.isMuted() else tr("Mute"))

    # ---------- trimming ----------
    def mark_in(self):
        pos, end = self.player.position(), self.timeline.out_ms
        self.timeline.set_range(pos, end if end > pos else self.timeline.duration)  # a start after the end: up to the end
        self._update_sel()

    def mark_out(self):
        start, pos = self.timeline.in_ms, self.player.position()
        self.timeline.set_range(start if start < pos else 0, pos)  # an end before the start: from the beginning
        self._update_sel()

    def _reset(self):
        self.timeline.set_range(0, self.timeline.duration)
        self.crop_box.setCurrentIndex(0)
        for sl in self.mix_sliders.values():
            sl.setValue(100)
        self._update_sel()

    def _set_in_sec(self, sec: float):
        ms = int(round(sec * 1000))
        if self.timeline.duration:
            ms = min(max(0, ms), self.timeline.out_ms - 200)
            self.timeline.set_range(ms, self.timeline.out_ms)
            self._set_pos(self.timeline.in_ms)
        self._update_sel()

    def _set_out_sec(self, sec: float):
        ms = int(round(sec * 1000))
        if self.timeline.duration:
            ms = max(min(self.timeline.duration, ms), self.timeline.in_ms + 200)
            self.timeline.set_range(self.timeline.in_ms, ms)
            self._set_pos(self.timeline.out_ms)
        self._update_sel()

    def _range_changed(self, *_):
        self._update_sel()

    def _update_sel(self):
        a, b = self.timeline.in_ms / 1000, self.timeline.out_ms / 1000
        self.edit_in.set_value(a)
        self.edit_out.set_value(b)
        self.sel_len.setText(fmt_time(b - a))

    def _crop_tip(self):
        i = self.crop_box.currentIndex()
        on = ASPECTS[i][2] is not None
        self.btn_crop.setChecked(on)
        set_svg_icon(self.btn_crop, "crop", "accent_text" if on else "text")
        self.btn_crop.setText(tr("Crop"))  # the mode is not shown on the button (user asked), see the tooltip
        self.btn_crop.setToolTip(tr("Crop: {mode}").format(mode=tr(ASPECTS[i][1]))
                                 + (tr(". Drag the frame on the video, drag corners to resize") if on else ""))
        if 0 <= i < len(self.crop_actions):
            self.crop_actions[i].setChecked(True)

    def _crop_clicked(self):
        if ASPECTS[self.crop_box.currentIndex()][2] is not None:  # on -> off, keep what was set
            self._crop_saved = (self.crop_box.currentIndex(), QRectF(self.view.crop.rect))
            self.crop_box.setCurrentIndex(0)
        elif self._crop_saved is not None:  # off -> the crop that was there before
            i, rect = self._crop_saved
            self._crop_restoring = True
            self.crop_box.setCurrentIndex(i)
            self._crop_restoring = False
            self.view.crop.aspect = ASPECTS[i][2] or 0.0
            self.view.crop.rect = QRectF(rect)
            self.view.crop.update()
            if self.view.crop.on_change:
                self.view.crop.on_change()
        else:  # off -> Free over the whole picture
            self.crop_box.setCurrentIndex(1)
        self._crop_tip()  # the click toggled the checkable button; put it back to the real state

    def _crop_open_menu(self):
        self.crop_menu.popup(self.btn_crop.mapToGlobal(QPoint(0, self.btn_crop.height() + 2)))

    def _crop_changed(self, i: int):
        key, _, aspect = ASPECTS[i]
        on = aspect is not None
        self._crop_tip()
        self.view.crop.setVisible(on)
        if on and not self._crop_restoring:
            self.view.crop.set_aspect(aspect)  # a preset picked: the largest part of the picture

    # ---------- export ----------
    def _export_or_cancel(self):
        if self.exporting:
            if self._cancel:
                self._cancel.set()
            return
        if not self.entry:
            return
        if not self.timeline.duration:
            self.toast.show_message(tr("The clip is still loading"), "warn")
            return
        cfg = oc.load_config()
        try:
            out_dir = oc.edits_dir(cfg)
        except OSError as e:
            self.toast.show_message(tr("Export failed: {e}").format(e=e), "error")
            return
        start, end = self.timeline.in_ms / 1000, self.timeline.out_ms / 1000
        name = naming.render(cfg.get("naming", {}).get("edited", naming.DEFAULT_EDIT), datetime.now(),
                             end - start, self.entry.path.stem, naming.DEFAULT_EDIT)
        dst = media.unique_path(out_dir / f"{name}.mp4")
        crop = self.view.crop.crop() if self.view.crop.isVisible() else None
        precise = bool(cfg["gui"].get("precise_cut", True))  # set in Settings
        mix = self._mix_values()
        preset = self.export_preset
        src_kbps = self._src_kbps()
        info = self.entry.info
        cw, ch = (crop.even().w, crop.even().h) if crop else ((info.width, info.height) if info else (0, 0))
        if preset == "discord" and media.discord_plan(media.discord_kbps(end - start, src_kbps), cw, ch,
                                                      info.fps if info else 0) is None:
            self.toast.show_message(tr("Too long for Discord: even 480p would look bad, shorten the clip"), "warn")
            return
        subs = self._subs_for_export(start, end, crop)
        if (not self.timeline.is_trimmed() and crop is None and not self._mix_changed_by_user() and subs is None
                and preset == "original"):
            self.toast.show_message(tr("Nothing to export: set start/end, a crop or audio volumes"), "warn")
            return
        self._cancel = threading.Event()
        self.exporting = True
        self._export_progress(0.0)
        self.player.pause()
        src = self.entry.path
        log.info("Exporting %s [%s - %s]%s%s", src.name, media.human_time(start), media.human_time(end),
                 f" crop {crop.w}x{crop.h}" if crop else "", " + subtitles" if subs else "")
        self.btn_export_more.setEnabled(False)
        run_bg(media.export_clip, src, dst, start, end, crop, precise, mix=mix, subs=subs, preset=preset, src_kbps=src_kbps,
               progress=self.exportProgress.emit, cancel=self._cancel,
               on_done=self._exported, on_error=self._export_failed)

    def _export_finished(self):
        self.exporting = False
        try:
            (subtitles.SUBS_DIR / "export.ass").unlink()  # the burned-in text is not kept on disk
        except OSError:
            pass
        self.btn_export.set_progress(-1)
        self.btn_export.setMinimumWidth(0)
        self.btn_export_more.setEnabled(True)
        self._export_label()

    def _export_progress(self, f: float):
        """Progress is drawn inside the Export button with a percent (user asked), the button cancels"""
        if not self.exporting:
            return
        if f <= 0:  # keep one width while the percent changes
            self.btn_export.setText(f"{tr('Cancel')} · 100%")
            self.btn_export.setMinimumWidth(self.btn_export.sizeHint().width())
        self.btn_export.set_progress(f)
        self.btn_export.setText(f"{tr('Cancel')} · {int(f * 100)}%")

    def _export_presets(self) -> list[tuple[str, str]]:
        return [("original", tr("Original quality")),
                ("1080p", "1080p"),
                ("720p", "720p"),
                ("discord", tr("Discord (up to 20 MB)"))]

    def _src_kbps(self) -> int:
        info = self.entry.info if self.entry else None
        if not info or info.duration <= 0:
            return 0
        return int(self.entry.size * 8 / 1000 / info.duration)

    def _size_text(self, n: int) -> str:
        mb = n / 1024 / 1024
        if mb >= 1024:
            return f"≈ {mb / 1024:.1f} {tr('GB')}"
        return f"≈ {mb:.1f} {tr('MB')}" if mb < 10 else f"≈ {mb:.0f} {tr('MB')}"

    def _export_label(self):
        short = {"1080p": "1080p", "720p": "720p", "discord": "Discord"}.get(self.export_preset)
        self.btn_export.setText(f"{tr('Export')} · {short}" if short else tr("Export"))
        self.btn_export.setToolTip(tr("Save the selected part as a new clip") + "\n"
                                   + dict(self._export_presets())[self.export_preset])

    def _export_open_menu(self):
        m = self.export_menu
        m.clear()
        info = self.entry.info if self.entry else None
        dur = max(0.0, (self.timeline.out_ms - self.timeline.in_ms) / 1000)
        sizes = {k: self._size_text(media.estimate_size(k, dur, self.entry.size, info.duration))
                 if info and info.duration > 0 and dur > 0 else "" for k, _ in self._export_presets()}
        # sizes on the left, padded with hair spaces so the names line up
        fm = m.fontMetrics()
        wmax = max(fm.horizontalAdvance(s) for s in sizes.values())
        pad = max(1, fm.horizontalAdvance("\u200a"))
        for key, text in self._export_presets():
            s = sizes[key]
            if s:
                text = s + "\u200a" * ((wmax - fm.horizontalAdvance(s)) // pad) + "    " + text
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(key == self.export_preset)
            a.triggered.connect(lambda _=False, k=key: self._export_set_preset(k))
        m.popup(self.btn_export.mapToGlobal(QPoint(0, self.btn_export.height() + 2)))

    def _export_set_preset(self, key: str):
        self.export_preset = key
        oc.save_user_settings({"gui": {"export_preset": key}})
        self._export_label()

    def _exported(self, dst: Path):
        self._export_finished()
        log.info("Exported %s", dst.name)
        self.store.rescan()
        self.toast.show_message(tr("Saved {name}").format(name=dst.name), "ok", tr("Open"), lambda: self.openPath.emit(dst))

    def _export_failed(self, msg: str):
        self._export_finished()
        if self._cancel and self._cancel.is_set():
            self.toast.show_message(tr("Export cancelled"), "warn")
        else:
            log.error("Export failed: %s", msg)
            self.toast.show_message(tr("Export failed, see the log") if msg.startswith("ffmpeg export failed")
                                    else tr("Export failed: {e}").format(e=tr_error(msg)), "error")

    def cancel_export(self):
        if self._cancel:
            self._cancel.set()

    # ---------- subtitles from speech ----------
    def _subs_roles(self) -> list[str]:
        return [r for r in subtitles.SPEAKERS if r in self.track_map]

    @staticmethod
    def _subs_settings() -> tuple[str, list[str]]:
        g = oc.load_config().get("gui", {})
        lang = g.get("subs_lang", "auto")
        srcs = g.get("subs_sources", list(subtitles.SPEAKERS))
        return (lang if lang in ("auto", "ru", "en") else "auto"), [r for r in srcs if r in subtitles.SPEAKERS]

    def _subs_load(self, entry: Entry):
        self.subs_box.setVisible(bool(self._subs_roles()))
        self.view.subs.set_layouts(oc.load_config().get("gui", {}).get("subs_layouts"))
        self.view.subs.set_on_layout(self._subs_layout_changed)
        cached = subtitles.load_cached(entry.path) if self._subs_roles() else None
        self.subs_cues, self.subs_on = cached if cached else ([], False)
        self.subs_on = self.subs_on and bool(self.subs_cues)
        self.view.subs.set_cues(self.subs_cues)
        self._subs_ui()

    def _subs_ui(self):
        on = self.subs_on and bool(self.subs_cues)
        self.view.subs.setVisible(on)
        self.btn_subs.setChecked(on or self.subs_busy)
        set_svg_icon(self.btn_subs, "cc", "accent_text" if (on or self.subs_busy) else "text")
        if self.subs_busy:
            pct = self._subs_pct
            self.btn_subs.setText(f"{tr('Subtitles')} · {pct}%" if pct >= 0 else f"{tr('Subtitles')} · …")
            self.btn_subs.setToolTip(self._subs_stage_text())
        else:
            self.btn_subs.setText(tr("Subtitles"))
            self.btn_subs.setToolTip(
                tr("Subtitles are on and will be burned into the export. Click to hide them") if on else
                tr("Subtitles are hidden. Click to show them") if self.subs_cues else
                tr("Subtitles from speech: click to recognise the mic, Discord and system sound"))

    _subs_pct = -1

    def _subs_stage_text(self) -> str:
        return {"install": tr("Installing speech recognition…"),
                "download": tr("Downloading the speech model…"),
                "load": tr("Loading the speech model…"),
                "cuda": tr("Recognising speech on the GPU…"),
                "cpu": tr("Recognising speech on the CPU (slower)…")}.get(self._subs_stage, tr("Recognising speech…"))

    def _subs_clicked(self):
        if self.subs_busy:
            self._subs_open_menu()
        elif not self.subs_cues:
            self._subs_ui()  # the click toggled the checkable button; put it back to the real state
            self._subs_run()
        else:
            self._subs_toggle(not self.subs_on)  # shown again where the user left them (layout in settings)

    def _subs_open_menu(self):
        self._subs_ui()
        self._subs_build_menu()
        self.subs_menu.popup(self.btn_subs.mapToGlobal(QPoint(0, self.btn_subs.height() + 2)))

    def _subs_layout_changed(self, group: str, layout: dict):
        oc.save_user_settings({"gui": {"subs_layouts": {group: layout}}})

    def _subs_build_menu(self):
        m = self.subs_menu
        m.clear()
        if self.subs_busy:
            m.addAction(tr("Stop recognition"), self._subs_stop)
        else:
            m.addAction(tr("Recognise again") if self.subs_cues else tr("Recognise speech"), self._subs_run)
        show = m.addAction(tr("Show on the video and burn into the export"))
        show.setCheckable(True)
        show.setChecked(self.subs_on and bool(self.subs_cues))
        show.setEnabled(bool(self.subs_cues))
        show.toggled.connect(self._subs_toggle)
        ed = m.addAction(tr("Edit text…"), self._subs_edit)
        ed.setEnabled(bool(self.subs_cues) and not self.subs_busy)
        lang, srcs = self._subs_settings()
        # only Whisper takes a language, the other models find it out themselves
        fixed = subtitles.engine(self._subs_model()) != "whisper"
        m.addSection(tr("Speech language (this model detects it itself)") if fixed else tr("Speech language"))
        grp = QActionGroup(m)
        for key, text in (("auto", tr("Detect automatically")), ("ru", tr("Russian")), ("en", tr("English"))):
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(key == ("auto" if fixed else lang))
            a.setEnabled(not fixed)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key, t=text: self._subs_set_lang(k, t))
        m.addSection(tr("Speech model"))
        cur = self._subs_model()
        grp = QActionGroup(m)
        for key, info in subtitles.MODELS.items():
            a = m.addAction(info["title"])
            a.setCheckable(True)
            a.setChecked(key == cur)
            grp.addAction(a)
            if not (subtitles.model_ready(key) and subtitles.installed(key)):  # greyed out (user asked)
                a.setEnabled(False)
                a.setToolTip(tr("Not downloaded. Download it in Settings > Advanced"))
            a.triggered.connect(lambda _=False, k=key: self._subs_set_model(k))
        m.addSection(tr("Voices"))
        for role, text in (("mic", tr("Mic (me)")), ("discord", tr("Discord")), ("system", tr("System sound"))):
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(role in srcs)
            a.setEnabled(role in self.track_map)
            a.toggled.connect(lambda on, r=role: self._subs_source(r, on))

    def _subs_set_lang(self, key: str, name: str):
        """Like the model: ready subtitles stay until the user recognises again (they may be edited by hand)"""
        if key == self._subs_settings()[0]:
            return
        oc.save_user_settings({"gui": {"subs_lang": key}})
        if self.subs_busy:
            self.toast.show_message(tr("Speech language: {name}, from the next recognition on").format(name=name), "info")
        elif self.subs_cues:
            self.toast.show_message(tr("Speech language: {name}. The current subtitles were not changed").format(name=name),
                                    "info", tr("Recognise again"), self._subs_run)

    @staticmethod
    def _subs_model() -> str:
        key = oc.load_config().get("gui", {}).get("subs_model")
        return key if key in subtitles.MODELS else subtitles.DEFAULT_MODEL

    def _subs_set_model(self, key: str):
        """Same setting as Settings > Advanced. Ready subtitles stay (they may be edited by hand), so
        recognising again is offered, not started"""
        if key == self._subs_model():
            return
        oc.save_user_settings({"gui": {"subs_model": key}})
        name = subtitles.MODELS[key]["title"]
        if self.subs_busy:
            self.toast.show_message(tr("{name} will be used for the next recognition").format(name=name), "info")
        elif self.subs_cues:
            self.toast.show_message(tr("{name} selected. The current subtitles were not changed").format(name=name),
                                    "info", tr("Recognise again"), self._subs_run)

    def _subs_source(self, role: str, on: bool):
        _, srcs = self._subs_settings()
        srcs = [r for r in subtitles.SPEAKERS if (r == role and on) or (r != role and r in srcs)]
        oc.save_user_settings({"gui": {"subs_sources": srcs}})

    def _subs_toggle(self, on: bool):
        self.subs_on = on
        if self.entry:
            subtitles.save_cached(self.entry.path, self.subs_cues, on)
        self._subs_ui()

    def _subs_run(self):
        if not self.entry or self.subs_busy:
            return
        lang, srcs = self._subs_settings()
        tracks = {r: self.track_map[r] for r in srcs if r in self.track_map}
        if not tracks:
            self.toast.show_message(tr("Turn on at least one source: Mic, Discord or System sound"), "warn")
            return
        subtitles.set_model(self._subs_model())
        key = subtitles.current_model()
        if not subtitles.installed(key) or not subtitles.model_ready(key):
            m = subtitles.MODELS[key]
            size = m["bytes"] + (0 if subtitles.installed(key) else subtitles.ENGINE_BYTES[m["engine"]])
            ans = QMessageBox.question(
                self, tr("Subtitles"),
                tr("Speech is recognised on this PC, nothing is sent anywhere. The model {name} is not downloaded "
                   "yet (about {gb} GB, the model can be changed in Settings > Advanced). Download now?")
                .format(name=m["title"], gb=f"{size / 1e9:.1f}"))
            if ans != QMessageBox.Yes:
                return
        src = self.entry.path
        cancel = threading.Event()
        self._subs_cancel, self._subs_src = cancel, src
        self.subs_busy, self._subs_stage, self._subs_pct = True, "", -1
        self._subs_ui()
        ff = media.ffmpeg_exe()
        emit = self.subsProgress.emit
        log.info("Recognising speech in %s: %s, language %s", src.name, ", ".join(tracks), lang)

        def job():
            if not subtitles.installed(key):
                emit(-1.0, "install")
                subtitles.install(cancel=cancel, key=key)
            return subtitles.transcribe(src, tracks, ff, None if lang == "auto" else lang,
                                        progress=emit, cancel=cancel)
        run_bg(job, on_done=lambda cues: self._subs_done(src, cancel, cues),
               on_error=lambda msg: self._subs_failed(src, cancel, msg))

    def _subs_progress(self, frac: float, stage: str):
        if not self.subs_busy:
            return
        if stage != self._subs_stage:
            if stage in ("install", "download") or (stage == "cpu" and self._subs_stage in ("cuda", "load")):
                self.toast.show_message(self._subs_stage_text_for(stage), "info")
            self._subs_stage = stage
        self._subs_pct = int(frac * 100) if frac >= 0 else -1
        self._subs_ui()

    def _subs_stage_text_for(self, stage: str) -> str:
        old, self._subs_stage = self._subs_stage, stage
        try:
            return self._subs_stage_text()
        finally:
            self._subs_stage = old

    def _subs_stop(self):
        if self._subs_cancel:
            self._subs_cancel.set()
        self.subs_busy = False
        self._subs_cancel = None
        self._subs_ui()

    def _subs_done(self, src: Path, cancel: threading.Event, cues: list):
        if cancel.is_set():
            return
        self.subs_busy, self._subs_cancel = False, None
        log.info("Subtitles: %d lines in %s", len(cues), src.name)
        if cues:  # nothing found this time: the lines from before (and their corrections) stay
            subtitles.save_cached(src, cues, True)
        if cues and self.entry and self.entry.path == src:
            self.subs_cues, self.subs_on = cues, True
            self.view.subs.set_cues(cues)
        self._subs_ui()
        if cues:
            self.toast.show_message(tr("Subtitles ready: {n} lines").format(n=len(cues)), "ok")
        else:
            self.toast.show_message(tr("No speech found in the clip"), "warn")

    def _subs_failed(self, src: Path, cancel: threading.Event, msg: str):
        if cancel.is_set():
            self.toast.show_message(tr("Recognition stopped"), "warn")
            return
        self.subs_busy, self._subs_cancel = False, None
        self._subs_ui()
        log.error("Speech recognition failed: %s", msg)
        self.toast.show_message(tr("Speech recognition failed, see the log"), "error")

    def _subs_edit(self):
        if not self.entry or not self.subs_cues:
            return
        dlg = SubtitleEditor(self, self.subs_cues, lambda sec: self._set_pos(int(sec * 1000)))
        dlg.exec()
        self.subs_cues = [c for c in self.subs_cues if c.text.strip()]
        subtitles.save_cached(self.entry.path, self.subs_cues, self.subs_on)
        self.view.subs.set_cues(self.subs_cues)
        self._subs_ui()

    def _subs_for_export(self, start: float, end: float, crop) -> Path | None:
        """Writes the .ass for the export, or None when subtitles are off or have no line in [start, end]"""
        if not (self.subs_on and self.subs_cues):
            return None
        if crop is not None:
            c = crop.even()
            w, h = c.w, c.h
        else:
            sr = self.view.scene_.sceneRect()
            info = self.entry.info if self.entry else None
            w = (info.width if info and info.width else int(sr.width())) or 1920
            h = (info.height if info and info.height else int(sr.height())) or 1080
        ass = subtitles.SUBS_DIR / "export.ass"
        n = subtitles.write_ass(self.subs_cues, ass, w, h, start, end, layouts=self.view.subs.layouts,
                                measure=subs_measure)
        return ass if n else None

    # ---------- misc ----------
    def _delete(self):
        if self.entry and delete_entries(self, self.store, [self.entry], before=self.release):
            self.backRequested.emit()

    def keyPressEvent(self, e):
        k = e.key()
        vk = e.nativeVirtualKey()  # the letters by their place on the keyboard: the layout may be Russian
        step = 1000 if e.modifiers() & Qt.ShiftModifier else 5000
        if k == Qt.Key_Space:
            self.toggle()
        elif k == Qt.Key_Left:
            self._set_pos(max(0, self.player.position() - step))
        elif k == Qt.Key_Right:
            self._set_pos(min(self.player.duration(), self.player.position() + step))
        elif k == Qt.Key_I or vk == 0x49:
            self.mark_in()
        elif k == Qt.Key_O or vk == 0x4F:
            self.mark_out()
        elif k == Qt.Key_Escape:
            self._back()
        else:
            super().keyPressEvent(e)


class SubtitleEditor(QDialog):
    """Table of the recognised lines: fix the text in place, delete lines, click a time to jump there.
    Several selected lines are copied or edited together; with no selection these two take every line"""

    def __init__(self, parent, cues: list, seek):
        super().__init__(parent)
        self.setWindowTitle(tr("Subtitles"))
        self.resize(760, 520)
        self.cues = cues
        self.seek = seek
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)
        hint = QLabel(tr("Double-click a line to fix the text, or select several (Ctrl, Shift, Ctrl+A) to copy "
                         "or edit them together. Click a time to jump there. An empty line is removed"))
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.table = QTableWidget(len(cues), 3)
        self.table.setHorizontalHeaderLabels([tr("Time"), tr("Voice"), tr("Text")])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        names = {"mic": tr("Mic (me)"), "discord": tr("Discord"), "system": tr("System sound")}
        for i, c in enumerate(cues):
            for col, text in enumerate((fmt_time(c.start), names.get(c.who, c.who), c.text)):
                it = QTableWidgetItem(text)
                if col < 2:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if col == 1 and c.who == "discord":
                    it.setForeground(QColor(th.theme.c["accent"]))
                self.table.setItem(i, col, it)
        c = th.theme.c  # without this the table takes the colors of Windows, white in a dark theme
        self.table.setStyleSheet(
            f"QTableWidget {{ background: {c['surface2']}; color: {c['text']}; gridline-color: {c['border']}; "
            f"border: 1px solid {c['border']}; selection-background-color: {c['accent']}; "
            f"selection-color: {c['accent_text']}; }}"
            f"QTableWidget::item:selected {{ background: {c['accent']}; color: {c['accent_text']}; }}"
            f"QHeaderView {{ background: {c['surface2']}; }}"
            f"QHeaderView::section {{ background: {c['surface2']}; color: {c['muted']}; border: none; "
            f"border-bottom: 1px solid {c['border']}; padding: 4px; }}")
        self.table.itemChanged.connect(self._changed)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.table.installEventFilter(self)  # the table takes Ctrl+C and F2 for a single cell
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.cellClicked.connect(lambda r, col: col == 0 and self.seek(self.cues[r].start))
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.btn_copy = _tool_button("copy", tr("Copy"), tr("Copy the text of the selected lines, or of all lines "
                                                            "if none is selected (Ctrl+C)"))
        self.btn_copy.clicked.connect(self._copy)
        self.btn_edit = _tool_button("edit", tr("Edit"), tr("Edit the selected lines together, or all lines "
                                                            "if none is selected (F2)"))
        self.btn_edit.clicked.connect(self._edit)
        self.btn_del = _tool_button("delete", tr("Delete line"), tr("Delete the selected lines (Del)"))
        self.btn_del.clicked.connect(self._delete)
        for b in (self.btn_copy, self.btn_edit, self.btn_del):
            b.setAutoDefault(False)  # Enter in the table must not press them
        self.note = QLabel()
        self.note.setObjectName("muted")
        close = QPushButton(tr("Done"))
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        row.addWidget(self.btn_copy)
        row.addWidget(self.btn_edit)
        row.addWidget(self.btn_del)
        row.addWidget(self.note)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)

    def _changed(self, it: QTableWidgetItem):
        if it.column() == 2 and 0 <= it.row() < len(self.cues):
            self.cues[it.row()].text = it.text().strip()

    def _selected(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _show_selected(self):
        n = len(self._selected())
        self.note.setText(tr("Selected: {n}").format(n=n) if n > 1 else "")

    def _copy(self):
        rows = self._selected() or range(len(self.cues))
        lines = [t for t in (self.cues[r].text for r in rows) if t]
        if lines:
            QApplication.clipboard().setText("\n".join(lines))
            self.note.setText(tr("Lines copied: {n}").format(n=len(lines)))

    def _edit(self):
        rows = self._selected() or list(range(len(self.cues)))
        if len(rows) == 1:
            self.table.setCurrentCell(rows[0], 2)
            self.table.editItem(self.table.item(rows[0], 2))
        elif rows:
            dlg = SubtitleBulkEditor(self, [self.cues[r] for r in rows])
            if dlg.exec():
                for r, text in zip(rows, dlg.lines()):
                    self.table.item(r, 2).setText(text)  # _changed() puts it into the cue
            dlg.deleteLater()

    def _menu(self, pos: QPoint):
        if not self._selected():
            return
        m = QMenu(self)
        m.setAttribute(Qt.WA_DeleteOnClose)
        m.addAction(tr("Copy"), self._copy)
        m.addAction(tr("Edit"), self._edit)
        m.addAction(tr("Delete"), self._delete)
        m.popup(self.table.viewport().mapToGlobal(pos))

    def _delete(self):
        for r in reversed(self._selected()):
            self.table.removeRow(r)
            del self.cues[r]

    def eventFilter(self, obj, e):
        if obj is self.table and e.type() == QEvent.KeyPress:
            ctrl = e.modifiers() == Qt.ControlModifier
            vk = e.nativeVirtualKey()  # the letters by their place on the keyboard: the layout may be Russian
            if e.matches(QKeySequence.Copy) or (ctrl and vk == 0x43):
                self._copy()
                return True
            if ctrl and vk == 0x41:
                self.table.selectAll()
                return True
            if e.key() == Qt.Key_F2:
                self._edit()
                return True
        return super().eventFilter(obj, e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Delete and self.table.state() != QAbstractItemView.EditingState:
            self._delete()
        else:
            super().keyPressEvent(e)


class CueTextEdit(QPlainTextEdit):
    """Plain text where every line is one subtitle, with the subtitle's time in the left margin"""

    def __init__(self, cues: list, parent=None):
        super().__init__(parent)
        self.cues = cues
        self.gutter = QWidget(self)
        self.gutter.installEventFilter(self)
        self.setPlainText("\n".join(" ".join(c.text.split()) for c in cues))
        self.updateRequest.connect(lambda rect, dy: self.gutter.update())
        c = th.theme.c
        self.setStyleSheet(f"QPlainTextEdit {{ background: {c['surface2']}; color: {c['text']}; border: 1px solid "
                           f"{c['border']}; selection-background-color: {c['accent']}; "
                           f"selection-color: {c['accent_text']}; }}")

    def _fit_gutter(self):
        fm = self.fontMetrics()
        w = max(fm.horizontalAdvance(fmt_time(c.start)) for c in self.cues) + 20
        self.setViewportMargins(w, 0, 0, 0)
        r = self.contentsRect()
        self.gutter.setGeometry(r.left(), r.top(), w, r.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_gutter()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._fit_gutter()

    def eventFilter(self, obj, e):
        if obj is self.gutter and e.type() == QEvent.Paint:
            self._paint_gutter()
            return True
        return super().eventFilter(obj, e)

    def _paint_gutter(self):
        p = QPainter(self.gutter)
        p.setFont(self.font())
        h = self.fontMetrics().height()
        block = self.firstVisibleBlock()
        while block.isValid():
            top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
            if top > self.gutter.height():
                break
            i = block.blockNumber()
            cue = self.cues[i] if i < len(self.cues) else None  # a line too many has no time
            p.setPen(QColor(th.theme.c["accent" if cue and cue.who == "discord" else "muted"]))
            p.drawText(QRectF(0, top, self.gutter.width() - 10, h), Qt.AlignRight | Qt.AlignVCenter,
                       fmt_time(cue.start) if cue else "?")
            block = block.next()
        p.end()


class SubtitleBulkEditor(QDialog):
    """The text of several subtitles in one field. A line of text is a subtitle, so their number must stay"""

    def __init__(self, parent, cues: list):
        super().__init__(parent)
        self.setWindowTitle(tr("Edit lines: {n}").format(n=len(cues)))
        self.resize(720, 460)
        self.n = len(cues)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)
        hint = QLabel(tr("Each line is one subtitle, its time is on the left. Keep the number of lines. "
                         "An empty line removes the subtitle"))
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.edit = CueTextEdit(cues)
        self.edit.textChanged.connect(self._check)
        lay.addWidget(self.edit, 1)
        row = QHBoxLayout()
        self.note = QLabel()
        self.note.setObjectName("muted")
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton(tr("Apply"))
        self.btn_ok.setObjectName("primary")
        self.btn_ok.setToolTip("Ctrl+Enter")
        self.btn_ok.clicked.connect(self.accept)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(key), self, self.btn_ok.click)
        row.addWidget(self.note)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.btn_ok)
        lay.addLayout(row)
        self.edit.setFocus()
        self._check()

    def lines(self) -> list[str]:
        """The lines of the field; empty ones past the last subtitle (left by a paste) do not count"""
        out, block = [], self.edit.document().begin()
        while block.isValid():
            out.append(" ".join(block.text().split()))
            block = block.next()
        while len(out) > self.n and not out[-1]:
            out.pop()
        return out

    def _check(self):
        k = len(self.lines())
        self.btn_ok.setEnabled(k == self.n)
        self.note.setText("" if k == self.n else
                          tr("Lines now: {k}, needed: {n}").format(k=k, n=self.n))
