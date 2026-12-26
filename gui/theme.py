"""Visual styles (3 Y2K variants, each with a dark and a light mode), the size system, icon glyphs
and the stylesheet.

Size system: every interactive control has one of a few fixed heights, so buttons, dropdowns, text fields,
segmented switches and sliders line up in any row:
    H      = 36  regular control (button, dropdown, text field, spin box, slider, segmented switch)
    H_IN   = 28  control nested inside a 36 px group (segment buttons, trim fields, tool group buttons)
    H_LG   = 48  the one big call-to-action (Save clip)
    H_NAV  = 40  sidebar rows
Heights are enforced by an application event filter (see _Sizer), not by padding, so a font change can not
make one control taller than its neighbours. Radii come from the active style (s["r"], s["r_in"], s["r_card"])
"""
from __future__ import annotations

import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QGraphicsEffect, QAbstractScrollArea, QAbstractSlider, QScrollBar, QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QFrame,
                               QKeySequenceEdit, QLineEdit, QPushButton, QSlider, QWidget)

# ---------------------------------------------------------------------------
# size system
# ---------------------------------------------------------------------------
H = 36
H_IN = 28
H_LG = 48
H_NAV = 40
GAP = 8          # spacing between neighbouring controls
SHADOW_PAD = 8   # room kept around HUD panels for their shadows (same in every style, so layouts match)
PAD_X = 16       # horizontal text padding inside buttons and fields
ICON = 18        # icon size inside a regular control

# ---------------------------------------------------------------------------
# styles
# ---------------------------------------------------------------------------
# palette keys used everywhere:
#   bg surface surface2 surface3 border text muted accent accent_hover accent_text
#   cta cta_hover cta_text (the bright call-to-action color: yellow / magenta / lime)
#   ok warn danger video_bg shadow
#   side_a side_b (sidebar gradient) side_text side_muted side_hover side_sel side_sel_text side_border
#   btn_top btn_bot (button fill, equal unless the style is glossy)

STYLES: dict[str, dict] = {
    # Y2K chrome, flat (user asked for no gradients): aqua cyan with hot magenta call-to-action, Exo 2
    "chrome": {
        "label": "Holo Chrome",
        "font": "Exo 2",
        "shape": {"kind": "chrome", "r": 8, "r_in": 6, "r_card": 12, "r_small": 6, "bw": 1, "gloss": False,
                  "title_w": 700, "title_grad": True},
        "dark": {
            "bg": "#070b18", "surface": "#0e1530", "surface2": "#151f40", "surface3": "#1e2b54",
            "border": "#2a3b6a", "text": "#e8f4ff", "muted": "#8ea3c8", "accent": "#22d3ee",
            "accent_hover": "#67e8f9", "accent_text": "#04111f", "cta": "#ff4fd8", "cta_hover": "#ff7be3",
            "cta_text": "#1a0420", "ok": "#4ade80", "warn": "#facc15", "danger": "#fb7185",
            "video_bg": "#000000", "shadow": "#000000",
            "side_a": "#0b1129", "side_b": "#0b1129", "side_text": "#e8f4ff", "side_muted": "#8ea3c8",
            "side_hover": "rgba(103,232,249,0.10)", "side_sel": "#22d3ee", "side_sel_text": "#04111f",
            "side_border": "#1f2b52",
        },
        "light": {
            "bg": "#e4e9f2", "surface": "#fbfcfe", "surface2": "#eef2f8", "surface3": "#dce3ee",
            "border": "#c3ccdc", "text": "#0d1530", "muted": "#56637f", "accent": "#0891b2",
            "accent_hover": "#0e7490", "accent_text": "#ffffff", "cta": "#d42aa8", "cta_hover": "#b81f90",
            "cta_text": "#ffffff", "ok": "#16a34a", "warn": "#ca8a04", "danger": "#e11d48",
            "video_bg": "#0a0f1c", "shadow": "#8a96ad",
            "side_a": "#dfe5ef", "side_b": "#dfe5ef", "side_text": "#0d1530", "side_muted": "#4d5a78",
            "side_hover": "rgba(13,21,48,0.07)", "side_sel": "#0891b2", "side_sel_text": "#ffffff",
            "side_border": "#c3ccdc",
        },
    },
    # Liquid Glass (Apple iOS / iPadOS 26): translucent glass with a specular rim on a soft multi-color
    # wallpaper, capsule controls, iOS 26 system colors. Glass is painted by the Liquid Glass painter (GLASS
    # tokens, glass_paint), the palette stays opaque because custom-painted widgets need plain colors
    "glass": {
        "label": "Liquid Glass",
        "font": "Exo 2",
        "shape": {"kind": "glass", "r": 14, "r_in": 10, "r_card": 24, "r_small": 12, "r_big": 24, "bw": 1,
                  "gloss": False, "title_w": 700, "title_grad": False},
        "dark": {
            # monotone (user asked): no color accents, the "accent" is frosted white glass with dark text
            "bg": "#101114", "surface": "#1c1d22", "surface2": "#26272d", "surface3": "#303139",
            "border": "#3b3c44", "text": "#f5f5f7", "muted": "#9a9aa2", "accent": "#e6e7ec",
            "accent_hover": "#f4f4f7", "accent_text": "#1c1c1e", "cta": "#34b864", "cta_hover": "#3fc970",
            "cta_text": "#ffffff", "go_text": "#ffffff", "ok": "#4cc979", "warn": "#d9bc8c", "danger": "#e59a9a",
            "video_bg": "#000000", "shadow": "#000000",
            "side_a": "#16171b", "side_b": "#16171b", "side_text": "#f5f5f7", "side_muted": "#a1a1a9",
            "side_hover": "rgba(255,255,255,0.08)", "side_sel": "#e6e7ec", "side_sel_text": "#f5f5f7",
            "side_border": "#2c2d33",
            "fill": "rgba(118,118,128,0.26)", "edge": "rgba(255,255,255,0.12)",  # style sheet tokens, see GLASS
        },
        "light": {
            # monotone (user asked): the "accent" is smoky graphite glass with white text
            "bg": "#eceef2", "surface": "#f8f9fb", "surface2": "#eff1f4", "surface3": "#e4e6eb",
            "border": "#d3d6dd", "text": "#1c1c1e", "muted": "#6c6c72", "accent": "#3a3b40",
            "accent_hover": "#2a2b30", "accent_text": "#ffffff", "cta": "#2fa35a", "cta_hover": "#28914f",
            "cta_text": "#ffffff", "go_text": "#ffffff", "ok": "#2f9a57", "warn": "#9c7a3e", "danger": "#b9605e",
            "video_bg": "#000000", "shadow": "#6b6f7a",
            "side_a": "#eff1f4", "side_b": "#eff1f4", "side_text": "#1c1c1e", "side_muted": "#5c5c63",
            "side_hover": "rgba(255,255,255,0.55)", "side_sel": "#3a3b40", "side_sel_text": "#1c1c1e",
            "side_border": "#d6d9df",
            "fill": "rgba(118,118,128,0.13)", "edge": "rgba(24,34,70,0.12)",  # style sheet tokens, see GLASS
        },
    },
    # Claymorphism (Claymorphism UI Kit: KiboCode / PawPal): soft inflated pastel surfaces, light top edge,
    # deeper bottom edge, a soft lifted shadow (DecorEffect), purple accent and coral call-to-action
    "clay": {
        "label": "Claymorphism",
        "font": "Exo 2",
        "shape": {"kind": "clay", "r": 14, "r_in": 10, "r_card": 26, "r_small": 12, "r_big": 22, "bw": 1,
                  "gloss": True, "title_w": 700, "title_grad": False},
        "dark": {  # not in the kit: a plum night version of the same pastel clay
            "bg": "#1b1528", "surface": "#272037", "surface2": "#30283f", "surface3": "#3c3250",
            "border": "#493d61", "text": "#f3edff", "muted": "#b2a6cc", "accent": "#9d88ff",
            "accent_hover": "#b3a3ff", "accent_text": "#170f2b", "cta": "#ff8a7a", "cta_hover": "#ffa294",
            "cta_text": "#2a0c07", "ok": "#5fd39a", "warn": "#f2c25c", "danger": "#ff6b81",
            "video_bg": "#0e0a16", "shadow": "#05030a",
            "side_a": "#211a30", "side_b": "#211a30", "side_text": "#f3edff", "side_muted": "#b2a6cc",
            "side_hover": "rgba(157,136,255,0.14)", "side_sel": "#9d88ff", "side_sel_text": "#170f2b",
            "side_border": "#30283f",
            "hi": "#3a3150", "lo": "#221b31",
        },
        "light": {
            "bg": "#f6f0fa", "surface": "#ffffff", "surface2": "#f3ecf9", "surface3": "#e5dafa",
            "border": "#e2d6ef", "text": "#2d2342", "muted": "#6b5d82", "accent": "#7b61ff",
            "accent_hover": "#6a4ff0", "accent_text": "#ffffff", "cta": "#ff7b6b", "cta_hover": "#f2604f",
            "cta_text": "#ffffff", "ok": "#259b63", "warn": "#b87a14", "danger": "#e05647",
            "video_bg": "#1f1830", "shadow": "#3a285c",
            "side_a": "#eae1f5", "side_b": "#eae1f5", "side_text": "#2d2342", "side_muted": "#6b5d82",
            "side_hover": "rgba(123,97,255,0.10)", "side_sel": "#7b61ff", "side_sel_text": "#ffffff",
            "side_border": "#ddd0ec",
            "hi": "#ffffff", "lo": "#d8c9ea",
        },
    },
    # Neo-brutalism (Neo-brutalism UI Kit: Zap Indie Fest / Crunch Budget): flat loud colors, thick black
    # outlines and hard offset shadows without blur (DecorEffect for panels, a thicker right/bottom border
    # for buttons), pink accent and yellow call-to-action
    "brutal": {
        "label": "Neo-brutalism",
        "font": "Exo 2",
        "shape": {"kind": "brutal", "r": 4, "r_in": 3, "r_card": 6, "r_small": 4, "r_big": 6, "bw": 1,
                  "gloss": False, "title_w": 700, "title_grad": False},
        "dark": {  # not in the kit: ink black with cream outlines, the same loud fills
            "bg": "#141414", "surface": "#1f1f1f", "surface2": "#2a2a2a", "surface3": "#363636",
            "border": "#f5efe0", "text": "#f5efe0", "muted": "#b9b2a2", "accent": "#ff5ca8",
            "accent_hover": "#ff7dbb", "accent_text": "#000000", "cta": "#ffe500", "cta_hover": "#fff066",
            "cta_text": "#000000", "ok": "#4ade80", "warn": "#fde047", "danger": "#fb7185",
            "video_bg": "#000000", "shadow": "#a78bfa",
            "side_a": "#1b1b1b", "side_b": "#1b1b1b", "side_text": "#f5efe0", "side_muted": "#b9b2a2",
            "side_hover": "rgba(245,239,224,0.10)", "side_sel": "#ffe500", "side_sel_text": "#000000",
            "side_border": "#f5efe0",
        },
        "light": {
            "bg": "#fffbeb", "surface": "#ffffff", "surface2": "#fffdf5", "surface3": "#fde68a",
            "border": "#000000", "text": "#000000", "muted": "#474747", "accent": "#ff5ca8",
            "accent_hover": "#ff3d96", "accent_text": "#000000", "cta": "#ffe500", "cta_hover": "#ffd000",
            "cta_text": "#000000", "ok": "#16a34a", "warn": "#c27c00", "danger": "#e11d48",
            "video_bg": "#000000", "shadow": "#000000",
            "side_a": "#c4b5fd", "side_b": "#c4b5fd", "side_text": "#000000", "side_muted": "#1f1f1f",
            "side_hover": "rgba(255,255,255,0.45)", "side_sel": "#ffe500", "side_sel_text": "#000000",
            "side_border": "#000000",
        },
    },
    # Amber HUD (ff.bio/ui/evangelion "Original" tokens by Soham Waychal, MIT, see THIRD_PARTY_NOTICES.md): an amber terminal on near-black, square
    # corners, hairline amber frames with corner brackets and a soft amber halation, vermilion alarm red for
    # the call-to-action, mint for nominal. Light is not in the kit: a warm paper briefing sheet
    "eva": {
        "label": "Amber HUD",
        "font": "Exo 2",
        "shape": {"kind": "eva", "r": 0, "r_in": 0, "r_card": 0, "r_small": 0, "r_big": 0, "r_seg": 0, "bw": 1,
                  "gloss": False, "title_w": 800, "title_grad": True},
        "dark": {
            "bg": "#060405", "surface": "#0b0607", "surface2": "#12090a", "surface3": "#24120b",
            "border": "#5a3214", "text": "#f4e8dc", "muted": "#a39388", "accent": "#f08724",
            "accent_hover": "#ffa24a", "accent_text": "#060405", "cta": "#e31c18", "cta_hover": "#ff3a2e",
            "cta_text": "#fff4ea", "ok": "#5ee39b", "warn": "#ffc53d", "danger": "#ff4a3d",
            "video_bg": "#000000", "shadow": "#f08724",
            "side_a": "#080506", "side_b": "#080506", "side_text": "#f4e8dc", "side_muted": "#a39388",
            "side_hover": "rgba(240,135,36,0.12)", "side_sel": "#f08724", "side_sel_text": "#060405",
            "side_border": "#3f2310", "soft": "#3f2310", "line": "#f08724",
        },
        "light": {
            "bg": "#efe7da", "surface": "#faf5ec", "surface2": "#f3ebde", "surface3": "#f6d9b8",
            "border": "#d9a878", "text": "#1a0f0a", "muted": "#6e5a4a", "accent": "#c25a00",
            "accent_hover": "#a54c00", "accent_text": "#ffffff", "cta": "#d0201a", "cta_hover": "#b31a14",
            "cta_text": "#ffffff", "ok": "#1f9e5c", "warn": "#a86a00", "danger": "#c81e1a",
            "video_bg": "#0b0607", "shadow": "#c25a00",
            "side_a": "#e7dccb", "side_b": "#e7dccb", "side_text": "#1a0f0a", "side_muted": "#5e4b3c",
            "side_hover": "rgba(194,90,0,0.10)", "side_sel": "#c25a00", "side_sel_text": "#ffffff",
            "side_border": "#d9a878", "soft": "#e6c7a4", "line": "#c25a00",
        },
    },
}
STYLE_ORDER = ["chrome", "glass", "clay", "brutal", "eva"]

