"""The versions of Unveil to choose from: in Settings > Updates, and in Change_version.bat's own window.
It uses nothing of Unveil itself, because the second has to work with any version, also one that doesn't
start. In Settings it gets its looks from the window's style sheet, through the same properties as
unveil/widgets.py. What it does is in versions.py."""
from __future__ import annotations

import threading
import time

from PySide6 import QtCore, QtWidgets

from . import versions as V

Qt = QtCore.Qt
GROUPS = {V.STABLE: ("Stable", "Finished and tried out. The one for everyday use."),
          V.PREVIEW: ("Preview", "The next version, to try out early. Some things may not work yet."),
          V.FEATURE: ("Feature", "One new feature that isn't in the stable version yet. Some things may not work yet."),
          V.RELEASE: ("Released", "A version that was released under this number. It never changes.")}
HOUR = 3600


def _label(text="", wrap=True, **props):
    lab = QtWidgets.QLabel(text)
    lab.setTextFormat(Qt.PlainText)
    lab.setWordWrap(wrap)
    for k, v in props.items():
        lab.setProperty(k, v)
    return lab


def _button(text, slot, tip="", **props):
    b = QtWidgets.QPushButton(text)
    b.clicked.connect(lambda *_: slot())
    b.setToolTip(tip)
    for k, v in props.items():
        b.setProperty(k, v)
    return b


def _day(date):
    """"1 January 2027"."""
    try:
        t = time.strptime(date, "%Y-%m-%d")
        return f"{t.tm_mday} {time.strftime('%B %Y', t)}"
    except ValueError:
        return date


def _ago(then):
    s = time.time() - float(then or 0)
    return "just now" if s < 120 else f"{s / 60:.0f} minutes ago" if s < HOUR else "today" if s < 12 * HOUR else \
        "on " + _day(time.strftime("%Y-%m-%d", time.localtime(then)))


