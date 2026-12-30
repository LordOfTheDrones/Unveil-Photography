"""The line in the Clean tab that offers to train the maps with photos that were just cleaned."""
from __future__ import annotations

import threading

from PySide6 import QtWidgets

from . import core
from . import training as TR
from .widgets import Bridge, accent, button, wrap


class TrainBar(QtWidgets.QWidget):
    def __init__(self, tab):
        super().__init__(tab)
        self.tab, self.busy, self._stop = tab, False, threading.Event()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.text = QtWidgets.QLabel("")
        self.text.setWordWrap(True)
        lay.addWidget(self.text)
        self.go_btn = accent(button("Train the maps", self.go,
                                    "Make better flat fields for the lens (the old ones stay), read the new photos for the hot-pixel "
                                    "map, and check the lens-cap photos on the Light leaks page"))
        self.later_btn = button("Not now", self.hide, "Keep these photos in mind until the next time you clean")
        self.no_btn = button("Don't use these", self.forget, "Never suggest these photos again")
        self.row = wrap(self.go_btn, self.later_btn, self.no_btn, None)
        lay.addWidget(self.row)
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.hide()

    def offer(self, words):
        """After a clean: what there is enough of, or "" for nothing."""
        if self.busy:
            return
        self.text.setText(f"These photos can train the maps. {words[:1].upper()}{words[1:]}.")
        self.row.show()
        self.setVisible(bool(words))

    def forget(self, *_):
        TR.forget()
        self.hide()

    def stop(self):
        self._stop.set()

    def go(self, *_):
        if self.busy:
            return
        self.busy, self._stop = True, threading.Event()
        self.row.hide()
        self.text.setText("Training the maps...")
        ready, stop = TR.ready(), self._stop

        def send(kind, what):
            try:
                self.bridge.message.emit(kind, what)
            except RuntimeError:                                 # closed meanwhile
                pass

        def work():
            made, failed = [], []
            try:
                made, failed = TR.train_lenses(ready["lens"], lambda i, n: send("progress", (i, n)), stop)
            except Exception as e:
                core.alog(f"Training failed: {e}", "error", exc=True)
                failed = [str(e)]
            send("done", (ready, made, failed))
        threading.Thread(target=work, daemon=True, name="train-maps").start()

    def _on_message(self, kind, payload):
        if kind == "progress":
            self.text.setText(f"Training the maps: learning the lens from photo {payload[0]} of {payload[1]}...")
            return
        ready, made, failed = payload
        self.busy = False
        out, main = [], self.tab.main
        if made:
            out.append(f"{len(made)} flat field{'s' if len(made) != 1 else ''} made for the lens; cleaning and Flat field > "
                       f"Automatic use {'them' if len(made) != 1 else 'it'} from now on.")
            main.develop.flats_changed()
        if failed:
            out.append(f"Not made: {'; '.join(dict.fromkeys(failed))}.")
        if ready["cap"] and not self.tab.leak.busy:
            self.tab.send_to(self.tab.leak, ready["cap"])
            TR.done("cap", ready["cap"])
            self.tab.leak.go()
            out.append("The lens-cap photos are being checked on the Light leaks page: click Make leak maps there.")
        if ready["hot"]:
            maps = main.settings_tab.maplearn
            if maps.running:
                out.append("Hot-pixel map training is busy already, so its photos wait for the next time.")
            else:
                maps.add_photos(ready["hot"])
                maps.set_open(True)
                maps.learn_photos()
                TR.done("hot", ready["hot"])
                out.append("Settings > Hot-pixel map training reads the new photos, then says if there is an update for the map.")
        for line in out:
            self.tab._append(line)
        self.text.setText(" ".join(out) or "Nothing was trained: the photos aren't there any more.")