# Segoe Fluent Icons (Windows 11) / Segoe MDL2 Assets (Windows 10) use the same code points
ICONS = {
    "home": "", "library": "", "settings": "", "play": "", "pause": "",
    "record": "", "folder": "", "delete": "", "crop": "", "cut": "",
    "volume": "", "mute": "", "save": "", "refresh": "", "back": "",
    "sun": "", "moon": "", "search": "", "video": "", "rename": "",
    "export": "", "mic": "", "speaker": "", "display": "", "keyboard": "",
    "check": "", "close": "", "start": "", "end": "", "open": "",
    "fullscreen": "",
}

_ICON_FAMILIES = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]
FONT_DIR = Path(__file__).with_name("fonts")


def _load_fonts() -> None:
    """Bundled fonts (SIL Open Font License): Nunito, Exo 2, Rubik, all with Cyrillic"""
    if FONT_DIR.is_dir():
        for f in sorted(FONT_DIR.glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(f))


def _palette(style: str, mode: str) -> dict:
    c = dict(STYLES[style][mode])
    c.setdefault("btn_top", c["surface2"])
    c.setdefault("btn_bot", c["surface2"])
    c.setdefault("go_text", c["accent_text"])  # icon on play / export (white on the glass green)
    return c


class _Sizer(QObject):
    """Gives every control its height from the size system when it is polished"""

    SKIP = {"iconBtn", "playBtn"}

    WHEEL_OFF = (QComboBox, QAbstractSlider, QAbstractSpinBox)

    def eventFilter(self, obj, ev):  # noqa: N802
        t = ev.type()
        if t == QEvent.Paint:
            if theme is not None and theme.s.get("kind") == "glass" and isinstance(obj, QWidget):
                try:
                    return glass_paint(obj, ev)
                except RuntimeError:
                    return False
            return False
        if t == QEvent.Polish and isinstance(obj, QWidget):
            try:
                size_widget(obj)
                decorate(obj)
            except RuntimeError:
                pass
        elif t == QEvent.Wheel and isinstance(obj, QWidget) and not isinstance(obj, QScrollBar):
            # user's choice: the mouse wheel never changes sliders, dropdowns or spin boxes;
            # it scrolls the page they sit on instead
            target = obj if isinstance(obj, self.WHEEL_OFF) else obj.parentWidget()
            if isinstance(target, self.WHEEL_OFF) and not isinstance(target, QScrollBar):
                p = target.parentWidget()
                while p is not None and not isinstance(p, QAbstractScrollArea):
                    p = p.parentWidget()
                if p is not None:
                    QApplication.sendEvent(p.verticalScrollBar(), ev)
                return True
        return False


def _nested(w: QWidget) -> bool:
    """True when the control sits inside a 36 px group (tool group, segmented switch, mix source)"""
    p = w.parentWidget()
    while p is not None:
        if p.objectName() in ("toolGroup", "segBox", "mixSource"):
            return True
        if p.objectName() in ("card", "playerBar", "sidebar", "root"):
            return False
        p = p.parentWidget()
    return False


