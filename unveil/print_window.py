"""The Print window, with a preview of every page, and the printing itself, which goes on in the
background after the window has closed. What goes where is worked out in printing.py."""
from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo

from ir_files import plain_reason

from . import core, export_opts as EO, printing as P
from .ai_noise import Stopped
from .widgets import (COLORS, Bridge, Section, SliderRow, accent, button, guard_all, hbox, hint, np_to_qimage,
                      scroll_panel, tool_button)

Qt = QtCore.Qt
MM = QtGui.QPageSize.Millimeter
PDF = "PDF file"
KEEP = 80                         # preview pictures kept in memory


def pdf_papers():
    S = QtGui.QPageSize
    own = lambda w, h, name: S(QtCore.QSizeF(w, h), MM, name, S.ExactMatch)
    return [S(S.A4), S(S.A3), own(329, 483, "A3+"), S(S.A2), S(S.A5), S(S.A6), S(S.Letter), S(S.Tabloid),
            own(100, 150, "10 \u00d7 15 cm"), own(130, 180, "13 \u00d7 18 cm"), own(200, 300, "20 \u00d7 30 cm"),
            own(300, 400, "30 \u00d7 40 cm")]


def upright(size):
    """A paper's (width, height) in mm, held upright."""
    s = size.size(MM)
    return min(s.width(), s.height()), max(s.width(), s.height())


def find_printers():
    """({name: [paper sizes]}, the usual printer's name). Can take seconds with printers on a network."""
    out = {}
    for name in QPrinterInfo.availablePrinterNames():
        info = QPrinterInfo.printerInfo(name)
        sizes = [s for s in info.supportedPageSizes() if s.isValid() and upright(s)[0] >= 40]
        usual = info.defaultPageSize()
        if usual.isValid():
            sizes = [usual] + [s for s in sizes if s.name() != usual.name()]
        out[name] = sizes or pdf_papers()
    return out, QPrinterInfo.defaultPrinterName()


# ================================================================ drawing (preview and paper alike)
def draw_photo(p, rect, img, crop=(0, 0, 1, 1), turned=False):
    w, h = img.width(), img.height()
    part = QtCore.QRectF(crop[0] * w, crop[1] * h, (crop[2] - crop[0]) * w, (crop[3] - crop[1]) * h)
    p.save()
    if turned:
        p.translate(rect.right(), rect.top())
        p.rotate(90)
        rect = QtCore.QRectF(0, 0, rect.height(), rect.width())
    p.drawImage(rect, img, part)
    p.restore()


def draw_caption(p, place, cell, text, mm):
    """The text under a photo. mm: pixels in a millimetre."""
    font = QtGui.QFont(p.font())
    font.setPixelSize(max(1, round(P.TEXT_MM * mm)))
    p.setFont(font)
    p.setPen(QtGui.QColor("#202020"))
    r = QtCore.QRectF(cell[0] * mm, (place.y + place.h) * mm, cell[2] * mm, P.CAPTION_MM * mm)
    p.drawText(r, Qt.AlignCenter, QtGui.QFontMetricsF(font).elidedText(text, Qt.ElideMiddle, r.width()))


def in_px(place, mm):
    return QtCore.QRectF(place.x * mm, place.y * mm, place.w * mm, place.h * mm)


