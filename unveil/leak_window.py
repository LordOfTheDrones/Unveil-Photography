"""The Clean tab's Light leaks page: how much light gets into the camera with the lens cap on, and where."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import hotspot_log as HL
from . import leaks as LS
from .hotspot_window import LensTools, _Page
from .widgets import np_to_qimage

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
        for w in (self.filter_lbl, self.filter_box, self.make_btn, self.better_btn):   # (a cap has no filter)
            w.hide()

    def _can_make(self):
        return False

    def _actions(self):
        return (self.report_btn,)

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