def size_widget(w: QWidget) -> None:
    name = w.objectName()
    if name in _Sizer.SKIP or w.property("fill"):  # fill: the control fills a tile (bento call-to-action)
        return
    if isinstance(w, QPushButton):
        h = {"nav": H_NAV, "seg": H_IN, "big": H_LG}.get(name, H_IN if _nested(w) else H)
        w.setFixedHeight(h)
        if name == "ghost" and not w.text():
            w.setFixedWidth(h)
    elif isinstance(w, (QComboBox, QLineEdit, QAbstractSpinBox, QKeySequenceEdit)):
        if isinstance(w.parentWidget(), (QComboBox, QAbstractSpinBox, QKeySequenceEdit)):
            return  # the line edit inside an editable combo / spin box
        w.setFixedHeight(H_IN if (_nested(w) or name == "timeEdit") else H)
    elif isinstance(w, QSlider) and w.orientation() == Qt.Horizontal:
        w.setFixedHeight(H_IN if _nested(w) else H)
    elif isinstance(w, QFrame) and name in ("segBox", "toolGroup", "mixSource"):
        w.setFixedHeight(H)


class ThemeManager:
    def __init__(self):
        _load_fonts()
        self.style = "chrome"
        self.name = "dark"
        self.c = _palette(self.style, self.name)
        self.s = STYLES[self.style]["shape"]
        self.font = STYLES[self.style]["font"]
        self._buttons: list[tuple[weakref.ref, str, str, int, str | None]] = []
        self._listeners: list = []
        self.window: QWidget | None = None  # the main window, carries the style sheet (see apply)
        fams = set(QFontDatabase.families())
        self.icon_family = next((f for f in _ICON_FAMILIES if f in fams), None)
        self._sizer = _Sizer()
        QApplication.instance().installEventFilter(self._sizer)

    # ---------- icons ----------

    def _glyph(self, name: str, color: str, size: int, alpha: int = 255) -> QPixmap:
        glyph = ICONS.get(name, "?")
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(2)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        col = QColor(color)
        col.setAlpha(alpha)
        p.setPen(col)
        if self.icon_family:
            f = QFont(self.icon_family)
            f.setPixelSize(int(size * 0.8))
            p.setFont(f)
            p.drawText(pm.rect().adjusted(0, 0, -size, -size), Qt.AlignCenter, glyph)
        else:  # no icon font: draw a simple dot so buttons are still recognisable
            p.setBrush(col)
            p.drawEllipse(size // 2 - 3, size // 2 - 3, 6, 6)
        p.end()
        return pm

    def icon(self, name: str, role: str = "text", size: int = ICON, role_on: str | None = None) -> QIcon:
        icon = QIcon()
        icon.addPixmap(self._glyph(name, self.c[role], size), QIcon.Normal, QIcon.Off)
        icon.addPixmap(self._glyph(name, self.c[role_on or role], size), QIcon.Normal, QIcon.On)
        icon.addPixmap(self._glyph(name, self.c["muted"], size, 110), QIcon.Disabled, QIcon.Off)
        return icon

    def set_icon(self, button: QAbstractButton, name: str, role: str = "text", size: int = ICON,
                 role_on: str | None = None) -> None:
        """Sets an icon that is recolored automatically when the theme changes.
        role_on: color for the checked state (sidebar items)"""
        button.setIcon(self.icon(name, role, size, role_on))
        button.setIconSize(QSize(size, size))
        self._buttons = [b for b in self._buttons if b[0]() is not None and b[0]() is not button]
        self._buttons.append((weakref.ref(button), name, role, size, role_on))

    def on_change(self, fn) -> None:
        """fn runs after every change of the theme. A method is held weakly: a widget that is gone must not stay in
        memory because of it"""
        self._listeners.append(weakref.WeakMethod(fn) if hasattr(fn, "__self__") else lambda: fn)

    # ---------- theme ----------

    def apply(self, name: str, style: str | None = None) -> None:
        self.name = "light" if name == "light" else "dark"
        if style is not None:
            self.style = style if style in STYLES else "chrome"
        self.c = _palette(self.style, self.name)
        self.s = STYLES[self.style]["shape"]
        self.font = STYLES[self.style]["font"]
        app = QApplication.instance()
        f = QFont(self.font)
        f.setPointSizeF(10)
        app.setFont(f)
        # on the window, not on the application: Qt then restyles its widgets in one pass (about 3 times faster), and
        # every menu and dialog here has a parent in the window, so it gets the same style
        (self.window or app).setStyleSheet(stylesheet(self.c, self.s, self.font))
        for cb in self.window.findChildren(QComboBox) if self.window else ():
            box = cb.view().parentWidget()  # the open list: its corners outside the rounded frame
            pal = box.palette()
            for role in (QPalette.Window, QPalette.Base):
                pal.setColor(role, QColor(self.c["surface"]))
            box.setPalette(pal)
        for w in app.allWidgets():
            if w.objectName() in DECOR_NAMES:
                try:
                    decorate(w)
                except RuntimeError:
                    pass
        alive = []
        for ref, icon, role, size, role_on in self._buttons:
            b = ref()
            if b is not None:
                try:
                    b.setIcon(self.icon(icon, role, size, role_on))
                    alive.append((ref, icon, role, size, role_on))
                except RuntimeError:  # widget already deleted on the C++ side
                    pass
        self._buttons = alive
        for ref in list(self._listeners):
            fn = ref()
            try:
                if fn is not None:
                    fn()
                    continue
            except RuntimeError:  # widget already deleted on the C++ side
                pass
            self._listeners.remove(ref)


theme = None  # created in main after QApplication


def init_theme() -> ThemeManager:
    global theme
    theme = ThemeManager()
    return theme


def glossy(color: str, lighter: int = 135) -> str:
    """Y2K gel fill: light top, the color in the middle, slightly darker bottom"""
    q = QColor(color)
    return (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {q.lighter(lighter).name()}, "
            f"stop:0.5 {color}, stop:1 {q.darker(112).name()})")


def _chevron(color: str) -> str:
    """Path of a small down-chevron SVG in the given color (Qt style sheets need a file for the arrow)"""
    import tempfile
    d = Path(tempfile.gettempdir()) / "screen_replay_ui"
    d.mkdir(exist_ok=True)
    f = d / f"chevron_{color.lstrip('#')}.svg"
    if not f.exists():
        f.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
                     f'<path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="{color}" stroke-width="1.8" '
                     f'stroke-linecap="round" stroke-linejoin="round"/></svg>', encoding="utf-8")
    return f.as_posix()