class PagePreview(QtWidgets.QWidget):
    """One page as it will be printed. set_page(paper, lying, [(Place, cell, picture or None, caption)])."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(260, 260)
        self.setAccessibleName("Preview of the page")
        self.paper, self.lying, self.photos = (210, 297), False, []

    def set_page(self, paper, lying, photos):
        self.paper, self.lying, self.photos = paper, lying, photos
        self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(COLORS["bg"]))
        pw, ph = sorted(self.paper, reverse=self.lying)
        mm = min((self.width() - 32) / pw, (self.height() - 32) / ph)
        p.setRenderHints(QtGui.QPainter.SmoothPixmapTransform | QtGui.QPainter.Antialiasing)
        p.translate((self.width() - pw * mm) / 2, (self.height() - ph * mm) / 2)
        p.fillRect(QtCore.QRectF(0, 0, pw * mm, ph * mm), Qt.white)
        for place, cell, img, text in self.photos:
            r = in_px(place, mm)
            if img is None:
                p.fillRect(r, QtGui.QColor("#d8d8d8"))
            else:
                draw_photo(p, r, img, place.crop, place.turned)
            if text:
                draw_caption(p, place, cell, text, mm)
        p.end()


# ================================================================ printing
class Printing(QtCore.QObject):
    """Prints in the background, one job at a time. Kept by the main window."""

    status = QtCore.Signal(str)
    notice = QtCore.Signal(str, str, float, bool)

    def __init__(self, main):
        super().__init__(main)
        self.main, self.left, self.stop = main, 0, threading.Event()
        self._printer = None
        self.bridge = Bridge(self)
        self.bridge.message.connect(self._on_message)
        self.stop_btn = button("Stop printing", self._stop, "Stop after the photo being made. Pages the printer already "
                                                            "has may still come out")
        self.stop_btn.hide()

    def open(self, items, videos=0):
        """The Print window for these photos."""
        if self.left:
            QtWidgets.QMessageBox.information(self.main, "Print", "Unveil is still printing. Wait until it has finished, "
                                              "or click Stop printing at the bottom of the window.")
        elif not items:
            QtWidgets.QMessageBox.information(self.main, "Print", "Videos can't be printed." if videos else
                                              "Select some photos first (Ctrl+A selects every photo shown).")
        else:
            PrintDialog(self.main, self, items, videos).exec()

    def busy_tasks(self):
        return [(f"Printing {self.left} more photo{'s' if self.left != 1 else ''}", True)] if self.left else []

    def _stop(self):
        self.stop.set()
        self.stop_btn.setEnabled(False)
        self.status.emit("Stopping...")

    def start(self, printer, items, o, paper, pdf="", only=None):
        """printer: a QPrinter that is set up. pdf: the file to write instead. only: (first, last) page."""
        todo = P.pages(o, len(items))
        if only:
            todo = todo[only[0] - 1:only[1]]
        todo = [pg for pg in todo if pg]
        self.left = n = sum(map(len, todo))
        if not n:
            return
        jobs = []                                       # the edits as they are now: they may change meanwhile
        for it in items:
            got = P.recipe(it)
            jobs.append((Path(it.path).name, P.Item(it.path) if got is None else
                         P.Item(str(got[0]), (), copy.deepcopy(got[1]))))
        dt = self.main.develop.darktable() if P.uses_darktable([j for _name, j in jobs]) else None
        self._printer, self._t0 = printer, time.time()
        self.stop.clear()
        self.stop_btn.setEnabled(True)
        self.stop_btn.show()
        self.status.emit("Printing...")
        core.alog(f"Print: {n} photos on {len(todo)} pages -> {pdf or printer.printerName()}")
        say = self.bridge.message.emit

        def work():
            failed, count, err = [], 0, ""
            try:
                count = self._print(printer, jobs, todo, o, paper, dt, pdf, failed,
                                    lambda k: say("progress", (k, n)))
            except Exception as e:
                core.alog(f"Print: {e}", "error", exc=True)
                err = plain_reason(e, pdf) if pdf else str(e)
            try:
                say("done", (count, n, len(todo), failed, err, pdf))
            except RuntimeError:                        # the program is closing
                pass
        threading.Thread(target=work, daemon=True, name="print").start()

    def _print(self, printer, jobs, todo, o, paper, dt, pdf, failed, progress):
        """Make and print the pages (in the background). Returns how many were printed."""
        part = Path(pdf + ".part") if pdf else None
        if part is not None:
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(str(part))
        painter, printed, k, last = QtGui.QPainter(), 0, 0, (None, None)
        ok = False
        try:
            for pg in todo:
                photos = []
                for i in pg:
                    if self.stop.is_set():
                        break
                    if last[0] != i:                    # (the same photo several times is made once)
                        try:
                            last = i, P.full(jobs[i][1], dt, self.stop)
                        except Stopped:
                            break
                        except Exception as e:          # the others are still printed
                            why = plain_reason(e, jobs[i][1].path)
                            core.alog(f"Print: {jobs[i][1].path} failed: {why} [{e}]", "warning", exc=True)
                            failed.append((jobs[i][0], why))
                            last = i, None
                    if last[1] is not None:
                        photos.append((i, last[1]))
                    k += 1
                    progress(k)
                if self.stop.is_set():
                    break
                if not photos:
                    continue
                lying, places = P.page(o, paper, [im.shape[1] / im.shape[0] for _i, im in photos])
                if pdf:
                    printer.setPageOrientation(QtGui.QPageLayout.Landscape if lying else QtGui.QPageLayout.Portrait)
                if not (printer.newPage() if painter.isActive() else painter.begin(printer)):
                    raise RuntimeError("the file can't be written" if pdf else
                                       "the printer didn't take the job, or it was cancelled")
                self._paint(painter, printer, lying and not pdf, photos, places, P.cells(o, paper, lying), o, jobs)
                printed += 1
            ok = printed > 0 and not self.stop.is_set()
        finally:
            if painter.isActive():
                if not ok:
                    printer.abort()
                painter.end()
            if part is not None and not ok:
                part.unlink(missing_ok=True)
        if part is not None and ok:
            os.replace(part, pdf)
        return printed

    @staticmethod
    def _paint(p, printer, turn, photos, places, cells, o, jobs):
        """turn: a landscape page. The paper always goes through the printer upright, so the page is
        turned on it instead; that works with every printer, also when only some pages need it."""
        mm = printer.resolution() / 25.4
        p.save()
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        if turn:
            p.translate(0, printer.pageLayout().fullRect(QtGui.QPageLayout.Millimeter).height() * mm)
            p.rotate(-90)
        for (i, im), place, cell in zip(photos, places, cells):
            draw_photo(p, in_px(place, mm), np_to_qimage(P.picture(im, place, o)))
            if o["caption"] == "name":
                draw_caption(p, place, cell, jobs[i][0], mm)
        p.restore()

    def _on_message(self, kind, payload):
        if kind == "progress":
            k, n = payload
            self.left = max(1, n - k)
            self.status.emit(f"Printing: photo {k} of {n}")
            return
        pages, _n, wanted, failed, err, pdf = payload
        self.left, self._printer = 0, None
        self.stop_btn.hide()
        stopped = self.stop.is_set()
        s = "s" if pages != 1 else ""
        if err:
            title, text = "Printing failed", f"Couldn't print: {err}."
        elif stopped:
            title, text = "Printing stopped", "Printing stopped" + (": no file was saved." if pdf else
                                                                    f" after {pages} of {wanted} pages.")
        elif not pages:
            title, text = "Printing failed", "Nothing was printed."
        else:
            title = "Printing finished"
            text = f"Saved {pages} page{s} in {pdf}." if pdf else f"Sent {pages} page{s} to the printer."
        if failed:
            names = list(dict(failed))
            text += f" Left out: {', '.join(names[:3])}{' ...' if len(names) > 3 else ''} ({failed[0][1]})."
        core.alog(f"Print: {text}")
        self.status.emit(text)
        self.notice.emit(title, text, time.time() - self._t0, bool(err or stopped or failed or not pages))


# ================================================================ the window
class PrintDialog(QtWidgets.QDialog):
    def __init__(self, parent, printing, items, videos=0):
        super().__init__(parent)
        self.setWindowTitle("Print")
        self.printing, self.items = printing, items
        self.pics = {}                    # photo -> (QImage or None, size at full size, long side asked for)
        self.at, self.closed, self._quiet = 0, False, True
        self.papers = {PDF: pdf_papers()}
        self.saved = P.load()
        self.bridge = Bridge(self)
        self.bridge.message.connect(self._on_message)
        self.wake, self.wanted = threading.Event(), []
        self._build(videos)
        self._set(self.saved)
        self._quiet = False
        QPrinterInfo.defaultPrinterName()               # (loads Qt's printing part in this thread)

        def look():
            try:
                got = find_printers()
            except Exception as e:
                core.alog(f"Print: no printers found: {e}", "warning")
                got = {}, ""
            self._say("printers", got)
        threading.Thread(target=look, daemon=True, name="printers").start()
        threading.Thread(target=self._load_pictures, daemon=True, name="print-preview").start()
        self.show_page(0)

    # ---- layout
    def _build(self, videos):
        outer = QtWidgets.QVBoxLayout(self)
        cols = QtWidgets.QHBoxLayout()
        cols.setSpacing(12)
        outer.addLayout(cols, 1)
        left = QtWidgets.QVBoxLayout()
        cols.addLayout(left, 1)
        self.preview = PagePreview()
        left.addWidget(self.preview, 1)
        self.prev_btn = tool_button("prev", "Previous page", lambda: self.show_page(self.at - 1))
        self.next_btn = tool_button("next", "Next page", lambda: self.show_page(self.at + 1))
        self.page_lbl = QtWidgets.QLabel()
        left.addWidget(hbox(None, self.prev_btn, self.page_lbl, self.next_btn, None))
        self.note = hint("")
        self.note.setAlignment(Qt.AlignCenter)
        left.addWidget(self.note)

        area, side = scroll_panel(340)
        s = Section("Paper", key="print:paper")
        self.printer = QtWidgets.QComboBox()
        self.printer.addItem("Looking for printers...")
        self.printer.setEnabled(False)
        s.row(self.printer, label="Printer")
        self.paper = QtWidgets.QComboBox()
        s.row(self.paper, label="Paper")
        self.page = self._list(P.PAGE, "Automatic: each page the way its photos come out larger")
        s.row(self.page, label="Page")
        self.margin = SliderRow(s, "Margin", *P.RANGES["margin"], fmt="{:.0f} mm", default=10)
        self.margin.label.setToolTip("White edge around the page. Most printers can't print the outer 3 to 5 mm")
        side.addWidget(s)
        s = Section("Layout", key="print:layout")
        self.per_page = self._list(P.PER_PAGE, "How many photos go on a page")
        s.row(self.per_page, label="Photos on a page")
        self.size = self._list(P.SIZES, "The size of each photo on paper")
        s.row(self.size, label="Size")
        self.fill = self._list(P.FILL, "Whole photo: nothing is cut off, so it can come out a little smaller")
        s.row(self.fill, label="Fit")
        self.gap = SliderRow(s, "Gap between photos", *P.RANGES["gap"], fmt="{:.0f} mm", default=5)
        self.repeat = SliderRow(s, "Copies of each photo", *P.RANGES["repeat"], value=1, fmt="{:.0f}", default=1)
        self.turn = QtWidgets.QCheckBox("Turn photos that fit better sideways")
        s.row(self.turn)
        self.caption = self._list(P.CAPTION, "Text under each photo")
        s.row(self.caption, label="Caption")
        side.addWidget(s)
        s = Section("Sharpness and colour", key="print:colour")
        self.sharpen = self._list(P.SHARPEN, "Paper softens a photo a little; this makes up for it. The edit doesn't change")
        self.strength = self._list(EO.STRENGTH, "How strongly to sharpen")
        s.row(hbox(self.sharpen, self.strength), label="Sharpen")
        self.colours = self._list(P.COLOURS, "A paper profile (.icc or .icm) comes from the maker of the paper or printer")
        s.row(self.colours, label="Colours")
        self.profile = QtWidgets.QLineEdit()
        self.profile.setAccessibleName("Paper profile")
        self.intent = self._list(P.INTENT, "What happens to colours the paper can't show. Perceptual keeps the steps "
                                           "between them; Relative colorimetric keeps all other colours exact")
        self.profile_rows = []
        for w, label in ((hbox(self.profile, button("Browse...", self._browse)), "Profile"), (self.intent, "Method")):
            r = s.row(w, label=label)
            self.profile_rows += [s.form.itemAtPosition(r, 0).widget(), w]
        h = hint("Turn off colour correction in the printer's own settings, or colours are changed twice.")
        s.row(h)
        self.profile_rows.append(h)
        side.addWidget(s)
        side.addStretch(1)
        cols.addWidget(area)
        guard_all(area)

        n = len(self.items)
        text = f"{n} photo{'s' if n != 1 else ''}, printed with {'their edits' if n != 1 else 'its edit'}."
        if videos:
            text += f" {videos} video{'s' if videos != 1 else ''} left out."
        self.print_btn = accent(button("Print...", self._go))
        self.print_btn.setEnabled(False)
        self.print_btn.setDefault(True)
        cancel = button("Cancel", self.reject)
        cancel.setAutoDefault(False)
        outer.addWidget(hbox(hint(text, wrap=False), None, cancel, self.print_btn))
        self.resize(1000, 700)

        for b in (self.page, self.per_page, self.size, self.fill, self.caption, self.sharpen, self.strength,
                  self.colours, self.intent):
            b.currentIndexChanged.connect(self._edited)
        self.printer.currentIndexChanged.connect(self._printer_chosen)
        self.paper.currentIndexChanged.connect(self._edited)
        self.profile.textChanged.connect(self._edited)
        self.turn.toggled.connect(self._edited)
        for r in (self.margin, self.gap, self.repeat):
            r.moved.connect(self._edited)

    @staticmethod
    def _list(items, tip):
        b = QtWidgets.QComboBox()
        for k, v in items.items():
            b.addItem(v, k)
        b.setToolTip(tip)
        return b

    # ---- values
    def _lists(self):
        return {"page": self.page, "per_page": self.per_page, "size": self.size, "fill": self.fill,
                "caption": self.caption, "sharpen": self.sharpen, "strength": self.strength, "colours": self.colours,
                "intent": self.intent}

    def _set(self, o):
        for k, b in self._lists().items():
            b.setCurrentIndex(b.findData(o[k]))
        for k, r in (("margin", self.margin), ("gap", self.gap), ("repeat", self.repeat)):
            r.set_value(o[k])
        self.turn.setChecked(o["turn"])
        self.profile.setText(o["profile"])
        self._fill_papers(self.papers[PDF], o["paper"])

    def options(self):
        """The choices in use (a PDF is for looking at anywhere, so it has no paper profile)."""
        o = {k: b.currentData() for k, b in self._lists().items()}
        o.update(margin=self.margin.value(), gap=self.gap.value(), repeat=self.repeat.value(),
                 turn=self.turn.isChecked(), profile=self.profile.text(), printer=self._name(),
                 paper=self.paper_size().name())
        if self._to_pdf():
            o["colours"] = "printer"
        return P.clean(o)

    def _name(self):
        return self.printer.currentText() if self.printer.isEnabled() else self.saved["printer"]

    def _to_pdf(self):
        return self._name() == PDF

    def paper_size(self):
        return self.paper.currentData() or self.papers[PDF][0]

    def _fill_papers(self, sizes, name):
        b = self.paper
        was = b.blockSignals(True)
        b.clear()
        for s in sizes:
            b.addItem(s.name(), s)
        names = [s.name() for s in sizes]
        b.setCurrentIndex(names.index(name) if name in names else 0)
        b.blockSignals(was)

    def _printer_chosen(self, *_):
        if not self._quiet:
            self._fill_papers(self.papers[self.printer.currentText()], self.paper_size().name())
            self._edited()

    def _browse(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Paper profile", self.profile.text(),
                                                     "Colour profiles (*.icc *.icm)")
        if f:
            self.profile.setText(f)

    def _edited(self, *_):
        if not self._quiet:
            self.show_page(self.at)

    # ---- preview
    def show_page(self, at):
        o, paper = self.options(), upright(self.paper_size())
        todo = P.pages(o, len(self.items))
        self.at = at = min(max(0, at), len(todo) - 1)
        self.page_lbl.setText(f"Page {at + 1} of {len(todo)}")
        self.prev_btn.setEnabled(at > 0)
        self.next_btn.setEnabled(at < len(todo) - 1)
        self.strength.setVisible(o["sharpen"] != "off")
        pdf = self._to_pdf()
        self.colours.setEnabled(not pdf)
        for w in self.profile_rows:
            w.setVisible(o["colours"] == "profile")
        self.print_btn.setText("Save PDF..." if pdf else "Print...")
        wrong = P.problem(o, paper)
        self.print_btn.setEnabled(self.printer.isEnabled() and not wrong)
        if wrong and not wrong.startswith("There is no room"):
            self.note.setText(wrong)
        if wrong.startswith("There is no room"):
            self.preview.set_page(paper, False, [])
            self.note.setText(wrong)
            return
        side = 1000 if o["per_page"] == "1" else 700 if o["per_page"] in ("2", "4") else 400
        near = [i for pg in todo[at:at + 2] + todo[max(0, at - 1):at] for i in pg]
        self.wanted = [(i, side) for i in dict.fromkeys(near) if self.pics.get(i, (None, None, 0))[2] < side]
        self.wake.set()
        if len(self.pics) > KEEP + len(near):
            for i in [i for i in self.pics if i not in near][:-KEEP]:
                del self.pics[i]
        pics = [self.pics.get(i, (None, None, 0)) for i in todo[at]]
        lying, places = P.page(o, paper, [s[0] / s[1] if s else 1.5 for _im, s, _l in pics])
        self.preview.set_page(paper, lying, [
            (pl, c, pic[0], Path(self.items[i].path).name if o["caption"] == "name" else "")
            for i, pic, pl, c in zip(todo[at], pics, places, P.cells(o, paper, lying))])
        if wrong:
            return
        bits = []
        if any(pl.reduced for pl in places):
            bits.append(f"{P.SIZES[o['size']]} doesn't fit here, so photos are printed smaller.")
        soft = sorted((P.pixels_per_inch(pl, pic[1]), i) for i, pic, pl in zip(todo[at], pics, places) if pic[1])
        if soft and soft[0][0] < P.SOFT:
            bits.append(f"{Path(self.items[soft[0][1]].path).name} may look soft at this size "
                        f"({soft[0][0]:.0f} pixels per inch).")
        bad = [Path(self.items[i].path).name for i, pic in zip(todo[at], pics) if pic[0] is None and pic[2]]
        if bad:
            bits.append(f"{bad[0]} can't be opened.")
        self.note.setText(" ".join(bits))

    def _say(self, kind, payload):
        if not self.closed:
            try:
                self.bridge.message.emit(kind, payload)
            except RuntimeError:                        # closed meanwhile
                pass

    def _load_pictures(self):
        """In the background: small pictures of the photos on this page, then on those beside it."""
        done = {}
        while not self.closed:
            job = next(((i, s) for i, s in list(self.wanted) if done.get(i) != s), None)
            if job is None:
                self.wake.wait()
                self.wake.clear()
                done.clear()                            # (what is still wanted now isn't there any more)
                continue
            i, side = job
            done[i] = side
            img, size = None, None
            try:
                rgb, size = P.preview(self.items[i], side)
                img = np_to_qimage(rgb)
            except Exception as e:
                core.alog(f"Print: no preview of {self.items[i].path}: {e}", "warning")
            self._say("picture", (i, img, size, side))

    def _on_message(self, kind, payload):
        if self.closed:
            return
        if kind == "picture":
            i, img, size, side = payload
            self.pics[i] = (img, size, side)
            self.show_page(self.at)
            return
        found, usual = payload
        self.papers = {**found, PDF: self.papers[PDF]}
        name = next((n for n in (self.saved["printer"], usual, *found) if n in self.papers), PDF)
        self._quiet = True
        self.printer.clear()
        self.printer.addItems(list(self.papers))
        self.printer.setCurrentText(name)
        self.printer.setEnabled(True)
        self._fill_papers(self.papers[name], self.paper_size().name() if self.saved["paper"] else "")
        self._quiet = False
        self.show_page(self.at)

    # ---- print
    def _go(self):
        o, size = self.options(), self.paper_size()
        P.save(dict(o, colours=self.colours.currentData()))
        if self._to_pdf():
            self._save_pdf(o, size)
            return
        pr = QPrinter(QPrinterInfo.printerInfo(o["printer"]), QPrinter.HighResolution)
        self._set_up(pr, size)
        n = len(P.pages(o, len(self.items)))
        d = QPrintDialog(pr, self)
        d.setOption(QPrintDialog.PrintPageRange, n > 1)
        if n > 1:
            d.setMinMax(1, n)
            d.setFromTo(1, n)
            d.setPrintRange(QPrintDialog.AllPages)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        got = pr.pageLayout().pageSize()
        if any(abs(a - b) > 1.5 for a, b in zip(upright(got), upright(size))):
            self._take_paper(pr.printerName(), got)
            return
        edge = pr.pageLayout()
        edge.setUnits(QtGui.QPageLayout.Millimeter)
        m = edge.minimumMargins()
        most = max(m.left(), m.top(), m.right(), m.bottom())
        if o["margin"] < most - 0.5 and QtWidgets.QMessageBox.question(
                self, "Print", f"This printer can't print the outer {most:.0f} mm of the paper, so edges of photos may be "
                               "cut off. Print anyway?\n\nTo avoid it, make the margin larger, or choose a borderless "
                               "paper size if the printer has one.") != QtWidgets.QMessageBox.Yes:
            return
        only = (pr.fromPage(), pr.toPage()) if pr.printRange() == QPrinter.PageRange and pr.fromPage() else None
        self._set_up(pr, None)
        self.printing.start(pr, self.items, o, upright(got), only=only)
        self.accept()

    @staticmethod
    def _set_up(pr, size):
        pr.setDocName("Unveil photos")
        pr.setFullPage(True)                            # places are measured from the paper's edge
        if size is not None:
            pr.setPageSize(size)
        pr.setPageOrientation(QtGui.QPageLayout.Portrait)

    def _take_paper(self, name, size):
        """Other paper was chosen in the printer's own window: lay the photos out for that first."""
        if name in self.papers:
            self.printer.setCurrentText(name)
        i = self.paper.findText(size.name())
        if i < 0:
            self.paper.addItem(size.name(), size)
            i = self.paper.count() - 1
        self.paper.setCurrentIndex(i)
        self.show_page(self.at)
        QtWidgets.QMessageBox.information(self, "Print", f"The printer is set to {size.name()} paper. The pages are laid "
                                          "out for it now: check the preview, then print again.")

    def _save_pdf(self, o, size):
        first = Path(self.items[0].path)
        out = core.load_settings().get("output")
        folder = Path(out) if out and Path(out).is_dir() else first.parent
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save pages as PDF", str(folder / f"{first.stem}_print.pdf"),
                                                     "PDF (*.pdf)")
        if not f:
            return
        if not f.lower().endswith(".pdf"):
            f += ".pdf"
        pr = QPrinter(QPrinter.HighResolution)
        pr.setOutputFormat(QPrinter.PdfFormat)
        pr.setResolution(P.DPI)
        pr.setCreator(core.APP_NAME)
        self._set_up(pr, size)
        self.printing.start(pr, self.items, o, upright(size), pdf=f)
        self.accept()

    def done(self, r):
        self.closed = True
        self.wake.set()
        super().done(r)
