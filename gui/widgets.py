"""Small reusable widgets and background-task helpers"""
from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPropertyAnimation, QRect, QRectF, QRunnable, QSize, Qt,
                            QThreadPool, QTimer, Signal, Property)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider,
                               QSizePolicy, QVBoxLayout, QWidget)

from i18n import tr

from . import theme as th

log = logging.getLogger("screen_replay.widgets")

# ---------------------------------------------------------------------------
# background tasks
# ---------------------------------------------------------------------------


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn, args, kwargs, signals, handled):
        super().__init__()
        self.fn, self.args, self.kwargs, self.signals, self.handled = fn, args, kwargs, signals, handled

    def run(self):
        try:
            res = self.fn(*self.args, **self.kwargs)
        except Exception as e:  # noqa: BLE001
            if self.handled:
                traceback.print_exc()
            else:  # nobody shows it, the log is the only place
                log.exception("Background task failed")
            self.signals.failed.emit(str(e) or type(e).__name__)
        else:
            self.signals.done.emit(res)


_keep: set = set()


def run_bg(fn: Callable, *args, on_done: Callable[[Any], None] | None = None,
           on_error: Callable[[str], None] | None = None, pool: QThreadPool | None = None, **kwargs) -> None:
    """Runs fn in a worker thread; callbacks are delivered in the GUI thread"""
    sig = _Signals()
    _keep.add(sig)

    def finish(*_):
        _keep.discard(sig)

    if on_done:
        sig.done.connect(on_done)
    if on_error:
        sig.failed.connect(on_error)
    sig.done.connect(finish)
    sig.failed.connect(finish)
    (pool or QThreadPool.globalInstance()).start(_Task(fn, args, kwargs, sig, on_error is not None))


# ---------------------------------------------------------------------------
# widgets
# ---------------------------------------------------------------------------


class ToggleSwitch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def sizeHint(self):
        return QSize(44, 24)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on):  # noqa: N802
        super().setChecked(on)
        self._pos = 1.0 if on else 0.0
        self.update()

    def get_knob(self):
        return self._pos

    def set_knob(self, v):
        self._pos = v
        self.update()

    knob = Property(float, get_knob, set_knob)

    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        track = QColor(c["accent"]) if self.isChecked() else QColor(c["surface3"])
        if th.theme.s.get("kind") == "glass":  # monotone glass: a see-through track, the white knob shows the state
            dark = th.theme.name == "dark"
            if self.isChecked():
                track = QColor(255, 255, 255) if dark else QColor(c["accent"])
                track.setAlphaF(0.42 if dark else 0.78)
            else:
                track = th.glass_color("well")
        if not self.isEnabled():
            track.setAlpha(90)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + self._pos * (r.width() - d - 6)
        if th.theme.s.get("kind") == "glass":
            p.setPen(QPen(th.glass_color("outline"), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


class StatusDot(QWidget):
    def __init__(self, size=10, parent=None):
        super().__init__(parent)
        self._color = QColor("#888")
        self.setFixedSize(size + 8, size + 8)
        self._size = size
        self._pulse = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._pulsing = False

    def set_color(self, color: str, pulse: bool = False):
        self._color = QColor(color)
        if pulse and not self._pulsing:
            self._timer.start(50)
        elif not pulse:
            self._timer.stop()
            self._pulse = 0
        self._pulsing = pulse
        self.update()

    def _tick(self):
        self._pulse = (self._pulse + 0.04) % 1.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy, r = self.width() / 2, self.height() / 2, self._size / 2
        if self._pulsing:
            halo = QColor(self._color)
            halo.setAlphaF(0.45 * (1 - self._pulse))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            rr = r + 4 * self._pulse
            p.drawEllipse(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr))
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))


class Segmented(QFrame):
    """Pill-style segmented control"""
    changed = Signal(str)

    def __init__(self, items: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.setObjectName("segBox")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}
        for key, text in items:
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[key] = b
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
        if items:
            self.buttons[items[0][0]].setChecked(True)

    def value(self) -> str:
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return ""

    def set_value(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)