def stylesheet(c: dict, s: dict, font: str) -> str:
    r, r_card, r_sm, bw = s["r"], s["r_card"], s["r_small"], s["bw"]
    tw = s["title_w"]
    gloss = s.get("gloss")
    accent_fill = glossy(c["accent"]) if gloss else c["accent"]
    accent_hover = glossy(c["accent_hover"]) if gloss else c["accent_hover"]
    cta_fill = glossy(c["cta"], 140) if gloss else c["cta"]
    cta_hover = glossy(c["cta_hover"], 140) if gloss else c["cta_hover"]
    side = c["side_a"]
    btn = c["surface2"]
    seg_r = s.get("r_seg", max(4, r - 4))
    q = QColor(c["surface"])
    hud = f"rgba({q.red()}, {q.green()}, {q.blue()}, 0.88)"
    # page titles in the accent color for the chrome and candy styles
    title = c["accent"] if s.get("title_grad") else c["text"]
    big_r = s["r_big"] if s.get("r_big") is not None else (H_LG // 2 if r >= 16 else r + 2)
    return f"""
* {{ font-family: "{font}", "Segoe UI Variable Text", "Segoe UI", sans-serif; font-size: 10pt; color: {c['text']}; }}
QMainWindow, #root {{ background: {c['bg']}; }}
QToolTip {{ background: {c['surface3']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 5px 10px; border-radius: {r_sm}px; }}

#sidebar {{ background: {side}; border: none; border-right: 1px solid {c['side_border']}; }}
#sidebar QLabel {{ color: {c['side_text']}; background: transparent; }}
#appTitle {{ font-size: 13pt; font-weight: {tw}; }}
#sidebar #appSub {{ color: {c['side_muted']}; font-size: 8.5pt; }}
QPushButton#nav {{ text-align: left; padding: 0 14px; border: none; border-radius: {r}px; background: transparent; color: {c['side_muted']}; font-weight: 700; }}
QPushButton#nav:hover {{ background: {c['side_hover']}; color: {c['side_text']}; }}
QPushButton#nav:checked {{ background: {c['side_sel']}; color: {c['side_sel_text']}; }}
#sideSep {{ background: {c['side_border']}; }}

#pageTitle {{ font-size: 20pt; font-weight: {tw}; color: {title}; }}
#sectionTitle {{ font-size: 12pt; font-weight: {tw}; }}
#muted, QLabel[muted="true"] {{ color: {c['muted']}; }}
#card {{ background: {c['surface']}; border: {bw}px solid {c['border']}; border-radius: {r_card}px; }}
#heroTitle {{ font-size: 16pt; font-weight: {tw}; }}
#chip {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {r_sm}px; padding: 3px 10px; color: {c['muted']}; font-weight: 700; }}

QPushButton {{ background: {btn}; border: {bw}px solid {c['border']}; border-radius: {r}px; padding: 0 {PAD_X}px; font-weight: 700; }}
QPushButton:hover {{ background: {c['surface3']}; border-color: {c['accent']}; }}
QPushButton:pressed {{ background: {c['border']}; }}
QPushButton:disabled {{ color: {c['muted']}; border-color: {c['border']}; }}
QPushButton#primary {{ background: {accent_fill}; color: {c['accent_text']}; border: {bw}px solid {c['accent']}; font-weight: 800; }}
QPushButton#primary:hover {{ background: {accent_hover}; border-color: {c['accent_hover']}; }}
QPushButton#primary:disabled {{ background: {c['surface3']}; color: {c['muted']}; border-color: {c['surface3']}; }}
QPushButton#big {{ background: {cta_fill}; color: {c['cta_text']}; border: {bw}px solid {c['cta']}; font-weight: 800; font-size: 12pt; padding: 0 28px; border-radius: {big_r}px; }}
QPushButton#big:hover {{ background: {cta_hover}; border-color: {c['cta_hover']}; }}
QPushButton#big:disabled {{ background: {c['surface3']}; color: {c['muted']}; border-color: {c['surface3']}; }}
QPushButton#danger {{ color: {c['danger']}; }}
QPushButton#danger:hover {{ border-color: {c['danger']}; }}
QPushButton#ghost, QToolButton#ghost {{ background: transparent; border: none; border-radius: {r}px; padding: 0 8px; }}
QPushButton#ghost:hover, QToolButton#ghost:hover {{ background: {c['surface2']}; }}
#segBox {{ background: {c['surface2']}; border: 1px solid {c['border']}; border-radius: {r}px; }}
QPushButton#seg {{ background: transparent; border: none; border-radius: {seg_r}px; padding: 0 14px; color: {c['muted']}; font-weight: 700; }}
QPushButton#seg:hover {{ color: {c['text']}; background: transparent; }}
QPushButton#seg:checked {{ background: {accent_fill}; color: {c['accent_text']}; }}
QPushButton#minuteChip {{ border-radius: {r}px; padding: 0 14px; min-width: 40px; }}
QPushButton#minuteChip:checked {{ background: {accent_fill}; color: {c['accent_text']}; border-color: {c['accent']}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{ background: {c['surface2']}; border: {bw}px solid {c['border']}; border-radius: {r}px; padding: 0 {PAD_X - 4}px; selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; font-weight: 600; }}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {c['muted']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QComboBox:on {{ border-color: {c['accent']}; }}
QComboBox {{ padding-right: 30px; }}
QComboBox::drop-down {{ border: none; width: 30px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{_chevron(c['muted'])}"); width: 12px; height: 12px; margin-right: 12px; }}
QComboBox::down-arrow:on {{ image: url("{_chevron(c['accent'])}"); }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: {bw}px solid {c['border']}; border-radius: {r_sm}px; selection-background-color: {c['surface3']}; selection-color: {c['text']}; outline: none; padding: 4px; }}
QComboBox QAbstractItemView::item {{ min-height: {H_IN}px; padding: 0 10px; border-radius: {max(4, r_sm - 2)}px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QCheckBox {{ spacing: 8px; }}
QSlider {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 8px; background: {c['surface3']}; border-radius: 4px; }}
QSlider::sub-page:horizontal {{ background: {accent_fill}; border-radius: 4px; }}
QSlider::handle:horizontal {{ background: #ffffff; border: 2px solid {c['accent']}; width: 14px; height: 14px; margin: -5px 0; border-radius: 9px; }}
QProgressBar {{ background: {c['surface2']}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {accent_fill}; border-radius: 4px; }}

QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: {c['surface2']}; width: 14px; margin: 2px; border-radius: 5px; }}
QScrollBar::handle:vertical {{ background: {c['muted']}; border-radius: 5px; min-height: 40px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {{ background: {c['accent']}; }}
QScrollBar:horizontal {{ background: {c['surface2']}; height: 14px; margin: 2px; border-radius: 5px; }}
QScrollBar::handle:horizontal {{ background: {c['muted']}; border-radius: 5px; min-width: 40px; }}
QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {{ background: {c['accent']}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; width: 0; height: 0; }}

QListView {{ background: transparent; border: none; outline: none; }}
QPlainTextEdit#log {{ background: {c['surface']}; border: {bw}px solid {c['border']}; border-radius: {r_card}px; font-family: "Cascadia Mono", Consolas, monospace; font-size: 8.5pt; color: {c['muted']}; padding: 10px; }}
QMenu {{ background: {c['surface']}; border: {bw}px solid {c['border']}; border-radius: {r_sm}px; padding: 4px; }}
QMenu::item {{ padding: 0 18px; min-height: {H_IN}px; border-radius: {max(4, r_sm - 2)}px; }}
QMenu::item:selected {{ background: {c['surface3']}; }}
QMenu::item:disabled, QMenu::item:disabled:selected {{ color: {c['muted']}; background: transparent; }}
QGraphicsView#videoView {{ background: transparent; border: none; }}
#playerBar {{ background: {c['surface']}; border: {bw}px solid {c['border']}; border-radius: {r_card}px; }}
#toast {{ background: {c['surface3']}; border: 1px solid {c['border']}; border-radius: {r_sm + 4}px; }}
#toast QLabel {{ color: {c['text']}; }}
#pill {{ background: {c['surface']}; border: 1.5px solid {c['accent']}; border-radius: {H // 2}px; }}
#hudPill {{ background: {hud}; border: 1px solid {c['border']}; border-radius: {H // 2}px; }}
#pillTitle {{ font-size: 10.5pt; font-weight: 800; background: transparent; }}
#displayTitle {{ font-size: 24pt; font-weight: 800; }}
#bigNumber {{ font-size: 64pt; font-weight: 800; color: {c['accent']}; }}
#bigUnit {{ font-size: 16pt; font-weight: 700; color: {c['muted']}; padding-bottom: 14px; }}
#dock {{ background: {c['surface']}; border: 1.5px solid {c['accent']}; border-radius: {r_card + 4}px; }}
#hudDock {{ background: {hud}; border: 1px solid {c['border']}; border-radius: {r_card + 2}px; }}
#hudDock QLabel, #hudPill QLabel {{ background: transparent; }}
#tower {{ background: {c['surface']}; border: 1px solid {c['border']}; border-left: 4px solid {c['cta']}; border-radius: {r_card}px; }}
#tile {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_card + 6}px; }}
#tileCta {{ background: {c['cta']}; border: none; border-radius: {r_card + 6}px; }}
#tileCta:hover {{ background: {c['cta_hover']}; }}
#tileCta QPushButton#big {{ background: transparent; color: {c['cta_text']}; border: none; font-size: 13pt; }}
#tileCta QPushButton#big:hover {{ background: transparent; }}
#kbd {{ background: {c['surface3']}; border: 1px solid {c['border']}; border-bottom: 3px solid {c['border']}; border-radius: 6px; padding: 0 8px; font-weight: 800; font-size: 9pt; color: {c['text']}; }}
#hudCap {{ color: {c['text']}; font-size: 8pt; font-weight: 800; background: transparent; }}
#hudPanel {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r_card}px; }}
#hudPanel QLabel {{ background: transparent; }}
#timeBig {{ font-size: 24pt; font-weight: 800; color: {c['accent']}; }}
#mixInline {{ border: none; background: transparent; }}
QDialog {{ background: {c['surface']}; }}
QMessageBox {{ background: {c['surface']}; }}
""" + style_qss(c, s)


# ---------------------------------------------------------------------------
# per-style decoration: extra style sheet rules and panel effects
# Styles change only colors and visuals. Every rule below keeps the outer size of a control the same as in
# Holo Chrome: a thicker border is paid for by an equally smaller padding, containers keep a 1 px border
# (their thicker outline and shadow are painted by DecorEffect outside the layout)
# ---------------------------------------------------------------------------

def _glass_qss(c: dict, s: dict) -> str:
    """Glass bodies, rims and the wallpaper are painted by glass_paint (see the Liquid Glass painter below);
    the rules here only clear what it paints and color the rest (text, sliders, popups)"""
    g = GLASS[theme.name if theme is not None else "dark"]
    fill = c["fill"]
    pop = c["surface"]
    return _glass_clear() + f"""
QMainWindow {{ background: {g['wall_base']}; }}
#sidebar {{ border: none; border-right: 1px solid transparent; }}
QPushButton#seg:checked, QPushButton#seg:checked:hover {{ color: {c['text']}; }}
QPushButton#nav:checked, QPushButton#nav:checked:hover {{ color: {c['side_sel_text']}; }}
QPushButton:disabled {{ color: {c['muted']}; }}
QComboBox QAbstractItemView, QMenu {{ background: {pop}; border: 1px solid {c['border']}; }}
QToolTip {{ background: {pop}; border: 1px solid {c['border']}; }}
QSlider::groove:horizontal {{ background: {fill}; height: 6px; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: #ffffff; border: 1px solid {c['edge']}; width: 22px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QProgressBar {{ background: {fill}; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {c['fill']}; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {c['muted']}; }}
"""


def _clay_qss(c: dict, s: dict) -> str:
    hi, lo = c["hi"], c["lo"]
    r_card = s["r_card"]
    raised = (f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hi}, stop:1 {c['surface2']}); "
              f"border: 1px solid {c['border']}; border-top-color: {hi}; border-bottom-color: {lo};")
    raised_h = f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hi}, stop:1 {c['surface3']});"
    inset = (f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {lo}, stop:0.4 {c['surface2']}, "
             f"stop:1 {c['surface2']}); border: 1px solid {c['border']}; border-top-color: {lo}; "
             f"border-bottom-color: {hi};")
    return f"""
#sidebar {{ border-right: 1px solid {c['side_a']}; }}
#card, #hudPanel, #playerBar {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hi}, stop:1 {c['surface']}); border: 1px solid {c['border']}; border-top-color: {hi}; border-bottom-color: {lo}; border-radius: {r_card}px; }}
QPlainTextEdit#log {{ {inset} }}
QPushButton {{ {raised} }}
QPushButton:hover {{ {raised_h} border-color: {c['accent']}; border-top-color: {hi}; }}
QPushButton:pressed {{ {inset} }}
QPushButton#primary, QPushButton#big {{ border-top-color: {QColor(c['accent']).lighter(130).name()}; }}
QPushButton#big {{ border-top-color: {QColor(c['cta']).lighter(125).name()}; border-bottom-color: {QColor(c['cta']).darker(125).name()}; }}
#segBox {{ {inset} }}
QPushButton#minuteChip {{ {raised} }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{ {inset} }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QComboBox:on {{ border-color: {c['accent']}; }}
#chip {{ {raised} }}
#kbd {{ {raised} border-bottom: 3px solid {lo}; }}
QSlider::groove:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {lo}, stop:1 {c['surface3']}); }}
QSlider::handle:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 {c['surface2']}); }}
#toast {{ {raised} }}
"""


