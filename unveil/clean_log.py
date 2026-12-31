"""The Clean tab's page with the photos being cleaned and those that are done, with a picture, how far each is
and what was done to it. The plain text of the log is on the other side of the same page."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import clean_words as CW
from . import core
from .widgets import (COLORS, ElideLabel, ScaledImage, ThumbCache, ThumbLoader, button, hbox, hint, photo_hub, set_style,
                      splitter)

Qt = QtCore.Qt
ROW, PIC = 64, QtCore.QSize(78, 52)
MOST_NOTES = 4


class Photos(QtCore.QAbstractListModel):
    """The photos being worked on, then those that are done, newest first."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.work, self.done = [], []                       # done: oldest first
        self.at = {}                                        # path -> its row while it is worked on

    def rowCount(self, parent=QtCore.QModelIndex()):  # noqa: B008
        return 0 if parent.isValid() else len(self.work) + len(self.done)

    def row(self, i):
        n = len(self.work)
        return self.work[i] if i < n else self.done[n - 1 - i]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.row(index.row())
        if role == Qt.UserRole:
            return r
        if role == Qt.ToolTipRole:
            return "\n".join([r["path"], *r.get("made", ())])
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return f"{Path(r['path']).name}: {r['words']}"
        return None

    def put(self, p):
        """News of a photo, as Runner sends it."""
        path, r = p["path"], self.at.get(p["path"])
        if p["state"] == "working":
            words = CW.doing(p["what"])
            if r is None:
                r = self.at[path] = {"path": path, "state": "working", "words": words, "part": p["part"]}
                n = len(self.work)
                self.beginInsertRows(QtCore.QModelIndex(), n, n)
                self.work.append(r)
                self.endInsertRows()
            else:
                r.update(words=words, part=p["part"])
                i = self.index(self.work.index(r))
                self.dataChanged.emit(i, i)
            return
        self._drop(r)
        n = len(self.work)
        self.beginInsertRows(QtCore.QModelIndex(), n, n)
        self.done.append({"path": path, "state": p["state"], "words": CW.result(p["text"], p["state"] == "done"),
                          "seconds": p["seconds"], "made": p["made"]})
        self.endInsertRows()

    def _drop(self, r):
        if r is None:
            return
        i = self.work.index(r)
        self.beginRemoveRows(QtCore.QModelIndex(), i, i)
        self.work.pop(i)
        self.at.pop(r["path"], None)
        self.endRemoveRows()

    def stopped(self):
        """Nothing is worked on any more: photos given up because of Stop go."""
        for r in list(self.work):
            self._drop(r)

    def clear(self):
        self.beginResetModel()
        self.work, self.done, self.at = [], [], {}
        self.endResetModel()