class TrimTimeline(QWidget):
    """Timeline with a playhead and two draggable trim handles (in/out)"""
    seekRequested = Signal(int)
    rangeChanged = Signal(int, int)

    HANDLE_W = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.duration = 0
        self.position = 0
        self.in_ms = 0
        self.out_ms = 0
        self._drag: str | None = None
        self._hover_x: float | None = None

    # ---- api ----
    def set_duration(self, ms: int):
        self.duration = max(0, int(ms))
        self.in_ms, self.out_ms = 0, self.duration
        self.update()

    def set_position(self, ms: int):
        self.position = int(ms)
        self.update()

    def set_range(self, a: int, b: int):
        a, b = max(0, int(a)), min(self.duration, int(b))
        if b - a < min(200, self.duration):
            return
        self.in_ms, self.out_ms = a, b
        self.rangeChanged.emit(a, b)
        self.update()

    def is_trimmed(self) -> bool:
        return self.in_ms > 0 or (self.duration and self.out_ms < self.duration)

    # ---- geometry ----
    def _track(self) -> QRectF:
        return QRectF(self.HANDLE_W, 12, max(1, self.width() - 2 * self.HANDLE_W), self.height() - 24)

    def _x(self, ms: int) -> float:
        t = self._track()
        return t.left() + (ms / self.duration if self.duration else 0) * t.width()

    def _ms(self, x: float) -> int:
        t = self._track()
        frac = min(1.0, max(0.0, (x - t.left()) / t.width()))
        return int(frac * self.duration)

    # ---- painting ----
    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self._track()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["surface3"]))
        p.drawRoundedRect(t, 6, 6)
        if not self.duration:
            return
        xi, xo = self._x(self.in_ms), self._x(self.out_ms)
        sel = QRectF(xi, t.top(), xo - xi, t.height())
        acc = QColor(c["accent"])
        acc.setAlphaF(0.28)
        p.setBrush(acc)
        p.drawRect(sel)
        # played part inside the selection
        xp = self._x(self.position)
        played = QColor(c["accent"])
        played.setAlphaF(0.55)
        p.setBrush(played)
        if xp > xi:
            p.drawRect(QRectF(xi, t.bottom() - 4, min(xp, xo) - xi, 4))
        # selection frame
        pen = QPen(QColor(c["accent"]), 2)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(sel.adjusted(1, 1, -1, -1), 4, 4)
        # handles
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["accent"]))
        for x, left in ((xi, True), (xo, False)):
            r = QRectF(x - self.HANDLE_W if left else x, t.top() - 2, self.HANDLE_W, t.height() + 4)
            path = QPainterPath()
            path.addRoundedRect(r, 4, 4)
            p.drawPath(path)
            p.setPen(QPen(QColor(c["accent_text"]), 1.5))
            p.drawLine(r.center().x(), r.top() + 8, r.center().x(), r.bottom() - 8)
            p.setPen(Qt.NoPen)
        # hover ghost line
        if self._hover_x is not None and self._drag is None:
            g = QColor(c["text"])
            g.setAlphaF(0.25)
            p.setPen(QPen(g, 1))
            p.drawLine(self._hover_x, t.top(), self._hover_x, t.bottom())
        # playhead
        p.setPen(QPen(QColor(c["text"]), 2))
        p.drawLine(xp, 4, xp, self.height() - 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["text"]))
        p.drawEllipse(QRectF(xp - 5, 0, 10, 10))

    # ---- mouse ----
    def _hit(self, x: float) -> str | None:
        xi, xo = self._x(self.in_ms), self._x(self.out_ms)
        if xi - self.HANDLE_W - 2 <= x <= xi + 3:
            return "in"
        if xo - 3 <= x <= xo + self.HANDLE_W + 2:
            return "out"
        return None

    def mousePressEvent(self, e):
        if not self.duration or e.button() != Qt.LeftButton:
            return
        x = e.position().x()
        self._drag = self._hit(x) or "seek"
        if self._drag == "seek":
            self.seekRequested.emit(self._ms(x))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self._hover_x = x
        gap = min(500, self.duration)  # the shortest selection
        if self._drag == "seek":
            self.seekRequested.emit(self._ms(x))
        elif self._drag == "in":
            self.in_ms = max(0, min(self._ms(x), self.out_ms - gap))
            self.rangeChanged.emit(self.in_ms, self.out_ms)
            self.seekRequested.emit(self.in_ms)
        elif self._drag == "out":
            self.out_ms = min(self.duration, max(self._ms(x), self.in_ms + gap))
            self.rangeChanged.emit(self.in_ms, self.out_ms)
            self.seekRequested.emit(self.out_ms)
        else:
            self.setCursor(Qt.SizeHorCursor if self._hit(x) else Qt.PointingHandCursor)
        self.update()

    def mouseReleaseEvent(self, _):
        self._drag = None

    def leaveEvent(self, _):
        self._hover_x = None
        self.update()


