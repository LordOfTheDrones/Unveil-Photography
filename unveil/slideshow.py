"""The slideshow: photos one after the other on the whole screen, as in the thumbnails (your
edit, or the filter's quick look). Nothing here changes a photo."""
from __future__ import annotations

import functools
import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import awake
from . import core
from . import ir_thumbs as IT
from . import review_util as RU
from . import shortcuts as SC
from . import slides as SL
from .core import H
from .widgets import ElideLabel, WrapBar, button, in_background, key_text, np_to_qimage, photo_hub, set_tip

Qt = QtCore.Qt
FADE, FADE_KEY = 800, 200         # ms: by itself, and after a key or button
HIDE = 2500                       # ms without a mouse movement until the controls go


class Slideshow(QtWidgets.QWidget):
    """entries: the photos ({"path", "twin", "outputs"}, as in the Library), from entries[start]."""

    ended = QtCore.Signal(object)                    # the entry shown last, when the window closes
    _loaded = QtCore.Signal(int, int, bool, object)
    keys_place = "slideshow"                         # its shortcuts, in shortcuts.py

    def __init__(self, entries, start=0, parent=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setWindowTitle("Slideshow")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.entries = list(entries)
        self.opts = SL.options(core.load_state().get("slideshow"))
        self.slides = SL.Slides(len(self.entries), start, self.opts["shuffle"], self.opts["repeat"])
        self.playing, self.finished, self.closed = True, False, False
        self.shown = None                            # the photo on screen (slides.now may still be loading)
        self.old = None                              # the picture fading out
        self.message = "Loading..."
        self.way = 1                                 # the direction of the last step
        self.pics = {}                               # photo -> (picture, whether it is the finished one)
        self.no_full = set()
        self.version = 0                             # goes up when edits change: older pictures are dropped
        self.jobs = ([], [])                         # photos to load: quickly, and as Export makes them
        self.busy = set()
        self.cond = threading.Condition()
        scr = (parent.screen() if parent else None) or QtGui.QGuiApplication.primaryScreen()
        self.box = scr.size() * scr.devicePixelRatio()
        self._build()
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._next_by_itself)
        self.anim = QtCore.QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(lambda _: self.update())
        self.anim.finished.connect(self._faded)
        self._loaded.connect(self._on_loaded)
        photo_hub().looksChanged.connect(self._changed)
        r = QtCore.QRect(0, 0, 1200, 800)            # its size when it isn't full screen
        r.moveCenter(scr.geometry().center())
        self.setGeometry(r)
        for stage in (0, 1):
            in_background(functools.partial(self._work, stage), self, f"slideshow-{stage}")
        awake.keep(True)
        self._arrive()

    def _build(self):
        self.bar = WrapBar((16, 10, 16, 10), 10)
        self.bar.setParent(self)
        self.bar.setObjectName("strip")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        self.play_btn = button("Pause", self.toggle_play, "Pause or go on ({slideshow.play})")
        self.play_btn.setMinimumWidth(80)
        self.where = ElideLabel("")
        self.secs = QtWidgets.QComboBox()
        for n in SL.SECONDS:
            self.secs.addItem(f"{n} seconds each" if n < 60 else "1 minute each", n)
        self.secs.setCurrentIndex(SL.SECONDS.index(self.opts["seconds"]))
        self.secs.setAccessibleName("Time for each photo")
        self.secs.setToolTip("How long each photo stays")
        self.secs.activated.connect(lambda _: self._set("seconds", self.secs.currentData()))
        checks = [("fade", "Fade", "Let each photo fade into the next"),
                  ("shuffle", "Shuffle", "Show the photos in random order"),
                  ("repeat", "Repeat", "Start again after the last photo"),
                  ("names", "Names", "Show each photo's file name in the corner ({slideshow.names})")]
        self.checks = {}
        for key, text, tip in checks:
            c = QtWidgets.QCheckBox(text)
            c.setChecked(self.opts[key])
            set_tip(c, tip)
            c.toggled.connect(lambda on, key=key: self._set(key, on))
            self.checks[key] = c
        self.screen_btn = button("Leave full screen", self.toggle_screen, "Full screen on or off ({slideshow.full_screen})")
        for w in (button("Previous", lambda: self.go(-1), "The photo before ({slideshow.previous})"), self.play_btn,
                  button("Next", lambda: self.go(1), "The next photo ({slideshow.next})")):
            self.bar.addWidget(w)
        self.bar.addWidget(self.where, 1)
        for w in (self.secs, *self.checks.values(), self.screen_btn,
                  button("Close", self.close, "Close (Esc)")):
            self.bar.addWidget(w)
        for w in self.bar.findChildren(QtWidgets.QWidget):
            w.setFocusPolicy(Qt.NoFocus)             # the keys belong to the show
            w.setMouseTracking(True)
        self.bar.setMouseTracking(True)
        self.hide_timer = QtCore.QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(HIDE)
        self.hide_timer.timeout.connect(self._hide_bar)
        self.mouse_at = None
        self.show_bar()

    # ---- the show
    def go(self, d, fade=FADE_KEY):
        """The next photo (1) or the one before (-1)."""
        self.finished = False
        self.way = d
        if self.slides.step(d) is None:
            if d > 0 and not self.slides.repeat:
                self._finish()
            elif self.playing and not self.message:
                self.timer.start(self.opts["seconds"] * 1000)
            return
        self._arrive(fade)

    def _next_by_itself(self):
        self.go(1, FADE)

    def _finish(self):
        """The last photo has had its time: it stays, until Play starts again."""
        self.finished = True
        self._set_playing(False)
        self.show_bar()

    def _arrive(self, fade=FADE_KEY):
        """Show the photo whose turn it is, once it is loaded."""
        self.timer.stop()
        self.fade_ms = fade
        i = self.slides.now
        if i in self.pics:
            self._show(i)
        else:
            self.message = "Loading..."
        self._want()
        self._say()
        self.update()

    def _show(self, i):
        self.anim.stop()
        self.old = self.pics[self.shown][0] if self.shown in self.pics else None
        self.shown, self.message = i, ""
        ms = self.fade_ms if self.opts["fade"] and self.old is not None else 0
        if ms:
            self.anim.setDuration(ms)
            self.anim.start()
        else:
            self.old = None
        if self.playing:
            self.timer.start(self.opts["seconds"] * 1000 + ms)

    def _faded(self):
        self.old = None
        self._want()
        self.update()

    def toggle_play(self):
        if not self.playing and self.finished:
            self.finished = False
            self.slides.restart()
            self._set_playing(True)
            self._arrive(FADE)
            return
        self._set_playing(not self.playing)
        if self.playing and not self.message:
            self.timer.start(self.opts["seconds"] * 1000)

    def _set_playing(self, on):
        self.playing = on
        self.play_btn.setText("Pause" if on else "Play")
        if not on:
            self.timer.stop()
        awake.keep(on)
        self._say()

    def _set(self, key, value):
        self.opts[key] = value
        core.save_state({"slideshow": dict(self.opts)})
        if key == "shuffle":
            self.slides.set_shuffle(value)
            self._want()
        elif key == "repeat":
            self.slides.repeat = value
            self._want()
        elif key == "seconds" and self.timer.isActive():
            self.timer.start(value * 1000)
        self._say()
        self.update()

    def _say(self):
        name = Path(self.entries[self.slides.now]["path"]).name
        t = f"{self.slides.place()} of {self.slides.n}   {name}"
        self.where.setText("The end. Play starts again." if self.finished else t)

    # ---- loading: a quick picture first, then one made as Export makes it (healed spots,
    # noise reduction, hot pixels), which takes seconds and is mostly ready before its turn
    def _want(self):
        now = self.slides.now
        after, before = self.slides.peek(1), self.slides.peek(-1)
        near = [i for i in dict.fromkeys((now, after, before)) if i is not None]
        self.pics = {i: p for i, p in self.pics.items() if i in near or i == self.shown}
        best = () if self.old is not None else (after, now)     # heavy work would make a fade stutter
        with self.cond:
            v = self.version
            self.jobs = ([i for i in near if i not in self.pics and (0, v, i) not in self.busy],
                         [i for i in dict.fromkeys(best) if i is not None and i not in self.no_full
                          and not self.pics.get(i, (None, False))[1] and (1, v, i) not in self.busy])
            self.cond.notify_all()

    def _work(self, stage):
        while True:
            with self.cond:
                while not self.closed and not self.jobs[stage]:
                    self.cond.wait()
                if self.closed:
                    return
                i, version = self.jobs[stage].pop(0), self.version
                self.busy.add((stage, version, i))
            img, e = None, self.entries[i]
            path = str(e["path"])
            others = [str(o) for o in (e.get("twin"), *(e.get("outputs") or [])) if o]
            try:
                rgb = self._picture(stage, path, others)
                if rgb is not None:
                    h, w = rgb.shape[:2]
                    if w > self.box.width() or h > self.box.height():
                        rgb = RU.fit(rgb, self.box.width(), self.box.height())
                    img = np_to_qimage(rgb)
            except Exception as ex:
                core.alog(f"Slideshow: can't show {path}: {ex}", "warning")
            if self.closed:
                return
            try:
                self._loaded.emit(i, version, bool(stage), img)
            except RuntimeError:                     # closed meanwhile
                return

    def _picture(self, stage, path, others):
        if not stage:
            return IT.sized(path, others, max(self.box.width(), self.box.height()))[0]
        got = IT.recipe(path, others)
        if got is None or Path(got[0]).suffix.lower() in H.VIDEO_EXTS:
            return None                              # the quick one is as good
        return IT.full_picture(path, others)

    def _on_loaded(self, i, version, full, img):
        with self.cond:                              # (only now, or it would be loaded a second time)
            self.busy.discard((int(full), version, i))
        if version != self.version or self.closed:
            return
        if img is None and full:
            self.no_full.add(i)
        elif img is None:
            self._skip(i)
            return
        elif full or i not in self.pics:
            self.pics[i] = (img, full)
            if i == self.slides.now and self.message:
                self._show(i)
            self.update()
        self._want()

    def _skip(self, i):
        """A photo that can't be opened is passed over."""
        if i in self.pics:                           # (its finished picture was there first)
            return
        self.slides.bad.add(i)
        if i == self.slides.now:
            if self.slides.step(self.way) is None and self.slides.step(-self.way) is None:
                self.message = "None of these photos could be opened"
                self._set_playing(False)
                self.show_bar()
                self.update()
                return
            self._arrive(self.fade_ms)
        else:
            self._want()

    def _changed(self, paths):
        """Photos were edited or tagged meanwhile: make their pictures again."""
        same = lambda p: os.path.normcase(os.path.abspath(str(p)))
        names = None if paths is None else {same(p) for p in paths}
        hit = {i for i, e in enumerate(self.entries) if names is None or names & {
            same(f) for f in (e["path"], e.get("twin"), *(e.get("outputs") or [])) if f}}
        if not hit:
            return
        with self.cond:
            self.version += 1
        self.no_full -= hit
        # the one on screen stays until its new picture is there
        self.pics = {i: (p[0], False) if i in hit else p for i, p in self.pics.items() if i not in hit or i == self.shown}
        self._want()

    # ---- drawing
    def _rect(self, img):
        """Where a picture goes, in the middle; pixel for pixel when it was made for this size."""
        k = self.devicePixelRatioF()
        room = QtCore.QSizeF(self.size()) * k
        size = QtCore.QSizeF(img.size()).scaled(room, Qt.KeepAspectRatio)
        if abs(size.width() - img.width()) <= 2 and abs(size.height() - img.height()) <= 2:
            size = QtCore.QSizeF(img.size())
        x, y = round((room.width() - size.width()) / 2), round((room.height() - size.height()) / 2)
        return QtCore.QRectF(x / k, y / k, size.width() / k, size.height() / k)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        new = self.pics[self.shown][0] if self.shown in self.pics else None
        t = self.anim.currentValue() if self.old is not None else 1.0
        if self.old is not None:
            p.setOpacity(1 - t)
            p.drawImage(self._rect(self.old), self.old)
            p.setCompositionMode(QtGui.QPainter.CompositionMode_Plus)     # the two add up: no dip halfway
        if new is not None:
            p.setOpacity(t)
            p.drawImage(self._rect(new), new)
        p.setOpacity(1)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
        if self.message:
            if new is None:
                p.setPen(QtGui.QColor("#a0a0a0"))
                p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
            else:
                self._label(p, self.message, right=True)
        if self.opts["names"] and new is not None and self.bar.isHidden():
            self._label(p, Path(self.entries[self.shown]["path"]).name)
        p.end()

    def _label(self, p, text, right=False):
        """Small text in a lower corner, readable on any photo."""
        r = QtCore.QRectF(p.fontMetrics().boundingRect(text)).adjusted(-10, -5, 10, 5)
        bottom = (self.height() if self.bar.isHidden() else self.bar.y()) - 16
        r.moveBottomLeft(QtCore.QPointF(self.width() - 16 - r.width() if right else 16, bottom))
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(0, 0, 0, 140))
        p.drawRoundedRect(r, 6, 6)
        p.setPen(QtGui.QColor("#e6e6e6"))
        p.drawText(r, Qt.AlignCenter, text)

    # ---- the controls
    def show_bar(self):
        self.unsetCursor()
        self.bar.show()
        self._place_bar()
        self.bar.raise_()
        self.hide_timer.start()
        self.update()

    def _hide_bar(self):
        on_bar = self.bar.isVisible() and self.bar.rect().contains(self.bar.mapFromGlobal(QtGui.QCursor.pos()))
        if on_bar or self.secs.view().isVisible() or not self.playing:
            self.hide_timer.start()                  # in use, or paused: they stay
            return
        self.bar.hide()
        self.setCursor(Qt.BlankCursor)
        self.update()

    def _place_bar(self):
        h = self.bar.heightForWidth(self.width())
        self.bar.setGeometry(0, self.height() - h, self.width(), h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_bar()

    def mouseMoveEvent(self, e):
        at = e.globalPosition().toPoint()
        if self.mouse_at is not None and at != self.mouse_at:     # (a window that opens under it sends one too)
            self.show_bar()
        self.mouse_at = at

    def mousePressEvent(self, e):
        self.show_bar()

    def toggle_screen(self):
        self.setWindowState(self.windowState() ^ Qt.WindowFullScreen)
        on = bool(self.windowState() & Qt.WindowFullScreen)
        self.screen_btn.setText("Leave full screen" if on else "Full screen")

    def keyPressEvent(self, e):
        k = key_text(e)
        do = SC.find(k, "slideshow")
        if k == "Esc":
            self.close()
        elif do == "slideshow.play" and e.isAutoRepeat():
            pass
        elif not self.run_action(do):
            super().keyPressEvent(e)

    def run_action(self, action):
        """Do one of the slideshow's shortcuts; False if it isn't one."""
        do = (action or "").rpartition(".")[2]
        if do == "play":
            self.toggle_play()
            self.show_bar()
        elif do in ("previous", "next"):
            self.go(1 if do == "next" else -1)
        elif do == "names":
            self.checks["names"].toggle()
        elif do == "full_screen":
            self.toggle_screen()
        else:
            return False
        return True

    def closeEvent(self, e):
        if not self.closed:
            with self.cond:
                self.closed = True
                self.cond.notify_all()
            self.timer.stop()
            self.anim.stop()
            self.hide_timer.stop()
            awake.keep(False)
            self.ended.emit(self.entries[self.slides.now if self.shown is None else self.shown])
        super().closeEvent(e)


def open_slideshow(tab, entries, start=0):
    v = Slideshow(entries, start, tab.window())
    v.showFullScreen()
    v.activateWindow()
    v.setFocus()
    return v
