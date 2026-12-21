"""Building blocks for the layout variants ("compositions") of the Home and Player pages.

  paint_frame()  draws the outline around a screen picture (preview or video) so it stands out from the app:
                 bezel, brackets, offset, double, glow. Flat colors only, no gradients
  Bezel          wraps a widget (the video view) and draws a frame around it
  Stage          a container whose overlays are anchored to the edges of a target rectangle (the picture
                 inside the preview, or the bezel), so cards can sit on, straddle or overlap its edges
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import theme as th

# space each frame style needs around the picture: (left, top, right, bottom)
FRAME_PAD = {
    "bezel": (12, 12, 12, 12),
    "brackets": (12, 12, 12, 12),
    "offset": (2, 2, 12, 12),
    "double": (9, 9, 9, 9),
    "glow": (12, 12, 12, 12),
    "plain": (1, 1, 1, 1),
}


def _col(name: str, alpha: float = 1.0) -> QColor:
    q = QColor(th.theme.c[name])
    q.setAlphaF(alpha)
    return q


def paint_frame(p: QPainter, r: QRectF, style: str, radius: float) -> None:
    """Draws the frame around picture rect r (the picture itself is painted afterwards, on top)"""
    c = th.theme.c
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if style == "bezel":
        # a monitor: thick flat bezel, accent rim, a magenta "power" dot at the bottom right
        outer = r.adjusted(-10, -10, 10, 10)
        p.setPen(QPen(_col("accent"), 1.5))
        p.setBrush(_col("surface3"))
        p.drawRoundedRect(outer, radius + 8, radius + 8)
        p.setPen(QPen(_col("video_bg"), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
        p.setPen(Qt.NoPen)
        p.setBrush(_col("cta"))
        p.drawEllipse(QRectF(outer.right() - 22, outer.bottom() - 7.5, 5, 5))
    elif style == "brackets":
        # a camera viewfinder: thin rim and accent corner brackets
        p.setPen(QPen(_col("border"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
        pen = QPen(_col("accent"), 3)
        pen.setCapStyle(Qt.SquareCap if th.theme.s.get("kind") == "eva" else Qt.RoundCap)
        p.setPen(pen)
        o, L = 8, 26
        x0, y0, x1, y1 = r.left() - o, r.top() - o, r.right() + o, r.bottom() + o
        for (x, y, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            p.drawLine(int(x), int(y), int(x + dx * L), int(y))
            p.drawLine(int(x), int(y), int(x), int(y + dy * L))
    elif style == "offset":
        # a sticker: solid magenta block shifted down-right, crisp accent outline on the picture
        p.setPen(Qt.NoPen)
        p.setBrush(_col("cta"))
        p.drawRoundedRect(r.translated(10, 10), radius, radius)
        p.setPen(QPen(_col("accent"), 2))
        p.setBrush(_col("video_bg"))
        p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
    elif style == "double":
        # two parallel accent lines, the outer one lighter
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_col("accent"), 2))
        p.drawRoundedRect(r.adjusted(-3, -3, 3, 3), radius + 3, radius + 3)
        p.setPen(QPen(_col("accent", 0.45), 1))
        p.drawRoundedRect(r.adjusted(-8, -8, 8, 8), radius + 8, radius + 8)
    elif style == "glow":
        # neon tube: an accent line with a soft halo built from transparent strokes
        p.setBrush(Qt.NoBrush)
        for i, a in ((10, 0.05), (7, 0.08), (4.5, 0.14), (2.5, 0.25)):
            p.setPen(QPen(_col("accent", a), 2.5))
            p.drawRoundedRect(r.adjusted(-i, -i, i, i), radius + i, radius + i)
        p.setPen(QPen(_col("accent"), 2))
        p.drawRoundedRect(r.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
    else:
        p.setPen(QPen(_col("border"), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, radius, radius)
    p.restore()


class Bezel(QWidget):
    """Wraps one widget and draws a frame around it (used for the player's video view)"""

    def __init__(self, child: QWidget, style: str, parent=None):
        super().__init__(parent)
        self.child = child
        self.style_ = style
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*FRAME_PAD.get(style, FRAME_PAD["plain"]))
        lay.addWidget(child)

    def target_rect(self) -> QRect:
        return self.child.geometry()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        paint_frame(p, QRectF(self.child.geometry()), self.style_, th.theme.s["r_card"] - 2)
        p.end()