class Toast(QFrame):
    """Notification card that lives in the sidebar layout, so it never covers page content"""
    changed = Signal()  # shown, hidden or given another text: the free height of the sidebar changed

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("toast")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.dot = StatusDot(8)
        self.label = QLabel()
        self.label.setWordWrap(True)
        row.addWidget(self.dot, 0, Qt.AlignTop)
        row.addWidget(self.label, 1)
        lay.addLayout(row)
        self.action = QPushButton()
        self.action.setObjectName("primary")
        self.action.setCursor(Qt.PointingHandCursor)
        lay.addWidget(self.action)
        self._cb = None
        self.action.clicked.connect(self._on_action)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, text: str, kind: str = "ok", action: str | None = None,
                     callback: Callable | None = None, ms: int = 6000):
        c = th.theme.c
        self.dot.set_color({"ok": c["ok"], "warn": c["warn"], "error": c["danger"]}.get(kind, c["accent"]))
        import re
        # allow long file names to wrap at _ . - so they fit the sidebar
        self.label.setText(re.sub(r"([_.\-])", "\\1\u200b", text))
        self.setToolTip(text)
        self._cb = callback
        self.action.setVisible(bool(action))
        if action:
            self.action.setText(action)
        self.show()
        self._timer.start(ms)
        self.changed.emit()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self.changed.emit()

    def _on_action(self):
        self.hide()
        if self._cb:
            self._cb()

    def mousePressEvent(self, _):
        self.hide()  # click to dismiss


