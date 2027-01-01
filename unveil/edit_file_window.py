"""Edit files in the program: saving the edits of photos for the phone, and giving photos the edits of a
file (edit_file.py does the work itself). Used by the Library and Develop; the work runs in the background."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ir_files import plain_reason

from . import batch as BT, core, develop_store as DS, edit_copy as EC, edit_file as EF, edit_history as EH
from . import library as LB, video as V
from .core import H

KINDS = f"Edit files (*{EF.ENDING})"


class Given(dict):
    """What an edit file changed ({photo: (before, after)}), for the Library's Undo."""


def _photos(n):
    return f"{n} photo{'' if n == 1 else 's'}"


def _names(names, most=6):
    return "\n".join("    " + n for n in names[:most]) + (f"\n    and {len(names) - most} more" if len(names) > most else "")


class EditFiles(QtCore.QObject):
    told = QtCore.Signal(str, object)

    def __init__(self, lib):
        super().__init__(lib)
        self.lib, self.busy = lib, ""
        self.told.connect(lambda kind, payload: getattr(self, kind)(*payload))

    @property
    def dev(self):
        return self.lib.main.develop

    def _say(self, title, text="", kind="ok"):
        """In the status bar, and over the photo when that is what is seen."""
        self.lib.status.emit(f"{title} {text}".strip())
        if self.dev.isVisible():
            self.dev.toast.say(title, text, kind)

    def _start(self, what, work):
        """Run work() in the background; `what` it is doing is shown, and waited for when Unveil is closed."""
        self.busy = what
        self.lib.status.emit(what + "...")

        def run():
            try:
                work()
            except Exception as e:                         # noqa: BLE001
                core.alog(f"Edit file: {what}: {e}", "error")
                self.told.emit("_failed", (what, plain_reason(e)))
        threading.Thread(target=run, daemon=False, name="edit-file").start()

    def _free(self):
        if self.busy:
            self.lib.status.emit(f"Please wait: {self.busy[0].lower()}{self.busy[1:]}.")
        return not self.busy

    def _failed(self, what, why):
        self.busy = ""
        self._say(f"{what} didn't work.", f"{why[:1].upper()}{why[1:]}.", "warn")

    def _progress(self, i, n):
        self.lib.status.emit(f"{self.busy}: {i} of {n}")

    def _folder(self):
        d = core.load_state().get("edit_file_folder")
        return Path(d) if d and Path(d).is_dir() else Path.home()

    # ---------------------------------------------------------------- saving
    def save_open(self):
        """The edit of the photo open in Develop."""
        d = self.dev
        if d.src is None or d.loading:
            self.lib.status.emit("Open a photo first." if not d.loading else "The photo is still opening.")
        elif d.is_video():
            self.lib.status.emit("Edit files are for photos: the phone app can't open videos.")
        else:
            d.flush_settings()
            path = d._settings_path
            self._save([(path, LB.tags().get(path), d._snapshot())])

    def save_selected(self):
        sel = self.lib._selected()
        if not sel:
            self.lib.status.emit("Select the photos whose edits you want in the file first.")
            return
        self.dev.flush_settings()
        todo, without = [], 0
        for e in sel:
            path, own = BT.source_for(e)
            if own is None or V.is_video(path):
                without += 1
            else:
                todo.append((path, e.get("tag") or LB.tags().get(path), own))
        if not todo:
            self.lib.status.emit("None of these photos has an edit yet: open one in Develop first.")
            return
        self._save(todo, without)

    def _save(self, todo, without=0):
        if not self._free():
            return
        name = Path(todo[0][0]).stem if len(todo) == 1 else f"Edits of {len(todo)} photos"
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self.lib.window(), "Save edit file", str(self._folder() / (name + EF.ENDING)), KINDS)
        if not f:
            return
        f = Path(f) if f.lower().endswith(EF.ENDING) else Path(f + EF.ENDING)
        core.save_state({"edit_file_folder": str(f.parent)})

        def work():
            EF.write(f, EF.from_pc(todo, lambda i, n: self.told.emit("_progress", (i, n))), "pc")
            self.told.emit("_saved", (f, todo, without))
        self._start("Saving the edit file", work)

    def _saved(self, f, todo, without):
        self.busy = ""
        core.alog(f"Edit file: saved {len(todo)} edits in {f}")
        text = "Copy it to the phone and open it in Unveil there."
        if without:
            text = f"{_photos(without)} had no edit and {'was' if without == 1 else 'were'} left out. " + text
        copies = [Path(p).name for p, _t, _s in todo if Path(p).stem.lower().endswith("_clean")]
        if copies:
            text += f" {copies[0]} is a cleaned copy" + (f", and so are {len(copies) - 1} others" if len(copies) > 1 else "") + \
                ": the edit belongs to that file, not to the RAW."
        self._say(f"Saved {f.name}.", text)

    # ---------------------------------------------------------------- opening
    def open(self, path=None):
        """Give photos the edits of a file, which is asked for when there is no path."""
        if not self._free():
            return
        if self.lib.pasting:
            self.lib.status.emit("The last paste is still running.")
            return
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self.lib.window(), "Open edit file", str(self._folder()),
                                                            KINDS + ";;All files (*)")
            if not path:
                return
        core.save_state({"edit_file_folder": str(Path(path).parent)})
        self.dev.flush_settings()
        here = self.dev._settings_path if self.dev.src is not None and not self.dev.loading and not self.dev.is_video() else None
        files = ([here] if here else []) + [f for e in self.lib.entries for f in (e["path"], e.get("twin"), *(e.get("outputs") or [])) if f]
        others = self._edited_before

        def work():
            box = EF.read(path)
            found = EF.find_photos(box.edits, files, others)
            replaced = []
            for e, f, _sure in found:
                own = DS.get(f) if f else None
                if own is not None and not EH.same_edit(EC._core(own), EF.for_pc(box, e, f)):
                    replaced.append(str(f))
            self.told.emit("_found", (Path(path).name, box, found, replaced, here))
        self._start("Opening the edit file", work)

    @staticmethod
    def _edited_before():
        """Photos in other folders that have or had an edit."""
        return [str(d["path"]) for d in map(DS.read_json, DS.folder().glob("*.json")) if isinstance(d.get("path"), str)]

    def _ask(self, title, text, yes, no=""):
        """True for yes, False for no, None for Cancel."""
        m = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text, parent=self.lib.window())
        y = m.addButton(yes, QtWidgets.QMessageBox.AcceptRole)
        n = m.addButton(no, QtWidgets.QMessageBox.DestructiveRole) if no else None
        m.addButton(QtWidgets.QMessageBox.Cancel)
        m.exec()
        return True if m.clickedButton() is y else False if n is not None and m.clickedButton() is n else None

    def _found(self, name, box, found, replaced, here):
        self.busy = ""
        here = here if here and self.dev.isVisible() and here == self.dev._settings_path else None
        todo = [(e, f) for e, f, sure in found if sure]
        maybe = [(e, f) for e, f, sure in found if f and not sure]
        missing = [e for e, f, _s in found if not f]
        if here and len(found) == 1 and not todo:                # the photo on the screen is probably meant
            e = found[0][0]
            if not self._ask("Open edit file", f"This edit was made for {e['photo']['name']}, and the open photo isn't the same file. "
                             f"Give it to {Path(here).name} anyway?\n\nMasks, spots and the crop only fit if it is the same picture.",
                             "Give it to this photo"):
                return
            todo, maybe, missing = [(e, here)], [], []
        elif maybe:
            go = self._ask("Open edit file", f"{_photos(len(maybe))} here {'has' if len(maybe) == 1 else 'have'} the same name as in the "
                           f"file, but {'is' if len(maybe) == 1 else 'are'} not the same file:\n\n{_names([Path(f).name for _e, f in maybe])}\n\n"
                           "The photo may have been changed by another program, or be another photo with that name. Give the edit "
                           "anyway?", "Give the edit", "Leave out")
            if go is None:
                return
            if go:
                todo += maybe
            else:
                missing += [e for e, _f in maybe]
        had = [f for _e, f in todo if str(f) in replaced and f != here]
        if had:
            go = self._ask("Open edit file", f"{_photos(len(had))} already {'has' if len(had) == 1 else 'have'} another edit here:\n\n"
                           f"{_names([Path(f).name for f in had])}\n\nReplace {'it' if len(had) == 1 else 'them'}? "
                           "You can take it back with Undo in the Library, or in the photo's History in Develop.",
                           "Replace", "Keep the edits here" if len(had) == 1 else "Keep those")
            if go is None:
                return
            if not go:
                todo = [(e, f) for e, f in todo if f not in had]
        if not todo:
            self._report(name, box, {"done": {}, "same": 0, "failed": []}, [], missing)
            return

        def work():
            res = EF.give(box, todo, lambda i, n: self.told.emit("_progress", (i, n)))
            self.told.emit("_given", (name, box, res, todo, missing))
        self._start("Giving the photos their edits", work)

    def _given(self, name, box, res, todo, missing):
        self.busy = ""
        if res["done"]:
            self.lib.pasted(Given(res["done"]))
            photo = [str(f) for _e, f in todo]
            now = [e for e in self.lib.entries if str(e["path"]) in photo and not e.get("tag")]
            for e in now:                                        # a filter tag can come with an edit
                e["tag"] = LB.tags().get(e["path"])
            self.lib._update_items(now)
            here = self.dev._settings_path
            if here and (not self.dev.loading or self.dev._keep_view) and str(here) in res["done"]:
                self.dev._show_tag(LB.tags().get(here))
                self.dev.remember_lbl.setText(f"{Path(here).name} has the edit from {name}.")
        self._report(name, box, res, [(e, f) for e, f in todo if str(f) in res["done"]], missing)

    def _report(self, name, box, res, given, missing):
        """What happened. In a window of its own when there is something to know about it."""
        done = len(res["done"])
        head = f"{_photos(done)} got {'its edit' if done == 1 else 'their edits'} from {name}." if done else \
            "These photos have the same edits already." if res["same"] else f"No photo got an edit from {name}."
        if done and res["same"]:
            head += f" {res['same']} already had {'it' if res['same'] == 1 else 'them'}."
        cant = {}
        for e, f in given:
            for what in EF.differs(e["edit"], False, box.version, H.is_raw(Path(f)))[0]:
                cant.setdefault(what, []).append(Path(f).name)
        more = []
        if cant:
            more.append("Looks different here, because this can't be done on this computer:\n" +
                        "\n".join(f"    {w}" + (f" ({_photos(len(n))})" if len(given) > 1 else "") for w, n in cant.items()) +
                        "\nIt is kept, and goes back with the edit when you save it in a file again.")
        if missing:
            more.append(f"Not found on this computer:\n{_names([e['photo']['name'] for e in missing])}\n"
                        "Open the folder with these photos in the Library and open the edit file again.")
        if res["failed"]:
            more.append("Couldn't be changed (see the log):\n" + _names([Path(f).name for f, _e in res["failed"]]))
            for f, e in res["failed"]:
                core.alog(f"Edit file: {f}: {e}", "error")
        if box.bad:
            more.append(f"{box.bad} of the edits in the file {'is' if box.bad == 1 else 'are'} damaged and left out.")
        core.alog(f"Edit file: {name} ({box.made_on}, {box.version}): {done} given, {res['same']} the same, {len(missing)} not found")
        self.lib.batch_lbl.setText(head)
        self._say(head)
        if more:
            QtWidgets.QMessageBox.information(self.lib.window(), "Edit file", "\n\n".join([head] + more))
