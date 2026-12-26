"""What the window shows of the self-test that runs by itself: a small pop-up with its progress, or, once
that is hidden, the same next to the Settings tab. It never takes the keyboard.

The pop-up says when the test is done. If it was hidden or closed, that is said next to the Settings tab
instead, where a click opens the pop-up again."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .widgets import COLORS, button, hint

Qt = QtCore.Qt
WIDTH = 380


class SelfTestNotice(QtCore.QObject):
    reportWanted = QtCore.Signal()

    def __init__(self, tabs):
        super().__init__(tabs)
        self.tabs = tabs
        self.running = False
        self.box = QtWidgets.QFrame(tabs)
        self.box.setObjectName("testnotice")
        self.box.setAttribute(Qt.WA_StyledBackground, True)
        self.box.setStyleSheet(f"QFrame#testnotice {{ background: {COLORS['panel']}; border: 1px solid {COLORS['line']}; "
                               "border-radius: 6px; }")
        self.box.setAccessibleName("Self-test")
        self.box.setFixedWidth(WIDTH)
        lay = QtWidgets.QVBoxLayout(self.box)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        self.title = QtWidgets.QLabel()
        self.title.setStyleSheet("font-weight: 600;")
        self.text = hint("")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setAccessibleName("Self-test progress")
        self.hide_btn = button("Hide", self.hide, "Show the progress next to the Settings tab instead")
        self.close_btn = button("Close", self.close)
        self.report_btn = button("Report", self._report, "What was checked, and what went wrong")
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        for b in (self.report_btn, self.hide_btn, self.close_btn):
            b.setFocusPolicy(Qt.TabFocus)
            row.addWidget(b)
        for w in (self.title, self.text, self.bar):
            lay.addWidget(w)
        lay.addLayout(row)
        self.chip = QtWidgets.QPushButton(tabs)
        self.chip.setObjectName("testchip")
        self.chip.setFocusPolicy(Qt.TabFocus)
        self.chip.setCursor(Qt.PointingHandCursor)
        self.chip.clicked.connect(self.open)
        self.box.hide()
        self.chip.hide()
        tabs.installEventFilter(self)
        tabs.tabBar().installEventFilter(self)

    # ------------------------------------------------------------ what the test tells
    def begin(self, first):
        """first: it started by itself. Started in Settings, its progress is shown there, not here."""
        self.running = True
        self.title.setText("Unveil is testing itself")
        self.text.setText("It checks in the background that everything works on this computer. You can go on working. "
                          "This happens once for each new version.")
        self.close_btn.setToolTip("Unveil tells you when it's finished")
        self._look(COLORS["soft"])
        self.progress(0, 0)
        self.bar.show()
        self.hide_btn.show()
        self.report_btn.hide()
        self.chip.hide()
        self.box.setVisible(first)
        self._place()

    def progress(self, done, total):
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        self.chip.setText(f"Self-test {100 * done // max(1, total)}%")
        self.chip.setToolTip(f"{done} of {total} checks done. Click for more")
        self._place()

    def end(self, ok, line):
        self.running = False
        self.title.setText("Self-test finished" if ok else "The self-test found a problem")
        self.text.setText(line)
        self.close_btn.setToolTip("")
        self.bar.hide()
        self.hide_btn.hide()
        self.report_btn.show()
        self._look(COLORS["ok"] if ok else COLORS["warn"])
        self.chip.setText("Self-test finished" if ok else "Self-test: problem found")
        self.chip.setToolTip(f"{line} Click for more")
        self.chip.setVisible(self.box.isHidden())
        self._place()

    def stop(self):
        """Stopped, or seen: nothing left to say."""
        self.running = False
        self.box.hide()
        self.chip.hide()

    # ------------------------------------------------------------ what the user does
    def hide(self, *_):
        self.box.hide()
        self.chip.show()
        self._place()

    def open(self, *_):
        self.chip.hide()
        self.box.show()
        self._place()

    def close(self, *_):
        self.box.hide()
        self.chip.hide()

    def _report(self, *_):
        self.close()
        self.reportWanted.emit()

    # ------------------------------------------------------------ where it is
    def _look(self, colour):
        self.chip.setStyleSheet(f"QPushButton#testchip {{ color: {colour}; background: {COLORS['field']}; border-radius: 4px; "
                                "padding: 5px 10px; }"
                                f"QPushButton#testchip:hover {{ background: {COLORS['hover']}; }}"
                                f"QPushButton#testchip:focus {{ border: 1px solid {COLORS['gold']}; }}")

    def _place(self):
        tb = self.tabs.tabBar()
        last = tb.tabRect(tb.count() - 1)
        at = tb.mapTo(self.tabs, last.topRight())
        if not self.chip.isHidden():
            self.chip.adjustSize()
            self.chip.move(at.x() + 10, at.y() + (last.height() - self.chip.height()) // 2)
            self.chip.raise_()
        if not self.box.isHidden():
            self.box.setFixedHeight(self.box.layout().heightForWidth(WIDTH))
            x = min(at.x() - last.width(), self.tabs.width() - WIDTH - 12)
            self.box.move(max(12, x), at.y() + last.height() + 12)
            self.box.raise_()

    def eventFilter(self, _obj, e):
        if e.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show, QtCore.QEvent.LayoutRequest):
            self._place()
        return False