def _brutal_qss(c: dict, s: dict) -> str:
    b = c["border"]
    # 2 px outline with a 4 px right/bottom edge (the hard shadow); paddings shrink by the same amount
    btn = f"border: 2px solid {b}; border-right-width: 4px; border-bottom-width: 4px;"
    btn_down = "border-top-width: 4px; border-left-width: 4px; border-right-width: 2px; border-bottom-width: 2px;"
    pad = lambda p: f"padding: 0 {p - 3}px 0 {p - 1}px;"  # noqa: E731
    pad_down = lambda p: f"padding: 0 {p - 1}px 0 {p - 3}px;"  # noqa: E731
    return f"""
#sidebar {{ border-right: 1px solid {c['side_border']}; }}
QPushButton#nav:checked {{ border: 2px solid {c['side_border']}; padding: 0 13px; }}
#card, #hudPanel, #playerBar {{ border: 1px solid {b}; border-radius: {s['r_card']}px; }}
QPushButton {{ background: {c['surface']}; {btn} {pad(PAD_X)} }}
QPushButton:hover {{ background: {c['surface3']}; border-color: {b}; }}
QPushButton:pressed {{ background: {c['surface3']}; {btn_down} {pad_down(PAD_X)} }}
QPushButton:disabled {{ border-color: {c['muted']}; }}
QPushButton#primary {{ {btn} border-color: {b}; {pad(PAD_X)} }}
QPushButton#primary:hover {{ border-color: {b}; }}
QPushButton#primary:pressed {{ {btn_down} {pad_down(PAD_X)} }}
QPushButton#big {{ {btn} border-color: {b}; {pad(28)} }}
QPushButton#big:hover {{ border-color: {b}; }}
QPushButton#big:pressed {{ {btn_down} {pad_down(28)} }}
QPushButton#big:disabled, QPushButton#primary:disabled {{ border-color: {c['muted']}; }}
QPushButton#minuteChip {{ {pad(14)} }}
QPushButton#minuteChip:checked {{ border-color: {b}; }}
QPushButton#minuteChip:pressed {{ {pad_down(14)} }}
QPushButton#danger {{ color: {c['danger']}; }}
#segBox {{ border: 1px solid {b}; }}
QPushButton#seg:checked {{ border: 1px solid {b}; padding: 0 13px; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{ background: {c['surface']}; border: 2px solid {b}; padding: 0 {PAD_X - 5}px; }}
QComboBox {{ padding-right: 29px; }}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {b}; background: {c['surface2']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QComboBox:on {{ border-color: {c['accent']}; }}
QComboBox QAbstractItemView, QMenu {{ border: 2px solid {b}; }}
#chip {{ border-color: {b}; color: {c['text']}; }}
#kbd {{ background: {c['surface']}; border: 1px solid {b}; border-bottom: 3px solid {b}; }}
QSlider::groove:horizontal {{ background: {c['surface']}; border: 1px solid {b}; }}
QSlider::sub-page:horizontal {{ border: 1px solid {b}; }}
QSlider::handle:horizontal {{ background: {c['surface']}; border: 2px solid {b}; }}
QProgressBar {{ border: 1px solid {b}; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {c['text']}; }}
#toast {{ border: 2px solid {b}; }}
QToolTip {{ border: 2px solid {b}; }}
"""


def _eva_qss(c: dict, s: dict) -> str:
    """Square amber terminal: hairline frames (soft amber), amber on hover/focus, uppercase-free so text
    widths and layouts stay the same; corner brackets and the halation are painted by DecorEffect"""
    a, soft, b = c["accent"], c["soft"], c["border"]
    return f"""
#sidebar {{ border-right: 1px solid {c['side_border']}; }}
QPushButton#nav {{ border-radius: 0; }}
QPushButton#nav:checked {{ border-left: 3px solid {c['cta']}; padding-left: 11px; }}
#card, #hudPanel, #playerBar {{ background: {c['surface']}; border: 1px solid {b}; border-radius: 0; }}
#hudCap {{ color: {a}; }}
#sectionTitle {{ color: {a}; }}
#chip {{ border-radius: 0; border-color: {b}; }}
QPushButton {{ background: {c['surface2']}; border-color: {b}; }}
QPushButton:hover {{ background: {c['surface3']}; border-color: {a}; color: {a}; }}
QPushButton:pressed {{ background: {a}; color: {c['accent_text']}; }}
QPushButton#primary:hover {{ color: {c['accent_text']}; }}
QPushButton#big:hover {{ color: {c['cta_text']}; }}
QPushButton#danger:hover {{ color: {c['danger']}; border-color: {c['danger']}; }}
QPushButton#ghost:hover, QToolButton#ghost:hover {{ border: none; }}
QPushButton#seg:hover {{ color: {a}; }}
QPushButton#seg:checked, QPushButton#seg:checked:hover {{ color: {c['accent_text']}; }}
QPushButton#minuteChip:checked:hover {{ color: {c['accent_text']}; }}
#segBox {{ border-color: {b}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{ background: {c['bg']}; border-color: {b}; }}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {a}; }}
QComboBox QAbstractItemView, QMenu {{ border: 1px solid {a}; border-radius: 0; }}
QComboBox QAbstractItemView::item, QMenu::item {{ border-radius: 0; }}
QComboBox QAbstractItemView, QMenu::item:selected {{ selection-background-color: {c['surface3']}; }}
QMenu::item:selected {{ background: {c['surface3']}; color: {a}; }}
QToolTip {{ border: 1px solid {a}; border-radius: 0; }}
#kbd {{ background: {c['bg']}; border: 1px solid {a}; border-bottom: 3px solid {a}; border-radius: 0; color: {a}; }}
QSlider::groove:horizontal {{ background: {soft}; border-radius: 0; }}
QSlider::sub-page:horizontal {{ border-radius: 0; }}
QSlider::handle:horizontal {{ background: {c['bg']}; border: 2px solid {a}; border-radius: 0; }}
QProgressBar, QProgressBar::chunk {{ border-radius: 0; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; border-radius: 0; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {soft}; border-radius: 0; }}
QPlainTextEdit#log {{ background: {c['bg']}; border-color: {b}; color: {a}; border-radius: 0; }}
#toast {{ border: 1px solid {a}; border-left: 3px solid {a}; border-radius: 0; }}
#pill, #hudPill, #dock, #hudDock, #tile, #tileCta, #tower {{ border-radius: 0; }}
"""


_STYLE_QSS = {"glass": _glass_qss, "clay": _clay_qss, "brutal": _brutal_qss, "eva": _eva_qss}


def style_qss(c: dict, s: dict) -> str:
    fn = _STYLE_QSS.get(s.get("kind", "chrome"))
    return fn(c, s) if fn else ""


