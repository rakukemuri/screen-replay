"""Clip library: scanning folders, metadata/thumbnail cache, gallery view with hover scrubbing"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (QAbstractListModel, QFile, QFileSystemWatcher, QModelIndex, QObject, QPoint,
                            QRect, QRectF, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListView, QMenu, QMessageBox, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)
from PySide6.QtCore import QUrl

import media
import obs_controller as oc
import replay
import subtitles

from i18n import tr, tr_count, tr_error

from . import theme as th
from .widgets import PageHeader, Segmented, run_bg

log = logging.getLogger("screen_replay.library")

CACHE_DIR = oc.APP_DIR / "cache"
THUMBS = CACHE_DIR / "thumbs"
CACHE_FILE = CACHE_DIR / "library.json"
SPRITE_FRAMES = 24
SPRITE_KEEP = 8  # decoded hover strips kept in memory
_sprites: "OrderedDict[str, QPixmap]" = OrderedDict()

CARD_W, CARD_H, THUMB_H = 288, 238, 162


@dataclass
class Entry:
    path: Path
    kind: str  # "replay" | "edit"
    size: int
    mtime: float
    info: media.MediaInfo | None = None
    thumb: QPixmap | None = None
    sprite_path: Path | None = None  # hover strip on disk; the picture is loaded only while it is needed
    sprite_tried: bool = False
    sprite_frames: int = 0
    busy: bool = False
    failed: bool = False  # ffmpeg could not read it

    @property
    def sprite(self) -> QPixmap | None:
        """The hover strip (24 frames, ~4 MB decoded). Every clip used to keep its own in memory, 4.5 MB per
        clip for the whole gallery; now only the last SPRITE_KEEP hovered ones are held"""
        if self.sprite_path is None:
            return None
        k = str(self.sprite_path)
        pm = _sprites.get(k)
        if pm is None:
            pm = QPixmap(k)
            _sprites[k] = pm
            while len(_sprites) > SPRITE_KEEP:
                _sprites.popitem(last=False)
        else:
            _sprites.move_to_end(k)
        return pm

    @property
    def key(self) -> str:
        return hashlib.sha1(f"{self.path}|{self.size}|{int(self.mtime)}".encode()).hexdigest()[:16]


def when_text(mtime: float) -> str:
    return datetime.fromtimestamp(mtime).strftime(tr("%d %b %Y, %H:%M"))  # month names come out in English only


def size_text(n: int) -> str:
    num, unit = media.human_size(n).split(" ")
    return f"{num} {tr(unit)}"


def open_in_explorer(path: Path) -> None:
    import subprocess
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class LibraryStore(QObject):
    """Single source of truth for all clips, shared by the gallery and the home page"""
    changed = Signal()
    entryUpdated = Signal(str)

    def __init__(self, cfg: dict):
        super().__init__()
        self.entries: dict[str, Entry] = {}
        self.cfg = cfg
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self._debounce.start())
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(800)
        self._debounce.timeout.connect(self.rescan)
        self._later = QTimer(self)  # looks again at files that are still being written
        self._later.setSingleShot(True)
        self._later.setInterval(3000)
        self._later.timeout.connect(self.rescan)
        self._save_soon = QTimer(self)  # one write for a whole batch of new clips
        self._save_soon.setSingleShot(True)
        self._save_soon.setInterval(1500)
        self._save_soon.timeout.connect(self._save_cache)
        self._watched: tuple[Path, ...] = ()
        self._cache = self._load_cache()
        self._swept = False
        self.set_config(cfg)

    # ---------- folders ----------
    def chosen(self) -> tuple[Path, Path]:
        return oc.resolve_path(self.cfg["replay"]["clips_dir"]), oc.resolve_path(self.cfg["gui"]["edits_dir"])

    def folders(self) -> tuple[Path, Path]:
        """Where the clips really are: a default folder stands in for a chosen one that is not available"""
        try:
            return oc.clips_dir(self.cfg), oc.edits_dir(self.cfg)
        except OSError:
            return self.chosen()

    def set_config(self, cfg: dict) -> None:
        self.cfg = cfg
        self.rescan()

    def _watch(self, folders: tuple[Path, ...]) -> None:
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        for d in set(folders):
            self.watcher.addPath(str(d))
        self._watched = folders

    # ---------- cache ----------
    def _load_cache(self) -> dict:
        try:
            cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return cache if isinstance(cache, dict) else {}

    def _save_cache(self) -> None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps(self._cache), encoding="utf-8")
        except OSError:
            pass

    def _sweep_cache(self) -> None:
        """Once per start: thumbnails and metadata of clips that no longer exist (deleted or renamed outside the
        program) are removed, so the cache does not grow forever and keeps no frames of deleted videos.
        Subtitles are not touched here: they may hold the user's edits and the clip may only be on an
        unplugged drive"""
        keys = {e.key for e in self.entries.values()}
        stale = [k for k in self._cache if k not in keys]
        for k in stale:
            del self._cache[k]
        if stale:
            self._save_cache()

        def work():
            n = 0
            try:
                files = list(THUMBS.iterdir())
            except OSError:
                return 0
            for f in files:
                if f.suffix.lower() == ".jpg" and f.stem.split("_")[0] not in keys:
                    try:
                        f.unlink()
                        n += 1
                    except OSError:
                        pass
            return n

        run_bg(work, on_done=lambda n: n and log.info("Removed %d cached thumbnails of clips that are gone", n),
               pool=self.pool)

    def forget(self, e: Entry, subs_file: Path | None = None) -> None:
        """Removes everything cached about a deleted clip: thumbnail, hover strip, metadata, recognised speech"""
        sprite = THUMBS / f"{e.key}_s{SPRITE_FRAMES}.jpg"
        _sprites.pop(str(sprite), None)
        for f in (THUMBS / f"{e.key}.jpg", sprite, subs_file):
            if f is not None:
                try:
                    f.unlink()
                except OSError:
                    pass
        if self._cache.pop(e.key, None) is not None:
            self._save_soon.start()
        self.entries.pop(str(e.path), None)

    # ---------- scanning ----------
    def rescan(self) -> None:
        clips, edits = folders = self.folders()
        if folders != self._watched:
            self._watch(folders)
        found: dict[str, Entry] = {}
        recent = False
        now = time.time()
        for folder, kind in ((clips, "replay"), (edits, "edit")):
            try:
                files = list(folder.iterdir())
            except OSError:
                continue
            for p in files:
                if p.suffix.lower() not in media.VIDEO_EXTS or replay.in_progress(p) or not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if -60 < now - st.st_mtime < 2.5:  # still being written by OBS or ffmpeg
                    recent = True
                    continue
                k = kind
                if clips == edits:
                    k = "edit" if "edit" in p.stem.lower() else "replay"
                key = str(p)
                old = self.entries.get(key)
                if old and old.size == st.st_size and old.mtime == st.st_mtime:
                    found[key] = old
                else:
                    found[key] = Entry(p, k, st.st_size, st.st_mtime)
        same = found.keys() == self.entries.keys() and all(self.entries[k] is e for k, e in found.items())
        self.entries = found
        if not same:  # a reset of the lists drops the selection
            self.changed.emit()
        for e in found.values():
            self._ensure_loaded(e)
        if found and not self._swept and folders == self.chosen():
            self._swept = True
            self._sweep_cache()
        if recent:
            self._later.start()

    def _ensure_loaded(self, e: Entry) -> None:
        if e.busy:
            return
        need_info = e.info is None
        need_thumb = e.thumb is None
        need_sprite = not e.sprite_tried
        if not (need_info or need_thumb or need_sprite):
            return
        e.busy = True
        cached = self._cache.get(e.key)

        def work():
            info = None
            try:
                info = media.MediaInfo(**{**cached, "path": e.path}) if cached else None
            except TypeError:  # written by another version
                pass
            if info is None and need_info:
                info = media.probe(e.path)
            dur = (info or e.info).duration if (info or e.info) else 0
            thumb_p = THUMBS / f"{e.key}.jpg"
            sprite_p = THUMBS / f"{e.key}_s{SPRITE_FRAMES}.jpg"
            if not thumb_p.exists():
                media.thumbnail(e.path, thumb_p, at=min(1.0, dur / 2) if dur else 0)
            if not sprite_p.exists() and dur > 1:
                media.sprite(e.path, sprite_p, dur, SPRITE_FRAMES, 320)
            return info, thumb_p, sprite_p

        def done(res):
            info, thumb_p, sprite_p = res
            e.busy = False
            if info is not None:
                e.info = info
                d = asdict(info)
                d.pop("path", None)
                if self._cache.get(e.key) != d:
                    self._cache[e.key] = d
                    self._save_soon.start()
            e.failed = not (e.info and e.info.vcodec)
            if thumb_p.exists():
                e.thumb = QPixmap(str(thumb_p))
            e.sprite_tried = True
            if sprite_p.exists():
                e.sprite_path = sprite_p
                e.sprite_frames = media.sprite_count(e.info.duration if e.info else 0, SPRITE_FRAMES)
            self.entryUpdated.emit(str(e.path))

        def failed(msg):
            e.busy = False
            e.thumb = e.thumb or QPixmap()
            e.sprite_tried = e.failed = True
            log.debug("Could not read %s: %s", e.path.name, msg)
            self.entryUpdated.emit(str(e.path))

        run_bg(work, on_done=done, on_error=failed, pool=self.pool)

    # ---------- queries / actions ----------
    def sorted_entries(self, kind: str = "all", sort: str = "newest", query: str = "") -> list[Entry]:
        items = [e for e in self.entries.values()
                 if (kind == "all" or e.kind == kind) and query.lower() in e.path.name.lower()]
        keyf = {
            "newest": lambda e: -e.mtime, "oldest": lambda e: e.mtime, "largest": lambda e: -e.size,
            "longest": lambda e: -(e.info.duration if e.info else 0), "name": lambda e: e.path.name.lower(),
        }.get(sort, lambda e: -e.mtime)
        return sorted(items, key=keyf)

    def total_size(self) -> int:
        return sum(e.size for e in self.entries.values())

    def rename(self, path: Path, new_name: str) -> Path:
        if re.search(r'[<>:"/\\|?*\x00-\x1f]', new_name):
            raise OSError('A file name cannot contain \\ / : * ? " < > |')
        if not new_name.lower().endswith(path.suffix.lower()):
            new_name += path.suffix
        dst = path.with_name(new_name)
        if dst.exists() and os.path.normcase(dst) != os.path.normcase(path):  # only the letter case may change
            raise FileExistsError(f"{dst.name} already exists")
        old_subs = subtitles.cache_file(path)
        path.rename(dst)
        if old_subs is not None and old_subs.exists():  # recognised / edited subtitles follow the clip
            new_subs = subtitles.cache_file(dst)
            if new_subs is not None:
                try:
                    old_subs.replace(new_subs)
                except OSError:
                    pass
        self.rescan()
        return dst


class ClipModel(QAbstractListModel):
    EntryRole = Qt.UserRole + 1

    def __init__(self, store: LibraryStore, limit: int = 0):
        super().__init__()
        self.store = store
        self.limit = limit
        self.items: list[Entry] = []
        self.kind, self.sort, self.query = "all", "newest", ""
        store.changed.connect(self.refresh)
        store.entryUpdated.connect(self._updated)

    def refresh(self):
        self.beginResetModel()
        self.items = self.store.sorted_entries(self.kind, self.sort, self.query)
        if self.limit:
            self.items = self.items[: self.limit]
        self.endResetModel()

    def _updated(self, path: str):
        for i, e in enumerate(self.items):
            if str(e.path) == path:
                idx = self.index(i)
                self.dataChanged.emit(idx, idx)
                break

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        e = self.items[index.row()]
        if role == self.EntryRole:
            return e
        if role == Qt.DisplayRole:
            return e.path.name
        if role == Qt.ToolTipRole:
            return str(e.path)
        return None


class ClipDelegate(QStyledItemDelegate):
    def __init__(self, view: "ClipView"):
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index):
        return QSize(self.view.card_w, self.view.card_h)

    def paint(self, p: QPainter, option, index):
        e: Entry = index.data(ClipModel.EntryRole)
        c = th.theme.c
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(4, 4, -4, -4)
        hovered = self.view.hover_row == index.row()
        selected = bool(option.state & QStyle.State_Selected)

        card = QPainterPath()
        rad = min(16, th.theme.s["r_card"])
        card.addRoundedRect(r, rad, rad)
        p.fillPath(card, QColor(c["surface2"] if hovered else c["surface"]))
        p.setPen(QColor(c["accent"]) if selected else QColor(c["border"]))
        p.drawPath(card)

        # thumbnail with rounded top corners
        thumb_r = QRectF(r.left(), r.top(), r.width(), self.view.thumb_h)
        rounded = QPainterPath()
        rounded.addRoundedRect(thumb_r, rad, rad)
        lower = QPainterPath()
        lower.addRect(QRectF(thumb_r.left(), thumb_r.top() + rad, thumb_r.width(), thumb_r.height() - rad))
        p.setClipPath(rounded.united(lower))
        p.fillRect(thumb_r, QColor(c["video_bg"]))
        pm, src = e.thumb, None
        frac = self.view.hover_frac if hovered else None
        if frac is not None and e.sprite is not None and not e.sprite.isNull() and e.sprite_frames:
            fw = e.sprite.width() / e.sprite_frames
            i = min(e.sprite_frames - 1, int(frac * e.sprite_frames))
            pm, src = e.sprite, QRectF(i * fw, 0, fw, e.sprite.height())
        if pm is not None and not pm.isNull():
            if src is None:
                src = QRectF(pm.rect())
            sw, sh = src.width(), src.height()
            scale = max(thumb_r.width() / sw, thumb_r.height() / sh)
            cw, ch = thumb_r.width() / scale, thumb_r.height() / scale
            crop = QRectF(src.left() + (sw - cw) / 2, src.top() + (sh - ch) / 2, cw, ch)
            p.drawPixmap(thumb_r, pm, crop)
        else:
            p.setPen(QColor(c["muted"]))
            f = QFont(th.theme.icon_family or p.font().family())
            f.setPixelSize(30)
            p.setFont(f)
            p.drawText(thumb_r, Qt.AlignCenter, th.ICONS["video"] if th.theme.icon_family else "…")
        # scrub progress line
        if frac is not None:
            p.fillRect(QRectF(thumb_r.left(), thumb_r.bottom() - 3, thumb_r.width() * frac, 3), QColor(c["accent"]))
        p.setClipping(False)

        small = QFont(p.font())
        small.setPointSizeF(8.5)
        small.setWeight(QFont.DemiBold)
        p.setFont(small)
        fm = QFontMetrics(small)
        # duration badge (shows the hovered time while scrubbing)
        if e.info and e.info.duration:
            t = media.human_time(e.info.duration * frac) if frac is not None else media.human_time(e.info.duration)
            bw = fm.horizontalAdvance(t) + 14
            badge = QRectF(thumb_r.right() - bw - 8, thumb_r.bottom() - 26, bw, 19)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignCenter, t)
        if e.kind == "edit":
            label = tr("EDITED")
            bw = fm.horizontalAdvance(label) + 14
            badge = QRectF(thumb_r.left() + 8, thumb_r.top() + 8, bw, 19)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["cta"]))
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(QColor(c["cta_text"]))
            p.drawText(badge, Qt.AlignCenter, label)

        # text
        title_f = QFont(p.font())
        title_f.setPointSizeF(9.5)
        title_f.setWeight(QFont.DemiBold)
        p.setFont(title_f)
        p.setPen(QColor(c["text"]))
        tx = QRectF(r.left() + 12, thumb_r.bottom() + 9, r.width() - 24, 20)
        p.drawText(tx, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(title_f).elidedText(e.path.stem, Qt.ElideMiddle, int(tx.width())))
        meta_f = QFont(p.font())
        meta_f.setPointSizeF(8.5)
        meta_f.setWeight(QFont.Normal)
        p.setFont(meta_f)
        p.setPen(QColor(c["muted"]))
        line1 = f"{when_text(e.mtime)}  ·  {size_text(e.size)}"
        bits = []
        if e.info:
            if e.info.resolution:
                bits.append(e.info.resolution)
            if e.info.fps:
                bits.append(f"{e.info.fps:g} fps")
            if e.info.vcodec:
                bits.append(e.info.vcodec.upper())
        line2 = "  ·  ".join(bits) if bits else tr("cannot be read") if e.failed else tr("reading…")
        p.drawText(QRectF(tx.left(), tx.bottom() + 2, tx.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, line1)
        p.drawText(QRectF(tx.left(), tx.bottom() + 20, tx.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, line2)
        p.restore()


class ClipView(QListView):
    openRequested = Signal(object)  # Entry

    def __init__(self, store: LibraryStore, model: ClipModel, horizontal: bool = False):
        super().__init__()
        self.store = store
        self.setModel(model)
        self.hover_row = -1
        self.hover_frac: float | None = None
        self.horizontal = horizontal
        self.card_w, self.card_h, self.thumb_h = CARD_W, CARD_H, THUMB_H
        self.setItemDelegate(ClipDelegate(self))
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        if horizontal:
            self.setFlow(QListView.LeftToRight)
            self.setWrapping(False)
            self.setFixedHeight(CARD_H + 22)
        self.doubleClicked.connect(lambda idx: self.openRequested.emit(idx.data(ClipModel.EntryRole)))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def resizeEvent(self, e):  # noqa: N802
        """Grid mode: the cards share the row evenly (no empty strip on the right), between ~240 and
        ~360 px wide; the thumbnail keeps its proportions"""
        super().resizeEvent(e)
        if self.horizontal:
            return
        avail = self.viewport().width() - 2 * self.spacing() - 2
        cols = max(1, avail // (240 + 2 * self.spacing()))
        w = max(240, avail // cols - 2 * self.spacing())
        if cols == 1:
            w = min(w, 360)
        th_h = round((w - 8) * THUMB_H / (CARD_W - 8))
        size = (w, CARD_H - THUMB_H + th_h, th_h)
        if size != (self.card_w, self.card_h, self.thumb_h):
            self.card_w, self.card_h, self.thumb_h = size
            self.doItemsLayout()

    def mouseMoveEvent(self, ev):
        idx = self.indexAt(ev.position().toPoint())
        old = self.hover_row
        if idx.isValid():
            rect = self.visualRect(idx).adjusted(4, 4, -4, -4)
            pos = ev.position().toPoint()
            self.hover_row = idx.row()
            if rect.top() <= pos.y() <= rect.top() + self.thumb_h:
                self.hover_frac = min(1.0, max(0.0, (pos.x() - rect.left()) / max(1, rect.width())))
            else:
                self.hover_frac = None
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.hover_row, self.hover_frac = -1, None
            self.unsetCursor()
        if old != self.hover_row and old >= 0:
            self.viewport().update(self.visualRect(self.model().index(old, 0)))
        if idx.isValid():
            self.viewport().update(self.visualRect(idx))
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev):
        self.hover_row, self.hover_frac = -1, None
        self.viewport().update()
        super().leaveEvent(ev)

    def selected_entries(self) -> list[Entry]:
        return [i.data(ClipModel.EntryRole) for i in self.selectedIndexes()]

    def _menu(self, pos: QPoint):
        idx = self.indexAt(pos)
        if not idx.isValid():
            return
        if not self.selectionModel().isSelected(idx):
            self.clearSelection()
            self.setCurrentIndex(idx)
        entries = self.selected_entries() or [idx.data(ClipModel.EntryRole)]
        m = QMenu(self)
        a_open = m.addAction(th.theme.icon("play"), tr("Open"))
        a_show = m.addAction(th.theme.icon("folder"), tr("Show in folder"))
        a_ren = m.addAction(th.theme.icon("rename"), tr("Rename"))
        m.addSeparator()
        a_del = m.addAction(th.theme.icon("delete", "danger"),
                            tr("Delete {n} clips").format(n=len(entries)) if len(entries) > 1 else tr("Delete"))
        a_ren.setEnabled(len(entries) == 1)
        act = m.exec(self.viewport().mapToGlobal(pos))
        m.deleteLater()  # it would stay in memory after every right click
        if act == a_open:
            self.openRequested.emit(entries[0])
        elif act == a_show:
            open_in_explorer(entries[0].path)
        elif act == a_ren:
            rename_entry(self, self.store, entries[0])
        elif act == a_del:
            delete_entries(self, self.store, entries)


def rename_entry(parent: QWidget, store: LibraryStore, e: Entry) -> Path | None:
    name, ok = QInputDialog.getText(parent, tr("Rename clip"), tr("New name:"), text=e.path.stem)
    if not ok or not name.strip() or name.strip() == e.path.stem:
        return None
    try:
        return store.rename(e.path, name.strip())
    except OSError as ex:
        QMessageBox.warning(parent, tr("Rename"), tr_error(ex))
        return None


def delete_entries(parent: QWidget, store: LibraryStore, entries: list[Entry], before=None) -> bool:
    names = "\n".join(e.path.name for e in entries[:5]) + ("\n…" if len(entries) > 5 else "")
    if QMessageBox.question(parent, tr("Delete"), tr("Move to the Recycle Bin?") + f"\n\n{names}") != QMessageBox.Yes:
        return False
    if before:
        before()
    failed = []
    until = time.monotonic() + 1.5  # the player may need a moment to let go of a clip that was just open
    for e in entries:
        subs_file = subtitles.cache_file(e.path)  # its name needs the file, so before it is gone
        while True:
            res = QFile.moveToTrash(str(e.path))
            ok = res[0] if isinstance(res, tuple) else bool(res)
            if ok or not e.path.exists() or time.monotonic() > until:
                break
            time.sleep(0.1)
        if not ok and e.path.exists():
            failed.append(e.path.name)
        else:
            store.forget(e, subs_file)
    store.changed.emit()
    if failed:
        QMessageBox.warning(parent, tr("Delete"), tr("Could not delete:\n") + "\n".join(failed))
    return not failed


class LibraryPage(QWidget):
    openRequested = Signal(object)

    def __init__(self, store: LibraryStore):
        super().__init__()
        self.store = store
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)  # same page frame as Settings and Log
        lay.setSpacing(16)

        title = QLabel(tr("Gallery"))
        self.stats = QLabel()
        self.stats.setObjectName("muted")
        self.btn_folder = QPushButton(tr("Open folder"))
        th.theme.set_icon(self.btn_folder, "folder")
        self.btn_folder.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.store.folders()[0]))))
        lay.addWidget(PageHeader(title, self.stats, (self.btn_folder,)))

        bar = QHBoxLayout()
        self.filter = Segmented([("all", tr("All")), ("replay", tr("Replays")), ("edit", tr("Edited"))])
        self.filter.changed.connect(self._apply)
        bar.addWidget(self.filter)
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search clips"))
        self.search.setClearButtonEnabled(True)
        # shrinks before anything else in a narrow window (down to 120), never wider than 240
        self.search.setMinimumWidth(120)
        self.search.setMaximumWidth(240)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search.addAction(th.theme.icon("search", "muted"), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self._apply)
        self.sort = QComboBox()
        for k, t in (("newest", tr("Newest first")), ("oldest", tr("Oldest first")), ("largest", tr("Largest")),
                     ("longest", tr("Longest")), ("name", tr("Name"))):
            self.sort.addItem(t, k)
        self.sort.currentIndexChanged.connect(self._apply)
        bar.addWidget(self.search, 10)  # takes the free room first (up to its 240 max), the gap gets the rest
        bar.addWidget(self.sort)
        # the filter and the sort list keep their natural width (labels never cut); the search box gives way
        self.filter.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.sort.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.sort.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        lay.addLayout(bar)

        self.model = ClipModel(store)
        self.view = ClipView(store, self.model)
        self.view.openRequested.connect(self.openRequested)
        lay.addWidget(self.view, 1)
        self.empty = QLabel(tr("No clips yet.\nPress “Save clip” on the Home page or use the hotkey"))
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("muted")
        lay.addWidget(self.empty, 1)
        store.changed.connect(self._update_stats)
        self._apply()

    def _apply(self, *_):
        self.model.kind = self.filter.value()
        self.model.sort = self.sort.currentData()
        self.model.query = self.search.text().strip()
        self.model.refresh()
        self._update_stats()

    def _update_stats(self):
        n = len(self.store.entries)
        self.stats.setText(tr_count(n, "clip") + f"  ·  {size_text(self.store.total_size())}")
        has = self.model.rowCount() > 0
        self.view.setVisible(has)
        self.empty.setVisible(not has)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Delete and self.view.selected_entries():
            delete_entries(self, self.store, self.view.selected_entries())
        elif ev.key() in (Qt.Key_Return, Qt.Key_Enter) and self.view.selected_entries():
            self.openRequested.emit(self.view.selected_entries()[0])
        else:
            super().keyPressEvent(ev)