class LevelMeter(QWidget):
    """Horizontal audio level meter (-60..0 dB) with peak hold"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(150, 10)
        self._level = None  # 0..1 linear or None = no signal data
        self._shown = 0.0
        self._hold = 0.0
        self._hold_t = 0

    @staticmethod
    def _frac(mul: float) -> float:
        import math
        if mul <= 0:
            return 0.0
        db = 20 * math.log10(mul)
        return min(1.0, max(0.0, (db + 60) / 60))

    def set_level(self, mul: float | None):
        self._level = mul
        target = self._frac(mul) if mul is not None else 0.0
        # fast attack, slow release
        self._shown = target if target > self._shown else self._shown * 0.82 + target * 0.18
        if self._shown >= self._hold:
            self._hold, self._hold_t = self._shown, 25
        elif self._hold_t > 0:
            self._hold_t -= 1
        else:
            self._hold = max(self._shown, self._hold - 0.02)
        self.update()

    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["surface3"]))
        p.drawRoundedRect(r, 4, 4)
        if self._level is None:
            return
        segs, gap = 30, 1.5
        w = (r.width() - gap * (segs - 1)) / segs
        lit = int(self._shown * segs + 0.5)
        for i in range(segs):
            frac = (i + 1) / segs
            col = QColor(c["ok"] if frac <= 0.75 else c["warn"] if frac <= 0.9 else c["danger"])
            if i >= lit:
                col.setAlphaF(0.12)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(r.left() + i * (w + gap), r.top(), w, r.height()), 2, 2)
        hx = r.left() + self._hold * r.width()
        if self._hold > 0.02:
            p.setBrush(QColor(c["text"]))
            p.drawRect(QRectF(min(hx, r.right() - 2), r.top(), 2, r.height()))


class LevelSlider(QSlider):
    """Volume slider with a live level meter inside its track (like a mixer fader).
    The meter uses a -60..0 dB scale, the handle sets the volume; click anywhere to jump, double-click resets"""

    R = 9  # handle radius

    def __init__(self, default: int = 100, maximum: int = 200, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setRange(0, maximum)
        self.setValue(default)
        self.default = default
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedHeight(th.H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._hover = False
        self._shown = 0.0
        self._hold = 0.0
        self._hold_t = 0
        self._has_level = False

    def sizeHint(self):
        return QSize(180, th.H)

    # ---- level ----
    def set_level(self, mul: float | None):
        """mul: linear peak 0..1 (values above 1 are clipped), None = no signal data"""
        self._has_level = mul is not None
        target = LevelMeter._frac(mul) if mul is not None else 0.0
        self._shown = target if target > self._shown else self._shown * 0.8 + target * 0.2
        if self._shown >= self._hold:
            self._hold, self._hold_t = self._shown, 20
        elif self._hold_t > 0:
            self._hold_t -= 1
        else:
            self._hold = max(self._shown, self._hold - 0.02)
        self.update()

    # ---- geometry ----
    def _track(self) -> QRectF:
        h = 8
        return QRectF(self.R, (self.height() - h) / 2, max(1, self.width() - 2 * self.R), h)

    def _x(self, v: int) -> float:
        t = self._track()
        span = max(1, self.maximum() - self.minimum())
        return t.left() + (v - self.minimum()) / span * t.width()

    def _value_at(self, x: float) -> int:
        t = self._track()
        frac = min(1.0, max(0.0, (x - t.left()) / t.width()))
        return int(round(self.minimum() + frac * (self.maximum() - self.minimum())))

    # ---- painting ----
    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        t = self._track()
        glass = th.theme.s.get("kind") == "glass"
        p.setPen(Qt.NoPen)
        p.setBrush(th.glass_color("well") if glass else QColor(c["surface3"]))
        p.drawRoundedRect(t, 4, 4)
        hx = self._x(self.value())
        vol = QColor(c["accent"])
        vol.setAlphaF(0.35)
        p.setBrush(vol)
        p.drawRoundedRect(QRectF(t.left(), t.top(), hx - t.left(), t.height()), 4, 4)
        if self._has_level and self._shown > 0.005:
            # flat zones (no gradient): green up to 72 %, yellow to 86 %, red above
            lv = QRectF(t.left(), t.top() + 2, self._shown * t.width(), t.height() - 4)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(lv, 2, 2)
            p.setClipPath(clip)
            for a0, a1, key in ((0.0, 0.72, "ok"), (0.72, 0.86, "warn"), (0.86, 1.0, "danger")):
                p.fillRect(QRectF(t.left() + a0 * t.width(), lv.top(), (a1 - a0) * t.width(), lv.height()),
                           QColor(c[key]))
            p.restore()
            if self._hold > 0.02:
                p.setBrush(QColor(c["text"]))
                p.drawRect(QRectF(min(t.left() + self._hold * t.width(), t.right() - 2), t.top() + 1, 2,
                                  t.height() - 2))
        # tick at the default value (100 %)
        if self.minimum() < self.default < self.maximum():
            dx = self._x(self.default)
            tick = QColor(c["muted"])
            tick.setAlphaF(0.7)
            p.setBrush(tick)
            p.drawRect(QRectF(dx - 0.75, t.top() - 4, 1.5, 3))
            p.drawRect(QRectF(dx - 0.75, t.bottom() + 1, 1.5, 3))
        # handle
        r = self.R + (1 if (self._hover or self.isSliderDown()) else 0)
        cy = t.center().y()
        if glass:  # iOS 26 knob: a white glass capsule with a soft shadow, the accent shows on hover
            hot = self._hover or self.isSliderDown()
            kw, kh = 2 * self.R, 2 * self.R - 4  # stays inside the widget at both ends
            knob = QRectF(hx - kw / 2, cy - kh / 2, kw, kh)
            sh = QColor(0, 0, 0)
            for i, a in ((2, 0.06), (1, 0.10)):
                sh.setAlphaF(a)
                p.setBrush(sh)
                p.drawRoundedRect(knob.adjusted(-i, -i + 1, i, i + 1), kh / 2 + i, kh / 2 + i)
            p.setBrush(QColor("#ffffff"))
            p.setPen(QPen(QColor(c["accent"]) if hot else th.glass_color("outline"), 1.5 if hot else 1))
            p.drawRoundedRect(knob, kh / 2, kh / 2)
            return
        p.setBrush(QColor(c["accent"]) if (self._hover or self.isSliderDown()) else QColor("#ffffff"))
        p.setPen(QPen(QColor("#ffffff") if (self._hover or self.isSliderDown()) else QColor(c["accent"]), 2))
        p.drawEllipse(QRectF(hx - r + 1, cy - r + 1, 2 * r - 2, 2 * r - 2))

    # ---- mouse ----
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.isEnabled():
            return super().mousePressEvent(e)
        self.setSliderDown(True)
        self.setValue(self._value_at(e.position().x()))
        self.update()

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self.setValue(self._value_at(e.position().x()))
        self.update()

    def mouseReleaseEvent(self, e):
        if self.isSliderDown():
            self.setSliderDown(False)
            self.update()

    def mouseDoubleClickEvent(self, _e):
        self.setValue(self.default)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)


class PageHeader(QWidget):
    """One header for every page (user asked: the title sits at the same height everywhere).
    Fixed height; title on the left, an optional note sitting on the title's baseline (like "18 clips · 3.3 GB"),
    then any buttons on the right, all vertically centered"""

    HEIGHT = th.H + 8

    def __init__(self, title: QLabel, note: QLabel | None = None, right: tuple = (), parent=None):
        super().__init__(parent)
        self.title, self.note = title, note
        title.setObjectName("pageTitle")
        self.setFixedHeight(self.HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(12)
        ll.addWidget(title, 0, Qt.AlignTop)
        if note is not None:
            self._note_box = QWidget()
            nl = QVBoxLayout(self._note_box)
            nl.setContentsMargins(0, 0, 0, 0)
            nl.addWidget(note)
            ll.addWidget(self._note_box, 0, Qt.AlignTop)
        row.addWidget(left, 0, Qt.AlignVCenter)
        row.addStretch(1)
        for w in right:
            row.addWidget(w, 0, Qt.AlignVCenter)

    def _align_note(self):
        if self.note is None:
            return
        # the note's baseline on the title's baseline (fonts come from the style sheet, so measure late)
        top = max(0, self.title.fontMetrics().ascent() - self.note.fontMetrics().ascent()
                  + self.title.contentsMargins().top() - self.note.contentsMargins().top())
        lay = self._note_box.layout()
        if lay.contentsMargins().top() != top:
            lay.setContentsMargins(0, top, 0, 0)

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._align_note()

    def event(self, e):  # noqa: D401
        if e.type() in (QEvent.StyleChange, QEvent.FontChange, QEvent.LayoutRequest):
            self._align_note()
        return super().event(e)


class StatusChip(QFrame):
    """Small status badge with an icon. kind: "on" (green tint, the thing is recorded), "off" (muted, dashed
    outline, crossed-out icon) or "info" (neutral, accent icon). Height is th.H_IN like every nested control"""

    def __init__(self, kind: str, icon: str, text: str, tip: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("statusChip")
        self.kind, self.icon_name = kind, icon
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 11, 0)
        lay.setSpacing(6)
        self.ic = QLabel()
        self.ic.setFixedSize(16, 16)
        self.text = QLabel(text)
        self.text.setObjectName("statusChipText")
        lay.addStretch(1)  # keeps icon + text centered when the chip is made wider (equal-width rows)
        lay.addWidget(self.ic)
        lay.addWidget(self.text)
        lay.addStretch(1)
        self.setFixedHeight(th.H_IN)
        if tip:
            self.setToolTip(tip)
        self._shown = 0.0  # live sound level of the source, drawn as a soft green fill (user asked)
        self._restyle()
        th.theme.on_change(self._restyle)

    def set_level(self, mul: float | None):
        """mul: linear peak 0..1 of the source, None = no data. Only "on" chips show it"""
        target = LevelMeter._frac(mul) if (mul is not None and self.kind == "on") else 0.0
        shown = target if target > self._shown else self._shown * 0.8 + target * 0.2  # fast attack, slow release
        if shown < 0.005:
            shown = 0.0
        if abs(shown - self._shown) > 0.002 or (shown == 0.0) != (self._shown == 0.0):
            self._shown = shown
            self.update()

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)  # background and border from the style sheet; icon and text paint on top
        if self._shown <= 0:
            return
        from PySide6.QtGui import QPainterPath
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        rad = max(0.0, th.theme.s["r"] - 1)
        if th.theme.s.get("kind") == "glass":
            rad = r.height() / 2
        clip = QPainterPath()
        clip.addRoundedRect(r, rad, rad)
        p.setClipPath(clip)
        fill = QColor(c["ok"])
        fill.setAlphaF(0.22)  # muted green, so the label stays readable
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRect(QRectF(r.left(), r.top(), r.width() * self._shown, r.height()))

    def _restyle(self):
        from .player import svg_icon
        c = th.theme.c
        role = {"on": "ok", "off": "muted", "info": "accent"}.get(self.kind, "muted")
        self.ic.setPixmap(svg_icon(self.icon_name, role, 16).pixmap(16, 16))
        q = QColor(c["ok"])
        r = th.theme.s["r"]
        base = QColor(c["surface"])

        def mix(k):  # opaque blend, so a chip that sits on a frame line does not show the line through it
            return QColor(int(base.red() + (q.red() - base.red()) * k), int(base.green() + (q.green() - base.green()) * k),
                          int(base.blue() + (q.blue() - base.blue()) * k)).name()
        if self.kind == "on":
            box = f"background: {mix(0.16)}; border: 1px solid {mix(0.6)};"
            col = c["ok"]
        elif self.kind == "off":
            box = f"background: {c['surface']}; border: 1px dashed {c['muted']};"
            col = c["muted"]
        else:
            box = f"background: {c['surface2']}; border: 1px solid {c['border']};"
            col = c["text"]
        if th.theme.s.get("kind") == "glass":  # the glass body is painted by theme.glass_paint
            box = "background: transparent; border: 1px solid transparent;"
        self.setStyleSheet(f"#statusChip {{ {box} border-radius: {r}px; }}"
                           f"#statusChipText {{ color: {col}; font-weight: 700; font-size: 9pt; background: transparent; }}"
                           f"QLabel {{ background: transparent; border: none; }}")


class HotkeyBadge(QWidget):
    """The save hotkey drawn as keyboard keys: [Alt] + [F10]  save clip"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(5)
        self.setFixedHeight(th.H_IN)
        self._show_action = True
        self._action = None

    def show_action(self, on: bool):
        """Compact mode hides the action text (the panel's caption already says what the keys do)"""
        self._show_action = on
        if self._action is not None:
            self._action.setVisible(on)

    def set_hotkey(self, pretty: str, action: str):
        while self.lay.count():
            w = self.lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        if pretty:
            for i, k in enumerate(pretty.split("+")):
                if i:
                    plus = QLabel("+")
                    plus.setObjectName("muted")
                    self.lay.addWidget(plus)
                cap = QLabel(k)
                cap.setObjectName("kbd")
                cap.setAlignment(Qt.AlignCenter)
                cap.setFixedHeight(th.H_IN - 4)
                cap.setMinimumWidth(max(th.H_IN, cap.sizeHint().width() + 4))
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self.lay.addWidget(cap)
            self.lay.addSpacing(6)
        lab = QLabel(action)
        lab.setObjectName("muted")
        lab.setVisible(self._show_action)
        self._action = lab
        self.lay.addWidget(lab)
        self.lay.addStretch(1)