def editor_qss(c: dict) -> str:
    """Style-specific rules for the player/editor controls (appended to player.editor_css)"""
    s = theme.s if theme else STYLES["chrome"]["shape"]
    kind = s.get("kind")
    if kind == "glass":  # bodies are painted by glass_paint
        return _glass_clear() + f"""
QPushButton#chip:checked, QPushButton#chip:checked:hover {{ color: {c['accent_text']}; }}
QPushButton[glassCta="true"], QPushButton[glassCta="true"]:hover {{ color: {c['cta_text']}; }}
#mixRow {{ border-top: 1px solid {c['edge']}; }}
#vsep {{ background: {c['edge']}; }}
"""
    if kind == "clay":
        hi, lo = c["hi"], c["lo"]
        raised = (f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hi}, stop:1 {c['surface2']}); "
                  f"border: 1px solid {c['border']}; border-top-color: {hi}; border-bottom-color: {lo};")
        inset = (f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {lo}, stop:0.4 {c['surface2']}, "
                 f"stop:1 {c['surface2']}); border: 1px solid {c['border']}; border-top-color: {lo}; "
                 f"border-bottom-color: {hi};")
        return f"""
#toolGroup, #mixSource {{ {raised} }}
QPushButton#chip {{ {raised} }}
QLineEdit#timeEdit {{ {inset} }}
QLineEdit#timeEdit:focus {{ border-color: {c['accent']}; }}
"""
    if kind == "brutal":
        b = c["border"]
        return f"""
#toolGroup, #mixSource {{ background: {c['surface']}; border: 1px solid {b}; }}
QPushButton#chip {{ background: {c['surface']}; border: 2px solid {b}; border-right-width: 4px; border-bottom-width: 4px; padding: 0 11px 0 13px; color: {c['text']}; }}
QPushButton#chip:checked {{ border-color: {b}; }}
QPushButton#playBtn {{ border: 2px solid {b}; }}
QPushButton#iconBtn:checked {{ border: 1px solid {b}; }}
QLineEdit#timeEdit {{ border: 1px solid {b}; }}
QLineEdit#timeEdit:focus {{ border-color: {c['accent']}; }}
#vsep {{ background: {b}; }}
"""
    if kind == "eva":
        a, b = c["accent"], c["border"]
        return f"""
#toolGroup, #mixSource {{ background: {c['surface']}; border: 1px solid {b}; border-radius: 0; }}
QPushButton#chip {{ border-radius: 0; border-color: {b}; }}
QPushButton#chip:hover {{ border-color: {a}; }}
QPushButton#playBtn {{ border-radius: 0; }}
QPushButton#iconBtn, #toolGroup QPushButton#iconBtn, #mixSource QPushButton#iconBtn {{ border-radius: 0; }}
QLineEdit#timeEdit {{ background: {c['bg']}; border: 1px solid {b}; border-radius: 0; color: {a}; }}
QLineEdit#timeEdit:focus {{ border-color: {a}; }}
#vsep {{ background: {b}; }}
"""
    return ""


DECOR_NAMES = ("card", "hudPanel", "playerBar")


class DecorEffect(QGraphicsEffect):
    """Paints a panel's shadow (soft clay / glass or hard brutalist) and an extra outline around the widget,
    outside its layout: the widget keeps its size and its contents are not moved.
    layers: (dx, dy, grow, QColor) rounded rects painted under the panel, clipped to outside the panel,
    so a translucent panel is not darkened by its own shadow"""

    def __init__(self, key: tuple, radius: float, layers: list, stroke_w: float = 0.0, stroke: QColor | None = None,
                 brackets: tuple | None = None):
        super().__init__()
        self.brackets = brackets  # (length, width, offset, QColor): HUD corner brackets outside the panel
        self.key = key
        self.radius = radius
        self.layers = layers
        self.stroke_w = stroke_w
        self.stroke = stroke
        ext = 0
        for dx, dy, g, _ in layers:
            ext = max(ext, abs(dx) + g, abs(dy) + g)
        if brackets:
            ext = max(ext, brackets[2] + brackets[1])
        self.ext = int(ext + 0.999) + 1

    def boundingRectFor(self, rect: QRectF) -> QRectF:  # noqa: N802
        e = self.ext
        return rect.adjusted(-e, -e, e, e)

    def draw(self, p: QPainter) -> None:
        r = self.sourceBoundingRect(Qt.LogicalCoordinates)
        rad = self.radius
        if self.layers:
            body = QPainterPath()
            body.addRoundedRect(r, rad, rad)
            clip = QPainterPath()
            clip.addRect(self.boundingRectFor(r))
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setClipPath(clip.subtracted(body))
            p.setPen(Qt.NoPen)
            for dx, dy, g, col in self.layers:
                p.setBrush(col)
                p.drawRoundedRect(r.adjusted(-g, -g, g, g).translated(dx, dy), rad + g, rad + g)
            p.restore()
        if self.brackets:  # before the source: in nested pages nothing drawn after drawSource shows up
            L, w, o, color = self.brackets
            L = min(L, r.width() / 3, r.height() / 3)
            p.save()
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            x0, y0, x1, y1 = r.left() - o - w, r.top() - o - w, r.right() + o, r.bottom() + o
            for x, y, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
                hx = x if dx > 0 else x - L + w
                vy = y if dy > 0 else y - L + w
                p.drawRect(QRectF(hx, y, L, w))
                p.drawRect(QRectF(x, vy, w, L))
            p.restore()
        self.drawSource(p)
        if self.stroke_w and self.stroke is not None:
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(self.stroke, self.stroke_w))
            p.setBrush(Qt.NoBrush)
            h = self.stroke_w / 2
            p.drawRoundedRect(r.adjusted(h, h, -h, -h), max(0.0, rad - h), max(0.0, rad - h))
            p.restore()

def _decor_effect() -> DecorEffect | None:
    if theme is None:
        return None
    kind = theme.s.get("kind")
    c = theme.c
    rad = theme.s["r_card"]
    key = (kind, theme.name)

    def col(hex_: str, a: float) -> QColor:
        q = QColor(hex_)
        q.setAlphaF(a)
        return q
    if kind == "brutal":
        return DecorEffect(key, rad, [(5, 5, 0, QColor(c["shadow"]))], 2.0, QColor(c["border"]))
    if kind == "clay":
        a = 0.08 if theme.name == "light" else 0.16
        layers = [(0, 1 + i, 1 + i, col(c["shadow"], a)) for i in range(4)]  # reaches 8 px down, 4 px aside
        return DecorEffect(key, rad, layers)
    if kind == "eva":
        # amber halation (dark only) and square corner brackets hugging the frame from outside (2 px, so panels
        # 8 px apart never touch)
        layers = [] if theme.name == "light" else [(0, 0, 1 + i, col(c["line"], 0.07 - i * 0.015)) for i in range(4)]
        return DecorEffect(key, 0, layers, brackets=(12, 2, 0, QColor(c["line"])))
    if kind == "glass":
        a = 0.05 if theme.name == "light" else 0.10
        layers = [(0, 1 + i * 0.75, 1 + i, col(c["shadow"], a)) for i in range(4)]  # within SHADOW_PAD
        return DecorEffect(key, rad, layers)
    return None


def decorate(w: QWidget) -> None:
    """Gives a panel the effect of the active style (or takes it away); called on polish and theme change"""
    if w.objectName() not in DECOR_NAMES:
        return
    cur = w.graphicsEffect()
    if cur is not None and not isinstance(cur, DecorEffect):
        return  # an effect set by the page itself
    eff = _decor_effect()
    if eff is None:
        if cur is not None:
            w.setGraphicsEffect(None)
        return
    if isinstance(cur, DecorEffect) and cur.key == eff.key:
        return
    eff.setParent(w)  # owned by the widget, so Python does not delete it
    w.setGraphicsEffect(eff)


# ---------------------------------------------------------------------------
# Liquid Glass painter
# Qt style sheets draw a rounded border as separate pieces, so a translucent border doubles its alpha where
# the pieces meet (bright ticks at button corners) and a border with a different top color shows seams.
# In the glass style every control and panel is therefore painted here, with one antialiased path per layer:
# a translucent fill with a soft top sheen, a dark hairline outside and a specular rim inside that is
# brightest at the top-left and bottom-right like light caught on the edge of a glass lens.
# The style sheet keeps every border width (so sizes and paddings are the same as in other styles) and only
# makes backgrounds and borders transparent. The application event filter (_Sizer) paints the glass body
# before the widget's own paintEvent (text, icons, arrows) and the rim after it
# ---------------------------------------------------------------------------

