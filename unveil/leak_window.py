"""The Clean tab's Light leaks page: how much light gets into the camera with the lens cap on, and where."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import hotspot_log as HL
from . import leakmaps as LM
from . import leaks as LS
from .hotspot_window import LensTools, _Page
from .widgets import button, hint, np_to_qimage

Qt = QtCore.Qt
HOW = ("Put the lens cap on and take RAW photos close to a bright light, with long-exposure noise reduction off: 30 seconds "
       "at ISO 1600 or more. Take them at two or more zoom positions or with different lenses, and move nothing else, to "
       "show where the light gets in. Sunlight and old-style bulbs give the most infrared; most LED lamps give none.")


class LeakTools(LensTools):
    PAGE = TITLE = "Light leaks"
    HEAD, TEXT = "Does infrared light leak into this camera?", HOW
    PICK, PICK_TIP = "RAW photos taken with the lens cap on", "RAW photos taken with the lens cap on"
    HEADS = (("Photo", "", 150), ("Zoom and aperture", "", 145), ("Exposure", "", 115),
             ("Leak", "None: below 0.1% of full brightness. Faint: up to 1%. Clear: 1 to 5%. Strong: over 5%", 65),
             ("Brightest", "The brightest part of the leak, as a part of full brightness", 90))
    LIST = "Light leak in each photo"

    def _setup(self, lay, tag="", start=""):
        self.cameras = []
        super()._setup(lay, tag, start)
        for w in (self.filter_lbl, self.filter_box, self.better_btn):       # (a cap has no filter)
            w.hide()
        self.make_btn.setText("Make leak maps")
        self.make_btn.setToolTip("Keep where this leak falls. When photos are cleaned, it is taken out of the long exposures that "
                                 "show it. One map for the camera if the leak is in the body, or else one for each lens and zoom "
                                 "position. A map that is there already gets better with new photos")
        self.maps_lbl = hint("")
        lay.addWidget(self.maps_lbl)

    def _can_make(self):
        return LM.can_make(self.cameras)

    def _actions(self):
        self.drop_btn = button("Delete leak maps...", self.delete_maps, "Cleaning then leaves these leaks in the photos")
        self._map_words()
        return self.make_btn, self.drop_btn, self.report_btn

    def _map_words(self):
        there = LM.maps()
        self.drop_btn.setEnabled(bool(there) and not self.busy)
        by = {}
        for i in there:
            by.setdefault(i["camera"], []).append(i)
        self.maps_lbl.setText("Leak maps: " + "; ".join(f"{c}, {LM.words(ii)}" for c, ii in sorted(by.items())) + "."
                              if by else "No leak maps yet.")

    def _ready(self):
        super()._ready()
        if hasattr(self, "drop_btn"):
            self._map_words()

    def make_flats(self, *_):
        cameras = self.cameras
        self.note.setText("Making the leak maps...")
        self._run(lambda send: send("maps", LM.make(cameras)))

    def _on_message(self, kind, payload):
        super()._on_message(kind, payload)
        if kind == "maps":
            n = len(payload)
            self.note.setText(f"{n} leak map{'s' if n != 1 else ''} made. Cleaning uses {'them' if n != 1 else 'it'} from now on "
                              "for long exposures that show the leak."
                              + (" A leak past the lens cap isn't there without the cap, so most of your photos stay as they are."
                                 if any(i["where"] != "body" for i in payload) else ""))

    def delete_maps(self, *_):
        there = LM.maps()
        n = len(there)
        if QtWidgets.QMessageBox.question(self, "Delete leak maps", f"Delete {'all ' if n != 1 else 'the '}{n if n != 1 else ''}"
                                          f"{' ' if n != 1 else ''}leak map{'s' if n != 1 else ''}? Your photos stay as they are.") \
                != QtWidgets.QMessageBox.Yes:
            return
        LM.delete(there)
        self._map_words()

    def _key(self, path, tag):
        return super()._key(path, "")[:2]

    def _look(self, path, _tag):
        return LS.look(path)

    def _put_together(self, send, shots, _tag):
        self.cameras = LS.cameras(shots)
        HL.leaks(shots, self.cameras)
        send("measured", (shots, []))

    def _regroup(self, *_):
        pass

    def _fill(self):
        self.list.clear()
        worst = None
        for c in self.cameras:
            head = QtWidgets.QTreeWidgetItem([c["camera"]])
            head.setData(0, Qt.UserRole, (c, None))
            self.list.addTopLevelItem(head)
            head.setFirstColumnSpanned(True)
            head.setExpanded(True)
            for s in c["shots"]:
                got = s["found"]["level"]
                it = QtWidgets.QTreeWidgetItem([Path(s["path"]).name, *LS.camera_words(s["meta"]),
                                                LS.WORDS[LS.LK.level(got)], LS.percent(got)])
                it.setToolTip(0, s["path"])
                it.setToolTip(1, s["meta"].get("lens") or "")
                it.setData(0, Qt.UserRole, (c, s))
                head.addChild(it)
                if worst is None or got > worst[0]:
                    worst = got, it
        if worst:
            self.list.setCurrentItem(worst[1])
        else:
            self._show_row(None)
            self.note.setText("None of these photos could be measured. The list says why.")

    def _show_row(self, it, _before=None):
        c, s = (it.data(0, Qt.UserRole) if it is not None else None) or (None, None)
        self.verdict.setText(LS.verdict(c) if c else "")
        self.note.setText(LS.remarks(c) if c else "")
        if not s:
            self.picture.clear()
            self.caption.setText("")
            return
        pic, k = s["picture"], LS.LK.level(s["found"]["level"])
        # a leak is shown as bright as it can be; noise alone stays dark
        light = np.clip(pic / max(float(np.percentile(pic, 99.7)), 0.002), 0, 1) ** 0.6
        self.picture.set_image(QtGui.QPixmap.fromImage(np_to_qimage(np.ascontiguousarray((light * 255).astype(np.uint8)))).scaled(
            480, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.caption.setText(f"{Path(s['path']).name}, made much brighter and as the sensor saw it. "
                             + ("The bright part is the leak." if k else "Even black or fine noise means no leak."))


class LeakPanel(LeakTools, _Page):
    """A page of the Clean tab."""
