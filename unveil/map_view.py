"""The Library's map: the photos shown, as small pictures where they were taken.

The built-in map (coasts, borders, towns) needs no internet. The detailed one is drawn from
OpenStreetMap's pictures, only after the user agreed to it, by the rules for its server
(operations.osmfoundation.org/policies/tiles): only what is in view is asked for, pictures are
kept as long as the server says, the program gives its name, and the credit is always shown.
"""
from __future__ import annotations

import time
from collections import OrderedDict

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from . import core
from . import places as PL
from .widgets import COLORS, ElideLabel, bar, button, flat

Qt = QtCore.Qt
PIN = 54                          # side of a photo on the map
SEA, LAND, BORDER = "#1c2126", "#33363b", "#565a62"
CREDIT = {True: ("\u00a9 OpenStreetMap contributors", "https://www.openstreetmap.org/copyright"),
          False: ("Made with Natural Earth", "https://www.naturalearthdata.com")}
AGENT = f"{core.APP_NAME}/{core.VERSION} (+https://github.com/LordOfTheDrones/Unveil-Photography)"
CACHE_MB = 200
RETRY = 30                        # seconds before a picture that didn't come is asked for again
ASK = ("The detailed map comes from OpenStreetMap over the internet.\n\n"
       "Its server sees your internet address and which part of the map you look at, so roughly where your photos "
       "were taken. Your photos, their names and their exact places are not sent.\n\n"
       "Unveil keeps the map pictures you have looked at on this computer. You can turn this off again at any time.")


class Tiles(QtCore.QObject):
    """OpenStreetMap's map pictures: asked for in the background, kept in memory and on disk."""
    came = QtCore.Signal()
    trouble = QtCore.Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.net = None
        self.got = OrderedDict()                 # (z, x, y) -> picture
        self.asked, self.failed = {}, {}         # key -> reply, key -> when it failed
        self.refused = False                     # the server said no: not asked again until turned on again

    def _start(self):
        self.net = QtNetwork.QNetworkAccessManager(self)
        disk = QtNetwork.QNetworkDiskCache(self.net)          # (keeps to the server's own expiry times)
        disk.setCacheDirectory(str(core.data_dir() / "map_tiles"))
        disk.setMaximumCacheSize(CACHE_MB * 1024 * 1024)
        self.net.setCache(disk)

    def get(self, key):
        pm = self.got.get(key)
        if pm is not None:
            self.got.move_to_end(key)
        return pm

    def want(self, keys):
        """Ask for these (nearest the middle first) and stop asking for all others."""
        wanted = set(keys)
        for k in [k for k in self.asked if k not in wanted]:
            self.asked.pop(k).abort()
        if self.refused:
            return
        if self.net is None and keys:
            self._start()
        now = time.monotonic()
        for k in keys:
            if k in self.got or k in self.asked or now - self.failed.get(k, -RETRY) < RETRY:
                continue
            req = QtNetwork.QNetworkRequest(QtCore.QUrl(PL.TILE_URL.format(z=k[0], x=k[1], y=k[2])))
            req.setHeader(QtNetwork.QNetworkRequest.UserAgentHeader, AGENT)
            req.setTransferTimeout(20000)
            r = self.asked[k] = self.net.get(req)
            r.finished.connect(lambda k=k, r=r: self._done(k, r))

    def _done(self, key, r):
        r.deleteLater()
        if self.asked.get(key) is not r:
            return                               # not wanted any more
        del self.asked[key]
        err, status = r.error(), r.attribute(QtNetwork.QNetworkRequest.HttpStatusCodeAttribute)
        data = r.readAll() if err == QtNetwork.QNetworkReply.NoError else None
        if data is None and not status:          # no connection: an older copy is better than none
            old = self.net.cache().data(r.request().url())
            data = old.readAll() if old is not None else None
        pm = QtGui.QPixmap()
        if data is not None and pm.loadFromData(data):
            self.failed.pop(key, None)
            self.got[key] = pm
            while len(self.got) > 600:
                self.got.popitem(last=False)
        else:
            self.failed[key] = time.monotonic()
            why = "The map server can't be reached." if not status else f"The map server answered {status}."
            if status in (401, 403, 418, 429):
                self.refused = True
                why = f"The map server refused ({status}). Try again later."
            if len(self.failed) == 1 or self.refused:
                core.alog(f"Map: {key}: {r.errorString()}", "warning")
            self.trouble.emit(why)
        self.came.emit()

    def again(self):
        """Forget what went wrong."""
        self.refused = False
        self.failed.clear()

    def stop(self):
        self.want([])