class _Row(QtWidgets.QStyledItemDelegate):
    """A photo: its picture, name, what is or was done, and how far it is or how long it took."""

    def __init__(self, page):
        super().__init__(page)
        self.page = page

    def sizeHint(self, option, index):
        return QtCore.QSize(200, ROW)

    def paint(self, p, option, index):
        r, box = index.data(Qt.UserRole), QtCore.QRect(option.rect)
        on = bool(option.state & QtWidgets.QStyle.State_Selected)
        over = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        col = lambda name: QtGui.QColor(COLORS[name])  # noqa: E731
        p.save()
        p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        if on or over:
            p.setPen(Qt.NoPen)
            p.setBrush(col("field" if on else "panel"))
            p.drawRoundedRect(box.adjusted(2, 2, -2, -2), 6, 6)
        pic = QtCore.QRect(box.left() + 8, box.top() + (ROW - PIC.height()) // 2, PIC.width(), PIC.height())
        pm = self.page.picture(r["path"])
        if pm is not None:
            size = pm.size().scaled(PIC, Qt.KeepAspectRatio)
            to = QtCore.QRect(QtCore.QPoint(0, 0), size)
            to.moveCenter(pic.center())
            p.drawPixmap(to, pm)
        else:
            p.fillRect(pic, col("panel"))
        right = box.right() - 12
        x, line = pic.right() + 12, p.fontMetrics().height()
        font = QtGui.QFont(option.font)
        p.setFont(font)
        end = f"{round(100 * r['part'])}%" if r["state"] == "working" else \
            CW.took(r["seconds"]) if r["state"] == "done" else "Not cleaned"
        w = p.fontMetrics().horizontalAdvance(end)
        top = box.top() + (9 if r["state"] == "working" else 13)
        p.setPen(col({"working": "gold", "done": "ok"}.get(r["state"], "bad")))
        p.drawText(QtCore.QRect(right - w, top, w + 1, line), Qt.AlignRight, end)
        if r["state"] == "done":                            # a tick in front of the time
            y = top + line // 2
            p.setPen(QtGui.QPen(col("ok"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QtCore.QPoint(right - w - 18, y), QtCore.QPoint(right - w - 14, y + 4), QtCore.QPoint(right - w - 7, y - 4)])
        room = right - w - 28 - x
        bold = QtGui.QFont(font)
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(col("fg"))
        p.drawText(QtCore.QRect(x, top, room, line), Qt.AlignLeft, p.fontMetrics().elidedText(Path(r["path"]).name, Qt.ElideMiddle, room))
        p.setFont(font)
        p.setPen(col("muted"))
        p.drawText(QtCore.QRect(x, top + line + 3, right - x, line), Qt.AlignLeft,
                   p.fontMetrics().elidedText(r["words"], Qt.ElideRight, right - x))
        if r["state"] == "working":
            bar = QtCore.QRectF(x, box.bottom() - 10, right - x, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(col("track"))
            p.drawRoundedRect(bar, 2, 2)
            bar.setWidth(max(4.0, bar.width() * min(1.0, r["part"])))
            p.setBrush(col("accent"))
            p.drawRoundedRect(bar, 2, 2)
        p.restore()


class CleanLog(QtWidgets.QWidget):
    """news(photo), line(text), start() and finish() are called by the Clean tab."""

    def __init__(self, text):
        super().__init__()
        self.text, self.notes, self.shown, self.picked = text, [], None, None
        self.cache = ThumbCache(400)
        self.loader = ThumbLoader(self.cache, workers=1, name="clean-pictures")
        self.loader.set_scale(3)                            # large enough for the picture at the top
        self.loader.ready.connect(self._ready)
        self.loader.again.connect(lambda: self.list.viewport().update())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        self.full_btn = button("Show the full log", self._turn, "Every line of the log as text, for looking something up or sending it")
        self.head = QtWidgets.QLabel()
        lay.addWidget(hbox(self.head, None, self.full_btn))
        self.stack = QtWidgets.QStackedWidget()
        lay.addWidget(self.stack, 1)

        page = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        self.note_lbl = hint("")
        self.note_lbl.hide()
        pl.addWidget(self.note_lbl)
        self.empty = hint("The photos appear here while they are cleaned, with what was done to each.")
        self.empty.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.empty, 1)
        top = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 4)
        tl.setSpacing(4)
        self.image = ScaledImage(90)
        set_style(self.image, "background: {photo};")
        tl.addWidget(self.image, 1)
        self.caption = ElideLabel()
        tl.addWidget(self.caption)
        self.model = Photos(self)
        self.list = QtWidgets.QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Row(self))
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(ROW)
        self.list.clicked.connect(self._pick)
        self.list.activated.connect(self._pick)
        self.split = splitter(Qt.Vertical, "clean_log_split", [230, 300], top, self.list)
        self.split.hide()
        pl.addWidget(self.split, 1)
        self.stack.addWidget(page)
        self.stack.addWidget(text)
        photo_hub().skinChanged.connect(self.list.viewport().update)
        self._head()

    # ---- what the Clean tab tells
    def start(self, as_text=False):
        """A run begins. as_text: an estimate, which is all text."""
        self.model.clear()
        self.notes, self.shown, self.picked = [], None, None
        self.image.clear()
        self.caption.setText("")
        self._notes()
        self._photos()
        self._side(as_text)

    def finish(self):
        self.model.stopped()
        self._head()
        if self.shown and self.picked is None:
            self._show(self.model.row(0) if self.model.rowCount() else None)

    def line(self, text):
        if CW.is_note(text):
            self.notes.append(text.strip())
            self._notes()

    def news(self, photo):
        self.model.put(photo)
        self._photos()
        now = self.model.at.get(self.shown)
        if self.picked is None and (now is None and self.model.work or self.shown is None):
            self._show(self.model.row(0))
        elif self.shown == photo["path"]:
            self._words(next((r for r in (now, self.model.done[-1] if self.model.done else None)
                              if r and r["path"] == self.shown), None))

    # ---- drawing
    def _head(self):
        done = sum(r["state"] == "done" for r in self.model.done)
        bad, work = len(self.model.done) - done, len(self.model.work)
        self.head.setText(" · ".join(x for x in (f"{work} in progress" if work else "", f"{done} cleaned" if done else "",
                                                f"{bad} not cleaned" if bad else "") if x))

    def _photos(self):
        some = self.model.rowCount() > 0
        self.split.setVisible(some)
        self.empty.setVisible(not some)
        self._head()

    def _notes(self):
        more = len(self.notes) - MOST_NOTES
        self.note_lbl.setText("\n".join(self.notes[-MOST_NOTES:] + ([f"{more} more in the full log."] if more > 0 else [])))
        self.note_lbl.setVisible(bool(self.notes))

    def _side(self, text):
        self.stack.setCurrentIndex(1 if text else 0)
        self.full_btn.setText("Show the photos" if text else "Show the full log")

    def _turn(self):
        self._side(self.stack.currentIndex() == 0)

    def _pick(self, index):
        r = index.data(Qt.UserRole)
        again = r["path"] == self.picked
        self.picked = None if again else r["path"]           # clicked again: follow the work again
        if again:
            self.list.clearSelection()
        self._show(self.model.row(0) if again and self.model.work else r)

    def _show(self, r):
        """This photo in the large picture: the cleaned one once it is there."""
        if r is None:
            self.shown = None
            self.image.clear()
            self.caption.setText("")
            return
        self.shown = r["path"]
        pm = self.picture(self._file(r)) or self.picture(r["path"])
        if pm is not None:
            self.image.set_image(pm)
        else:
            self.image.clear()
        self._words(r)

    def _file(self, r):
        """What to show of it large. A DNG shows as red as the RAW itself, so that isn't read again."""
        return next((m for m in r.get("made", ()) if Path(m).suffix.lower() != ".dng"), r["path"]) if self.picked else r["path"]

    def _words(self, r):
        if r:
            self.caption.setText(f"{Path(r['path']).name}: {r['words']}")

    def picture(self, path):
        """Its picture if there is one by now; it is made otherwise."""
        self.loader.want(path)
        return self.cache.get(path)

    def _ready(self, path, img):
        self.cache.put(path, QtGui.QPixmap.fromImage(img))
        self.list.viewport().update()
        r = next((x for x in [*self.model.work, *reversed(self.model.done)] if x["path"] == self.shown), None)
        if r and path in (self._file(r), r["path"]):
            pm = self.cache.get(self._file(r)) or self.cache.get(r["path"])
            self.image.set_image(pm)

    def close_pictures(self):
        self.loader.close()