class Stage(QWidget):
    """Holds a base widget (laid out normally) and overlay widgets placed relative to a target rect.

    target(): returns the rect (in base coordinates) the overlays are anchored to. Default: the base rect.
    add(widget, anchor, ...):
        anchor: t, b, l, r, tl, tr, bl, br, c, plus the suffix "_in" to stay inside the edge;
        without "_in" the overlay's center line sits ON the edge (straddles it)
        width: None = size hint, float 0..1 = fraction of the target width, int = pixels
        dx, dy: extra shift in pixels
    margins: room around the base for the straddling halves of overlays
    """

    def __init__(self, base: QWidget, target=None, margins=(0, 0, 0, 0), parent=None):
        super().__init__(parent)
        self.base = base
        self.target = target or (lambda: base.rect())
        self.items: list[tuple] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*margins)
        lay.addWidget(base)
        base.installEventFilter(self)

    def add(self, w: QWidget, anchor: str = "", width=None, dx: int = 0, dy: int = 0, max_w: int = 0,
            min_w: int = 0, overlap: int | None = None, geo=None):
        """overlap (bottom anchors only): how many pixels of the overlay hang over the target; the rest
        hangs below it and the stage grows its bottom margin to make room
        geo: fn(target_rect, widget) -> QRect, full control over the overlay geometry (stage coordinates)"""
        w.setParent(self)
        self.items.append((w, anchor, width, dx, dy, max_w, min_w, overlap, geo))
        w.installEventFilter(self)  # re-place when the overlay's content changes size
        w.raise_()
        self.place()
        return w

    def eventFilter(self, obj, ev):  # noqa: N802
        try:
            if obj.parentWidget() is not self:
                return False
        except RuntimeError:
            return False
        if obj is self.base and ev.type() in (QEvent.Resize, QEvent.Move):
            self.place()
        elif obj is not self.base and ev.type() in (QEvent.LayoutRequest, QEvent.Show):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.place)
        return False

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.place()

    def place(self):
        try:
            if self.base.parentWidget() is not self:  # this stage was taken apart by a new composition
                return
        except RuntimeError:
            return
        t = self.target()
        if t.isEmpty():
            return
        t = QRect(self.base.mapTo(self, t.topLeft()), t.size())
        for w, anchor, width, dx, dy, max_w, min_w, overlap, geo in self.items:
            if w.isHidden():
                continue
            if geo is not None:
                w.setGeometry(geo(t, w))
                w.raise_()
                continue
            hint = w.sizeHint()
            if isinstance(width, float):
                ww = int(t.width() * width)
            elif isinstance(width, int):
                ww = width
            else:
                ww = hint.width()
            if max_w:
                ww = min(ww, max_w)
            if min_w:
                ww = max(ww, min_w)
            ww = max(ww, w.minimumSizeHint().width())
            hh = w.heightForWidth(ww) if w.hasHeightForWidth() else hint.height()
            hh = max(hh, w.minimumHeight())
            inside = anchor.endswith("_in")
            a = anchor.replace("_in", "")
            gap = 14 if inside else 0
            # horizontal
            if "l" in a:
                x = t.left() + gap if inside else t.left() - ww // 2
                if a in ("tl", "bl"):
                    x = t.left() + gap if inside else t.left() + 24
            elif "r" in a:
                x = t.right() - ww - gap if inside else t.right() - ww // 2
                if a in ("tr", "br"):
                    x = t.right() - ww - gap if inside else t.right() - ww - 24
            else:
                x = t.center().x() - ww // 2
            # vertical
            if a.startswith("t"):
                y = t.top() + gap if inside else t.top() - hh // 2
            elif a.startswith("b"):
                y = t.bottom() - hh - gap if inside else t.bottom() - hh // 2
                if overlap is not None and not inside:
                    y = t.bottom() - overlap
                    need = hh - overlap + 2
                    m = self.layout().contentsMargins()
                    if m.bottom() != need:
                        self.layout().setContentsMargins(m.left(), m.top(), m.right(), need)
            else:
                y = t.center().y() - hh // 2
            if a in ("l", "r"):
                y = t.center().y() - hh // 2
            w.setGeometry(int(x + dx), int(y + dy), int(ww), int(hh))
            w.raise_()


def detach(parts: list[QWidget], holder: QWidget) -> dict:
    """Moves persistent widgets out of the old composition and remembers which were meant to be visible"""
    # a widget that has no parent yet (first build) counts as visible
    vis = {w: w.parentWidget() is None or not w.isHidden() for w in parts}
    for w in parts:
        w.setParent(holder)
    return vis


def restore(vis: dict) -> None:
    for w, v in vis.items():
        w.setVisible(v)


def clear_layout(lay) -> None:
    """Removes every item of a layout; widgets that are not persistent are deleted"""
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())


def hint_h(w: QWidget, width: int) -> int:
    """Height a widget wants at a given width"""
    if w.hasHeightForWidth():
        return max(w.heightForWidth(width), w.minimumSizeHint().height())
    lay = w.layout()
    if lay is not None and lay.hasHeightForWidth():
        return max(lay.totalHeightForWidth(width), w.minimumSizeHint().height())
    return max(w.sizeHint().height(), w.minimumSizeHint().height())


def hint_w(w: QWidget) -> int:
    return max(w.sizeHint().width(), w.minimumSizeHint().width())


def hud_caption(text: str):
    """Small spaced-out caption used on HUD panels (text color: black on light, white on dark)"""
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QLabel
    return as_caption(QLabel(text))


def as_caption(lab):
    """Turns a label (also one whose text changes, like the buffer state) into a HUD caption"""
    from PySide6.QtGui import QFont
    lab.setObjectName("hudCap")
    lab.style().unpolish(lab)
    lab.style().polish(lab)
    f = lab.font()
    f.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
    f.setCapitalization(QFont.AllUppercase)
    lab.setFont(f)
    return lab