class MapView(QtWidgets.QWidget):
    """The map itself. pins are groups of photos; which photos they are is up to the owner."""
    picked = QtCore.Signal(list, bool)           # photos (indices) of a pin that was clicked; added to the selection?
    opened = QtCore.Signal(int)
    placed = QtCore.Signal(float, float)         # the map was clicked while placing
    menuAt = QtCore.Signal(QtCore.QPoint, float, float)
    ended = QtCore.Signal()                      # placing was given up with Esc
    wantPictures = QtCore.Signal(list)           # photos (indices) whose pins are in view

    def __init__(self, icon_of):
        super().__init__()
        self.icon_of = icon_of                   # index -> QIcon or None
        self.setMinimumSize(200, 160)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Map")
        self.x, self.y, self.zoom = 0.5, 0.4, 2
        self.points, self.names, self.chosen = [], [], set()
        self.detailed = self.placing = False
        self.message = self.trouble = ""
        self._pins, self._paths = None, None
        self._drag = self._press = None
        self._wheel = 0
        self._credit_at = QtCore.QRectF()
        self.tiles = Tiles(self)
        self.tiles.came.connect(self.update)
        self.tiles.trouble.connect(self._trouble)
        self._soon = QtCore.QTimer(self)         # not while the map is flying past
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self._ask)
        self.buttons = []
        for text, tip, fn in (("+", "Closer", lambda: self.step(1)), ("\u2212", "Further away", lambda: self.step(-1))):
            b = QtWidgets.QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setFixedSize(32, 32)
            b.setStyleSheet(f"QToolButton {{ background: {COLORS['panel']}; border: 1px solid {COLORS['border']}; "
                            f"border-radius: 6px; font-size: 18px; }} QToolButton:hover {{ background: {COLORS['hover']}; }}")
            b.clicked.connect(fn)
            self.buttons.append(b)

    # ---------------------------------------------------------------- what is shown
    def set_photos(self, points, names, chosen):
        """points: (x, y) on the map of each photo; names for the tooltips; chosen: the selected ones."""
        self.points, self.names, self.chosen, self._pins = points, names, set(chosen), None
        self.changed()

    def set_chosen(self, chosen):
        self.chosen = set(chosen)
        self.update()

    def set_detailed(self, on):
        self.detailed, self.trouble = on, ""
        self.tiles.again()
        if not on:
            self.tiles.stop()
        self.go(self.x, self.y, self.zoom)

    def set_placing(self, on):
        self.placing = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.update()

    def _trouble(self, why):
        self.trouble = why

    def most(self):
        return PL.TILE_ZOOM if self.detailed else PL.SIMPLE_ZOOM

    def least(self):
        z = 0
        while PL.TILE * 2 ** z < max(self.width(), self.height()) and z < 5:
            z += 1
        return z

    def size_now(self):
        return PL.TILE * 2 ** self.zoom

    def go(self, x, y, zoom):
        self.zoom = max(self.least(), min(self.most(), int(zoom)))
        half = self.height() / 2 / self.size_now()
        self.x, self.y = x % 1.0, max(half, min(1 - half, y)) if half < 0.5 else 0.5
        self.changed()

    def changed(self):
        self.update()
        self._soon.start()

    def show_points(self, points, closest=14):
        if points:
            self.go(*PL.fit(points, max(50, self.width() - 2 * PIN), max(50, self.height() - 2 * PIN),
                            min(closest, self.most())))

    def step(self, by, at=None):
        """Zoom, keeping what is under `at` where it is."""
        at = at or QtCore.QPointF(self.width() / 2, self.height() / 2)
        wx, wy = self.from_screen(at)
        z = max(self.least(), min(self.most(), self.zoom + by))
        s = PL.TILE * 2 ** z
        self.go(wx - (at.x() - self.width() / 2) / s, wy - (at.y() - self.height() / 2) / s, z)

    def from_screen(self, p):
        s = self.size_now()
        return self.x + (p.x() - self.width() / 2) / s, self.y + (p.y() - self.height() / 2) / s

    def corner(self):
        """Where the map's top left corner is in the view."""
        s = self.size_now()
        return self.width() / 2 - self.x * s, self.height() / 2 - self.y * s

    # ---------------------------------------------------------------- pins
    def pins(self):
        """[(photos, x, y)] for this zoom."""
        if self._pins is None or self._pins[0] != self.zoom:
            self._pins = (self.zoom, [(g, *self.points[g[0]]) for g in PL.groups(self.points, self.zoom, PIN + 6)])
        return self._pins[1]

    def visible(self):
        """[(photos, where on the screen)] of the pins in view."""
        s, (ox, oy) = self.size_now(), self.corner()
        out, m = [], PIN
        for g, x, y in self.pins():
            sy = oy + y * s
            if not -m < sy < self.height() + m:
                continue
            for turn in (-1, 0, 1):
                sx = ox + (x + turn) * s
                if -m < sx < self.width() + m:
                    out.append((g, QtCore.QRectF(sx - PIN / 2, sy - PIN / 2, PIN, PIN)))
        return out

    def pin_at(self, pos):
        return next((g for g, r in reversed(self.visible()) if r.contains(pos)), None)

    # ---------------------------------------------------------------- drawing
    def _simple_paths(self):
        """The built-in map as drawing paths: [(rough path, fine path)] for land, lakes, borders."""
        if self._paths is None:
            w = PL.world()

            def path(rings, step, closed):
                p = QtGui.QPainterPath()
                p.setFillRule(Qt.OddEvenFill)
                for r in rings:
                    pts = r[::step] if len(r) > 6 * step else r if step == 1 or len(r) > 12 else ()
                    if len(pts):
                        p.addPolygon(QtGui.QPolygonF([QtCore.QPointF(a, b) for a, b in pts]))
                        if closed:
                            p.closeSubpath()
                return p

            def boxes(rings):
                return [QtCore.QRectF(QtCore.QPointF(*r.min(0)), QtCore.QPointF(*r.max(0))) for r in rings]
            self._paths = {}
            for kind, closed in (("land", True), ("lakes", True), ("borders", False)):
                rings = getattr(w, kind)
                fine = [path([r], 1, closed) for r in rings]
                # (drawn together, so that inner rings such as the Caspian Sea are cut out of the land)
                self._paths[kind] = (path(rings, 4, closed), list(zip(fine, boxes(rings))))
        return self._paths

    def _draw_simple(self, p):
        p.fillRect(self.rect(), QtGui.QColor(SEA))
        s, (ox, oy) = self.size_now(), self.corner()
        paths = self._simple_paths()
        for turn in (-1, 0, 1):
            left = ox + turn * s
            if left > self.width() or left + s < 0:
                continue
            view = QtCore.QRectF(-left / s, -oy / s, self.width() / s, self.height() / s)
            p.save()
            p.translate(left, oy)
            p.scale(s, s)
            for kind, colour in (("land", LAND), ("lakes", SEA), ("borders", BORDER)):
                rough, fine = paths[kind]
                if self.zoom <= 3:
                    path = rough
                else:
                    path = QtGui.QPainterPath()
                    path.setFillRule(Qt.OddEvenFill)
                    for one, box in fine:
                        # (a border along a parallel has a box without height, which never "intersects")
                        if box.right() >= view.left() and box.left() <= view.right() and box.bottom() >= view.top() \
                                and box.top() <= view.bottom():
                            path.addPath(one)
                if kind == "borders":
                    pen = QtGui.QPen(QtGui.QColor(colour), 1)
                    pen.setCosmetic(True)
                    p.strokePath(path, pen)
                else:
                    p.fillPath(path, QtGui.QColor(colour))
            p.restore()
        self._draw_towns(p, s, ox, oy)

    def _draw_towns(self, p, s, ox, oy):
        w = PL.world()
        rank = next(r for z, r in PL.CITIES if self.zoom <= z)
        p.setFont(self.font())
        fm, taken = p.fontMetrics(), []
        for turn in (-1, 0, 1):
            sx, sy = ox + (w.city_xy[:, 0] + turn) * s, oy + w.city_xy[:, 1] * s
            hit = (w.city_rank <= rank) & (sx > -20) & (sx < self.width()) & (sy > 0) & (sy < self.height())
            for i in hit.nonzero()[0][:150]:
                at = QtCore.QPointF(sx[i], sy[i])
                r = QtCore.QRectF(at.x() - 4, at.y() - fm.height() / 2, fm.horizontalAdvance(w.names[i][0]) + 14, fm.height())
                if any(r.intersects(t) for t in taken):
                    continue
                taken.append(r)
                p.setPen(Qt.NoPen)
                p.setBrush(QtGui.QColor(COLORS["muted"]))
                p.drawEllipse(at, 2, 2)
                p.setPen(QtGui.QColor(COLORS["muted"]))
                p.drawText(r.adjusted(11, 0, 4, 0), Qt.AlignLeft | Qt.AlignVCenter, w.names[i][0])

    def _in_view(self):
        """[(x, y)] of the map pictures in view, x not yet taken round the world."""
        ox, oy = self.corner()
        n = 2 ** self.zoom
        xs = range(int(-ox // PL.TILE), int((self.width() - 1 - ox) // PL.TILE) + 1)
        ys = range(max(0, int(-oy // PL.TILE)), min(n - 1, int((self.height() - 1 - oy) // PL.TILE)) + 1)
        return [(x, y) for y in ys for x in xs]

    def _draw_tiles(self, p):
        n, (ox, oy) = 2 ** self.zoom, self.corner()
        ox, oy = round(ox), round(oy)                         # whole pixels: no seams, sharp text
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        for x, y in self._in_view():
            to = QtCore.QRectF(ox + x * PL.TILE, oy + y * PL.TILE, PL.TILE, PL.TILE)
            pm = self.tiles.get((self.zoom, x % n, y))
            if pm is not None:
                p.drawPixmap(to, pm, QtCore.QRectF(pm.rect()))
                continue
            for up in range(1, min(5, self.zoom) + 1):        # a part of a coarser one until it comes
                k = 2 ** up
                pm = self.tiles.get((self.zoom - up, (x % n) // k, y // k))
                if pm is not None:
                    side = pm.width() / k
                    p.drawPixmap(to, pm, QtCore.QRectF((x % n) % k * side, y % k * side, side, side))
                    break

    def _ask(self):
        """Get what is in view: map pictures and photos."""
        if not self.isVisible():
            return
        if self.detailed:
            n, (ox, oy) = 2 ** self.zoom, self.corner()
            mx, my = (self.width() / 2 - ox) / PL.TILE - 0.5, (self.height() / 2 - oy) / PL.TILE - 0.5
            near = sorted(self._in_view(), key=lambda t: (t[0] - mx) ** 2 + (t[1] - my) ** 2)
            self.trouble = self.trouble if self.tiles.refused else ""
            self.tiles.want(list(dict.fromkeys((self.zoom, x % n, y) for x, y in near)))
            self.update()
        self.wantPictures.emit([self._front(g) for g, _r in self.visible()])

    def _front(self, g):
        """The photo of a group that its pin shows: a selected one if there is any."""
        return next((i for i in g if i in self.chosen), g[0])

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        self._draw_simple(p)
        if self.detailed:
            self._draw_tiles(p)
        small = QtGui.QFont(self.font())
        small.setBold(True)
        for g, r in self.visible():
            on = sum(i in self.chosen for i in g)
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent"] if on else COLORS["fg"]), 3 if on else 2))
            p.setBrush(QtGui.QColor(COLORS["panel"]))
            p.drawRoundedRect(r, 5, 5)
            icon = self.icon_of(self._front(g))
            if icon is not None:
                pm = icon.pixmap(200, 200)
                k = min(pm.width(), pm.height())
                p.drawPixmap(r.adjusted(2, 2, -2, -2), pm,
                             QtCore.QRectF((pm.width() - k) / 2, (pm.height() - k) / 2, k, k))
            if len(g) > 1:
                p.setFont(small)
                text = str(len(g))
                w = max(20, p.fontMetrics().horizontalAdvance(text) + 12)
                b = QtCore.QRectF(r.right() - w + 8, r.top() - 8, w, 20)
                p.setPen(Qt.NoPen)
                p.setBrush(QtGui.QColor(COLORS["accent"]))
                p.drawRoundedRect(b, 10, 10)
                p.setPen(QtGui.QColor(COLORS["on_accent"]))
                p.drawText(b, Qt.AlignCenter, text)
        p.setFont(self.font())
        self._credit_at = self._label(p, CREDIT[self.detailed][0], right=True)
        text = self.message or (f"{self.trouble} The simple map is shown where pictures are missing."
                                if self.trouble and self.detailed else "")
        if text:
            self._label(p, text)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(COLORS["accent"]), 1))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()

    def _label(self, p, text, right=False):
        """Text on a dark patch: at the bottom right, or at the top in the middle."""
        fm = p.fontMetrics()
        if right:
            r = QtCore.QRectF(fm.boundingRect(text)).adjusted(-7, -3, 7, 3)
            r.moveBottomRight(QtCore.QPointF(self.width(), self.height()))
        else:
            wide = max(60, self.width() - 120)
            r = QtCore.QRectF(fm.boundingRect(QtCore.QRect(0, 0, wide, 400), Qt.AlignCenter | Qt.TextWordWrap, text))
            r = r.adjusted(-12, -6, 12, 6)
            r.moveCenter(QtCore.QPointF(self.width() / 2, 0))
            r.moveTop(12)
        p.setPen(Qt.NoPen)
        back = QtGui.QColor(COLORS["bg"])
        back.setAlpha(215)
        p.setBrush(back)
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QtGui.QColor(COLORS["soft"] if right else COLORS["fg"]))
        p.drawText(r, Qt.AlignCenter | Qt.TextWordWrap, text)
        return r

    # ---------------------------------------------------------------- mouse and keys
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press, self._drag = e.position(), None
        elif e.button() == Qt.RightButton:
            g = self.pin_at(e.position())
            if g and not self.chosen.intersection(g):
                self.picked.emit(list(g), False)
            self.menuAt.emit(e.globalPosition().toPoint(), *PL.to_place(*self.from_screen(e.position())))

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._press is not None and e.buttons() & Qt.LeftButton:
            if self._drag is None and (pos - self._press).manhattanLength() < QtWidgets.QApplication.startDragDistance():
                return
            if self._drag is None:
                self._drag = self._press
            d, s = pos - self._drag, self.size_now()
            self._drag = pos
            self.setCursor(Qt.ClosedHandCursor)
            self.go(self.x - d.x() / s, self.y - d.y() / s, self.zoom)
            return
        g, link = self.pin_at(pos), self._credit_at.contains(pos)
        self.setCursor(Qt.CrossCursor if self.placing else Qt.PointingHandCursor if g or link else Qt.ArrowCursor)
        tip = "" if not g else self.names[g[0]] if len(g) == 1 else \
            f"{len(g)} photos: {', '.join(self.names[i] for i in g[:4])}" + (" ..." if len(g) > 4 else "")
        if tip != self.toolTip():
            self.setToolTip(tip)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._press is None:
            return
        dragged, self._press, self._drag = self._drag is not None, None, None
        self.setCursor(Qt.CrossCursor if self.placing else Qt.ArrowCursor)
        if dragged:
            return
        if self._credit_at.contains(e.position()):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(CREDIT[self.detailed][1]))
            return
        if self.placing:
            self.placed.emit(*PL.to_place(*self.from_screen(e.position())))
            return
        g = self.pin_at(e.position())
        add = bool(e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        if g or not add:
            self.picked.emit(list(g or ()), add)

    def mouseDoubleClickEvent(self, e):
        self._press = None
        if self.placing or e.button() != Qt.LeftButton:
            return
        g = self.pin_at(e.position())
        if not g:
            self.step(1, e.position())
        elif len(g) == 1:
            self.opened.emit(g[0])
        else:
            pts = [self.points[i] for i in g]
            before = self.zoom
            self.show_points(pts, PL.TILE_ZOOM)
            if self.zoom <= before:              # as far apart as they get
                self.go(*pts[0], before + 1)

    def wheelEvent(self, e):
        self._wheel += e.angleDelta().y()
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self.step(steps, e.position())
        e.accept()

    def keyPressEvent(self, e):
        by = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(e.key())
        if by:
            self.go(self.x + by[0] * 80 / self.size_now(), self.y + by[1] * 80 / self.size_now(), self.zoom)
        elif e.key() == Qt.Key_Escape and self.placing:
            self.ended.emit()
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for i, b in enumerate(self.buttons):
            b.move(12, 12 + 36 * i)
        self.go(self.x, self.y, self.zoom)

    def showEvent(self, e):
        super().showEvent(e)
        self._soon.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.tiles.stop()


class MapPage(QtWidgets.QWidget):
    """The map with its row of buttons, shown in the Library in place of the thumbnails."""
    place = QtCore.Signal(object)                # (latitude, longitude) for the selected photos, None: take it away
    undo = QtCore.Signal()
    selectWithout = QtCore.Signal()
    pick = QtCore.Signal(list, bool)             # photos (positions in the list given to show_photos), add to the selection?
    openPhoto = QtCore.Signal(int)
    wantPictures = QtCore.Signal(list)

    def __init__(self, icon_of):
        super().__init__()
        st = core.load_state()
        self.map = MapView(lambda i: icon_of(self.where[i]))
        self.where, self.at, self.selected = [], {}, []  # photo of each point; the reverse; selected photos
        self.places, self._none = [], False
        self.fitted = None                       # what the view was last fitted to
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.place_btn = button("Place selected...", self._toggle_placing,
                                "Click the map where the selected photos were taken. It is saved in the .xmp file next "
                                "to each photo; the photo itself isn't changed.")
        self.place_btn.setCheckable(True)
        self.remove_btn = button("Remove place", lambda: self.place.emit(None),
                                 "Take away the place given to the selected photos by hand. One the camera saved stays.")
        self.undo_btn = button("Undo", self.undo.emit, "Take back the last change of place")
        self.undo_btn.hide()
        self.none_btn = flat(button("Select photos without a place", self.selectWithout.emit))
        self.all_btn = button("Show all", self.show_all, "Fit all photos in the map")
        self.find = QtWidgets.QLineEdit()
        self.find.setPlaceholderText("Go to a town, or 51.5, -0.12")
        self.find.setAccessibleName("Go to a place")
        self.find.setToolTip("Moves the map to a town or to a latitude and longitude. The towns are built in; nothing is "
                             "sent over the internet.")
        self.find.setFixedWidth(210)
        self.find.returnPressed.connect(self.find_town)
        self.find.installEventFilter(self)       # (the list of towns is made when it is first used)
        self.net_chk = QtWidgets.QCheckBox("Detailed map (internet)")
        self.net_chk.setToolTip("Streets and paths from OpenStreetMap. Its server sees which part of the map you look at; "
                                "your photos are not sent.")
        self.net_chk.setChecked(st.get("map_online") is True)
        self.net_chk.clicked.connect(self._online)
        self.count_lbl = ElideLabel()
        self.count_lbl.setProperty("hint", True)
        self.count_lbl.setMinimumWidth(230)
        lay.addWidget(bar([self.place_btn, self.remove_btn, self.undo_btn, self.all_btn, self.find, self.net_chk,
                           self.none_btn, self.count_lbl]))
        lay.addWidget(self.map, 1)
        self.map.detailed = self.net_chk.isChecked()
        try:
            v = [float(x) for x in st.get("map_view")]
            self.map.x, self.map.y, self.map.zoom = min(1, max(0, v[0])), min(1, max(0, v[1])), int(min(19, max(0, v[2])))
        except (TypeError, ValueError, IndexError, OverflowError):
            pass                                 # none yet, or damaged
        self.map.picked.connect(lambda g, add: self.pick.emit([self.where[i] for i in g], add))
        self.map.opened.connect(lambda i: self.openPhoto.emit(self.where[i]))
        self.map.wantPictures.connect(lambda g: self.wantPictures.emit([self.where[i] for i in g]))
        self.map.placed.connect(self._put_here)
        self.map.ended.connect(self.stop_placing)
        self.map.menuAt.connect(self._menu)

    def eventFilter(self, obj, ev):
        if obj is self.find and ev.type() == QtCore.QEvent.FocusIn and self.find.completer() is None:
            c = QtWidgets.QCompleter([f"{a}, {b}" for a, b in PL.world().names], self.find)
            c.setCaseSensitivity(Qt.CaseInsensitive)
            c.setMaxVisibleItems(10)
            c.activated.connect(lambda _t: self.find_town())
            self.find.setCompleter(c)
        return super().eventFilter(obj, ev)

    # ---------------------------------------------------------------- photos
    def show_photos(self, places, names, selected, key, reading=False):
        """places: (latitude, longitude, by hand?) or None for each photo; key: which folder they are
        of (the map moves to fit when it changes); reading: more places are still to come."""
        self.places = places
        self.where = [i for i, p in enumerate(places) if p]
        self.at = {i: k for k, i in enumerate(self.where)}
        points = [tuple(float(v) for v in PL.to_world(*places[i][:2])) for i in self.where]
        self.map.set_photos(points, [names[i] for i in self.where], ())
        n, k = len(places), len(self.where)
        if reading:
            text = "Reading where the photos were taken..."
        elif not n:
            text = "No photos to show"
        else:
            text = f"{k} of {n} photo{'s' if n != 1 else ''} ha{'s' if n == 1 else 've'} a place"
        self.count_lbl.setText(text)
        self.none_btn.setVisible(not reading and k < n)
        self._none = bool(n) and not k and not reading
        if self.fitted != key and not reading:
            self.fitted = key
            if points:
                self.show_all()
        self.set_selected(selected)

    def set_selected(self, selected):
        self.selected = [i for i in selected if i < len(self.places)]
        self.map.set_chosen(self.at[i] for i in self.selected if i in self.at)
        self.place_btn.setEnabled(bool(self.selected))
        self.remove_btn.setEnabled(any(self.places[i] and self.places[i][2] for i in self.selected))
        if not self.selected:
            self.map.set_placing(False)
        self._say()

    def _say(self):
        n = len(self.selected)
        self.place_btn.setChecked(self.map.placing)
        self.map.message = (
            f"Click where the {n} selected photos were taken. Esc cancels." if self.map.placing and n > 1 else
            "Click where the selected photo was taken. Esc cancels." if self.map.placing else
            "None of these photos has a place. Select some, then click 'Place selected...'." if self._none else "")
        self.map.update()

    def show_all(self):
        self.map.show_points(self.map.points)

    # ---------------------------------------------------------------- giving a place
    def _toggle_placing(self):
        self.map.set_placing(self.place_btn.isChecked() and bool(self.selected))
        self.map.setFocus(Qt.OtherFocusReason)
        self._say()

    def stop_placing(self):
        self.map.set_placing(False)
        self._say()

    def _put_here(self, lat, lon):
        self.stop_placing()
        self.place.emit((lat, lon))

    def _menu(self, pos, lat, lon):
        n = len(self.selected)
        menu = QtWidgets.QMenu(self)
        a = menu.addAction(f"Put the {n} selected photos here" if n > 1 else "Put the selected photo here",
                           lambda: self._put_here(lat, lon))
        a.setEnabled(n > 0)
        a = menu.addAction("Remove place", lambda: self.place.emit(None))
        a.setEnabled(self.remove_btn.isEnabled())
        menu.addSeparator()
        menu.addAction(f"Copy {PL.shown(lat, lon)}",
                       lambda: QtWidgets.QApplication.clipboard().setText(f"{lat:.6f}, {lon:.6f}"))
        self.menu = menu                         # kept for the self-test
        menu.popup(pos)

    # ---------------------------------------------------------------- the map
    def find_town(self):
        got = PL.find(self.find.text())
        if got is None:
            if self.find.text().strip():
                self.count_lbl.setText("Not found: try a larger town nearby.")
            return
        x, y = PL.to_world(*got)
        self.map.go(float(x), float(y), 11)

    def _online(self, on):
        if on and not core.load_state().get("map_online_agreed") and QtWidgets.QMessageBox.question(
                self, "Detailed map", ASK, QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel) \
                != QtWidgets.QMessageBox.Ok:
            self.net_chk.setChecked(False)
            return
        core.save_state({"map_online": on, **({"map_online_agreed": True} if on else {})})
        self.map.set_detailed(on)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.stop_placing()
        core.save_state({"map_view": [self.map.x, self.map.y, self.map.zoom]})
