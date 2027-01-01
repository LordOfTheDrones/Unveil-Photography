"""Draws Unveil's real windows with changed wording, for the wording editor. A program of its own, started by
edit_wording.py: it loads the libraries, then waits for lines of JSON and answers each with one.

    {"begin": {"edits": {id: text}, "sources": {file: its code with those}}}    build Unveil with this wording
    {"show": id, "size": [w, h]}                       the window where this text is, with a frame around it
    {"screen": name, "size": [w, h]}                   one window
    {"click": [x, y]}  {"wheel": [x, y, steps]}        what is there in the last picture; move what is under it
    {"scan": true}                                     where every text is

It works on made-up photos in a temporary folder. Unveil's own settings and photos are never touched.
"""
from __future__ import annotations

import importlib.abc
import importlib.machinery
import json
import os
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine"), str(HERE)]
OUT = sys.stdout                                   # the answers; whatever Unveil prints goes elsewhere
sys.stdout = sys.stderr
TMP = Path(tempfile.mkdtemp(prefix="unveil_wording_"))
os.environ.update(APPDATA=str(TMP), XDG_CONFIG_HOME=str(TMP), UNVEIL_SELF_TEST="1", OPENCV_LOG_LEVEL="SILENT")
if sys.platform != "win32":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import PIL.Image  # noqa: E402,F401
import rawpy  # noqa: E402,F401
from PySide6 import QtCore, QtGui, QtNetwork, QtPrintSupport, QtWidgets  # noqa: E402,F401

import texts as T  # noqa: E402

Qt = QtCore.Qt
W = QtWidgets
MAX_WAIT = 12.0                                    # seconds to wait for a photo or a folder


# ================================================================ Unveil with other wording
class _Changed(importlib.machinery.SourceFileLoader):
    def __init__(self, name, path, src):
        super().__init__(name, path)
        self.src = src

    def get_code(self, _name):
        return compile(self.src, self.path, "exec", dont_inherit=True)