class VersionsPanel(QtWidgets.QWidget):
    """Lives as long as the window it is in, so its threads may use it."""
    status = QtCore.Signal(str)
    found = QtCore.Signal(object)          # the newer Version of the kind in use, or None
    chosen = QtCore.Signal(object)         # for versions.carry_out, once Unveil has closed
    _told = QtCore.Signal(str, object)     # from the threads

    def __init__(self, folder, log=lambda text, level="info": None, parent=None):
        super().__init__(parent)
        self.folder, self.log = folder, log
        self.thread, self.stop, self.what = None, threading.Event(), ""
        self._told.connect(self._on_told)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.now_lbl = _label(strong=True)
        self.look_btn = _button("Check for updates", self.look, "Ask GitHub, where Unveil is made, which versions there are")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.now_lbl, 1)
        row.addWidget(self.look_btn, 0, Qt.AlignTop)
        lay.addLayout(row)
        self.said = _label(hint=True)
        self.said.setAccessibleName("Updates")
        lay.addWidget(self.said)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setObjectName("roomy")
        self.tree.setAccessibleName("Versions of Unveil")
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Kind", "Version", "What it is", "Date", ""])
        self.tree.setMinimumHeight(228)
        h = self.tree.header()
        h.setStretchLastSection(False)
        h.setSectionsMovable(False)
        for i in range(5):
            h.setSectionResizeMode(i, QtWidgets.QHeaderView.Stretch if i == 2 else QtWidgets.QHeaderView.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda *_: self._show_choice())
        lay.addWidget(self.tree)
        self.about = QtWidgets.QPlainTextEdit()
        self.about.setReadOnly(True)
        self.about.setTabChangesFocus(True)
        self.about.setAccessibleName("About the chosen version")
        self.about.setFixedHeight(170)
        lay.addWidget(self.about)

        self.go_btn = _button("Update", self._go, accent=True)
        self.stop_btn = _button("Stop", self._stop)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("Progress")
        self.doing = _label(hint=True, wrap=False)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.go_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.bar, 1)
        row.addWidget(self.doing)
        row.addStretch(1)
        lay.addLayout(row)
        self.auto = QtWidgets.QCheckBox("Look for updates once a day when Unveil starts")
        self.auto.setToolTip("Only looks. Nothing is downloaded or changed until you say so.")
        self.auto.setChecked(self._auto())
        self.auto.toggled.connect(self._auto_changed)
        lay.addWidget(self.auto)
        self.back_btn = _button("", self._back, "The version you had before is still on this computer, so this needs no internet")
        self.copy_btn = _button("Put settings back...", self._settings_back,
                                "Before each change Unveil keeps a copy of your settings, albums and edits")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.back_btn)
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_label("Your settings, edits, albums and logs are shared by all versions and stay when you change. GitHub "
                             "sees your internet address, as every website does. Nothing else about you, this computer or "
                             "your photos is sent.", hint=True))
        self.refresh()

    # ------------------------------------------------------------ what is shown
    def _auto(self):
        return bool(V.setting(self.folder).get("auto", True))

    def refresh(self):
        now, kept = V.installed(), V.setting(self.folder)
        self.now, self.versions, self.mine = now, V.known(self.folder), V.my_news()
        self.now_lbl.setText("You have " + V.called(now["version"], now["kind"], now["name"]) +
                             (f" ({_day(now['date'])})" if now["date"] else ""))
        self.newer = V.update_for(self.versions, now)
        if self.what != "look":
            self.said.setText(self._line(kept))
        chosen = self._chosen()
        keep = (chosen.kind, chosen.ref) if chosen else None
        self.tree.blockSignals(True)
        self.tree.clear()
        want = None
        for kind in V.ORDER:
            those = [v for v in self.versions if v.kind == kind]
            if kind == V.PREVIEW and self.versions and not those:
                it = QtWidgets.QTreeWidgetItem([GROUPS[kind][0], "", "There is none at the moment"])
                it.setFlags(Qt.NoItemFlags)
                self.tree.addTopLevelItem(it)
            for v in those:
                mark = "In use" if self._in_use(v) else "Newer" if v is self.newer else ""
                it = QtWidgets.QTreeWidgetItem([GROUPS[kind][0], v.version, v.name or GROUPS[kind][1], _day(v.date), mark])
                it.setData(0, Qt.UserRole, v)
                it.setToolTip(2, v.name or GROUPS[kind][1])
                self.tree.addTopLevelItem(it)
                if keep == (v.kind, v.ref) or keep is None and (v is self.newer or self.newer is None and self._in_use(v)):
                    want = it
        self.tree.blockSignals(False)
        self.tree.setVisible(bool(self.versions))
        self.about.setVisible(bool(self.versions))
        self.tree.setCurrentItem(want or self.tree.topLevelItem(0))
        was = V.before()
        self.back_btn.setVisible(was is not None)
        if was:
            self.back_btn.setText(f"Go back to {V.called(was['version'], was['kind'])}...")
        self.copy_btn.setVisible(bool(V.copies(self.folder)))
        self._show_choice()

    def _line(self, kept):
        if not kept.get("checked"):
            return "Not checked yet."
        when = f"Checked {_ago(kept['checked'])}. "
        n = self.newer
        if n is None:
            return when + ("You have the newest one." if self.now["kind"] not in ("", V.RELEASE) else
                           "Choose a version below to change to it.")
        if n.kind != self.now["kind"]:
            return when + f"The feature you are trying out is finished or was taken away. Unveil {n.version}, stable, is the one to go on with."
        return when + f"There is a newer one: Unveil {n.version}."

    def _in_use(self, v):
        return v.sha == self.now["sha"] or v.kind == V.RELEASE == self.now["kind"] and v.ref == self.now["ref"]

    def _chosen(self):
        it = self.tree.currentItem()
        return it.data(0, Qt.UserRole) if it else None

    def _show_choice(self):
        v, busy = self._chosen(), self.thread is not None
        self.look_btn.setEnabled(not busy)
        self.tree.setEnabled(self.what != "get")
        for w in (self.stop_btn, self.bar, self.doing):
            w.setVisible(self.what == "get")
        self.go_btn.setVisible(v is not None and self.what != "get")
        for b in (self.back_btn, self.copy_btn):
            b.setEnabled(not busy)
        if v is None:
            return
        self.go_btn.setText("In use" if self._in_use(v) else f"Update to {v.version}" if v.kind == self.now["kind"] and
                            v.ref == self.now["ref"] else f"Change to {v.version}...")
        self.go_btn.setEnabled(not busy and not self._in_use(v))
        self.about.setPlainText(self._about(v))

    def _about(self, v):
        out = [GROUPS[v.kind][1]]
        new, gone = V.not_in(v.news, self.mine), V.not_in(self.mine, v.news)
        if self._in_use(v):
            out[0] = "This is the version you have. " + out[0]
            new, gone = v.news[:1], []
        if gone:
            out += ["", "It doesn't have these, which you have now:", *(f"- {h} ({n})" for n, h, _t in gone[:12])]
            if len(gone) > 12:
                out.append(f"- and {len(gone) - 12} more")
        if not v.updater:
            out += ["", self._way_back()]
        for n, head, text in new[:12]:
            out += ["", f"New in {n}: {head}", text]
        return "\n".join(out).rstrip()

    @staticmethod
    def _way_back():
        how = "double-click Change_version.bat in Unveil's folder" if V.os.name == "nt" else \
            f"run this in a terminal: \"{V.python()}\" \"{V.HERE / 'updater' / 'change_version.py'}\""
        return f"This version has no Updates in its Settings yet. To come back from it, {how}."

    # ------------------------------------------------------------ looking
    def at_start(self):
        """Look by itself, if the user wants that and it is time."""
        if self._auto() and self.thread is None and not self.now["git"] and \
                not 0 <= time.time() - float(V.setting(self.folder).get("checked") or 0) < V.EVERY:
            self.look()
        elif self.newer:
            self.found.emit(self.newer)

    def _auto_changed(self, on):
        V.setting(self.folder, auto=bool(on))

    def look(self):
        if self.thread is not None:
            return
        self.said.setText("Checking...")

        def work():
            try:
                V.look(self.folder)
                self._told.emit("looked", None)
            except Exception as e:
                self._told.emit("failed", e)
        self._begin("look", work)

    def _begin(self, what, work):
        self.what, self.stop = what, threading.Event()
        self.thread = threading.Thread(target=work, daemon=True, name=f"versions-{what}")
        self._show_choice()
        self.thread.start()

    # ------------------------------------------------------------ changing
    def _ask(self, title, text, yes):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text, parent=self.window())
        go = box.addButton(yes, QtWidgets.QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() is go

    def _go(self):
        v = self._chosen()
        if v is None or self.thread is not None:
            return
        why = V.why_not()
        if why:
            QtWidgets.QMessageBox.information(self.window(), "Change the version", why)
            return
        gone = V.not_in(self.mine, v.news)
        text = f"Change from {V.called(self.now['version'], self.now['kind'])} to {v.called()}?\n\nUnveil downloads it, closes and " \
               "starts again. Your settings, edits and logs stay, and a copy of your settings and edits is kept first."
        if gone:
            text += f"\n\nIt doesn't have {len(gone)} thing{'s' if len(gone) != 1 else ''} you have now, such as \"{gone[0][1]}\". " \
                    "If you save an edit there that uses something it doesn't know, that part of the edit can be lost."
        if not v.updater:
            text += "\n\n" + self._way_back()
        if not self._ask("Change the version", text, "Update" if v is self.newer and not gone else "Change"):
            return
        self._say("Starting", None)

        def work():
            try:
                V.get(v, lambda text, at=None: self._told.emit("say", (text, at)), self.stop)
                self._told.emit("got", v)
            except V.Stopped:
                self._told.emit("stopped", None)
            except Exception as e:
                self._told.emit("failed", e)
        self.log(f"Updates: getting {v.called()} ({v.ref}, {v.sha[:10]})")
        self._begin("get", work)

    def _stop(self):
        self.stop.set()
        self.stop_btn.setEnabled(False)
        self.doing.setText("Stopping...")

    def _say(self, text, at):
        self.bar.setRange(0, 0 if at is None else 1000)
        self.bar.setValue(int(1000 * (at or 0)))
        self.doing.setText(text + "...")

    def _on_told(self, kind, v):
        if kind == "say":
            if not self.stop.is_set():
                self._say(*v)
            return
        self.thread, was, self.what = None, self.what, ""
        self.stop_btn.setEnabled(True)
        self.refresh()
        if kind == "looked":
            self.log(f"Updates: {len(self.versions)} versions on GitHub, " +
                     (f"newer: {self.newer.version}" if self.newer else "none newer"))
            self.found.emit(self.newer)
        elif kind == "got":
            self.status.emit(f"{v.called()} is ready.")
            self.chosen.emit(("change",))
        elif kind == "stopped":
            self.said.setText("Stopped. Nothing was changed.")
        elif kind == "failed":
            self.log(f"Updates: {was} failed: {v}", "warning")
            self.said.setText(str(v) + (" Nothing was changed." if was == "get" else ""))

    def _back(self):
        was = V.before()
        if was and self._ask("Go back", f"Go back to {V.called(was['version'], was['kind'], was['name'])}?\n\nUnveil closes and "
                             "starts again. Your settings, edits and logs stay as they are now.", "Go back"):
            self.chosen.emit(("undo",))

    def _settings_back(self):
        names = {c.stem.replace(" Unveil ", ", from Unveil ").replace(".", ":", 2): c for c in V.copies(self.folder)}
        name, ok = QtWidgets.QInputDialog.getItem(self.window(), "Put settings back", "Settings, albums and edits as they were on:",
                                                  list(names), 0, False)
        if ok and self._ask("Put settings back", f"Put back the settings, albums and edits of {name}?\n\nEdits you made since then to the same "
                            "photos are replaced. A copy of how everything is now is kept first, so you can return to it. Your "
                            "photos aren't touched. Unveil closes and starts again.", "Put back"):
            self.chosen.emit(("settings", str(names[name])))

    def busy(self):
        return self.what == "get"