GLASS = {
    "dark": {
        "ctl": ((255, 255, 255, 0.17), (255, 255, 255, 0.07)),       # neutral control fill, top -> bottom
        "ctl_hover": ((255, 255, 255, 0.24), (255, 255, 255, 0.12)),
        "ctl_down": ((255, 255, 255, 0.09), (255, 255, 255, 0.05)),
        "faint": ((255, 255, 255, 0.10), (255, 255, 255, 0.05)),     # hover of flat buttons (nav, ghost)
        "thumb": ((255, 255, 255, 0.30), (255, 255, 255, 0.18)),     # selected segment
        "panel": ((255, 255, 255, 0.11), (255, 255, 255, 0.045)),
        "panel_tint": (10, 12, 26, 0.32),                            # darkens the wallpaper under panels
        "well": (118, 118, 128, 0.26),                               # recessed fields and tracks
        "well_hover": (118, 118, 128, 0.34),
        "well_shade": (0, 0, 0, 0.28),                               # inner shadow along a field's top
        "outline": (0, 0, 0, 0.38),
        "rim": (0.62, 0.10, 0.34),                                   # specular rim: top-left, sides, bottom-right
        "sheen": 0.16,                                               # white sheen on tinted buttons
        "wall_base": "#0c0d10",   # neutral graphite, only light and shade (user asked: no color accents)
        "wall": ((0.10, 0.10, 0.55, "#3a3d46", 0.70), (0.92, 0.12, 0.50, "#34333b", 0.60),
                 (0.75, 0.92, 0.60, "#2c3036", 0.65), (0.15, 0.95, 0.45, "#26272c", 0.50),
                 (0.55, 0.40, 0.35, "#4a4c55", 0.30)),
    },
    "light": {
        "ctl": ((255, 255, 255, 0.90), (255, 255, 255, 0.62)),
        "ctl_hover": ((255, 255, 255, 1.00), (255, 255, 255, 0.80)),
        "ctl_down": ((240, 243, 250, 0.80), (232, 236, 245, 0.70)),
        "faint": ((255, 255, 255, 0.55), (255, 255, 255, 0.35)),
        "thumb": ((255, 255, 255, 1.00), (255, 255, 255, 0.94)),
        "panel": ((255, 255, 255, 0.66), (255, 255, 255, 0.44)),
        "panel_tint": None,
        "well": (118, 118, 128, 0.13),
        "well_hover": (118, 118, 128, 0.19),
        "well_shade": (0, 0, 0, 0.05),
        "outline": (24, 34, 70, 0.12),
        "rim": (1.0, 0.45, 0.85),
        "sheen": 0.22,
        "wall_base": "#e6e8ec",   # neutral silver, only light and shade
        "wall": ((0.08, 0.10, 0.60, "#ffffff", 0.90), (0.94, 0.08, 0.55, "#d6d9e0", 0.80),
                 (0.78, 0.94, 0.62, "#f6f6f8", 0.85), (0.14, 0.92, 0.50, "#cfd3da", 0.60),
                 (0.55, 0.50, 0.40, "#ffffff", 0.50)),
    },
}

# objects the glass painter draws; buttons and fields are matched by class
GLASS_FRAMES = {"card": "panel", "hudPanel": "panel", "playerBar": "panel", "toast": "toast", "log": "panel",
                "sidebar": "sidebar", "segBox": "track", "toolGroup": "track", "mixSource": "track",
                "statusChip": "chip", "statusCard": "status", "chip": "chip", "kbd": "key", "root": "wall"}
_FIELDS = (QLineEdit, QComboBox, QAbstractSpinBox, QKeySequenceEdit)
_wall_cache: dict = {}


def _rgba(t, k: float = 1.0) -> QColor:
    q = QColor(t[0], t[1], t[2])
    q.setAlphaF(max(0.0, min(1.0, t[3] * k)))
    return q


def _alpha(color, a: float) -> QColor:
    q = QColor(color)
    q.setAlphaF(max(0.0, min(1.0, a)))
    return q


def glass_color(key: str) -> QColor:
    """A glass token of the active mode as a QColor (well, outline, ...) for custom-painted widgets"""
    return _rgba(GLASS[theme.name if theme is not None else "dark"][key])


def glass_wallpaper(mode: str) -> QPixmap:
    """Soft multi-color wallpaper behind the glass (like the iOS 26 default wallpapers), made once per mode"""
    pm = _wall_cache.get(mode)
    if pm is None:
        from PySide6.QtGui import QImage, QRadialGradient
        g = GLASS[mode]
        w, h = 1600, 1000
        img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor(g["wall_base"]))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        for x, y, rad, col, a in g["wall"]:
            rg = QRadialGradient(x * w, y * h, rad * w)
            rg.setColorAt(0.0, _alpha(col, a))
            rg.setColorAt(0.55, _alpha(col, a * 0.45))
            rg.setColorAt(1.0, _alpha(col, 0.0))
            p.fillRect(img.rect(), rg)
        p.end()
        pm = QPixmap.fromImage(img)
        _wall_cache[mode] = pm
    return pm


def _vgrad(r: QRectF, top: QColor, bot: QColor):
    from PySide6.QtGui import QLinearGradient
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    g.setColorAt(0.0, top)
    g.setColorAt(1.0, bot)
    return g


def _round(p: QPainter, r: QRectF, rad: float, brush=None, pen=None) -> None:
    p.setPen(pen if pen is not None else Qt.NoPen)
    p.setBrush(brush if brush is not None else Qt.NoBrush)
    rad = min(rad, r.height() / 2, r.width() / 2)
    p.drawRoundedRect(r, rad, rad)


def _specular(r: QRectF, k: float = 1.0, color: QColor | None = None):
    """Brush for the inner rim: bright at the top-left and bottom-right corners, dim on the sides"""
    from PySide6.QtGui import QConicalGradient
    g = GLASS[theme.name]
    hi, lo, br = g["rim"]
    base = QColor(color) if color is not None else QColor(255, 255, 255)
    cg = QConicalGradient(r.center(), 0)  # angle 0 = 3 o'clock, counter-clockwise
    for pos, a in ((0.0, lo), (0.16, lo * 1.6), (0.36, hi), (0.52, lo * 1.4), (0.64, lo),
                   (0.86, br), (1.0, lo)):
        cg.setColorAt(pos, _alpha(base, a * k))
    return cg


def _glass_body(p: QPainter, r: QRectF, rad: float, fill, *, outline: bool = True) -> None:
    """Fill plus the dark hairline that separates glass from a light background"""
    g = GLASS[theme.name]
    _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, brush=fill,
           pen=QPen(_rgba(g["outline"]), 1) if outline else None)


def _glass_rim(p: QPainter, r: QRectF, rad: float, k: float = 1.0, color: QColor | None = None) -> None:
    _round(p, r.adjusted(1.5, 1.5, -1.5, -1.5), max(0.0, rad - 1.5),
           pen=QPen(_specular(r, k, color), 1.0))


def _tint_fill(r: QRectF, color: str, a: float = 1.0):
    """Prominent glass: the neutral accent (frosted white on dark, smoky graphite on light), still see-through"""
    q = QColor(color)
    top = q.lighter(108) if theme.name == "dark" else q.lighter(116)
    top.setAlphaF(0.84 * a)
    bot = QColor(q)
    bot.setAlphaF(0.72 * a)
    return _vgrad(r, top, bot)


def _sheen(p: QPainter, r: QRectF, rad: float) -> None:
    """Soft white light on the upper half of a tinted control"""
    k = GLASS[theme.name]["sheen"]
    top = QColor(255, 255, 255)
    top.setAlphaF(k)
    clear = QColor(255, 255, 255, 0)
    from PySide6.QtGui import QLinearGradient
    lg = QLinearGradient(r.topLeft(), r.bottomLeft())
    lg.setColorAt(0.0, top)
    lg.setColorAt(0.55, clear)
    _round(p, r.adjusted(1, 1, -1, -1), max(0.0, rad - 1), brush=lg)


def _button_look(w: QPushButton):
    """(kind, color): kind is None (nothing painted), "glass", "hover", "thumb" or "tint" """
    name = w.objectName()
    c = theme.c
    on = w.isCheckable() and w.isChecked()
    hov = w.underMouse() and w.isEnabled()
    if not w.isEnabled():
        if name in ("seg", "nav", "ghost", "iconBtn") and not on:
            return None, None
        return "glass", None
    if name == "playBtn" or w.property("glassCta"):  # user asked: play, export and save clip in the green
        return "tint", c["cta_hover"] if hov else c["cta"]
    if name == "primary":
        return "tint", c["accent_hover"] if hov else c["accent"]
    if name == "big":
        return "tint", c["cta_hover"] if hov else c["cta"]
    if name == "nav":
        return ("thumb", None) if on else (("hover", None) if hov else (None, None))
    if name == "seg":
        return ("thumb", None) if on else (None, None)
    if name in ("ghost", "iconBtn"):
        return ("tint", c["accent"]) if on else (("hover", None) if hov else (None, None))
    if on:  # minute presets, editor chips
        return "tint", c["accent_hover"] if hov else c["accent"]
    return "glass", None


def _paint_button(w: QPushButton, p: QPainter, after: bool) -> None:
    r = QRectF(w.rect())
    rad = r.height() / 2  # capsules everywhere, like iOS 26
    kind, color = _button_look(w)
    if kind is None:
        return
    g = GLASS[theme.name]
    dim = 1.0 if w.isEnabled() else 0.55
    if after:
        k = {"tint": 0.6 if theme.name == "light" else 0.8, "hover": 0.6, "thumb": 1.0}.get(kind, 1.0) * dim
        _glass_rim(p, r, rad, k)
        return
    if kind == "tint":  # no dark hairline: a colored button needs no separation from the background
        _glass_body(p, r, rad, _tint_fill(r, color, 0.8 if w.isDown() else 1.0), outline=False)
        _sheen(p, r, rad)
    elif kind == "hover":
        _glass_body(p, r, rad, _vgrad(r, _rgba(g["faint"][0]), _rgba(g["faint"][1])), outline=False)
    elif kind == "thumb":
        _glass_body(p, r, rad, _vgrad(r, _rgba(g["thumb"][0]), _rgba(g["thumb"][1])))
    else:
        key = "ctl_down" if w.isDown() else "ctl_hover" if w.underMouse() and w.isEnabled() else "ctl"
        _glass_body(p, r, rad, _vgrad(r, _rgba(g[key][0], dim), _rgba(g[key][1], dim)))