class _Finder(importlib.abc.MetaPathFinder):
    def __init__(self, sources):
        self.sources = {os.path.normcase(str(ROOT / f)): s for f, s in sources.items()}

    def find_spec(self, name, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(name, path, target)
        src = self.sources.get(os.path.normcase(spec.origin)) if spec and spec.origin else None
        if src is not None:
            spec.loader = _Changed(name, spec.origin, src)
        return spec


def sample_photos(folder):
    """A few made-up infrared landscapes: nobody's photos."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(6):
        rng = np.random.default_rng(i)
        w, h = 900, 600
        y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
        img = np.tile(np.array([150, 110, 170], np.float32) * (0.5 + 0.6 * y) + 20, (1, w, 1))
        x = np.arange(w, dtype=np.float32)
        for k in range(4):
            line = h * (0.42 + 0.13 * k) + sum(rng.uniform(6, 26) * np.sin(x / rng.uniform(25, 160) + rng.uniform(0, 6)) for _ in range(4))
            mask = (np.arange(h)[:, None] > line[None]).astype(np.float32)[..., None]
            colour = np.array([140 + 18 * k, 120 + 14 * k, 235 - 9 * k], np.float32) * (0.62 + 0.11 * k)
            rough = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 1.2 + k)
            img = img * (1 - mask) + mask * (colour + 60 * rough[..., None])
        p = folder / f"DSC_04{12 + i}.JPG"
        cv2.imwrite(str(p), np.clip(img, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 90])
        out.append(p)
    return out


class Shown(Exception):
    """Unveil was about to wait for an answer in this window."""

    def __init__(self, window):
        self.window = window


# ================================================================ the windows
class Unveil:
    SCREENS = [("library", "Library"), ("clean", "Clean"), ("review", "Review"), ("look", "Develop: Look"),
               ("adjust", "Develop: Adjust"), ("crop", "Develop: Crop"), ("retouch", "Develop: Retouch"),
               ("masks", "Develop: Masks"), ("history", "Develop: History"), ("export", "Develop: Export"),
               ("combine", "Combine"), ("settings", "Settings"), ("rename", "Library: Rename photos"), ("smart", "Library: Smart album"),
               ("hotspot", "Check for a hotspot"),
               ("learn", "Learn from my photos"), ("lens", "Library: Set lens"),
               ("my_lenses", "My lenses"), ("edit_lens", "Add a lens"),
               ("people", "Library: People"), ("batch", "Library: Develop selected"), ("clean_selected", "Library: Clean selected"),
               ("import", "Library: Import from memory card"), ("paste", "Paste edit"), ("map", "Library: Map"),
               ("print", "Print"), ("compare", "Compare"), ("slideshow", "Slideshow"), ("shortcuts", "Settings: Keyboard shortcuts"),
               ("midi", "Settings: MIDI controller"), ("download", "Download of an AI model"),
               ("restore", "After a crash: open work"), ("python", "At start: Python for the AI features"), ("start", "Start-up")]
    GROUPS = {"Library": "library", "Clean": "clean", "Review": "review", "Develop": "adjust", "Develop: Look": "look",
              "Develop: Adjust": "adjust", "Develop: Crop and lens": "crop", "Develop: Retouch": "retouch", "Develop: Masks": "masks",
              "Export": "export", "Combine": "combine", "Settings": "settings"}

    def __init__(self, entries, edits, sources):
        self.app = W.QApplication.instance() or W.QApplication([])
        self.entries = entries
        self.by_id = {e.id: e for e in self.entries}
        self.edits = {i: t for i, t in edits.items() if i in self.by_id}
        sys.meta_path.insert(0, _Finder(sources))
        import unveil  # noqa: F401
        from unveil import core
        from unveil.self_test import leave_the_computer_alone
        from unveil.widgets import apply_theme
        leave_the_computer_alone(TMP)
        self.photos = sample_photos(TMP / "Photos" / "Autumn")
        core.save_state({"library_roots": [str(TMP / "Photos")], "people_on": False, "tab": 0})
        apply_theme(self.app)
        for cls in (W.QDialog, W.QMessageBox, W.QMenu):
            cls.exec = lambda w, *_a, **_k: (_ for _ in ()).throw(Shown(w))
        for name in ("information", "warning", "critical", "question"):
            setattr(W.QMessageBox, name, staticmethod(lambda _p, title, text, *a, **k: W.QMessageBox.StandardButton.Cancel))
        from unveil.app import MainWindow
        self.main = MainWindow()
        self._hide(self.main)
        self.main.resize(1500, 1000)
        self.main.show()
        self.open, self.name, self.extra = {}, "", []
        self.window, self.ready = self.main, set()
        self.settle(0.05)
        self.patterns = None

    @staticmethod
    def _hide(w):
        """Drawn, but never on the user's screen."""
        w.setAttribute(Qt.WA_DontShowOnScreen, True)
        w.setAttribute(Qt.WA_QuitOnClose, False)

    def settle(self, secs=0.05, until=None):
        end = time.time() + (MAX_WAIT if until else secs)
        while time.time() < end:
            self.app.processEvents()
            if until and until():
                break
            time.sleep(0.004)
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    # ------------------------------------------------------------ opening one
    def go(self, name, size=(1500, 1000)):
        """Bring a window up. Returns it."""
        if self.main.size().toTuple() != tuple(size):
            self.main.resize(*size)
            self.settle(0.03)
        if name not in dict(self.SCREENS):
            name = "library"
        self.extra = []
        w = self.open.get(name)
        if w is None or name in ("compare", "slideshow") and w.size().toTuple() != tuple(size):
            w = self.open[name] = self._build(name) or self.main
            if w is not self.main:
                self._hide(w)
                if name in ("compare", "slideshow"):
                    w.resize(*size)
                w.show()
                self.settle(0.6 if name in ("compare", "slideshow", "print") else 0.05)
        if w is self.main:
            self._tab(name)
        self.name, self.window = name, w
        self.settle(0.02)
        return w

    def _tab(self, name):
        m = self.main
        tools = ("look", "adjust", "crop", "retouch", "masks", "history", "export")
        if name in tools:
            self._need_photo()
            m.tabs.setCurrentWidget(m.develop)
            if m.develop.tool != name:
                m.develop.show_tool(name)
        elif name == "settings":
            m.tabs.setCurrentWidget(m.settings_tab)
        else:
            m.tabs.setCurrentWidget({"map": m.library}.get(name) or getattr(m, name, m.library))
            if name in ("library", "map"):
                self._need_library()
                if m.library.mapped() != (name == "map"):
                    m.library.show_map(name == "map")
        self.settle(0.05)

    def _need_photo(self):
        d = self.main.develop
        if "photo" not in self.ready:
            self.ready.add("photo")
            d.load(self.photos[0])
            self.settle(until=lambda: not d.loading and d.src is not None)
            self.settle(0.25)

    def _need_library(self):
        lib = self.main.library
        if "library" not in self.ready:
            self.ready.add("library")
            lib.open_folder(self.photos[0].parent)
            self.settle(until=lambda: len(getattr(lib, "entries", [])) >= len(self.photos))
            lib.show_lens_bar(True)
            lib.grid.setCurrentRow(1)
            self.settle(0.4)

    def _asked(self, fn, *args):
        """The window that opens when this is done."""
        try:
            fn(*args)
        except Shown as s:
            return s.window
        return None

    def _build(self, name):
        m = self.main
        lib, dev = m.library, m.develop
        if name in ("rename", "people", "batch", "clean_selected", "paste", "import", "compare", "slideshow", "print"):
            self._need_library()
            lib.grid.selectAll()
        if name == "rename":
            from unveil.rename_dialog import RenameDialog
            return RenameDialog(lib, lib._selected())
        if name == "smart":
            return self._asked(lib.new_smart)
        if name == "hotspot":
            from unveil.hotspot_window import HotspotDialog
            return HotspotDialog(m)
        if name == "learn":
            from unveil.hotspot_window import LearnDialog
            return LearnDialog(m)
        if name == "lens":
            from unveil.lens_window import LensDialog
            return LensDialog(lib, self.photos, m)
        if name == "my_lenses":
            from unveil.lens_window import MyLensesDialog
            return MyLensesDialog(lib, m)
        if name == "edit_lens":
            from unveil.lens_window import EditLensDialog
            return EditLensDialog(lib)
        if name == "people":
            return self._asked(lib.show_people)
        if name == "batch":
            return self._asked(lib.batch_dialog)
        if name == "clean_selected":
            m.clean.settings = lambda real=m.clean.settings: dict(real(), output=str(TMP / "Cleaned"))
            return self._asked(lib.clean_selected)
        if name == "import":
            return self._asked(lib.import_dialog)
        if name == "paste":
            from unveil.develop_panels import PasteDialog
            self._need_photo()
            return PasteDialog(dev, self.photos[0].name, dev._snapshot(), 5, 2)
        if name == "print":
            from unveil.print_window import PrintDialog
            return PrintDialog(m, m.printing, self._print_items())
        if name == "compare":
            from unveil.compare import Viewer
            return Viewer(lib._selected()[:3], lib._selected(), lambda *_a: None, None)
        if name == "slideshow":
            from unveil.slideshow import Slideshow
            return Slideshow(lib._selected(), 0, None)
        if name == "shortcuts":
            from unveil.shortcut_panel import ShortcutDialog
            return ShortcutDialog(m)
        if name == "midi":
            from unveil.midi_panel import MidiDialog
            return MidiDialog(m.midi, m)
        if name == "download":
            from unveil import smart_masks as SM
            from unveil.model_download import ModelDialog
            return ModelDialog(m, SM.PACK)
        if name == "restore":
            from unveil import open_work as OW
            from unveil.restore_window import RestoreDialog
            p = str(self.photos[0])
            return RestoreDialog(m, OW.look({"tabs": {"Develop": {"path": p}, "Clean": {"files": [p]},
                                                      "Library": {"folder": str(Path(p).parent)}}, "running": []}))
        if name == "python":
            from unveil.python_screen import PythonScreen
            return PythonScreen((sys.executable, "Python 3.13", True), None)
        if name == "start":
            from unveil.boot import Splash
            w = Splash()
            w.step("Develop")
            return w
        return None

    def _print_items(self):
        got = []
        real, self.main.printing.open = self.main.printing.open, lambda items, videos=0: got.append(items)
        try:
            self.main.library.print_photos()
        finally:
            self.main.printing.open = real
        return got[0]

    # ------------------------------------------------------------ the texts in a window
    def words(self, w):
        """[(role, text, more)] of one widget."""
        out = []

        def add(role, text, more=None):
            if text and re.search(r"[^\W\d_]", text):
                out.append((role, text, more))
        if isinstance(w, (W.QAbstractButton, W.QLabel)):
            add("text", w.text())
        elif isinstance(w, W.QGroupBox):
            add("text", w.title())
        elif isinstance(w, W.QLineEdit):
            add("field", w.placeholderText())
        elif isinstance(w, (W.QPlainTextEdit, W.QTextEdit)):
            add("text", w.toPlainText())
            add("field", w.placeholderText())
        elif isinstance(w, W.QComboBox):
            for i in range(min(w.count(), 200)):
                add("choice", w.itemText(i), i)
                t = w.itemData(i, Qt.ToolTipRole)
                if isinstance(t, str):
                    add("choicetip", t, i)
        elif isinstance(w, W.QTabBar):
            for i in range(w.count()):
                add("tab", w.tabText(i), i)
                add("tabtip", w.tabToolTip(i), i)
        elif isinstance(w, W.QAbstractItemView) and w.model() is not None and not isinstance(w.parent(), W.QComboBox):
            m = w.model()
            cols = 1 if isinstance(w, W.QListView) else m.columnCount(QtCore.QModelIndex())
            for r in range(min(m.rowCount(QtCore.QModelIndex()), 150)):
                for c in range(min(cols, 4)):
                    k = m.index(r, c)
                    if isinstance(m.data(k), str):
                        add("item", m.data(k), k)
                    if isinstance(m.data(k, Qt.ToolTipRole), str):
                        add("itemtip", m.data(k, Qt.ToolTipRole), k)
            for c in range(cols if cols > 1 else 0):
                t = m.headerData(c, Qt.Horizontal)
                if isinstance(t, str) and not t.isdigit():
                    add("text", t)
        elif isinstance(w, W.QProgressBar) and w.isTextVisible():
            add("text", w.format())
        if w.isWindow():
            add("title", w.windowTitle())
        elif hasattr(w, "toPlainText") is False and type(w).__module__.startswith("unveil"):
            for a in ("empty_text", "placeholder", "message"):
                if isinstance(getattr(w, a, None), str):
                    add("text", getattr(w, a))
        add("tip", w.toolTip())
        add("reader", w.accessibleName())
        return out

    def widgets(self, window=None):
        window = window or self.window
        if window is not self.main:
            return [window, *window.findChildren(W.QWidget)]
        page = self.main.tabs.currentWidget()
        out = [page, *page.findChildren(W.QWidget)]
        rest = [self.main, *self.main.findChildren(W.QWidget)]
        pages = [self.main.tabs.widget(i) for i in range(self.main.tabs.count())]
        inside = {id(x) for p in pages for x in [p, *p.findChildren(W.QWidget)]}
        return out + [w for w in rest if id(w) not in inside and w.window() is self.main]

    @staticmethod
    def plain(s):
        s = re.sub(r"<[a-zA-Z/][^>]*>", " ", s)
        return re.sub(r"\s+", " ", re.sub(r"&(?=\w)", "", s.replace("&&", "&"))).strip()

    def pattern(self, e):
        """What this text looks like once Unveil has filled it in: (its exact text, or None, a pattern)."""
        text = self.edits.get(e.id, e.text)
        plain = self.plain(text)
        parts = re.split(r"(\{[^{}\n]*\})", plain)
        if len(parts) == 1:
            return plain, None
        if len(re.sub(r"[\W\d_]", "", "".join(parts[::2]))) < 3:
            return None, None                      # nearly nothing but filled-in parts
        return None, re.compile("".join(".*?" if i % 2 else re.escape(p) for i, p in enumerate(parts)), re.S)

    def _patterns(self):
        if self.patterns is None:
            exact, loose, part = {}, [], []
            for e in self.entries:
                if e.style != "py":
                    continue
                text, rx = self.pattern(e)
                if text:
                    exact.setdefault(text, []).append(e)
                    if len(text) > 12:
                        part.append((text, e))
                elif rx:
                    loose.append((rx, e))
            self.patterns = exact, loose, part
        return self.patterns

    def files_of(self, w):
        """The files whose code this widget is likely to come from."""
        out = []
        while w is not None:
            for c in type(w).__mro__:
                m = c.__module__
                if m.startswith("unveil"):
                    out.append(m.replace(".", "/") + ".py")
            w = w.parentWidget()
        return out

    def who(self, w, role, text):
        """The entries this text on this widget can be, the likeliest first."""
        exact, loose, part = self._patterns()
        p = self.plain(text)
        got = list(exact.get(p, []))
        if not got:
            got = [e for rx, e in loose if rx.fullmatch(p)]
            got += [e for t, e in part if t in p and t != p]
            got.sort(key=lambda e: -len(re.sub(r"\{[^{}]*\}", "", e.text)))
            got = got[:6]
        if len(got) > 1:
            files = self.files_of(w)
            kind = {"tip": ("tip",), "reader": ("reader",), "title": ("title",)}.get(role, ())
            got.sort(key=lambda e: ((files.index(e.file) if e.file in files[:12] else 99) if exact.get(p) else 0,
                                    0 if e.kind in kind or not kind and e.kind not in ("tip", "reader") else 1))
        return got

    def scan(self):
        """{id: [window, role]} for every text that can be seen somewhere, and [window, its texts in order]."""
        where, lists = {}, {}
        for name, _label in self.SCREENS:
            t0 = time.time()
            try:
                self.go(name)
            except Exception:
                traceback.print_exc()
                continue
            rank, mine = {}, []
            other = [p.parentWidget() for k, p in self.main.develop.pages.items() if k != name] if self.main.develop.isVisible() else []
            for w in self.widgets():
                if any(o is w or o.isAncestorOf(w) for o in other):
                    continue
                for role, text, _more in self.words(w):
                    shown = w.isVisibleTo(self.window)
                    for i, e in enumerate(self.who(w, role, text)):
                        if e.id not in mine:
                            mine.append(e.id)
                        q = (i > 0) * 4 + (not shown) * 2 + (self.GROUPS.get(e.group) != name) + (role == "reader")
                        if q < rank.get(e.id, 99):
                            rank[e.id] = q
                            if e.id not in where or q < where[e.id][2]:
                                where[e.id] = [name, role, q]
            lists[name] = mine
            print(f"scan {name}: {len(mine)} texts, {time.time() - t0:.1f} s", file=sys.stderr)
        return {"where": {i: v[:2] for i, v in where.items()}, "lists": lists}

    # ------------------------------------------------------------ showing one text
    def reveal(self, w):
        """Open and scroll whatever this widget is in."""
        from unveil.widgets import Section
        x = w
        while x is not None and x is not self.window:
            up = x.parentWidget()
            if isinstance(up, W.QStackedWidget) and up.objectName() != "qt_tabwidget_stackedwidget":
                if up.indexOf(x) >= 0:
                    up.setCurrentWidget(x)
            elif isinstance(up, Section) and not up.is_open() and x is not up.head_row:
                up.set_open(True)
            if x.isHidden() and not isinstance(x, (W.QMenu, W.QScrollBar)):
                x.show()
            x = up
        self.settle(0.03)
        x = w.parentWidget()
        while x is not None and x is not self.window:
            if isinstance(x, W.QScrollArea) and x.widget() is not None and x.widget().isAncestorOf(w):
                x.ensureWidgetVisible(w, 20, 90)
            x = x.parentWidget()
        self.settle(0.02)

    def find_on(self, e, window=None):
        """[(widget, role, more)] that show this text now, the likeliest first."""
        text, rx = self.pattern(e)
        got = []
        for w in self.widgets(window):
            for role, t, more in self.words(w):
                p = self.plain(t)
                if p == text or rx and rx.fullmatch(p):
                    q = 0
                elif text and len(text) > 12 and text in p or rx and len(rx.pattern) > 24 and rx.search(p):
                    q = 3
                else:
                    continue
                files = self.files_of(w)
                q += 0 if e.file in files[:6] else 1 if e.file in files else 2
                q += (role in ("tip", "tabtip", "choicetip", "itemtip")) != (e.kind == "tip") and e.kind != "text"
                q += 2 * (role == "reader" and e.kind != "reader") + (not w.isVisibleTo(self.window))
                got.append((q, len(got), w, role, more))
        got.sort(key=lambda g: g[:2])
        return [g[2:] for g in got]

    def by_name(self, e):
        """The widget a text is put on later in the program, such as "noise_state"."""
        if not e.widget:
            return None
        first, *rest = e.widget.split(".")
        for w in [self.window, *self.widgets()]:
            if e.file in self.files_of(w)[:12] and hasattr(w, first):
                x = w
                try:
                    for a in (first, *rest):
                        x = getattr(x, a)
                except AttributeError:
                    continue
                if isinstance(x, W.QWidget) and hasattr(x, "setText"):
                    return x
        return None

    def show_text(self, id_, size, screen=None, role=None):
        e = self.by_id[id_]
        text = e.example(self.edits.get(id_, e.text))
        if e.group == "Setup":
            return self._card(e, text)
        if e.box:
            return self._message(e)
        if e.kind == "menu":
            return self._menu(e)
        name = screen or self.GROUPS.get(e.group, "library")
        self.go(name, size)
        got = self.find_on(e)
        if role:
            got.sort(key=lambda g: g[1] != role)
        if got and not (e.kind in ("status",)):
            w, role, more = got[0]
            return self._framed(w, role, more, e)
        w = None if e.kind == "status" else self.by_name(e)
        if w is not None:
            old = (w.text(), w.toolTip())
            if e.kind == "tip":
                w.setToolTip(text)
            else:
                w.setText(text)
            try:
                return self._framed(w, "tip" if e.kind == "tip" else "text", None, e, now=True)
            finally:
                w.setText(old[0])
                w.setToolTip(old[1])
        if e.kind == "status" and self.window is self.main:
            old = self.main.status_text()
            self.main.show_status(text.strip())
            self.settle(0.02)
            lbl = self.main.status_lbl
            try:
                return self._answer(self._rect(lbl), "It appears in the bottom line of the window.",
                                    cut=lbl.sizeHint().width() > lbl.width() + 1)
            finally:
                self.main.show_status(old)
        return self._card(e, text)

    def _rect(self, w, r=None):
        r = r or w.rect()
        a = w.mapTo(self.window, r.topLeft())
        return [a.x(), a.y(), r.width(), r.height()]

    def _framed(self, w, role, more, e, now=False):
        self.reveal(w)
        said, rect, tip = "", None, None
        if role in ("choice", "choicetip"):
            was = w.blockSignals(True)
            w.setCurrentIndex(more)
            w.blockSignals(was)
            self.settle(0.02)
            said = "It is one of the choices in this list."
        elif role in ("tab", "tabtip"):
            rect = self._rect(w, w.tabRect(more))
        elif role in ("item", "itemtip"):
            w.scrollTo(more)
            at, x = w.visualRect(more).center(), w.parentWidget()
            while x is not None and x is not self.window:
                if isinstance(x, W.QScrollArea) and x.widget() is not None and x.widget().isAncestorOf(w):
                    p = w.viewport().mapTo(x.widget(), at)
                    x.ensureVisible(p.x(), p.y(), 60, 90)
                x = x.parentWidget()
            self.settle(0.02)
            rect = self._rect(w.viewport(), w.visualRect(more).intersected(w.viewport().rect()))
        elif role == "reader":
            said = "It isn't shown: screen readers say it for this part."
        elif role == "title":
            return self._answer(None, "It is the title of this window.", title=w.windowTitle())
        if role.endswith("tip"):
            text = {"choicetip": lambda: w.itemData(more, Qt.ToolTipRole), "tabtip": lambda: w.tabToolTip(more),
                    "itemtip": lambda: more.data(Qt.ToolTipRole)}.get(role, w.toolTip)()
            tip = text
            said = (said + " " if said else "") + "It appears when the mouse rests here."
        elif now:
            said = "Unveil puts it here when it is needed."
        rect = rect or self._rect(w)
        return self._answer(rect, said, tip=tip, cut=role in ("text", "tab") and (self._cut(w) or self._outside(w, rect)))

    def _outside(self, w, rect):
        """Is part of it past the side of the window, or of the panel it scrolls in?"""
        left, right, x = 0, self.window.width(), w.parentWidget()
        while x is not None and x is not self.window:
            if isinstance(x, W.QAbstractScrollArea):
                a, _y, b, _h = self._rect(x.viewport())
                left, right = max(left, a), min(right, a + b)
            x = x.parentWidget()
        return rect[0] < left - 2 or rect[0] + rect[2] > right + 2

    @staticmethod
    def _cut(w):
        """Doesn't the text fit?"""
        if isinstance(w, W.QLabel):
            if w.wordWrap():
                return w.heightForWidth(w.width()) > w.height() + 2
            return type(w).__name__ == "ElideLabel" and w.fontMetrics().horizontalAdvance(w.text()) > w.width() + 1 or \
                type(w) is W.QLabel and w.sizeHint().width() > w.width() + 1
        if isinstance(w, W.QAbstractButton):
            lines = w.text().replace("&", "").split("\n")
            need = max(w.fontMetrics().horizontalAdvance(t) for t in lines) + (w.iconSize().width() + 4 if not w.icon().isNull() else 0)
            if isinstance(w, (W.QCheckBox, W.QRadioButton)):
                need += w.style().pixelMetric(W.QStyle.PM_IndicatorWidth) + 4
            return need > w.width()
        return False

    # ------------------------------------------------------------ pictures
    def _tooltip(self, text):
        lab = W.QLabel(text)
        lab.setObjectName("qtooltip_label")
        lab.setAttribute(Qt.WA_StyledBackground, True)
        lab.setWordWrap(bool(re.search(r"<\w+>", text)) or lab.sizeHint().width() > 420)
        pal = W.QToolTip.palette()
        lab.setPalette(pal)
        from unveil.widgets import COLORS
        lab.setStyleSheet(f"QLabel {{ background: {COLORS['panel']}; color: {COLORS['fg']}; border: 1px solid {COLORS['line']}; padding: 6px 8px; }}")
        if lab.wordWrap():
            lab.setFixedWidth(420)
        lab.adjustSize()
        if lab.wordWrap():
            lab.setFixedHeight(lab.heightForWidth(420))
        return lab.grab()

    def _answer(self, rect, said="", tip=None, cut=False, title=None, target=None):
        w = target or self.window
        pic = w.grab()
        ratio = pic.devicePixelRatio()
        if tip:
            t = self._tooltip(tip)
            size = t.size() / t.devicePixelRatio()
            x = min(max(rect[0] + min(rect[2] // 2, 40), 6), w.width() - size.width() - 6)
            y = rect[1] + rect[3] + 8
            if y + size.height() > w.height():
                y = max(6, rect[1] - size.height() - 8)
            p = QtGui.QPainter(pic)
            p.drawPixmap(QtCore.QPoint(int(x), int(y)), t)
            p.end()
        path = TMP / f"{time.time_ns()}.png"
        pic.save(str(path))
        return {"image": str(path), "width": w.width(), "height": w.height(), "ratio": ratio, "rect": rect, "said": said,
                "cut": bool(cut), "title": title if title is not None else w.windowTitle() if w is not self.main else "",
                "screen": self.name if target is None else ""}

    def _message(self, e):
        now = lambda x: x.example(self.edits.get(x.id, x.text))
        icon = e.box["icon"]
        titles = [x for x in self.entries if x.box is e.box and x.kind == "title"]
        body = [e] if e.kind != "title" and e in e.box["text"][1:] else e.box["text"]
        text = "".join(now(x) for x in body if not isinstance(getattr(x, "holder", None), T.Entry)) or "..."
        title = now(titles[0]) if titles else e.box["title"]
        if icon.startswith("get"):
            d = W.QInputDialog(self.main)
            d.setLabelText(text)
        else:
            d = W.QMessageBox(self.main)
            d.setText(text)
            d.setIcon({"warning": d.Icon.Warning, "critical": d.Icon.Critical, "question": d.Icon.Question}.get(icon, d.Icon.Information))
            d.setStandardButtons(d.StandardButton.Yes | d.StandardButton.No if icon == "question" else d.StandardButton.Ok)
        d.setWindowTitle(title)
        self._hide(d)
        d.show()
        self.settle(0.03)
        try:
            return self._answer(None, "It is a message in a small window of its own.", title=title, target=d)
        finally:
            d.close()
            d.deleteLater()

    def _menu(self, e):
        m = W.QMenu(self.main)
        mine = None
        for x in self.entries:
            if x.kind == "menu" and x.file == e.file and x.where == e.where:
                a = m.addAction(x.example(self.edits.get(x.id, x.text)))
                mine = a if x is e else mine
        m.ensurePolished()
        m.resize(m.sizeHint())
        if mine is not None:
            m.setActiveAction(mine)
        try:
            r = m.actionGeometry(mine) if mine is not None else None
            return self._answer([r.x(), r.y(), r.width(), r.height()] if r else None, "It is in a menu.", target=m, title="")
        finally:
            m.deleteLater()

    def _card(self, e, text):
        box = W.QFrame()
        box.setObjectName("card")
        box.setAttribute(Qt.WA_StyledBackground, True)
        lay = W.QVBoxLayout(box)
        lay.setContentsMargins(28, 24, 28, 24)
        lab = W.QLabel(text)
        lab.setWordWrap(True)
        lab.setTextFormat(Qt.AutoText)
        lay.addWidget(lab)
        lab.setFixedWidth(min(560, max(160, lab.fontMetrics().horizontalAdvance(max(self.plain(text).split("\n"), key=len)) + 12)))
        box.adjustSize()
        said = {"error": "It appears when something goes wrong, usually after \"Couldn't...\".",
                "log": "It appears in the log on the Clean tab."}.get(
                    e.kind if e.group != "Setup" else "", "It isn't on a window that can be opened here, so this is only how the text looks.")
        try:
            return self._answer(None, said, target=box, title="")
        finally:
            box.deleteLater()

    def click(self, x, y):
        """The texts of what is at this place in the last picture."""
        w = self.window.childAt(int(x), int(y)) or self.window
        out = []
        while w is not None:
            at = w.mapFrom(self.window, QtCore.QPoint(int(x), int(y)))
            for role, text, more in self.words(w):
                if role in ("tab", "tabtip") and w.tabAt(at) != more:
                    continue
                if role in ("item", "itemtip") and not w.visualRect(more).contains(w.viewport().mapFrom(self.window, QtCore.QPoint(int(x), int(y)))):
                    continue
                if role in ("choice", "choicetip") and more != w.currentIndex():
                    continue
                for e in self.who(w, role, text)[:3]:
                    if e.id not in out:
                        out.append(e.id)
            if out or w is self.window:
                break
            w = w.parentWidget()
        return {"ids": out}

    def wheel(self, x, y, steps):
        w = self.window.childAt(int(x), int(y))
        while w is not None:
            bar = w.verticalScrollBar() if isinstance(w, W.QAbstractScrollArea) else None
            if bar is not None and bar.maximum() > 0:
                bar.setValue(bar.value() + int(steps))
                self.settle(0.03)
                break
            w = w.parentWidget()
        return self._answer(None)


# ================================================================ answering
def main():
    unveil, entries = None, T.find(ROOT)
    print(json.dumps({"ready": True}), file=OUT, flush=True)
    for line in sys.stdin:
        try:
            q = json.loads(line)
            size = q.get("size") or (1500, 1000)
            if "begin" in q:
                unveil = Unveil(entries, q["begin"]["edits"], q["begin"]["sources"])
                a = {"built": True}
            elif "show" in q:
                a = unveil.show_text(q["show"], size, q.get("on"), q.get("role"))
            elif "screen" in q:
                unveil.go(q["screen"], size)
                a = unveil._answer(None)
            elif "click" in q:
                a = unveil.click(*q["click"])
            elif "wheel" in q:
                a = unveil.wheel(*q["wheel"])
            elif "scan" in q:
                a = unveil.scan()
            else:
                a = {"error": "unknown"}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            a = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(a), file=OUT, flush=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(TMP, ignore_errors=True)
        OUT.flush()
        os._exit(0)                                # (threads of Unveil's may still be at work)