class StatusCard(QFrame):
    """Sidebar status: a tinted card with a pulsing dot, a bold state and a muted detail line.
    Same width, radius and padding as the navigation buttons, so the sidebar reads as one column"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusCard")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 12, 8)
        lay.setSpacing(6)
        self.dot = StatusDot(8)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("statusTitle")
        self.detail = QLabel()
        self.detail.setObjectName("statusDetail")
        self.detail.setWordWrap(True)
        col.addWidget(self.title)
        col.addWidget(self.detail)
        lay.addWidget(self.dot, 0, Qt.AlignVCenter)
        lay.addLayout(col, 1)
        self._color = th.theme.c["muted"]
        th.theme.on_change(self._restyle)

    def set_state(self, color: str, title: str, detail: str = "", pulse: bool = False):
        self._color = color
        self.dot.set_color(color, pulse)
        self.title.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self._restyle()

    def _restyle(self):
        c = th.theme.c
        q = QColor(self._color)
        bg = f"rgba({q.red()}, {q.green()}, {q.blue()}, 0.16)"
        bd = f"rgba({q.red()}, {q.green()}, {q.blue()}, 0.45)"
        if th.theme.s.get("kind") == "glass":  # painted by theme.glass_paint
            bg = bd = "transparent"
        self.setStyleSheet(f"#statusCard {{ background: {bg}; border: 1px solid {bd}; border-radius: {th.theme.s['r']}px; }}"
                           f"#statusTitle {{ font-weight: 800; color: {c['side_text']}; background: transparent; }}"
                           f"#statusDetail {{ color: {c['side_muted']}; font-size: 9pt; background: transparent; }}")


class HotkeyEdit(QLineEdit):
    """Records a hotkey by its physical key (Windows virtual key), so it does not depend on the keyboard
    layout: Alt + the key with "M"/"Ь" on it is always stored and shown as Alt+M.
    Esc cancels, Backspace/Delete without modifiers clears"""
    changed = Signal()
    recording = Signal(bool)  # the field waits for a combination: the active hotkey must not save a clip now

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText(tr("Press a key combination"))
        self.setAlignment(Qt.AlignCenter)
        self.combo = ""

    def set_combo(self, combo: str):
        import hotkey as hk
        self.combo = hk.normalize_hotkey(combo or "")
        self.setText(hk.pretty_hotkey(self.combo) if self.combo else "")

    def clear(self):
        if self.combo:
            self.set_combo("")
            self.changed.emit()

    def event(self, e):
        # let Tab be recorded instead of moving focus
        if e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        import hotkey as hk
        vk = int(e.nativeVirtualKey())
        if vk in hk.MODIFIER_VKS or vk == 0:
            return
        m = e.modifiers()
        mods = ((0x2 if m & Qt.ControlModifier else 0) | (0x1 if m & Qt.AltModifier else 0)
                | (0x4 if m & Qt.ShiftModifier else 0) | (0x8 if m & Qt.MetaModifier else 0))
        if not mods and vk == 0x1B:  # Esc
            self.clearFocus()
            return
        if not mods and vk in (0x08, 0x2E):  # Backspace / Delete
            self.clear()
            return
        combo = hk.combo_from_vk(mods, vk)
        if combo and combo != self.combo:
            self.set_combo(combo)
            self.changed.emit()

    def keyReleaseEvent(self, e):
        e.accept()

    def focusInEvent(self, e):  # noqa: N802
        super().focusInEvent(e)
        self.recording.emit(True)

    def focusOutEvent(self, e):  # noqa: N802
        super().focusOutEvent(e)
        self.recording.emit(False)


class ScreenPreview(QWidget):
    """Live picture of the recorded screen: rounded, keeps the aspect ratio.
    Default mode: the widget height follows its width (optional height limit), used in the sidebar.
    fill mode: the widget takes whatever space the layout gives and the picture is fitted inside it,
    with a frame (see compose.paint_frame) drawn around the picture itself, used on Home"""
    aspectChanged = Signal()  # the recorded screen's shape changed (e.g. 16:9 -> 21:9)

    def __init__(self, max_h: int = 0, parent=None, fill: bool = False, frame: str = "plain"):
        super().__init__(parent)
        from PySide6.QtGui import QPixmap
        self._pm = QPixmap()
        self._aspect = 16 / 9
        self._max_h = max_h
        self.fill = fill
        self.frame = frame
        if fill:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.setMinimumSize(160, 90)
        else:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(tr("Live preview of the recorded screen"))

    def set_frame(self, frame: str):
        self.frame = frame
        self.update()

    def heightForWidth(self, w):
        h = int(w / self._aspect)
        return min(h, self._max_h) if self._max_h else h

    def sizeHint(self):
        if self.fill:
            return QSize(960, 540)
        return QSize(192, self.heightForWidth(192))

    def image_rect(self) -> QRect:
        """Where the picture is drawn (fill mode: fitted inside the frame padding)"""
        if not self.fill:
            return self.rect()
        from .compose import FRAME_PAD
        l, t, r, b = FRAME_PAD.get(self.frame, FRAME_PAD["plain"])
        avail = self.rect().adjusted(l, t, -r, -b)
        w = min(avail.width(), avail.height() * self._aspect)
        h = w / self._aspect
        return QRect(int(avail.center().x() - w / 2 + 0.5), int(avail.center().y() - h / 2 + 0.5), int(w), int(h))

    def set_jpeg(self, data: bytes | None):
        from PySide6.QtGui import QPixmap
        pm = QPixmap()
        if data and pm.loadFromData(data, "JPG"):
            self._pm = pm
            a = pm.width() / max(1, pm.height())
            if abs(a - self._aspect) > 0.01:
                self._aspect = a
                if not self.fill:
                    self.setFixedHeight(self.heightForWidth(self.width()))
                self.aspectChanged.emit()
        else:
            self._pm = QPixmap()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fill:
            return
        h = self.heightForWidth(self.width())
        if h != self.height():
            self.setFixedHeight(h)

    def paintEvent(self, _):
        c = th.theme.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.fill:
            r = QRectF(self.image_rect())
            radius = th.theme.s["r_card"] - 2
            from .compose import paint_frame
            paint_frame(p, r, self.frame, radius)
        else:
            r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = th.theme.s["r_small"] + 2
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.setClipPath(path)
        p.fillRect(r, QColor(c["video_bg"]))
        if not self._pm.isNull():
            # fit inside, centered (when the height is limited the sides stay dark)
            s = min(r.width() / self._pm.width(), r.height() / self._pm.height())
            w, h = self._pm.width() * s, self._pm.height() * s
            p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h).toRect(), self._pm)
        else:
            p.setPen(QColor(c["muted"]))
            p.drawText(r, Qt.AlignCenter, tr("No preview"))
        p.setClipping(False)
        if not self.fill:
            p.setPen(QPen(QColor(c["border"]), 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