def _field_open(w: QWidget) -> bool:
    if w.hasFocus():
        return True
    if isinstance(w, QComboBox):
        try:
            return w.view().isVisible()
        except RuntimeError:
            return False
    return False


def _well_shade(p: QPainter, r: QRectF, rad: float) -> None:
    """Inner shadow along the top of a recessed field or track, fading out by the middle"""
    from PySide6.QtGui import QLinearGradient
    g = GLASS[theme.name]
    lg = QLinearGradient(r.topLeft(), r.bottomLeft())
    lg.setColorAt(0.0, _rgba(g["well_shade"]))
    lg.setColorAt(0.5, _rgba(g["well_shade"], 0.0))
    _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, brush=lg)


def _paint_field(w: QWidget, p: QPainter, after: bool) -> None:
    g = GLASS[theme.name]
    r = QRectF(w.rect())
    rad = r.height() / 2
    if isinstance(w, QComboBox) and isinstance(w.parentWidget(), QFrame) and w.parentWidget().objectName() == "toolGroup":
        if not after and w.underMouse():  # flat dropdown inside an editor tool group
            _glass_body(p, r, rad, _vgrad(r, _rgba(g["faint"][0]), _rgba(g["faint"][1])), outline=False)
        return
    if after:
        if _field_open(w):
            _round(p, r.adjusted(1, 1, -1, -1), rad - 1, pen=QPen(_alpha(theme.c["accent"], 0.95), 2))
        else:
            # light caught on the lower edge of a recessed field
            _round(p, r.adjusted(1.5, 1.5, -1.5, -1.5), rad - 1.5, pen=QPen(_specular(r, 0.35), 1))
        return
    well = _rgba(g["well_hover"] if (w.underMouse() and w.isEnabled()) else g["well"])
    _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, brush=well)
    _well_shade(p, r, rad)


def _paint_frame(w: QWidget, role: str, p: QPainter, after: bool) -> None:
    g = GLASS[theme.name]
    c = theme.c
    s = theme.s
    r = QRectF(w.rect())
    if role == "wall":
        if not after:
            # scaled once per window size: the root repaints under every translucent child that changes
            dpr = w.devicePixelRatioF()
            key = (theme.name, w.width(), w.height(), dpr)
            pm = _wall_cache.get(key)
            if pm is None:
                for k in [k for k in _wall_cache if isinstance(k, tuple)]:
                    del _wall_cache[k]
                src = glass_wallpaper(theme.name)
                pm = src.scaled(max(1, int(w.width() * dpr)), max(1, int(w.height() * dpr)),
                                Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                _wall_cache[key] = pm
            p.drawPixmap(0, 0, pm)
        return
    if role == "sidebar":
        if not after:
            p.fillRect(r, _vgrad(r, _rgba(g["panel"][0]), _rgba(g["panel"][1])))
            if g["panel_tint"]:
                p.fillRect(r, _rgba(g["panel_tint"]))
        else:
            from PySide6.QtGui import QLinearGradient
            lg = QLinearGradient(r.topRight(), r.bottomRight())
            hi, lo, br = g["rim"]
            lg.setColorAt(0.0, _alpha("#ffffff", hi))
            lg.setColorAt(0.5, _alpha("#ffffff", lo * 2))
            lg.setColorAt(1.0, _alpha("#ffffff", br))
            p.setPen(Qt.NoPen)
            p.fillRect(QRectF(r.right() - 1, 0, 1, r.height()), _rgba(g["outline"]))
            p.fillRect(QRectF(r.right() - 2, 0, 1, r.height()), lg)
        return
    if role in ("panel", "toast"):
        rad = s["r_card"] if role == "panel" else s["r_small"] + 4
        if not after:
            if g["panel_tint"]:
                _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, brush=_rgba(g["panel_tint"]))
            _glass_body(p, r, rad, _vgrad(r, _rgba(g["panel"][0]), _rgba(g["panel"][1])))
        else:
            _glass_rim(p, r, rad)
        return
    if role == "track":
        rad = r.height() / 2
        if not after:
            _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, brush=_rgba(g["well"]))
            _well_shade(p, r, rad)
        else:
            _round(p, r.adjusted(1.5, 1.5, -1.5, -1.5), rad - 1.5, pen=QPen(_specular(r, 0.3), 1))
        return
    if role == "chip":
        rad = r.height() / 2
        kind = getattr(w, "kind", "info")
        if kind == "off":
            if not after:
                pen = QPen(_alpha(c["muted"], 0.75), 1, Qt.DashLine)
                _round(p, r.adjusted(0.5, 0.5, -0.5, -0.5), rad, pen=pen)
            return
        if not after:
            _glass_body(p, r, rad, _vgrad(r, _rgba(g["ctl"][0]), _rgba(g["ctl"][1])))
        else:
            _glass_rim(p, r, rad, 0.9)
        return
    if role == "status":
        rad = min(s["r"], r.height() / 2)
        if not after:  # neutral glass, only the status dot carries the color
            _glass_body(p, r, rad, _vgrad(r, _rgba(g["ctl"][0]), _rgba(g["ctl"][1])))
        else:
            _glass_rim(p, r, rad, 0.8)
        return
    if role == "key":
        rad = 6.0
        if not after:
            body = r.adjusted(0, 0, 0, 0)
            _glass_body(p, body, rad, _vgrad(r, _rgba(g["ctl"][0]), _rgba(g["ctl"][1])))
            lip = _rgba(g["outline"], 0.8)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
            p.setClipPath(clip)
            p.fillRect(QRectF(r.left(), r.bottom() - 3, r.width(), 3), lip)
            p.restore()
        else:
            _glass_rim(p, r.adjusted(0, 0, 0, -2), rad, 0.9)


def glass_role(w: QWidget) -> str | None:
    if isinstance(w, QPushButton):
        return "button"
    if isinstance(w, _FIELDS):
        par = w.parentWidget()
        if isinstance(par, (QComboBox, QAbstractSpinBox, QKeySequenceEdit)):
            return None  # the line edit inside a combo / spin box: its parent is painted
        return "field"
    return GLASS_FRAMES.get(w.objectName())


def glass_paint(w: QWidget, ev) -> bool:
    """Paints a glass widget around its own paintEvent. Returns True when the event was handled"""
    role = glass_role(w)
    if role is None:
        return False
    p = QPainter(w)
    p.setRenderHint(QPainter.Antialiasing)
    try:
        if role == "button":
            _paint_button(w, p, False)
        elif role == "field":
            _paint_field(w, p, False)
        else:
            _paint_frame(w, role, p, False)
    finally:
        p.end()
    if isinstance(w, QAbstractScrollArea):
        QFrame.paintEvent(w, ev)  # the frame only: the text is painted by the viewport's own paint event
    else:
        type(w).paintEvent(w, ev)
    if role == "wall":
        return True
    p = QPainter(w)
    p.setRenderHint(QPainter.Antialiasing)
    try:
        if role == "button":
            _paint_button(w, p, True)
        elif role == "field":
            _paint_field(w, p, True)
        else:
            _paint_frame(w, role, p, True)
    finally:
        p.end()
    return True


def _glass_clear() -> str:
    """Style sheet rules that hand backgrounds and borders of glass widgets over to the glass painter.
    Border widths stay as they are (sizes do not change); every state is listed so no rule of the base
    style sheet wins by specificity"""
    states = ("", ":hover", ":pressed", ":checked", ":checked:hover", ":disabled", ":focus", ":on")
    btn = ["QPushButton"] + [f"QPushButton#{n}" for n in ("primary", "big", "ghost", "seg", "minuteChip", "nav",
                                                             "danger", "chip", "iconBtn", "playBtn", "toolBtn")]
    btn += ["#toolGroup QPushButton#iconBtn", "#mixSource QPushButton#iconBtn"]
    fld = ["QLineEdit", "QSpinBox", "QDoubleSpinBox", "QComboBox", "QKeySequenceEdit", "QLineEdit#timeEdit",
           "#toolGroup QComboBox"]
    frames = ["#card", "#hudPanel", "#playerBar", "#toast", "QPlainTextEdit#log", "#sidebar", "#segBox",
              "#toolGroup", "#mixSource", "#chip", "#kbd", "#root"]
    sel = ", ".join(f"{b}{st}" for b in btn + fld for st in states)
    return (f"{sel} {{ background: transparent; border-color: transparent; }}\n"
            f"{', '.join(frames)} {{ background: transparent; border-color: transparent; }}\n")
