"""Library tab: browse folders of photos, see each photo's status (cleaned,
flagged, developed, sent to GIMP), tag the filter it was shot with, rate and
colour-label photos and give them keywords (in XMP sidecars Darktable reads too),
search, sort and rename them, show only some lenses, filters or dates, collect them in albums, also ones that fill
themselves, stack bursts, see them on a map, import from a memory card, and hand photos on to Clean, Develop or GIMP.

Original photos are only read, or renamed when asked to. Ratings/labels/keywords/places are written to sidecar files
next to them ("DSC_0001.NEF.xmp"); filter tags live in Unveil's data folder.
"""
from __future__ import annotations

import html
import os
import queue
import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import albums as AL
from . import batch as BT
from .album_list import AlbumList, drag_photos
from .batch_dialog import BatchDialog
from . import compare as CP
from . import core
from . import develop_store as DS
from . import export_opts as EO
from . import ir_thumbs as IT
from . import keywords as KW
from . import my_lenses as ML
from . import library as LB
from . import library_view as LV
from . import rename as RN
from . import people as PP
from . import places as PL
from . import review_util as RU
from . import shortcuts as SC
from . import slideshow as SS
from . import smart_albums as SA
from . import stacks as ST
from .core import F, H
from ir_files import plain_reason
from .culling import LookPage
from .date_list import DateList
from .edit_file_window import EditFiles, Given
from .filmstrip import norm
from .keyword_panel import KeywordPanel
from .lens_filter_bar import LensFilterBar
from .library_bottom import BottomBar
from .library_grid import LibraryGrid, USUAL, WORDS, scale_for
from .hotspot_window import HotspotDialog, LearnDialog
from .lens_window import LensDialog, MyLensesDialog
from .rename_dialog import RenameDialog, Working
from .smart_dialog import SmartDialog
from .map_view import MapPage
from .people_window import PeopleDialog, PeopleWork
from .widgets import (Bridge, COLORS, ElideLabel, ScaledImage, Section, ThumbCache, ThumbLoader, accent, bar, bind_key,
                      button, even, flat, hbox, hint, np_to_qimage, photo_hub, scroll_panel,
                      set_icon, set_style, set_tip, splitter, tool_button)
from .skins import readable

Qt = QtCore.Qt
TW, TH = RU.TW, RU.TH
SHOW = ("All photos", "Not tagged", "Not cleaned yet", "Cleaned", "Flagged as blurry", "Developed or edited",
        "Rated 1+ stars", "Rated 3+ stars", "Rejected", "Colour label set", "Similar photos (last search)")
# how the photos are shown (the View menu): headings, dates in one group, the second order, names, marks, next one after a rating
LOOK = {"heads": True, "step": "day", "then": "", "names": True, "marks": True, "next": False, "stacks": True}


class LibraryTab(QtWidgets.QWidget):
    status = QtCore.Signal(str)
    notice = QtCore.Signal(str, str, float, bool)   # long work finished: title, text, seconds, warning
    openInDevelop = QtCore.Signal(str)
    prefetchPhoto = QtCore.Signal(str)              # a RAW photo is selected: Develop can decode it ahead
    sendToGimp = QtCore.Signal(list)
    viewChanged = QtCore.Signal()                   # other photos are shown, or in another order, or one changed

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.bridge = Bridge()
        self.bridge.message.connect(self._on_message)
        self.thumbs = ThumbCache()
        self.items = {}
        self.view = []
        self._seen = None               # the folder or album and the order that were last shown
        self.folder = None              # the open folder, or
        self.album = None               # the open album's id: only one of the two is set
        self._before = None             # the filters from before a smart album was opened: they come back after it
        self._lost = []                 # folders a smart album couldn't find
        self.open_stacks = set()        # the stacks that are open
        self.hidden = 0                 # photos out of sight in closed stacks
        self._stack_undo = []           # the stacks before the last changes
        self.bursting = False           # looking for bursts
        self.import_stop = threading.Event()
        self.sim = {}                   # path -> (group number, sharpest?) from the last similar-photo search
        self.sim_groups = []
        self._big_for = self._big_entry = None     # the photo in the panel on the right
        self._sigs = {}                 # path|size|mtime -> signature, for this session
        self.sim_busy = False
        self._select_next = set()       # photos to select once the folder is read
        self._exif = {}                 # path -> EXIF fields read for the details panel
        self.importing = 0              # photos being copied from a card
        self.batch_left = 0             # photos still to develop in a batch
        self.batch_stop = threading.Event()
        self.pasting = 0                # photos an edit is being pasted onto
        self.keywording = 0             # photos whose keywords are being saved
        self._kw_jobs = queue.Queue()   # changes to keywords, saved one after the other
        self._kw_thread = None
        self._kw_now = {}               # keywords saved while the folder is being read
        self._missing = 0               # photos of the open album that can't be found
        self.renaming = 0               # photos being renamed
        self._renames = []              # how to take the last renames back, for Undo rename
        self.placing = 0                # photos whose place is being saved
        self._reading_places = 0        # which reading of the folder the places are being read for
        self._place_undo = []           # the places photos had before the last changes, for Undo on the map
        self.people = PeopleWork(self)  # looking for faces
        self.people.done.connect(self._people_done)
        self._pastes = []               # what the last pastes and edit files changed, for Undo paste
        self.edit_files = EditFiles(self)
        self.large = ThumbCache()       # the thumbnails when they are larger than usual, as pixmaps
        kept = core.load_state().get("library_look")
        self.look = {k: kept[k] if isinstance(kept, dict) and type(kept.get(k)) is type(v) else v for k, v in LOOK.items()}
        if self.look["step"] not in LV.STEPS or self.look["then"] not in dict(LV.sorts(True)):
            self.look.update(step="day", then="")
        self._build()
        self.large_loader = ThumbLoader(self.large, 2, name="library-large")
        self.large_loader.ready.connect(self._large_ready)
        self.large_loader.again.connect(self._thumbs_again)
        self.loader = ThumbLoader(self.thumbs, 2, name="library-thumbs")
        self.loader.ready.connect(self._thumb_ready)
        self.loader.again.connect(self._thumbs_again)
        photo_hub().looksChanged.connect(self._mark_edited)
        photo_hub().skinChanged.connect(self._skin_changed)
        self._skin_changed()
        QtCore.QTimer.singleShot(0, self._restore)

    # ================================================================ layout
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.roots_lbl = ElideLabel()                 # (the whole text is its tooltip)
        self.show_box = QtWidgets.QComboBox()
        self.show_box.addItems(list(SHOW))
        self.show_box.setMaxVisibleItems(20)
        self.pair_chk = QtWidgets.QCheckBox("RAW+JPEG as one")
        self.pair_chk.setChecked(bool(core.load_state().get("library_pairs", True)))
        self.pair_chk.setToolTip("A RAW and the JPEG or HIF the camera saved with it show as one photo; tags, "
                                 "ratings and labels go to both")
        self.ir_chk = QtWidgets.QCheckBox("Infrared thumbnails")
        self.ir_chk.setChecked(IT.enabled())
        self.ir_chk.setToolTip("Show photos the way you edited them, or in a quick look for their filter tag, "
                               "here, in Review and in Develop's filmstrip. Off: the camera's own picture.")
        self.ir_chk.toggled.connect(lambda on: (core.save_state({"infrared_thumbs": on}),
                                                photo_hub().looksChanged.emit(None)))
        self.sub_chk = QtWidgets.QCheckBox("Include subfolders")
        self.show_box.activated.connect(lambda _=0: self.refresh())
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search names, keywords, lenses")
        self.search.setAccessibleName("Search photos")
        set_tip(self.search, "Finds photos in the open folder or album by file name, keyword, person, filter, lens or subfolder ({library.search}). Several "
                               "words must all be there; \"quotes\" keep words together. Esc clears it.")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(230)
        self._search_timer = QtCore.QTimer(self)    # not at every letter
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        self.search.returnPressed.connect(self._search_enter)
        self.search.installEventFilter(self)
        self.pair_chk.toggled.connect(lambda on: (core.save_state({"library_pairs": on}), self._show_albums(),
                                                  self.load_folder()))
        self.sub_chk.toggled.connect(lambda _: self.load_folder())
        st = core.load_state()
        self.sort_box = QtWidgets.QComboBox()
        self.sort_box.setAccessibleName("Sort")
        self.sort_box.setMinimumWidth(0)
        self.sort_box.setFixedWidth(136)
        self.sort_box.setToolTip("The order of the photos here, on the map, in Compare and the slideshow, and for numbers given by "
                                 "Rename. Photos without a filter tag or a lens come last.")
        self._sort, self._backwards = st.get("library_sort") or LV.OWN, bool(st.get("library_sort_backwards"))
        self.sort_box.activated.connect(lambda _=0: self.sort_by(self.sort_box.currentData()))
        self.sort_btn = tool_button("sort_down", "Turn the order round", lambda: self.sort_by(self._sort, not self._backwards))
        self._fill_sorts()
        self.lens_bar = LensFilterBar()
        self.lens_bar.changed.connect(self.refresh)
        self.lens_bar.save.connect(self.new_smart)
        self.lens_bar.saveChanges.connect(self.save_smart)
        self.lens_btn = button("Lens and filter", self.show_lens_bar, "Buttons for every lens and filter tag of these photos: show only "
                               "those, or hide them. For cameras, stars, labels and exposure too ({library.lens_filter})")
        self.lens_btn.setCheckable(True)
        self.map_btn = button("Map", self.show_map, "The photos where they were taken, in place of the thumbnails ({library.map})")
        self.map_btn.setCheckable(True)
        self.people_btn = button("People...", self.show_people, "Find the faces in these photos, and give people a name you can "
                                 "search for ({library.people})")
        lay.addWidget(bar(
            [self.roots_lbl,
             button("Add folder...", self._browse_root,
                    "Add another folder of photos to the library (e.g. a second camera's folder)"),
             button("Remove...", self._remove_root_dialog,
                    "Take a folder out of the library (the folder and its photos aren't touched)"),
             button("Refresh", self._refresh_now, "Read the folders and photos again from disk ({library.refresh})"),
             accent(button("Import from card...", self.import_dialog,
                           "Copy new photos from a memory card into your photo folder"))],
            [hint("Show", wrap=False), self.show_box, 6, self.search, 6, self.lens_btn, 6, self.map_btn, self.people_btn, 6,
             self.pair_chk, 6, self.sub_chk, 6, self.ir_chk]))
        lay.addWidget(self.lens_bar)
        self.show_lens_bar(bool(st.get("library_lens_bar")))

        split = QtWidgets.QSplitter(Qt.Horizontal)
        from .foldertree import FolderTree
        self.tree = FolderTree()
        self.tree.setObjectName("folders")
        self.tree.folderClicked.connect(self.open_folder)
        self.tree.removeRoot.connect(self.remove_root)
        self.albums = AlbumList()
        self.albums.opened.connect(self.open_album)
        self.albums.dropped.connect(self.add_to_album)
        self.albums.create.connect(self.new_album)
        self.albums.rename.connect(self.rename_album)
        self.albums.delete.connect(self.delete_album)
        self.albums.removeMissing.connect(self.remove_missing)
        self.albums.createSmart.connect(self.new_smart)
        self.albums.change.connect(self.change_smart)
        self.albums.saveChanges.connect(self.save_smart)
        self.albums.useFilters.connect(self.use_filters)
        self.dates = DateList()
        self.dates.picked.connect(self.show_date)
        self.left = splitter(Qt.Vertical, "library_left_side", [400, 200, 220], self.tree, self.albums, self.dates)
        for w in (self.tree, self.albums, self.dates):
            w.setMinimumHeight(110 if w is self.albums else 70)
        split.addWidget(self.left)

        self.grid = LibraryGrid(lambda i: self.view[i] if i < len(self.view) else None, self._picture)
        self.grid.colour = self._colour
        side = st.get("library_size")
        self.grid.side = max(110, min(480, side)) if isinstance(side, int) else USUAL
        self.grid.show_words(self.look["names"], self.look["marks"])
        self.grid.starClicked.connect(self._star_clicked)
        self.grid.headClicked.connect(self._select_rows)
        self.grid.stackClicked.connect(lambda row: self.toggle_stack(self.view[row]))
        self.grid.opened.connect(lambda i: self.openInDevelop.emit(str(self.view[i]["path"])))
        self.grid.larger.connect(self.step_size)
        self._size_timer = QtCore.QTimer(self)      # not at every step of the slider
        self._size_timer.setSingleShot(True)
        self._size_timer.setInterval(300)
        self._size_timer.timeout.connect(lambda: core.save_state({"library_size": self.grid.side}))
        self.grid.laidOut.connect(lambda: self.want_timer.start())
        self.grid.itemSelectionChanged.connect(self._show_selected)
        self._pf_timer = QtCore.QTimer(self)        # not while arrowing through the photos
        self._pf_timer.setSingleShot(True)
        self._pf_timer.setInterval(350)
        self._pf_timer.timeout.connect(self._prefetch_selected)
        self.grid.itemSelectionChanged.connect(self._pf_timer.start)
        self.grid.itemDoubleClicked.connect(lambda it: self.openInDevelop.emit(str(self._entry(it)["path"])))
        self.grid.setDragEnabled(True)              # onto an album
        self.grid.startDrag = lambda _actions: self._drag_selected()
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.want_timer = QtCore.QTimer(self)
        self.want_timer.setSingleShot(True)
        self.want_timer.setInterval(50)
        self.want_timer.timeout.connect(self._want_visible)
        self.grid.verticalScrollBar().valueChanged.connect(lambda _: self.want_timer.start())
        self.map_page = MapPage(lambda i: self.thumbs.get(str(self.view[i]["path"])) if i < len(self.view) else None)
        self.map_page.pick.connect(self._map_pick)
        self.map_page.openPhoto.connect(lambda i: self.openInDevelop.emit(str(self.view[i]["path"])))
        self.map_page.wantPictures.connect(self._map_wants)
        self.map_page.place.connect(self.set_place)
        self.map_page.undo.connect(self.undo_place)
        self.map_page.selectWithout.connect(self._select_without_place)
        self.middle = QtWidgets.QStackedWidget()
        self.middle.addWidget(self.grid)
        self.middle.addWidget(self.map_page)
        self.look_page = LookPage(self)
        self.look_page.left.connect(lambda: self.show_view("grid"))
        self.middle.addWidget(self.look_page)
        split.addWidget(self.middle)

        area, rl = scroll_panel(340)
        self.panel, self.panel_area = rl, area
        self.big = ScaledImage(190)
        self.big.setFixedHeight(200)
        # (its usual policy counts as no height at all, and the buttons below got squeezed)
        self.big.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.big.sizeHint = lambda: QtCore.QSize(80, 200)
        set_style(self.big, "background: {photo}; border-radius: 6px;")
        rl.addSpacing(8)
        rl.addWidget(self.big)
        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setContentsMargins(0, 10, 0, 8)
        rl.addWidget(self.info)

        s = Section("Use these photos", key="library:do")
        self.batch_btn = button("Develop selected...", self.batch_dialog,
                                "Give the selected photos a Develop look and save them at full size")
        self.batch_stop_btn = button("Stop developing", self._batch_stop, "Stop after the photo being developed")
        self.batch_stop_btn.setEnabled(False)
        s.row(accent(button("Open in Develop", self.open_develop)))
        s.row(even(2, button("Compare", self.compare, "Look at the selected photos side by side with linked zoom ({library.compare})"),
                   button("Full screen", lambda: self.view_large(True),
                          "The selected photo on the whole screen; Left / Right for the others ({library.full_screen})"),
                   (button("Slideshow", self.slideshow,
                           "Show the selected photos one after the other on the whole screen. With one or none "
                           "selected: every photo shown here, except rejected ones ({library.slideshow})"), 2)))
        self.paste_btn = button("Paste edit...", self.paste_edit,
                                "Give the selected photos the copied edit, or parts of it. Nothing is exported "
                                "({library.paste})")
        self.unpaste_btn = button("Undo paste", self.undo_paste, "Give the photos of the last paste their own edits back")
        self.unpaste_btn.hide()
        s.row(even(2, button("Copy edit", self.copy_edit,
                             "Copy the Develop settings of the photo you clicked last ({library.copy})"), self.paste_btn,
                   button("Save edit file...", self.edit_files.save_selected,
                          "Save the edits of the selected photos in a file, to open in Unveil on your phone or another "
                          "computer. The photos aren't in it"),
                   button("Open edit file...", lambda: self.edit_files.open(),
                          "Give photos the edits of a file from your phone or another computer. Photos are found by what "
                          "is in them, in the open folder and where you edited before"),
                   (self.unpaste_btn, 2)))
        self.album_btn = button("Add to album...", self.album_menu,
                                "Put the selected photos in an album. They stay in their folders ({library.album})")
        self.unalbum_btn = button("Remove from album", self.remove_from_album,
                                  "Take the selected photos out of the open album. Nothing is deleted ({library.unalbum})")
        self.unalbum_btn.setEnabled(False)
        s.row(even(2, self.album_btn, self.unalbum_btn))
        self.unrename_btn = button("Undo rename", self.undo_rename, "Give the photos of the last rename their old names back")
        self.unrename_btn.hide()
        self.send_btn = button("Send to...", self.send_menu,
                               "Add the selected photos to a list elsewhere in Unveil: Check for a hotspot, Learn a lens, "
                               "Light leaks or Hot-pixel map training. Add more from other folders as often as you like; their "
                               "filter tags go with them")
        s.row(even(2, button("Clean selected...", self.clean_selected), self.batch_btn, (self.send_btn, 2),
                   button("Send to GIMP", self.send_gimp), button("Show in folder", self.show_in_folder),
                   button("Print...", self.print_photos, "Print the selected photos with their edits, or save the "
                                                         "pages as a PDF ({library.print})"),
                   button("Rename...", self.rename_photos,
                          "Give the selected photos new names, for example the date and a number ({library.rename})"),
                   (self.unrename_btn, 2), (self.batch_stop_btn, 2)))
        self.batch_lbl = hint("")
        s.row(self.batch_lbl)
        rl.addWidget(s)

        s = Section("Filter and lens", key="library:filter")
        self.tag_box = QtWidgets.QComboBox()
        for k, v in LB.FILTERS.items():
            self.tag_box.addItem(v[0], k)
        s.row(self.tag_box)
        s.row(even(1, button("Tag selected", self.tag_selected,
                             "Select a run of photos (Shift+click) and tag the filter. Develop then opens them with "
                             "the matching RAW white balance and lists that filter's looks first; Clean selected "
                             "uses it too.")))
        s.row(even(2, button("Set lens...", self.set_lens,
                             "Say which lens the selected photos were taken with, for lenses the camera doesn't recognise. "
                             "With nothing selected: every photo here that doesn't say its lens"),
                   button("My lenses...", self.my_lenses, "Your own lenses: their numbers, a correction profile, and learning their "
                                                          "hotspot and dark corners")))
        self.filter_card = hint("")                    # what the chosen filter gives
        s.row(self.filter_card)
        self.tag_box.currentIndexChanged.connect(
            lambda _: self.filter_card.setText(LB.filter_card(self.tag_box.currentData() or "")))
        rl.addWidget(s)

        s = Section("Rating and label", key="library:rating")
        self.star_btns = []
        stars = QtWidgets.QHBoxLayout()
        stars.setSpacing(2)
        for n in range(1, 6):
            b = QtWidgets.QToolButton()
            b.setObjectName("star")
            b.setText("★")
            b.setAccessibleName(f"{n} star{'s' if n > 1 else ''}")
            set_tip(b, f"{n} star{'s' if n > 1 else ''} ({{library.rate{n}}})")
            b.clicked.connect(lambda _=False, n=n: self.rate(n))
            stars.addWidget(b)
            self.star_btns.append(b)
        stars.addStretch(1)
        stars.addWidget(flat(button("Clear", lambda: self.rate(0), "No stars ({library.rate0})")))
        self.reject_btn = button("Reject", lambda: self.rate(-1), "Darktable's 'rejected' ({library.reject})")
        self.reject_btn.setCheckable(True)
        stars.addWidget(self.reject_btn)
        stars.setContentsMargins(0, 0, 0, 0)
        w = QtWidgets.QWidget()
        w.setLayout(stars)
        s.row(w)
        self.label_btns = {}
        labs = QtWidgets.QHBoxLayout()
        for lab in LB.LABELS:
            b = QtWidgets.QPushButton("●")
            b.setCheckable(True)
            b.setAccessibleName(f"{lab.title()} label")
            b.setFixedSize(36, 32)
            set_tip(b, f"{lab.title()} label ({{library.{lab}}})")
            b.clicked.connect(lambda on, lab=lab: self.set_label(lab, on))
            labs.addWidget(b)
            self.label_btns[lab] = b
        labs.addStretch(1)
        labs.setContentsMargins(0, 0, 0, 0)
        w = QtWidgets.QWidget()
        w.setLayout(labs)
        s.row(w)
        s.row(hint("Saved next to each photo as a .xmp sidecar Darktable reads; the photo itself isn't changed."))
        rl.addWidget(s)

        s = Section("Keywords", key="library:keywords")
        self.kw_section = s
        self.keywords = KeywordPanel()
        self.keywords.add.connect(lambda words: self.change_keywords(add=words))
        self.keywords.remove.connect(lambda word: self.change_keywords(remove=[word]))
        self.keywords.find.connect(self.find_keyword)
        s.row(self.keywords)
        # typing keywords makes the list under the field grow: keep it in view
        area.verticalScrollBar().rangeChanged.connect(
            lambda *_: self.keywords.edit.hasFocus() and self._scroll_to_keywords())
        rl.addWidget(s)

        s = Section("Similar photos", key="library:similar", open_=False)
        self.sim_box = QtWidgets.QComboBox()
        self.sim_box.addItems(list(LB.SIMILARITY))
        self.sim_box.setCurrentText(core.load_state().get("library_similar", "Similar (bursts, retakes)"))
        self.sim_box.activated.connect(lambda _=0: core.save_state({"library_similar": self.sim_box.currentText()}))
        self.sim_btn = button("Find", self.find_similar,
                              "Group photos in this folder (and subfolders, if ticked) that look alike - bursts, "
                              "retakes and copies - and mark the sharpest of each group")
        s.row(self.sim_box, self.sim_btn)
        self.sim_keep_btn = button("Reject all but the sharpest", self.reject_similar,
                                   "Rate every photo in each group 'rejected' except the sharpest (or, if you've "
                                   "selected one in a group, the one you chose). Nothing is deleted; Clear under Rating takes it back.")
        self.sim_keep_btn.setEnabled(False)
        s.row(even(1, self.sim_keep_btn))
        self.sim_lbl = hint("Finds bursts and near-duplicates and picks the sharpest of each set. Nothing is "
                            "deleted or moved.")
        s.row(self.sim_lbl)
        self.sim_stack_btn = button("Stack these sets", self.stack_similar, "Make a stack of each set, with the sharpest on top (or the one "
                                    "you've selected)")
        self.sim_stack_btn.setEnabled(False)
        s.row(even(1, self.sim_stack_btn))
        rl.addWidget(s)

        s = Section("Stacks", key="library:stacks", open_=False)
        self.stack_btn = button("Stack selected", self.stack_selected, "The selected photos show as one, until you click the number on it "
                                                                       "({library.stack})")
        self.unstack_btn = button("Unstack", self.unstack, "Take the selected stacks apart. In an open stack: only the selected photos "
                                                           "leave it, or all if the top one is among them ({library.unstack})")
        self.top_btn = button("Put on top", self.stack_top, "The selected photo is the one that shows while its stack is closed "
                                                            "({library.stack_top})")
        self.stacks_btn = button("Open or close all", self.toggle_stacks, "Open all stacks here, or close them ({library.open_stacks})")
        s.row(even(2, self.stack_btn, self.unstack_btn, self.top_btn, self.stacks_btn))
        self.gap_box = QtWidgets.QComboBox()
        for n in ST.GAPS:
            self.gap_box.addItem(f"{n} second{'s' if n != 1 else ''} apart at most" if n < 60 else "1 minute apart at most", n)
        gap = core.load_state().get("library_burst_gap")
        self.gap_box.setCurrentIndex(ST.GAPS.index(gap if gap in ST.GAPS else ST.USUAL_GAP))
        self.gap_box.setAccessibleName("Time between the photos of a burst")
        self.gap_box.activated.connect(lambda _=0: core.save_state({"library_burst_gap": self.gap_box.currentData()}))
        self.burst_btn = button("Stack bursts", self.stack_bursts, "Make a stack of the open photos that were taken right after one another "
                                "with the same camera. Photos that are in a stack already stay in it")
        s.row(self.gap_box, self.burst_btn)
        self.unstack_undo_btn = button("Undo", self.undo_stacks, "Take back the last change to the stacks")
        self.unstack_undo_btn.hide()
        s.row(even(1, self.unstack_undo_btn))
        self.stack_lbl = hint("What you do with a closed stack is done to its top photo only. Open it to reach the others.")
        s.row(self.stack_lbl)
        rl.addWidget(s)
        rl.addStretch(1)
        for cb in (self.tag_box, self.sim_box, self.gap_box):       # a long name must not widen the panel
            cb.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            cb.setSizePolicy(QtWidgets.QSizePolicy.Expanding, cb.sizePolicy().verticalPolicy())
        split.addWidget(area)
        split.setChildrenCollapsible(False)
        split.setStretchFactor(1, 1)
        split.setSizes(st.get("library_split", [240, 760, 380]))
        split.splitterMoved.connect(lambda *_: core.save_state(        # (one that is hidden has no width)
            {"library_split": split.sizes()} if all(split.sizes()) else {}))
        # (the page counts its usual height as needed, and a low window would lose the bar below)
        split.sizeHint = split.minimumSizeHint
        lay.addWidget(split, 1)
        self.bottom = BottomBar(self)
        self.bottom.set_size(self.grid.side)
        self.count_lbl = self.bottom.count
        lay.addWidget(self.bottom)
        for side in ("left", "right"):
            if st.get(f"library_{side}_open") is False:
                self.show_side(side, False)

        keys = [(f"rate{n}", lambda n=n: self.rate(n)) for n in range(6)] + [("reject", lambda: self.rate(-1))]
        keys += [(lab, lambda lab=lab: self.toggle_label(lab)) for lab in LB.LABELS]
        keys += [("compare", self.compare), ("full_screen", lambda: self.view_large(True)),
                 ("slideshow", self.slideshow),
                 ("copy", self.copy_edit), ("paste", self.paste_edit), ("refresh", self._refresh_now),
                 ("rename", self.rename_photos), ("print", self.print_photos),
                 ("search", self.focus_search), ("lens_filter", lambda: self.show_lens_bar(self.lens_bar.isHidden())), ("keywords", self.focus_keywords),
                 ("album", self.album_menu), ("unalbum", self.remove_from_album),
                 ("stack", self.stack_selected), ("unstack", self.unstack), ("open_stack", self.toggle_selected_stacks),
                 ("open_stacks", self.toggle_stacks), ("stack_top", self.stack_top),
                 ("filters_off", self.lens_bar.switch), ("left", lambda: self.show_side("left")), ("right", lambda: self.show_side("right")),
                 ("larger", lambda: self.step_size(1)), ("smaller", lambda: self.step_size(-1)),
                 ("people", self.show_people), ("map", lambda: self.show_map(not self.mapped())), ("grid", lambda: self.show_view("grid")),
                 ("one", lambda: self.show_view("one")), ("few", lambda: self.show_view("few")), ("zoom", self.look_page.toggle_zoom)]
        for key, fn in keys:
            bind_key(self, f"library.{key}", fn)

    # ---- for restoring after a crash (restore_window.py)
    def open_work(self):
        """The photos selected, the search, and the lenses and filters chosen. (The open folder or album comes back anyway.)"""
        items, search = self.grid.selectedItems(), self.search.text().strip()
        choice = self.lens_bar.choice.saved()
        if len(items) < 2 and (not search and not choice or self.smart() and not self._changed()):
            return None
        return {"folder": str(self.folder or ""), "album": self.album or "", "sub": self.sub_chk.isChecked(),
                "show": self.show_box.currentText(), "search": search, "choice": choice, "stacks": sorted(self.open_stacks),
                "selected": sorted(str(self._entry(it)["path"]) for it in items)}

    def restore_work(self, d):
        self.sub_chk.blockSignals(True)              # (the folder is read below)
        self.sub_chk.setChecked(bool(d.get("sub")))
        self.sub_chk.blockSignals(False)
        show = d.get("show", "")
        if self.show_box.findText(show) >= 0 and not show.startswith("Similar photos"):    # (that search is gone)
            self.show_box.setCurrentText(show)
        self.lens_bar.choice.restore(d.get("choice"))
        tag = next((k for k, v in LB.FILTERS.items() if k and show == f"Filter: {v[0]}"), None)     # (before 1.42 it was under Show)
        if tag:
            self.lens_bar.choice.restore({"filter": {"on": [tag]}})
        if len(self.lens_bar.choice):
            self.show_lens_bar(True)
        self.search.setText(d.get("search", ""))
        self._select_next = set(d.get("selected") or ())
        self.open_stacks |= {x for x in d.get("stacks") or () if isinstance(x, str)}
        if d.get("album") and self._album_name(d["album"]):
            self.open_album(d["album"], own=False)
        elif d.get("folder"):
            self.open_folder(d["folder"])

    def busy_tasks(self):
        out = []
        if self.importing:
            out.append((f"Copying {self.importing} photos from the memory card (Library tab)", True))
        if self.pasting:
            out.append((f"Pasting an edit onto {self.pasting} photos (Library tab)", True))
        if self.edit_files.busy:
            out.append((f"{self.edit_files.busy} (Library tab)", True))
        if self.renaming:
            out.append((f"Renaming {self.renaming} photos (Library tab)", True))
        if self.keywording:
            out.append((f"Saving keywords for {self.keywording} photos (Library tab)", True))
        if self.placing:
            out.append((f"Saving the place of {self.placing} photos (Library tab)", True))
        if self.people.left:
            out.append((f"Looking for faces in {self.people.left} photos (Library tab, People)", True))
        if self.batch_left:
            out.append((f"Developing {self.batch_left} more photos (Library tab, Develop selected)", True))
        return out

    # ================================================================ folders
    def _default_root(self):
        s = core.load_settings()
        p = Path(s.get("input") or "")
        for cand in (p.parent.parent, p.parent, p):
            if str(cand) not in ("", ".") and cand.is_dir():
                return str(cand)
        return str(Path.home() / "Pictures")

    def _restore(self):
        st = core.load_state()
        roots = [r for r in (st.get("library_roots") or []) if r]
        if not roots:                                       # older versions kept one folder
            roots = [st.get("library_root") or self._default_root()]
        self.set_roots(roots)
        last, album = st.get("library_folder"), st.get("library_album")
        self._show_albums()
        if album and self._album_name(album):
            self.open_album(album)
        elif last and Path(last).is_dir():
            self.open_folder(last)

    def roots(self):
        return list(self.tree.roots)

    def set_roots(self, roots):
        seen, out = set(), []
        for r in roots:
            k = os.path.normcase(os.path.abspath(str(r)))
            if k not in seen:
                seen.add(k)
                out.append(str(r))
        self.tree.set_roots(out)
        self.roots_lbl.setText("; ".join(out) if out else "No folders yet - click Add folder...")
        self.roots_lbl.setToolTip("\n".join(out))
        core.save_state({"library_roots": out, "library_root": out[0] if out else ""})

    def set_root(self, root):
        """Make `root` the only library folder (older single-folder behaviour)."""
        self.set_roots([root])

    def add_root(self, root):
        if self.tree.root_of(root) and os.path.normcase(os.path.abspath(self.tree.root_of(root))) \
                == os.path.normcase(os.path.abspath(str(root))):
            return
        # a folder inside one that's already there doesn't need its own entry; one that holds
        # library folders replaces them
        if self.tree.root_of(root):
            self.tree.reveal(root)
            return
        inside = [r for r in self.roots() if self._is_under(r, root)]
        self.set_roots([r for r in self.roots() if r not in inside] + [str(root)])
        self.status.emit(f"Added {root} to the library.")

    def remove_root(self, root):
        rs = [r for r in self.roots() if os.path.normcase(os.path.abspath(r)) != os.path.normcase(os.path.abspath(root))]
        self.set_roots(rs)
        if self.folder and self._is_under(self.folder, root):
            self.load_token = getattr(self, "load_token", 0) + 1       # a folder still being read comes too late
            self.folder = None
            self.entries = []
            self.refresh()
        self.status.emit(f"Took {root} out of the library (nothing on disk was changed).")

    @staticmethod
    def _is_under(path, root):
        try:
            Path(path).resolve().relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            return False

    def _browse_root(self):
        start = self.folder or (self.roots()[0] if self.roots() else "")
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Add a folder of photos to the library", str(start))
        if d:
            self.add_root(d)

    def _remove_root_dialog(self):
        rs = self.roots()
        if not rs:
            return
        r, ok = QtWidgets.QInputDialog.getItem(self, "Remove from the library",
                                               "Folder to take out of the library\n(it isn't deleted or changed):",
                                               rs, 0, False)
        if ok and r:
            self.remove_root(r)

    def _refresh_now(self):
        """Folders and the open folder's photos read again from disk."""
        self.refresh_folders()
        self.load_folder()
        self.status.emit("Library read again from disk.")

    def refresh_folders(self, select=None):
        """Re-read the folder tree from disk (new folders appear, deleted ones go),
        keep the open folders open and show `select` (or the current folder)."""
        target = select or self.folder
        self.tree.refresh(select=str(target) if target and Path(target).is_dir() else None)

    def _reveal(self, folder, expand=False):
        return self.tree.reveal(folder, expand=expand, select=not expand)

    def _inside_root(self, folder):
        return self.tree.root_of(folder) is not None

    def open_folder(self, folder):
        self._leave(Path(folder))
        self.folder, self.album = Path(folder), None
        core.save_state({"library_folder": str(folder), "library_album": ""})
        self._reveal(folder)
        self._album_opened()
        self.load_folder()

    def _place(self):
        """What is open: a folder, an album's id, or None."""
        return self.album or self.folder

    def _place_name(self, place):
        return self._album_name(place) if isinstance(place, str) else Path(place).name

    @staticmethod
    def _album_name(id_):
        return SA.store().name(id_) or AL.store().name(id_)

    def smart(self):
        """The id of the open album if it is a smart one, else None."""
        return self.album if self.album and SA.store().has(self.album) else None

    def _leave(self, new):
        """Another folder or album is opened: a smart album's filters go with it, and a similar-photo search was for this one."""
        if self.smart() and not SA.store().has(new):
            self._set_filters(self._before)
            self._before = None
        if self._place() not in (None, new) and self.sim:
            self.sim, self.sim_groups = {}, []
            self.sim_keep_btn.setEnabled(False)
            self.sim_stack_btn.setEnabled(False)
            self.sim_lbl.setText("Finds bursts and near-duplicates and picks the sharpest of each set. Nothing "
                                 "is deleted or moved.")
            if self.show_box.currentText().startswith("Similar photos"):
                self.show_box.setCurrentIndex(0)

    def load_folder(self):
        """Read the open folder's or album's photos and everything known about them - in the
        background (fingerprints, sidecars and blur status take a moment for
        big folders); the grid fills in when it's done."""
        place = self._place()
        if not place:
            return
        self.load_token = getattr(self, "load_token", 0) + 1
        token, name = self.load_token, self._place_name(place)
        smart = SA.store().rules(self.album) if self.smart() else None
        roots = [] if smart is None else list(map(Path, [smart["where"]] if smart["where"] else self.roots()))
        album = AL.store().photos(self.album) if self.album and smart is None else None
        subs, pairs = self.sub_chk.isChecked(), self.pair_chk.isChecked()
        out_root = core.load_settings().get("output") or ""
        self.count_lbl.setText(f"Reading {name}...")
        self._kw_now = {}
        about = self._needs_lenses()                        # read first, or the photos would change places
        choice = LV.Choice()
        choice.restore(self.lens_bar.choice.saved())
        plain = [g for g in LV.GROUPS if g not in LV.READ]

        def work():
            try:
                if smart is not None:
                    missing = [r for r in roots if not r.is_dir()]
                    groups = ((fo, g) for r in roots for fo, g in self._folder_groups(r, True, pairs))
                elif album is None:
                    groups, missing = self._folder_groups(place, subs, pairs), 0
                else:
                    groups, missing = self._album_groups(album, pairs)
                entries = self._read_entries(groups, out_root, token)
                if about and entries:
                    for e in entries:
                        if token != self.load_token:
                            return
                        if smart is None or choice.allows(e, plain, False):      # (it may look through thousands: the others later)
                            e.update(self._about(e))
                if entries is not None:
                    if smart is not None:                   # for a search by subfolder
                        for e in entries:
                            e["root"] = next((r for r in roots if r in e["path"].parents), None)
                    if album is not None:                   # in the album's order, not folder by folder
                        order = {f: i for i, f in enumerate(map(Path, album))}
                        entries.sort(key=lambda e: min(order[f] for f in (e["path"], e["twin"]) if f))
                    self.bridge.message.emit("entries", (token, entries, missing))
            except Exception as e:
                core.alog(f"Library: couldn't read {name}: {e}", "error", exc=True)
                self.bridge.message.emit("unreadable", (token, f"Couldn't read {name}: {e}"))
        threading.Thread(target=work, daemon=True, name="library-load").start()

    @staticmethod
    def _folder_groups(folder, subs, pairs):
        """(folder, [(photo, its JPEG)]) for a folder and, if wanted, the ones inside it."""
        folders = [folder]
        if subs:
            try:
                folders += sorted(p for p in folder.rglob("*") if p.is_dir())
            except OSError:
                pass
        for fo in folders:
            files = LB.list_media(fo)
            if files:
                yield fo, LB.pair_up(files) if pairs else [(f, None) for f in files]

    @staticmethod
    def _album_groups(files, pairs):
        """The same for an album's photos, and how many of them can't be found."""
        here = [f for f in map(Path, files) if f.is_file()]
        out = {}
        for main, twin in AL.pairs(here, pairs):
            out.setdefault(main.parent, []).append((main, twin))
        return out.items(), len(AL.pairs(files, pairs)) - sum(map(len, out.values()))

    def _read_entries(self, places, out_root, token):
        svc = core.focus_service()
        with svc.lock:
            recs = {os.path.normcase(r["src"]): dict(r) for r in svc.store.records()}
        edited = self._edited_stems(out_root)
        remembered = DS.all_paths()
        people = PP.store().names_in if PP.is_on() else lambda _files: []
        entries, t0 = [], time.time()
        for fo, groups in places:
            if token != self.load_token:
                return None                               # another folder was picked meanwhile
            if time.time() - t0 > 0.5:
                t0 = time.time()
                self.bridge.message.emit("reading", (token, len(entries)))
            cleaned = LB.cleaned_index(fo, out_root)
            for main, twin in groups:
                rec = recs.get(os.path.normcase(str(main)))
                status = None
                if rec:
                    status, _ = svc.status(rec)
                outs = LB.cleaned_outputs_of(main, cleaned) + (LB.cleaned_outputs_of(twin, cleaned) if twin else [])
                both = [main, twin] if twin else [main]
                KW.note_cleaned(outs, both)
                texts = [LB.sidecar_text(f) for f in both]
                labels = LB.parse_sidecar(texts[0])[1]
                entries.append({"path": main, "twin": twin, "rec": rec, "status": status, "outputs": outs,
                                "edited": sorted(edited.get(main.stem.lower(), [])),
                                "rating": KW.rating(both, texts),
                                "labels": labels,
                                "keywords": KW.of_photo(both, texts),
                                "people": people(both), "tag": LB.tags().get(main),
                                # Develop settings may be on the photo, its JPEG twin or a cleaned copy
                                "dev": any(os.path.normcase(os.path.abspath(str(f))) in remembered
                                           for f in [main, twin, *outs] if f)})
        return entries

    def _edited_stems(self, out_root):
        """{stem: [developed / GIMP files]} from the output folder's Color and GIMP folders
        (read every time: photos are saved there while Unveil runs)."""
        out = {}
        if out_root:
            for sub in ("Color", "GIMP"):
                d = Path(out_root) / sub
                try:
                    for f in d.iterdir():
                        if f.is_file():               # "DSC_0099_Aerochrome.tif" -> dsc_0099, dsc_0099_aerochrome
                            parts = f.stem.lower().split("_")
                            for i in range(1, len(parts) + 1):
                                out.setdefault("_".join(parts[:i]), []).append(f)
                except OSError:
                    continue
        return out

    # ================================================================ view
    def _belongs(self, e):
        return {
            "Not tagged": not e["tag"],
            "Not cleaned yet": not e["outputs"],
            "Cleaned": bool(e["outputs"]),
            "Flagged as blurry": e["status"] in F.FLAGGED,
            "Developed or edited": bool(e["edited"]) or bool(e.get("dev")),
            "Rated 1+ stars": e["rating"] >= 1,
            "Rated 3+ stars": e["rating"] >= 3,
            "Rejected": e["rating"] < 0,
            "Colour label set": bool(e["labels"]),
            "Similar photos (last search)": str(e["path"]) in self.sim,
        }.get(self.show_box.currentText(), True)

    # ---- lenses, filters and the order
    def _fill_sorts(self):
        have = LV.sorts(bool(self.album) and not self.smart())
        if self._sort not in dict(have):                    # by name, chosen in an album
            self._sort = LV.OWN
        box = self.sort_box
        box.clear()
        for key, name in have:
            box.addItem(name, key)
        box.setCurrentIndex(box.findData(self._sort))
        set_icon(self.sort_btn, "sort_up" if self._backwards else "sort_down")

    def sort_by(self, key, backwards=False):
        self._sort, self._backwards = key, backwards
        core.save_state({"library_sort": key, "library_sort_backwards": backwards})
        self._fill_sorts()
        self.refresh()
        sel = self.grid.selectedItems()
        if sel:
            self.grid.scrollToItem(sel[0], QtWidgets.QAbstractItemView.PositionAtCenter)

    def show_lens_bar(self, on):
        self.lens_bar.setVisible(on)
        self.lens_btn.setChecked(on)
        core.save_state({"library_lens_bar": on})
        if on:
            self._show_choice()

    def _show_choice(self):
        """The buttons for the photos that are open. (What is chosen stays chosen while they are out of sight.)"""
        n = len(self.lens_bar.choice)
        self.lens_btn.setText("Lens and filter" + (f" ({n})" if n else ""))
        changed = self._changed()
        self.lens_bar.can_save(bool(n or self._filters()["search"] or self._filters()["show"]),
                               self._album_name(self.album) if changed else "")
        if hasattr(self, "albums"):
            self.albums.changed, self.albums.place = changed, bool(self._place()) and not self.smart()
        if not self.lens_bar.isHidden():
            self.lens_bar.show_for(getattr(self, "entries", []))
        if hasattr(self, "dates"):
            self.dates.fill(getattr(self, "entries", []), self.lens_bar.choice)

    def _needs_lenses(self):
        """Does what is shown, or its order, depend on what is read from the photos?"""
        return bool({self._sort, self.look["then"]} & {LV.TAKEN, LV.FILTER, *LV.READ}) or self.lens_bar.choice.reads() \
            or bool(self.search.text().strip())

    def show_date(self, date):
        """Only the photos of a year, month or day; "": of all."""
        self.lens_bar.choice.date, self.lens_bar.choice.off = date, False
        self.refresh()

    # ---- how the photos are shown
    def set_look(self, key, value):
        self.look[key] = value
        core.save_state({"library_look": self.look})
        if key in ("names", "marks"):
            self.grid.show_words(self.look["names"], self.look["marks"])
        elif key != "next":
            self.refresh()

    def resize_photos(self, side):
        self.grid.set_side(side)
        self.bottom.set_size(self.grid.side)
        self._size_timer.start()

    def step_size(self, way):
        """One photo fewer or more in a row; with large photos: zoom."""
        if self.looking():
            self.look_page.zoom_step(way)
            return
        g = self.grid
        wide, n = g.viewport().width() - 20, g._cols - way
        self.resize_photos(wide // n if n > 0 else 480)

    def show_side(self, side, on=None):
        """The folders, or the panel on the right (on=None: the other way round)."""
        w = self.left if side == "left" else self.panel_area
        on = w.isHidden() if on is None else on
        w.setVisible(on)
        core.save_state({f"library_{side}_open": on})

    def _star_clicked(self, row, n):
        """A star on a photo: for all the selected ones if it is one of those. The star it has already: none."""
        e, sel = self.view[row], self._selected()
        self.rate_entries(sel if any(x is e for x in sel) else [e], 0 if e["rating"] == n else n)

    def _go_on(self, sel):
        """The next photo after a rating, if that is wanted."""
        if self.look["next"] and len(sel) == 1 and self.looking():
            self.look_page.step(1)
        elif self.look["next"] and len(sel) == 1:
            row = next((i for i, e in enumerate(self.view) if e is sel[0]), len(self.view)) + 1
            if row < len(self.view):
                self.grid.setCurrentRow(row)

    @staticmethod
    def _about(e):
        try:
            return LV.about(e["path"], e["twin"])
        except Exception as ex:                              # one odd file must not hide the others
            core.alog(f"Library: couldn't read the lens of {e['path']}: {ex}", "warning")
            return {"lens": "", "lens_name": "", "taken": ""}

    def _read_about(self, entries, new):
        """Read the lens and time of photos in the background. new: they were just opened; else their lens may
        have been changed, and the photos stay where they are until the next look."""
        if not entries:
            return
        token = getattr(self, "load_token", 0)

        def work():
            found, t0 = {}, time.time()
            for e in entries:
                if token != self.load_token:
                    return                                    # another folder was opened
                found[str(e["path"])] = self._about(e)
                if time.time() - t0 > 1:
                    self.bridge.message.emit("about", (token, found, False, new))
                    found, t0 = {}, time.time()
            self.bridge.message.emit("about", (token, found, True, new))
        threading.Thread(target=work, daemon=True, name="library-about").start()

    def _about_read(self, token, found, last, new):
        if token != self.load_token:
            return
        for e in self.entries:
            e.update(found.get(str(e["path"]), {}))
        if last and new and self._needs_lenses():
            self.refresh()
        else:
            self._show_choice()
            for e in self.entries:
                it = self.items.get(str(e["path"])) if str(e["path"]) in found else None
                if it is not None:
                    self._look(it, e)

    def refresh(self):
        self._search_timer.stop()
        sel = {str(e["path"]) for e in self._selected()}
        wanted = KW.terms(self.search.text())
        self.view = [e for e in getattr(self, "entries", []) if self._belongs(e) and KW.matches(e, wanted, self.folder or e.get("root"))
                     and self.lens_bar.choice.allows(e)]
        found, self.hidden = len(self.view), 0
        if self.show_box.currentText().startswith("Similar photos"):
            self.view.sort(key=lambda e: (self.sim[str(e["path"])][0], not self.sim[str(e["path"])][1]))
            sets = [self.sim[str(e["path"])][0] for e in self.view]
            heads = [(i, f"Set {n + 1}") for i, n in enumerate(sets) if not i or sets[i - 1] != n]
            for e in self.view:
                e["stack"] = None
        else:
            self.view = LV.arrange(self.view, self._sort, self._backwards, self.look["then"], self.look["step"])
            stacks = ST.store() if self.look["stacks"] else ()
            self.view, self.hidden, starts, tops = ST.fold(
                self.view, (lambda e: stacks.place(*filter(None, self._keys(e)))) if len(stacks) else lambda _e: None, self.open_stacks)
            heads = [(starts[i], text) for i, text in LV.headings(tops, self._sort, self.look["step"])]     # (a stack is under one)
        self._show_choice()
        g = self.grid
        place = (str(self._place()), self._sort, self._backwards)
        y = g.verticalScrollBar().value() if place == self._seen else 0      # another folder or order starts at the top
        if self._seen and place[0] != self._seen[0] and self.looking():
            self.show_view("grid")
        self._seen = place
        g.blockSignals(True)
        g.clear()
        self.items = {}
        for i, e in enumerate(self.view):
            it = QtWidgets.QListWidgetItem()
            it.setData(Qt.UserRole, i)              # index into self.view (Qt would copy a dict)
            self._look(it, e)
            g.addItem(it)
            self.items[str(e["path"])] = it
            if str(e["path"]) in sel:
                it.setSelected(True)
        g.blockSignals(False)
        g.set_heads(heads if self.look["heads"] else [])
        g.doItemsLayout()
        g.verticalScrollBar().setValue(y)
        n = len(getattr(self, "entries", []))
        cleaned = sum(1 for e in self.entries if e["outputs"]) if n else 0
        tagged = sum(1 for e in self.entries if e["tag"]) if n else 0
        more = f", {self.hidden} more in closed stacks" if self.hidden else ""
        text = f"{len(self.view)} shown{more}  |  {n} photo{'s' if n != 1 else ''}: {cleaned} cleaned, {tagged} tagged"
        if wanted and n and not self.view:
            text = f"Nothing found among {n} photos." + (
                "" if self.album or self.sub_chk.isChecked() else " Tick 'Include subfolders' to search further.")
        elif self.lens_bar.choice.off:
            text += "  |  the lens and filter buttons are off for now"
        elif len(self.lens_bar.choice) and n and not self.view:
            text = f"Reading {n} photos..." if self.lens_bar.choice.reads() and "lens" not in self.entries[-1] else \
                f"None of these {n} photos fit the {'date' if len(self.lens_bar.choice) == 1 and self.lens_bar.choice.date else 'lens and filter buttons'}."
        elif self.smart() and not n and not self._lost:
            text = "There are no photos where this album looks."
        elif self.album and not n and not self._missing and not self._lost:
            text = "This album is empty. Select photos in a folder and click 'Add to album...'."
        if self.album and self._missing:
            text += f"  |  {self._missing} can't be found"
        if self.smart() and self._lost:
            more = f" and {len(self._lost) - 1} more" if len(self._lost) > 1 else ""
            text += f"  |  {self._lost[0]}{more} can't be found"
        if self._changed():
            text += "  |  not the album's own filters"
        elif self.smart() and not self.lens_bar.choice.off and (not self._needs_lenses() or all("lens" in e for e in self.entries)):
            self._count_smart(found)
        self.count_lbl.setText(text)
        self.want_timer.start()
        if self.looking():
            e = self.look_page.renew(self.view)
            if e is None:
                self.show_view("grid")
            elif [x["path"] for x in self._selected()] != [e["path"]]:
                self.select_photo(e)
        self._show_selected()
        self._refresh_map()
        self.viewChanged.emit()

    # ---- for Develop's filmstrip
    @staticmethod
    def _keys(e):
        """How a photo and its JPEG are compared with others, kept until it has another name."""
        got = e.get("_keys")
        if got is None or got[0] is not e["path"] or got[1] is not e["twin"]:
            got = e["_keys"] = (e["path"], e["twin"], norm(e["path"]), norm(e["twin"]) if e["twin"] else None)
        return got[2:]

    def film_rows(self, path):
        """(the photos as they are shown here, what they are) if this photo is in the open folder or album, else None."""
        k, entries = norm(path), getattr(self, "entries", [])
        if not any(k in self._keys(e) for e in entries):
            return None
        rows = [{"path": str(e["path"]), "key": self._keys(e)[0], "twin": self._keys(e)[1], "tag": e["tag"],
                 "rating": e["rating"], "edited": bool(e.get("dev"))} for e in self.view]
        name = self._place_name(self._place()) if self._place() else ""
        by = "" if self._sort == LV.OWN else f", by {dict(LV.sorts(True))[self._sort].lower()}"
        return rows, name + by + (f", {len(rows)} of {len(entries)} photos shown in the Library" if len(rows) != len(entries) else "")

    def film_picture(self, path):
        """The thumbnail of a photo, if there is an up-to-date one."""
        return None if path in self.thumbs.stale else self.thumbs.get(path)

    def _skin_changed(self):
        """The colours that depend on what is under them."""
        for lab, b in self.label_btns.items():
            set_style(b, f"QPushButton {{ color: {readable(LB.LABEL_COLORS[lab], COLORS['field'])}; "
                         "font-size: 16px; padding: 0; }")
        self.bottom.skin()
        self._show_albums()                           # (its little pictures)
        self.grid.viewport().update()

    @staticmethod
    def _colour(e):
        """The colour of a photo's name."""
        color = COLORS["fg"]
        if e["rating"] < 0:
            color = COLORS["muted"]
        elif e["status"] in F.FLAGGED:
            color = RU.STATUS_COLOR.get(e["status"], color)
        elif e["labels"]:
            color = LB.LABEL_COLORS[e["labels"][0]]
        return color

    def _look(self, it, e):
        name = e["path"].name + (f" +{LB.twin_kind(e['twin'])}" if e["twin"] else "")
        bits = []
        if e["tag"]:
            bits.append(e["tag"].upper() if e["tag"] in ("uv", "vis") else e["tag"])
        if e["rating"] > 0:
            bits.append("★" * e["rating"])
        elif e["rating"] < 0:
            bits.append("rejected")
        if e["labels"]:
            bits.append("●" * len(e["labels"]))
        st = []
        if Path(e["path"]).suffix.lower() in H.VIDEO_EXTS:
            st.append("video")
        if e["outputs"]:
            st.append("cleaned")
        if e["status"] in F.FLAGGED:
            st.append(RU.STATUS_TEXT.get(e["status"], e["status"]).lower())
        if e["edited"] or e.get("dev"):
            st.append("edited")
        if str(e["path"]) in self.sim:
            gi, best = self.sim[str(e["path"])]
            st.insert(0, f"set {gi + 1}" + (" sharpest" if best else ""))
        stack = e.get("stack")
        if stack:
            st.insert(0, f"{stack['at'] + 1} of {stack['n']}" if stack["open"] else f"{stack['n']} photos")
        text = f"{name}\n{'  '.join(bits) or ' '}  {', '.join(st)}"
        it.setText(text)
        it.setData(WORDS, ", ".join(st[1:] if stack and not stack["open"] else st))      # (its number is on the photo)
        tip = [str(e["path"])]
        if e["twin"]:
            tip.append(f"with {e['twin'].name}")
        if e.get("lens_name"):
            tip.append(f"lens: {e['lens_name']}")
        if e.get("taken"):
            tip.append(f"taken: {LV.day(e['taken'])}")
        tip += [f"cleaned: {o.name}" for o in e["outputs"][:4]] + [f"edited: {o.name}" for o in e["edited"][:4]]
        albums = AL.store().names_of(self._all_files([e]))
        if albums:
            tip.append(f"albums: {', '.join(albums)}")
        if e["keywords"]:
            tip.append(f"keywords: {', '.join(e['keywords'])}")
        if e.get("people"):
            tip.append(f"people: {', '.join(e['people'])}")
        it.setToolTip("\n".join(tip))

    def _entry(self, it):
        return self.view[it.data(Qt.UserRole)]

    def _selected(self):
        if not hasattr(self, "grid"):
            return []
        items = sorted(self.grid.selectedItems(), key=lambda it: it.data(Qt.UserRole))
        cur = self.grid.currentItem()
        if cur is not None and cur in items:          # the clicked one last (shown in the panel)
            items.remove(cur)
            items.append(cur)
        return [self._entry(it) for it in items]

    def _all_files(self, entries):
        out = []
        for e in entries:
            out.append(e["path"])
            if e["twin"]:
                out.append(e["twin"])
        return out

    def _prefetch_selected(self):
        sel = self._selected()
        if not self.looking() and len(sel) == 1 and H.is_raw(Path(sel[0]["path"])):
            self.prefetchPhoto.emit(str(sel[0]["path"]))

    def _show_selected(self):
        sel = self._selected()
        self.keywords.show_for(sel)
        self.bottom.show_for(sel[-1] if sel else None)
        if self.mapped():
            self.map_page.set_selected(self._rows(sel))
        elif self.looking() and len(sel) == 1:
            self.look_page.follow(sel[0])
        if not sel:
            self.info.setText(SC.fill("Select photos to rate, label and tag them; double-click opens one in Develop. "
                                      "Reject: {library.reject}. Keywords: {library.keywords}. "
                                      "Settings > Keyboard shortcuts lists all keys."))
            self.big.clear()
            return
        e = sel[-1]
        rec = e["rec"] or {}
        if not rec.get("taken"):
            ex = self._exif.get(str(e["path"]))
            if ex is None:
                threading.Thread(target=self._read_exif, args=(e["path"],), daemon=True).start()
            else:
                rec = dict(rec, **ex)
        lines = [f"<b>{e['path'].name}</b>" + (f" + {e['twin'].name}" if e["twin"] else "") +
                 (f"  ({len(sel)} selected)" if len(sel) > 1 else "")]
        if rec.get("taken"):
            lines.append(str(rec["taken"]))
        rec = ML.apply(rec, e["path"])                       # (the lens that was set for it)
        ex = RU.exif_text(rec)
        if ex:
            lines.append(ex)
        lines.append(f"Filter: {LB.FILTERS.get(e['tag'], ('Not tagged',))[0]}")
        if e["status"]:
            lines.append(f"Blur check: {RU.STATUS_TEXT.get(e['status'], e['status'])}"
                         + (f" - {RU.DECISION_TEXT[rec['decision']]}" if rec.get("decision") in RU.DECISION_TEXT else ""))
        else:
            lines.append("Blur check: not checked yet")
        lines.append(f"Cleaned copies: {', '.join(o.name for o in e['outputs'])}" if e["outputs"]
                     else "Not cleaned yet")
        if e.get("dev"):
            lines.append("Develop settings: " + DS.describe(DS.get(e["path"])))
        if e["edited"]:
            lines.append("Developed/edited: " + ", ".join(o.name for o in e["edited"][:5]))
        if e.get("stack"):
            lines.append("Stack: {} of {}".format(e["stack"]["at"] + 1, e["stack"]["n"]) + (", on top" if not e["stack"]["at"] else ""))
        albums = AL.store().names_of(self._all_files([e]))
        if albums:
            lines.append("Albums: " + html.escape(", ".join(albums)))
        if e.get("people"):
            lines.append("People: " + html.escape(", ".join(e["people"])))
        self.info.setText("<br>".join(lines))
        i = self.tag_box.findData(e["tag"])
        self.tag_box.setCurrentIndex(max(0, i))
        for lab, b in self.label_btns.items():
            b.setChecked(lab in e["labels"])
        self._show_rating(e.get("rating") or 0)
        small = self._picture_of(str(e["path"]))
        self._big_for, self._big_entry = str(e["path"]), e
        if not self.looking():                        # (it is shown larger there)
            threading.Thread(target=self._load_big, args=(e,), daemon=True).start()
        if small is not None:
            self.big.set_image(small)

    def _show_rating(self, stars):
        for i, b in enumerate(self.star_btns):
            b.setProperty("on", i < stars)
            b.style().unpolish(b)
            b.style().polish(b)
        self.reject_btn.setChecked(stars < 0)

    def _read_exif(self, path):
        try:
            ex = F.exif_info(path)
        except Exception:
            ex = {}
        self.bridge.message.emit("exif", (str(path), ex))

    def _load_big(self, e):
        path = e["path"]
        time.sleep(0.1)
        if self._big_for != str(path):                # arrowing past it
            return
        try:
            rgb = IT.picture(path, [o for o in (e["twin"], *e["outputs"]) if o], 700)
            self.bridge.message.emit("big", (str(path), np_to_qimage(rgb)))
        except Exception:
            pass

    # ================================================================ thumbnails
    def eventFilter(self, obj, ev):
        if obj is self.search and ev.type() == QtCore.QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            self.search.clear()
            return True
        return super().eventFilter(obj, ev)

    def _want_visible(self):
        g = self.grid
        if not g.count() or self.middle.currentWidget() is not g:
            return
        scale = scale_for(g.picture_size(), self.devicePixelRatioF())
        for row in reversed(g.rows_between(0, g.viewport().height() + 2 * g.cell().height())):
            e = self.view[row]
            if scale == 1:
                self.loader.want(str(e["path"]), (e["twin"], *e["outputs"]))
            else:
                if scale != self.large_loader.scale:
                    self.large_loader.set_scale(scale)
                    self.large.cap = max(120, 2000 // scale ** 2)      # 150 MB at most
                self.large_loader.want(str(e["path"]), (e["twin"], *e["outputs"]))

    def _picture_of(self, path):
        """The best thumbnail there is at the moment (a QPixmap), or None."""
        pm, icon = self.large.get(path), self.thumbs.get(path)
        if pm is not None and not (path in self.large.stale and icon is not None and path not in self.thumbs.stale):
            return pm
        return icon.pixmap(TW, TH) if icon is not None else None

    def _picture(self, row):
        return self._picture_of(str(self.view[row]["path"]))

    def _thumb_ready(self, src, img):
        self.thumbs.put(src, QtGui.QIcon(QtGui.QPixmap.fromImage(img)))
        self._repaint(src)
        if self.mapped():
            self.map_page.map.update()

    def _large_ready(self, src, img):
        self.large.put(src, QtGui.QPixmap.fromImage(img))
        self._repaint(src)

    def _repaint(self, src):
        it = self.items.get(src)
        if it is not None:
            self.grid.viewport().update(self.grid.visualItemRect(it))

    def _thumbs_again(self):
        """Some photos look different now (edited, tagged): their pictures are made again."""
        if not self.isVisible():
            return                                    # showEvent asks for them
        self.want_timer.start()
        if self.mapped():
            self.map_page.map.changed()
        e = self._big_entry
        if e is not None and str(e["path"]) in self.thumbs.stale | self.large.stale:
            threading.Thread(target=self._load_big, args=(e,), daemon=True).start()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._thumbs_again()

    def _on_message(self, kind, payload):
        if kind == "big":
            src, img = payload
            if src == getattr(self, "_big_for", None):
                pm = QtGui.QPixmap.fromImage(img)
                self.big.set_image(pm)
        elif kind == "status":
            self.status.emit(payload)
        elif kind == "unreadable":
            token, text = payload
            if token == self.load_token:
                self.count_lbl.setText(text)
                self.status.emit(text)
        elif kind == "reading":
            token, n = payload
            if token == self.load_token and self._place():
                self.count_lbl.setText(f"Reading {self._place_name(self._place())}: {n} photos so far...")
        elif kind == "bursts":
            self._bursts_found(*payload)
        elif kind == "entries":
            token, entries, missing = payload
            if token == getattr(self, "load_token", 0):
                for e in entries if self._kw_now else ():      # saved after its sidecar was read
                    e["keywords"] = self._kw_now.get(str(e["path"]), e["keywords"])
                self._kw_now = {}
                self._lost = missing if self.smart() else []
                if self.smart():
                    missing = 0
                elif self.album:                               # removed from it while it was being read
                    entries = [e for e in entries if any(AL.store().has(self.album, f) for f in self._all_files([e]))]
                    self.albums.missing[self.album] = missing
                self._missing = missing
                self.entries = entries
                self.keywords.learn(w for w, _n in KW.count(entries))
                self.refresh()
                self._read_about([e for e in entries if "lens" not in e], True)
                if self._select_next:                          # restored after a crash
                    rows = [i for i, e in enumerate(self.view) if str(e["path"]) in self._select_next]
                    self._select_next = set()
                    self._select_rows(rows)
        elif kind == "about":
            self._about_read(*payload)
        elif kind == "exif":
            path, ex = payload
            self._exif[path] = ex
            sel = self._selected()
            if sel and str(sel[-1]["path"]) == path:
                self._show_selected()
        elif kind == "import_plan":
            self._import_planned(*payload)
        elif kind == "import_done":
            self.importing = 0
            self._import_done(*payload)
        elif kind == "batch_progress":
            i, n, src, err, left = payload
            self.batch_left = left
            self.batch_lbl.setText(f"Developing {i} of {n}: {Path(src).name}" + (f" - failed: {err}" if err else ""))
            self.status.emit(f"Develop selected: {i} of {n} done")
        elif kind == "paste_progress":
            self.status.emit("Pasting the edit: {} of {}".format(*payload))
        elif kind == "paste_done":
            self._paste_done(*payload)
        elif kind == "rename_progress":
            self._working.bar.setValue(payload[0])
        elif kind == "rename_done":
            self._rename_done(*payload)
        elif kind == "keywords_progress":
            self.status.emit("Saving keywords: {} of {}".format(*payload))
        elif kind == "keywords_done":
            self._keywords_done(*payload)
        elif kind == "places":
            token, places, last = payload
            if token == self.load_token:
                for e in self.entries:
                    if str(e["path"]) in places:
                        e.setdefault("place", places[str(e["path"])])      # (not over one given meanwhile)
                self._reading_places = 0 if last else token
                self._refresh_map()
        elif kind == "place_done":
            self._place_done(*payload)
        elif kind == "batch_done":
            self._batch_done(*payload)
        elif kind == "sim_progress":
            i, n = payload
            self.sim_lbl.setText(f"Looking at photo {i} of {n}...")
        elif kind == "sim_done":
            self._similar_done(*payload)
        elif kind == "lenses_unknown":
            self._lenses_found(*payload)
        elif kind == "lenses_set":
            photo_hub().looksChanged.emit(payload)
            self._read_about([e for e in getattr(self, "entries", []) if str(e["path"]) in set(payload)], False)
            self._show_selected()
        elif kind == "import_failed":
            self.importing = 0
            err, done = payload if isinstance(payload, tuple) else (payload, [])
            if done and self._import_opts[1]:             # importing again skips these: tag them now
                LB.tags().set(done, self._import_opts[1])
            self._after_import(sorted({Path(p).parent for p in done}))
            self._find_unknown(self._mains(done), lambda: None)
            self.status.emit(f"Import stopped: {err}" + (f" ({len(done)} photos were copied first)" if done else ""))
            self.notice.emit("Card import stopped", f"{err}" + (f" ({len(done)} photos were copied first)" if done else ""),
                             time.time() - getattr(self, "_import_t0", time.time()), True)

    # ================================================================ tags, ratings, labels
    def _update_items(self, entries):
        for e in entries:
            it = self.items.get(str(e["path"]))
            if it is not None:
                self._look(it, e)
        self._show_selected()
        self.look_page.ratings()
        self.viewChanged.emit()

    # ================================================================ lenses
    def set_lens(self):
        """Ask for the lens of the selected photos, or of all here that don't say it."""
        sel = self._in_view_order(self._selected())
        if sel:
            self._ask_lens([e["path"] for e in sel])
            return
        files = [e["path"] for e in getattr(self, "entries", [])]
        self.status.emit("Looking for photos that don't say their lens...")
        self._find_unknown(files, None)

    def _find_unknown(self, files, then):
        """Which of these don't say their lens? Read in the background, then asked for."""
        def work():
            found = []
            for f in files:
                try:
                    if ML.unknown(f):
                        found.append(f)
                except Exception as e:                       # one odd file must not hide the others
                    core.alog(f"Library: couldn't read the lens of {f}: {e}", "warning")
            self.bridge.message.emit("lenses_unknown", (found, then))
        threading.Thread(target=work, daemon=True, name="library-lenses").start()

    def _lenses_found(self, files, then):
        """then: what follows an import, or None when the user asked."""
        if files:
            self._ask_lens(files, after_import=then is not None)
        elif then is None:
            self.status.emit("Every photo here says its lens.")
        if then is not None:
            then()

    def _ask_lens(self, files, after_import=False):
        d = LensDialog(self, files, self.main, after_import)
        if d.exec() == QtWidgets.QDialog.Accepted and d.photos:
            photos, every = d.photos, []
            for e in getattr(self, "entries", []):           # the JPEG of a pair and the cleaned copies change with it
                if str(e["path"]) in {str(p) for p, _d in photos}:
                    every += [*self._all_files([e]), *e["outputs"]]
            every = list(map(str, every or [p for p, _d in photos]))

            def work():
                try:
                    ML.store().put_photos(photos)
                    self.bridge.message.emit("lenses_set", every)
                    self.bridge.message.emit("status", f"Lens saved for {len(photos)} photo{'s' if len(photos) != 1 else ''}.")
                except Exception as e:
                    core.alog(f"Library: couldn't save the lenses: {e}", "error", exc=True)
                    self.bridge.message.emit("status", f"Couldn't save the lenses: {plain_reason(e)}")
            if after_import:
                work()                                       # cleaning may start next, and needs it
            else:
                threading.Thread(target=work, daemon=True, name="library-lenses").start()
        d.deleteLater()

    def my_lenses(self):
        d = MyLensesDialog(self, self.main)
        d.exec()
        d.deleteLater()
        self._read_about(getattr(self, "entries", []), False)      # (one may have another name now)
        self._show_selected()

    def tag_selected(self):
        self.set_tag(self.tag_box.currentData())

    def _grid_menu(self, pos):
        """Right-click on the photos: set the filter tag of the whole selection."""
        it = self.grid.itemAt(pos)
        if it is not None and not it.isSelected():          # right-click outside the selection: just that one
            self.grid.setCurrentItem(it)
            self.grid.clearSelection()
            it.setSelected(True)
        sel = self._selected()
        if not sel:
            return
        n = len(sel)
        same = {e.get("tag") or "" for e in sel}
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        head = menu.addAction(f"Filter for {n} photo{'s' if n != 1 else ''}:" if n > 1 else "Filter:")
        head.setEnabled(False)
        grp = QtGui.QActionGroup(menu)
        for k, v in LB.FILTERS.items():
            a = menu.addAction(v[0])
            a.setCheckable(True)
            a.setChecked(len(same) == 1 and k in same)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=k: self.set_tag(k))
        if len(same) > 1:
            menu.addSeparator()
            note = menu.addAction("(the selection has mixed filters)")
            note.setEnabled(False)
        menu.addSeparator()
        menu.addAction("Set lens...", self.set_lens)
        menu.addAction("Add keywords...", self.focus_keywords)
        menu.addMenu(self._fill_album_menu(QtWidgets.QMenu("Add to album", menu)))
        if self.album and not self.smart():
            menu.addAction("Remove from this album", self.remove_from_album)
        self._fill_stack_menu(menu, sel)
        menu.addAction(f"Rename {n} photos..." if n > 1 else "Rename...", self.rename_photos)
        menu.addAction("Print...", self.print_photos)
        menu.addMenu(self._fill_send_menu(QtWidgets.QMenu("Send to", menu)))
        menu.addAction("Check for a hotspot...", self.check_hotspot)
        menu.addAction("Learn the lens from these photos...", self.learn_lens)
        menu.addSeparator()
        menu.addAction("Copy edit", self.copy_edit)
        a = menu.addAction(f"Paste edit onto {n} photos..." if n > 1 else "Paste edit...", self.paste_edit)
        a.setEnabled(bool(self.main.develop._clip_settings))
        menu.addAction("Save edit file...", self.edit_files.save_selected)
        self._menu = menu                                      # kept for the self-test
        menu.popup(self.grid.viewport().mapToGlobal(pos))

    def set_tag(self, tag):
        """Set the filter tag (and so the RAW white balance) of every selected photo."""
        sel = self._selected()
        if not sel:
            return
        tag = tag or ""
        LB.tags().set(self._all_files(sel), tag)
        photo_hub().looksChanged.emit(self._all_files(sel))
        for e in sel:
            e["tag"] = tag
        self._update_items(sel)
        self._show_choice()
        core.alog(f"Library: tagged {len(sel)} photos as {tag or 'untagged'}")
        self.status.emit(f"Tagged {len(sel)} photo{'s' if len(sel) != 1 else ''}: {LB.FILTERS[tag][0]}.")

    def tag_changed(self, path, tag):
        """Develop tagged a photo: show it here too."""
        k = os.path.normcase(str(Path(path)))
        hit = [e for e in getattr(self, "entries", []) if k in (os.path.normcase(str(e["path"])),
                                                                 os.path.normcase(str(e["twin"] or "")))]
        for e in hit:
            e["tag"] = tag
        self._update_items(hit)
        self._show_choice()

    def rate(self, n):
        sel = self._selected()
        self.rate_entries(sel, n)
        self._go_on(sel)

    def rate_entries(self, sel, n):
        self._save_in_sidecars(sel, lambda e: {"rating": n})

    def set_label(self, lab, on):
        self._save_in_sidecars(self._selected(), lambda e: {
            "labels": [x for x in LB.LABELS if (on if x == lab else x in e["labels"])]})

    def _save_in_sidecars(self, entries, values):
        """Write a rating or labels beside each photo (and its JPEG) and show them. values(entry)
        gives what to save. Returns the entries saved; a folder that can't be written to (a locked
        card, for example) is reported and changes nothing here."""
        saved, problem = [], None
        for e in entries:
            new = values(e)
            try:
                for f in [e["path"]] + ([e["twin"]] if e["twin"] else []):
                    LB.write_sidecar(f, **new)
            except (OSError, ValueError) as ex:
                problem = problem or f"{Path(e['path']).name}: {plain_reason(ex)}"
                continue
            e.update(new)
            saved.append(e)
        if entries:
            self._update_items(entries)
        if problem:
            n = len(entries) - len(saved)
            self.status.emit(f"Couldn't save that for {n} photo{'s' if n != 1 else ''} ({problem}).")
        return saved

    def toggle_label(self, lab):
        sel = self._selected()
        if sel:
            self.set_label(lab, lab not in sel[-1]["labels"])
            self._go_on(sel)

    # ================================================================ keywords and search
    def focus_search(self):
        self.search.setFocus(Qt.ShortcutFocusReason)
        self.search.selectAll()

    def _search_enter(self):
        """Enter in the search: on to the photos it found."""
        self.refresh()
        if self.grid.count():
            if not self.grid.selectedItems():
                self.grid.setCurrentRow(0)
            self.grid.setFocus(Qt.OtherFocusReason)

    def find_keyword(self, word):
        self.show_box.setCurrentIndex(0)
        self.lens_bar.choice.clear()
        self.search.setText(f'"{word}"' if " " in word else word)
        self.refresh()

    def focus_keywords(self):
        """Ready to type keywords for the selected photos."""
        if not self._selected():
            self.status.emit("Select the photos to give keywords to first.")
            return
        self.kw_section.set_open(True)
        self.keywords.edit.setFocus(Qt.ShortcutFocusReason)
        self._scroll_to_keywords()

    def _scroll_to_keywords(self):
        def go():
            # (ensureWidgetVisible stops at the line being typed in)
            k = self.keywords
            y = k.mapTo(self.panel_area.widget(), QtCore.QPoint(0, 0)).y()
            self.panel_area.ensureVisible(0, y + k.height(), 0, 24)
            self.panel_area.ensureVisible(0, y, 0, 24)
        QtCore.QTimer.singleShot(0, go)

    def change_keywords(self, add=(), remove=()):
        """Add or take away keywords on every selected photo; saved in the background."""
        sel = self._selected()
        if not sel:
            self.status.emit("Select the photos to give keywords to first.")
            return
        photos = [self._all_files([e]) for e in sel]
        self.keywording += len(photos)
        self._kw_jobs.put((photos, list(add), list(remove)))
        if self._kw_thread is None or not self._kw_thread.is_alive():
            self._kw_thread = threading.Thread(target=self._save_keywords, daemon=True, name="library-keywords")
            self._kw_thread.start()

    def _save_keywords(self):
        while True:
            photos, add, remove = self._kw_jobs.get()
            step = max(25, len(photos) // 20)
            try:
                now, failed = KW.edit_many(photos, add, remove, lambda i, n: self.bridge.message.emit(
                    "keywords_progress", (i, n)) if i % step == 0 else None)
            except Exception as e:                     # the next change is still saved
                core.alog(f"Library: saving keywords failed: {e}", "error", exc=True)
                now, failed = {}, [(str(photos[0][0]), str(e))]
            self.bridge.message.emit("keywords_done", (now, failed, len(photos), add, remove))

    def _keywords_done(self, now, failed, n, add, remove):
        self.keywording -= n
        self._kw_now.update(now)
        hit = [e for e in getattr(self, "entries", []) if str(e["path"]) in now]
        for e in hit:
            e["keywords"] = now[str(e["path"])]
        self.keywords.learn(add)
        self._update_items(hit)
        photos = f"{n} photo{'s' if n != 1 else ''}"
        text = f"Added {', '.join(add)} to {photos}." if add else f"Removed {', '.join(remove)} from {photos}."
        if failed:
            text = f"Couldn't save keywords in {len(failed)} file{'s' if len(failed) != 1 else ''}: " \
                   f"{Path(failed[0][0]).name}, {failed[0][1]}" + (" (the others are in the log)." if len(failed) > 1 else ".")
            for f, err in failed:
                core.alog(f"Library: couldn't save keywords for {f}: {err}", "error")
        core.alog(f"Library: keywords +{add} -{remove} on {photos}")
        self.keywords.say(text if failed else "")
        self.status.emit(text)

    # ================================================================ albums
    def _pairs(self):
        return self.pair_chk.isChecked()

    def _show_albums(self):
        self.albums.fill(self.album, self._pairs(), core.load_state().get("library_smart_counts"))

    def _album_opened(self):
        """The controls for what is open now: a folder or an album."""
        self._fill_sorts()
        self.albums.select(self.album)
        self.unalbum_btn.setEnabled(bool(self.album) and not self.smart())
        self.sub_chk.setEnabled(not self.album)

    def open_album(self, id_, own=True):
        """own: a smart album is shown with its own filters, else with the ones chosen now."""
        if not self._album_name(id_):
            return
        self._leave(id_)
        if SA.store().has(id_):
            if not self.smart():
                self._before = self._filters() if own else None
            if own:
                self._set_filters(SA.store().rules(id_))
        self.folder, self.album = None, id_
        core.save_state({"library_album": id_})
        self.tree.setCurrentItem(None)
        self._album_opened()
        self.load_folder()

    def shows_in_album(self, path):
        """Whether the open album holds this photo."""
        if self.smart():
            k = norm(path)
            return any(k in self._keys(e) for e in getattr(self, "entries", []))
        return bool(self.album) and AL.store().has(self.album, path)

    def _album_change(self, fn, *args):
        """Change the albums and show it. Returns (done, what fn returned); a problem is reported."""
        try:
            out = fn(*args)
        except (OSError, ValueError) as e:
            text = str(e) if isinstance(e, ValueError) else f"Couldn't save the albums: {plain_reason(e)}."
            core.alog(f"Library: albums: {text}", "error")
            self.status.emit(text)
            return False, None
        self._show_albums()
        self._update_items(getattr(self, "entries", []))
        return True, out

    def _ask_album_name(self, heading, name="", own=None):
        """A name no other album has, or "" if the user thinks better of it."""
        problem = ""
        while True:
            name, ok = QtWidgets.QInputDialog.getText(self, heading, (problem + "\n\n" if problem else "") + "Name:",
                                                      text=name)
            if not ok:
                return ""
            try:
                if SA.store().find(name):
                    raise ValueError(f"There is already a smart album called '{SA.store().name(SA.store().find(name))}'.")
                return AL.store().free_name(name, own)
            except ValueError as e:
                problem = str(e)

    def new_album(self, files=()):
        """Ask for a name and make an album, with these files in it."""
        name = self._ask_album_name("New album")
        if not name:
            return
        ok, id_ = self._album_change(AL.store().create, name, files)
        if ok:
            n = AL.store().count(id_, self._pairs())
            self.status.emit(f"Made the album {name}" + (f" with {n} photo{'s' if n != 1 else ''}." if n else "."))

    def rename_album(self, id_):
        name = self._ask_album_name("Rename album", AL.store().name(id_), id_)
        if name:
            self._album_change(AL.store().rename, id_, name)

    def delete_album(self, id_):
        name = self._album_name(id_)
        if QtWidgets.QMessageBox.question(self, "Delete album", f"Delete the album '{name}'?\n\nOnly the album goes: "
                                          "its photos stay where they are.") != QtWidgets.QMessageBox.Yes:
            return
        smart = SA.store().has(id_)
        if self.album == id_:
            self._leave(None)
        if not self._album_change((SA if smart else AL).store().delete, id_)[0]:
            return
        if self.album == id_:
            self.load_token = getattr(self, "load_token", 0) + 1       # (it may still be being read)
            self.album, self.entries = None, []
            core.save_state({"library_album": ""})
            self._album_opened()
            self.refresh()
        self.status.emit(f"Deleted the album {name}. Its photos weren't touched.")

    def _in_view_order(self, entries):
        """(the photo clicked last comes last in a selection)"""
        order = {id(e): i for i, e in enumerate(self.view)}
        return sorted(entries, key=lambda e: order.get(id(e), 0))

    def _selected_files(self):
        return self._all_files(self._in_view_order(self._selected()))

    def _drag_selected(self):
        sel = self._selected()
        if sel:
            drag_photos(self.grid, self._selected_files(), len(sel))

    def _fill_album_menu(self, menu):
        """The albums the selected photos can go into; ones that hold them all are ticked."""
        store, files = AL.store(), self._selected_files()
        for id_, name in store.all():
            a = menu.addAction(name.replace("&", "&&"), lambda id_=id_: self.add_to_album(id_, files))
            if all(store.has(id_, f) for f in files):
                a.setCheckable(True)
                a.setChecked(True)
                a.setEnabled(False)
        if menu.actions():
            menu.addSeparator()
        menu.addAction("New album...", lambda: self.new_album(files))
        return menu

    def album_menu(self):
        """Choose an album for the selected photos."""
        if not self._selected():
            self.status.emit("Select the photos to put in an album first.")
            return
        self._popup(self._fill_album_menu(QtWidgets.QMenu(self)), self.album_btn)

    def _popup(self, menu, b):
        """Open a button's menu under it, or at the mouse."""
        self._menu = menu
        shown = not b.visibleRegion().isEmpty()                  # (the panel may be scrolled past it)
        menu.popup(b.mapToGlobal(QtCore.QPoint(0, b.height())) if shown else QtGui.QCursor.pos())

    def add_to_album(self, id_, files):
        ok, new = self._album_change(AL.store().add, id_, files)
        if not ok:
            return
        n, name = len(AL.pairs(new, self._pairs())), AL.store().name(id_)
        self.status.emit(f"Added {n} photo{'s' if n != 1 else ''} to {name}." if n else
                         f"Already in {name}.")
        if new and id_ == self.album:
            self.load_folder()

    def remove_from_album(self):
        """Take the selected photos out of the open album."""
        if self.smart():
            self.status.emit("A smart album fills itself: change its filters to leave photos out.")
            return
        sel, name = self._selected(), AL.store().name(self.album)
        if not self.album or not sel:
            self.status.emit("Select photos in an album first. This only removes them from the album.")
            return
        n = len(sel)
        if n > 1 and QtWidgets.QMessageBox.question(
                self, "Remove from album", f"Remove {n} photos from '{name}'?\n\nThe photos stay in their folders.") \
                != QtWidgets.QMessageBox.Yes:
            return
        files = self._all_files(sel)
        if not self._album_change(AL.store().remove, self.album, files)[0]:
            return
        gone = {str(e["path"]) for e in sel}
        self.entries = [e for e in self.entries if str(e["path"]) not in gone]
        bar_ = self.grid.verticalScrollBar()
        y = bar_.value()
        self.refresh()
        self.grid.doItemsLayout()
        bar_.setValue(y)                                      # stay where the photos were
        self.status.emit(f"Removed {n} photo{'s' if n != 1 else ''} from {name}. "
                         f"{'They are' if n != 1 else 'It is'} still in {'their folders' if n != 1 else 'its folder'}.")

    def remove_missing(self, id_):
        """Forget an album's photos that can't be found, after asking."""
        gone = [f for f in AL.store().photos(id_) if not Path(f).is_file()]
        n = len(AL.pairs(gone, self._pairs()))
        if gone and QtWidgets.QMessageBox.question(
                self, "Photos that can't be found", f"Remove {n} photo{'s' if n != 1 else ''} from "
                f"'{AL.store().name(id_)}'?\n\nIf they are on a drive or card that isn't connected, connect it "
                "instead: they come back by themselves.\n\n" + "\n".join(gone[:5]) + ("\n..." if len(gone) > 5 else "")) \
                != QtWidgets.QMessageBox.Yes:
            return
        if self._album_change(AL.store().remove, id_, gone)[0]:
            self.albums.missing.pop(id_, None)
            if id_ == self.album:
                self.load_folder()

    # ================================================================ smart albums
    def _filters(self):
        """What decides which photos are shown, as the rules of a smart album."""
        names, choice = self.lens_bar.names, self.lens_bar.choice
        i = self.show_box.currentIndex()
        return {"where": "", "show": SA.SHOW[i] if 0 <= i < len(SA.SHOW) else "", "search": self.search.text().strip(),
                "choice": choice.saved(), "names": {v: names[v] for v in choice.on["lens"] if v in names}}

    def _set_filters(self, rules):
        """Show only what fits these rules. (The photos follow when the folder or album is read, or with refresh().)"""
        r = SA.tidy(rules)
        self.show_box.setCurrentIndex(SA.SHOW.index(r["show"]))
        self.search.setText(r["search"])
        self._search_timer.stop()
        self.lens_bar.choice.restore(r["choice"])
        self.lens_bar.names.update(r["names"])

    def _changed(self):
        """Is the open smart album shown with other filters than its own?"""
        id_ = self.smart()
        if not id_:
            return False
        rules = SA.store().rules(id_)
        return self.show_box.currentIndex() >= len(SA.SHOW) or not SA.same(dict(self._filters(), where=rules["where"]), rules)

    def _count_smart(self, n):
        counts = core.load_state().get("library_smart_counts")
        counts = {k: v for k, v in counts.items() if SA.store().has(k)} if isinstance(counts, dict) else {}
        if counts.get(self.album) != n:
            core.save_state({"library_smart_counts": {**counts, self.album: n}})
        self.albums.set_count(self.album, n)

    def new_smart(self):
        """An album that fills itself from the filters as they are now."""
        if self.show_box.currentIndex() >= len(SA.SHOW):
            self.status.emit("A similar-photo search can't be kept in a smart album. Choose something else under Show first.")
            return
        rules = self._filters()
        if self.smart():
            rules["where"] = SA.store().rules(self.album)["where"]
        words = SA.in_words(rules, SHOW)
        d = SmartDialog(self, "New smart album", ", ".join(w.split(": ", 1)[-1] for w in words)[:40] if words else "All photos", rules,
                        self.folder, SHOW)
        done = d.exec() == QtWidgets.QDialog.Accepted
        name, rules = d.name.text(), d.rules()
        d.deleteLater()
        if not done:
            return
        ok, id_ = self._album_change(SA.store().create, name, rules)
        if ok:
            self.open_album(id_)
            self.status.emit(f"Made the smart album {name}. It fills itself every time you open it.")

    def change_smart(self, id_):
        """Another name, or another place to look."""
        store = SA.store()
        d = SmartDialog(self, "Smart album", store.name(id_), store.rules(id_), self.folder, SHOW, own=id_)
        done = d.exec() == QtWidgets.QDialog.Accepted
        name, rules = d.name.text(), d.rules()
        d.deleteLater()
        if done and self._album_change(store.change, id_, name, rules)[0] and id_ == self.album:
            self.load_folder()

    def save_smart(self):
        """The open smart album keeps the filters as they are now."""
        id_ = self.smart()
        if not id_:
            return
        if self.show_box.currentIndex() >= len(SA.SHOW):
            self.status.emit("A similar-photo search can't be kept in a smart album. Choose something else under Show first.")
            return
        rules = dict(self._filters(), where=SA.store().rules(id_)["where"])
        if self._album_change(SA.store().change, id_, None, rules)[0]:
            self.refresh()
            self.status.emit(f"{SA.store().name(id_)} now has these filters.")

    def use_filters(self, id_):
        """A smart album's filters on the folder or album that is open."""
        if self._place() and not self.smart():
            self._set_filters(SA.store().rules(id_))
            self.albums.select(self.album)
            self.refresh()

    # ================================================================ stacks
    def _stack_change(self, fn, *args):
        """Change the stacks. Returns (done, what fn returned); a problem is reported."""
        kept = ST.store().kept()
        try:
            out = fn(*args)
        except OSError as e:
            core.alog(f"Library: stacks: {plain_reason(e)}", "error")
            self.status.emit(f"Couldn't save the stacks: {plain_reason(e)}.")
            return False, None
        if fn != ST.store().put_back and ST.store().kept() != kept:
            self._stack_undo.append(kept)
            del self._stack_undo[:-20]
        self.unstack_undo_btn.setVisible(bool(self._stack_undo))
        return True, out

    def _refold(self, entries=()):
        """Show the photos again with their stacks; these are selected after it, or the top of the closed stack they are in."""
        ids = {e["stack"]["id"] for e in entries if e.get("stack")} | {self._stack_of(e) for e in entries}
        paths = {str(e["path"]) for e in entries}
        self.refresh()
        rows = [i for i, e in enumerate(self.view) if str(e["path"]) in paths
                or (e.get("stack") and not e["stack"]["open"] and e["stack"]["id"] in ids)]
        if entries and not self.looking():
            self._select_rows(rows)
            if rows:
                self.grid.scrollToItem(self.grid.item(rows[0]))

    def _stack_of(self, e):
        got = ST.store().place(*filter(None, self._keys(e))) if len(ST.store()) else None
        return got and got[0]

    def stack_selected(self):
        sel, files = self._in_view_order(self._selected()), []
        for e in sel:
            s = e.get("stack")
            files += ST.store().files(s["id"]) if s and not s["open"] else self._all_files([e])      # a closed one comes along
        if len(sel) < 2:
            self.status.emit("Select the photos to stack first (Ctrl+click or Shift+click).")
            return
        ok, ids = self._stack_change(ST.store().make, [files])
        if ok and ids:
            self.look["stacks"] or self.set_look("stacks", True)
            self.open_stacks -= set(ids)
            self._refold(sel[:1])
            self.status.emit(f"Stacked {len(AL.pairs(files))} photos. Click the number on the stack to open it.")

    def unstack(self):
        sel = self._selected()
        ids = {self._stack_of(e) for e in sel if not (e.get("stack") and e["stack"]["open"] and e["stack"]["at"])} - {None}
        out = [e for e in sel if self._stack_of(e) and self._stack_of(e) not in ids]
        if not ids and not out:
            self.status.emit("Select a stack first.")
            return

        def change():
            files = [f for i in ids for f in ST.store().files(i)] + self._all_files(out)
            ST.store().take_out(files)
        if self._stack_change(change)[0]:
            self._refold(sel)
            self.status.emit(f"Took {len(ids)} stack{'s' if len(ids) != 1 else ''} apart." if ids else
                             f"Took {len(out)} photo{'s' if len(out) != 1 else ''} out of {'their' if len(out) != 1 else 'its'} stack.")

    def stack_top(self):
        sel = self._selected()
        if len(sel) != 1 or not self._stack_of(sel[0]):
            self.status.emit("Open a stack and select the photo to put on top first.")
        elif self._stack_change(ST.store().put_on_top, self._all_files(sel))[0]:
            self._refold(sel)
            self.status.emit(f"{Path(sel[0]['path']).name} is on top of its stack now.")

    def toggle_stack(self, e):
        """Open or close the stack of a photo."""
        s = e.get("stack")
        if s:
            self.open_stacks ^= {s["id"]}
            self._refold([e])

    def toggle_selected_stacks(self):
        sel = [e for e in self._selected() if e.get("stack")]
        ids = {e["stack"]["id"] for e in sel}
        if not ids:
            self.status.emit("Select a stack first.")
            return
        self.open_stacks = self.open_stacks - ids if ids <= self.open_stacks else self.open_stacks | ids
        self._refold(sel)

    def toggle_stacks(self):
        """Open all stacks that are shown here, or close them if they are all open."""
        ids = {e["stack"]["id"] for e in self.view if e.get("stack")}
        if not ids:
            self.status.emit("There are no stacks here.")
            return
        self.open_stacks = self.open_stacks - ids if ids <= self.open_stacks else self.open_stacks | ids
        self._refold(self._selected())

    def select_stack(self):
        """Open the selected stacks and select all their photos, for what is to be done to every one of them."""
        ids = {e["stack"]["id"] for e in self._selected() if e.get("stack")}
        self.open_stacks |= ids
        self.refresh()
        self._select_rows([i for i, e in enumerate(self.view) if e.get("stack") and e["stack"]["id"] in ids])

    def _fill_stack_menu(self, menu, sel):
        stacks = {e["stack"]["id"]: e["stack"] for e in sel if e.get("stack")}
        if len(sel) > 1:
            menu.addAction(f"Stack {len(sel)} photos", self.stack_selected)
        if stacks:
            one = len(stacks) == 1
            if len(sel) == 1 and sel[0]["stack"]["at"]:
                menu.addAction("Put on top of the stack", self.stack_top)
            menu.addAction(("Close" if all(s["open"] for s in stacks.values()) else "Open") + (" the stack" if one else " the stacks"),
                           self.toggle_selected_stacks)
            menu.addAction(f"Select all photos of the stack{'' if one else 's'}", self.select_stack)
            menu.addAction("Unstack", self.unstack)

    def stack_bursts(self):
        """Stack the open photos that were taken right after one another. Their times are read in the background."""
        entries = [e for e in getattr(self, "entries", []) if Path(e["path"]).suffix.lower() not in H.VIDEO_EXTS]
        if self.bursting or not entries:
            self.stack_lbl.setText("Still looking for bursts." if self.bursting else "Open a folder or album with photos first.")
            return
        self.bursting = True
        self.burst_btn.setEnabled(False)
        self.stack_lbl.setText("Looking for bursts...")
        gap, free = self.gap_box.currentData(), [(e, self._all_files([e])) for e in entries if not self._stack_of(e)]

        def work():
            groups, err = [], ""
            try:
                photos = []
                for e, files in free:
                    taken, camera = LV.taken_with(files)        # (not a file's own date: copies made together have the same)
                    photos.append((files, taken, (files[0].parent, camera)))
                groups = ST.bursts(photos, gap)
            except Exception as ex:
                core.alog(f"Library: looking for bursts failed: {ex}", "error", exc=True)
                err = plain_reason(ex)
            self.bridge.message.emit("bursts", (groups, len(free), err))
        threading.Thread(target=work, daemon=True, name="library-bursts").start()

    def _bursts_found(self, groups, n, err):
        self.bursting = False
        self.burst_btn.setEnabled(True)
        if err or not groups:
            self.stack_lbl.setText(f"Couldn't finish: {err}" if err else f"No bursts among {n} photo{'s' if n != 1 else ''}.")
            return
        # (one may have been stacked by hand meanwhile)
        groups = [g for g in groups if not any(ST.store().of(f) for files in g for f in files)]
        self._make_stacks([[f for files in g for f in files] for g in groups])

    def _make_stacks(self, groups):
        ok, ids = self._stack_change(ST.store().make, groups)
        if not ok:
            self.stack_lbl.setText("The stacks couldn't be saved.")
            return
        self.look["stacks"] or self.set_look("stacks", True)
        n = sum(len(AL.pairs(ST.store().files(i))) for i in ids)
        text = f"Made {len(ids)} stack{'s' if len(ids) != 1 else ''} of {n} photos."
        self.stack_lbl.setText(text)
        self.status.emit(text)
        core.alog(f"Library: made {len(ids)} stacks of {n} photos")
        self._refold(self._selected())

    def stack_similar(self):
        """Each set of the last similar-photo search becomes a stack."""
        byname = {str(e["path"]): e for e in getattr(self, "entries", [])}
        chosen, groups = {str(e["path"]) for e in self._selected()}, []
        for g in self.sim_groups:
            names = [str(d["path"]) for d in g if str(d["path"]) in byname]
            names.sort(key=lambda p: p not in chosen)
            groups.append(self._all_files([byname[p] for p in names]))
        if groups:
            if self.show_box.currentText().startswith("Similar photos"):
                self.show_box.setCurrentIndex(0)
            self._make_stacks(groups)
            self.sim_lbl.setText(self.stack_lbl.text())

    def undo_stacks(self):
        if self._stack_undo and self._stack_change(ST.store().put_back, self._stack_undo[-1])[0]:
            self._stack_undo.pop()
            self.unstack_undo_btn.setVisible(bool(self._stack_undo))
            self.stack_lbl.setText("The stacks are as they were before.")
            self._refold(self._selected())

    # ================================================================ renaming
    def _can_rename(self):
        """Renaming waits for work that may be using the photos."""
        busy = self.main.busy_tasks()                   # (this also saves the edit open in Develop)
        if busy:
            self.status.emit(f"Photos can't be renamed while Unveil is busy: {busy[0][0]}.")
        return not busy

    # ================================================================ sending photos to other lists
    def _fill_send_menu(self, menu):
        clean, maps = self.main.clean, self.main.settings_tab.maplearn
        menu.setToolTipsVisible(True)
        for name, tip, n, fn in (
                ("Check for a hotspot", "Clean tab. For photos of a plain, evenly lit target", len(clean.hotspot.files),
                 lambda: self._send_to_page(clean.hotspot)),
                ("Learn a lens", "Clean tab. For ordinary photos, 8 or more at each aperture", len(clean.learn.files),
                 lambda: self._send_to_page(clean.learn)),
                ("Light leaks", "Clean tab. For RAW photos taken with the lens cap on", len(clean.leak.files),
                 lambda: self._send_to_page(clean.leak)),
                ("Hot-pixel map training", "Settings tab. For ordinary photos, or dark frames taken with the cap on",
                 len(maps.photos), self._send_to_map)):
            menu.addAction(name + (f"  ({n} in the list)" if n else ""), fn).setToolTip(tip)
        return menu

    def send_menu(self):
        """Choose which list the selected photos are added to."""
        if not self._selected():
            self.status.emit("Select the photos to send first.")
            return
        self._popup(self._fill_send_menu(QtWidgets.QMenu(self)), self.send_btn)

    def _send_to_page(self, panel):
        files = [e["path"] for e in self._in_view_order(self._selected())
                 if Path(e["path"]).suffix.lower() not in H.VIDEO_EXTS]
        n = self.main.clean.send_to(panel, files)
        if n is None:
            self.status.emit(f"{panel.TITLE} is busy in the Clean tab. Send the photos when it has finished.")
        else:
            self._sent(n, len(files), len(panel.files), f"Clean > {panel.PAGE}")

    def _send_to_map(self):
        maps = self.main.settings_tab.maplearn
        files = self._selected_files()                       # the JPEG of a pair too: JPEGs have a map of their own
        n = maps.add_photos(files)
        maps.set_open(True)
        self._sent(n, len(files), len(maps.photos), "Settings > Hot-pixel map training")

    def _sent(self, n, asked, total, where):
        if not total:
            self.status.emit(f"{where} can't use {'these files' if asked != 1 else 'this file'}.")
            return
        rest = asked - n
        self.status.emit((f"Sent {n} file{'s' if n != 1 else ''} to {where}, {total} in the list." if n
                          else f"Nothing new for {where}, {total} in the list.")
                         + (f" {rest} left out: already there, or not usable for it." if n and rest else ""))

    def learn_lens(self):
        """Learn the lens's hotspot and dark corners from the selected ordinary photos."""
        self.check_hotspot(LearnDialog)

    def check_hotspot(self, window=HotspotDialog):
        """Measure the lens's infrared hotspot on the selected photos of a plain target."""
        files = [e["path"] for e in self._selected() if Path(e["path"]).suffix.lower() not in H.VIDEO_EXTS]
        d = window(self, files)
        d.exec()
        if d.made:
            self.main.develop.flats_changed()
        d.deleteLater()

    def rename_photos(self):
        sel = self._selected()
        if not sel:
            self.status.emit("Select the photos to rename first.")
            return
        if not self._can_rename():
            return
        order = {id(e): i for i, e in enumerate(self.view)}
        sel.sort(key=lambda e: order.get(id(e), 0))
        d = RenameDialog(self, sel)
        if d.exec() == QtWidgets.QDialog.Accepted and self._can_rename():
            self._run_rename(d.plan["rows"], False)

    def undo_rename(self):
        if self._renames and self._can_rename():
            self._run_rename(self._renames.pop(), True)

    def _run_rename(self, rows, undoing):
        """Rename in the background, behind a small window that keeps the photos from being used."""
        self.renaming = len(rows)
        for name in ("viewer", "show_window"):          # Compare and the slideshow know the photos by their old names
            try:
                if getattr(self, name, None) is not None:
                    getattr(self, name).close()
            except RuntimeError:                        # closed already
                pass
        self._working = Working(self, "Giving the old names back..." if undoing else "Renaming...", len(rows))
        self._working.show()
        step = max(1, len(rows) // 100)

        def work():
            try:
                res = RN.run(rows, lambda i, n: self.bridge.message.emit("rename_progress", (i, n))
                             if i % step == 0 else None)
            except Exception as e:
                core.alog(f"Library: renaming failed: {e}", "error", exc=True)
                res = {"moved": {}, "photos": 0, "failed": [("the photos", plain_reason(e))], "problems": [], "undo": []}
            self.bridge.message.emit("rename_done", (res, undoing))
        threading.Thread(target=work, daemon=False, name="rename").start()

    def _rename_done(self, res, undoing):
        self.renaming = 0
        self._working.end()
        n, failed = res["photos"], res["failed"]
        photos = f"{n} photo{'s' if n != 1 else ''}"
        text = f"{photos} {'have their' if n != 1 else 'has its'} old name{'s' if n != 1 else ''} back." if undoing \
            else f"Renamed {photos}."
        if failed:
            text += f" {len(failed)} couldn't be renamed: {failed[0][0]}, {failed[0][1]}" + \
                (" (the others are in the log)." if len(failed) > 1 else ".")
        if res["problems"]:
            text += f" Couldn't update {', '.join(res['problems'])}."
        for a, b in res["moved"].items():
            core.alog(f"Library: renamed {a} -> {Path(b).name}")
        for name, why in failed:
            core.alog(f"Library: couldn't rename {name}: {why}", "error")
        if res["undo"] and not undoing:
            self._renames.append(res["undo"])
            del self._renames[:-10]
        self.unrename_btn.setVisible(bool(self._renames))
        if res["moved"]:
            self._renamed(res["moved"])
        self.batch_lbl.setText(text)
        self.status.emit(text)

    def _renamed(self, moved):
        """Photos have other names now, {old path: new path}: every list in the window follows."""
        new = lambda p: type(p)(moved.get(str(p), p)) if p else p
        self.thumbs.renamed(moved)
        self.large.renamed(moved)
        for e in getattr(self, "entries", []):
            e.update(path=new(e["path"]), twin=new(e["twin"]), outputs=[new(o) for o in e["outputs"]],
                     edited=[new(o) for o in e["edited"]])
            e.pop("_find", None)
        self._stack_undo.clear()                        # (they know the old names)
        self.unstack_undo_btn.hide()
        self.sim = {moved.get(p, p): v for p, v in self.sim.items()}
        for g in self.sim_groups:
            for d in g:
                d["path"] = new(d["path"])
        self._exif = {moved.get(p, p): v for p, v in self._exif.items()}
        self._sigs.clear()
        self._pastes = [type(done)({moved.get(p, p): v for p, v in done.items()}) for done in self._pastes]
        self._place_undo = [([[new(f) for f in files] for files in photos], {moved.get(f, f): p for f, p in before.items()})
                            for photos, before in self._place_undo]
        for tab in (self.main.clean, self.main.review, self.main.develop, self.main.combine,
                    self.main.settings_tab.maplearn):
            tab.photos_renamed(moved)
        photo_hub().looksChanged.emit([*moved, *moved.values()])
        self.refresh()                                  # at once, with the same photos selected
        self.load_folder()

    # ================================================================ the map
    def mapped(self):
        """Whether the map is shown in place of the thumbnails."""
        return self.middle.currentWidget() is self.map_page

    def looking(self):
        """Whether one large photo or a few are shown in place of the thumbnails."""
        return self.middle.currentWidget() is self.look_page

    def show_map(self, on):
        self.show_view("map" if on else "grid")

    def show_view(self, name):
        """"grid", "one" (a large photo), "few" (a few side by side) or "map"."""
        page, was = self.look_page, self.looking()
        if name in ("one", "few"):
            sel = self._in_view_order(self._selected())
            if was:                                       # from one to the other: the same photos
                photos, only, e = page.photos, page.only is not None, page.photos[page.at]
            else:
                only = len(sel) > 1
                photos = sel if only else self.view
                e = photos[0] if only else sel[0] if sel else photos[0] if photos else None
            if e is None:
                self.status.emit("There are no photos to show here.")
                self.bottom.show_view(self._view_name())
                return
            self.middle.setCurrentWidget(page)
            page.open(name == "one", photos, next(i for i, x in enumerate(photos) if x is e), only)
            self.select_photo(e)
            page.setFocus(Qt.OtherFocusReason)
        else:
            self.middle.setCurrentWidget(self.map_page if name == "map" else self.grid)
        self.map_btn.setChecked(name == "map")
        self.bottom.show_view(name)
        if name == "map":
            self._refresh_map()
            self.map_page.map.setFocus(Qt.OtherFocusReason)
        elif name == "grid":
            sel = self.grid.selectedItems()
            if sel:
                self.grid.scrollToItem(sel[0])
            self.want_timer.start()
            self.grid.setFocus(Qt.OtherFocusReason)
            if was:
                self._show_selected()                     # the panel's own picture

    def _view_name(self):
        return "map" if self.mapped() else ("one" if self.look_page.one else "few") if self.looking() else "grid"

    def select_photo(self, e):
        """Select just this one."""
        it = self.items.get(str(e["path"]))
        if it is not None:
            self.grid.setCurrentItem(it, QtCore.QItemSelectionModel.ClearAndSelect)

    def _rows(self, entries):
        at = {id(e): i for i, e in enumerate(self.view)}
        return [at[id(e)] for e in entries if id(e) in at]

    def _refresh_map(self):
        """Show the places of the photos in view; those not known yet are read first, in the background."""
        if not self.mapped():
            return
        entries = getattr(self, "entries", [])
        todo = [(str(e["path"]), self._all_files([e])) for e in entries if "place" not in e]
        token = getattr(self, "load_token", 0)
        if todo and self._reading_places != token:
            self._reading_places = token
            threading.Thread(target=self._read_places, args=(token, todo), daemon=True, name="library-places").start()
        self.map_page.show_photos([e.get("place") for e in self.view], [Path(e["path"]).name for e in self.view],
                                  self._rows(self._selected()), str(self._place()), bool(todo))

    def _read_places(self, token, todo):
        found, t0 = {}, time.time()
        for path, files in todo:
            if token != self.load_token:
                return                                    # another folder was opened
            try:
                found[path] = PL.of_photo(files)
            except Exception as e:                        # one odd file must not hide the others
                core.alog(f"Library: couldn't read the place of {path}: {e}", "warning")
                found[path] = None
            if time.time() - t0 > 1:
                self.bridge.message.emit("places", (token, found, False))
                found, t0 = {}, time.time()
        self.bridge.message.emit("places", (token, found, True))

    def _map_wants(self, rows):
        for i in reversed(rows):
            if i < len(self.view):
                e = self.view[i]
                self.loader.want(str(e["path"]), (e["twin"], *e["outputs"]))

    def _select_rows(self, rows, add=False):
        g = self.grid
        g.blockSignals(True)
        if not add:
            g.clearSelection()
        for i in rows:
            g.item(i).setSelected(True)
        if rows:
            g.setCurrentItem(g.item(rows[0]), QtCore.QItemSelectionModel.NoUpdate)
        g.blockSignals(False)
        self._show_selected()
        self._pf_timer.start()

    def _map_pick(self, rows, add):
        """A pin was clicked; with Ctrl or Shift its photos join the selection, or leave it."""
        if add and rows and all(self.grid.item(i).isSelected() for i in rows):
            gone = set(rows)
            rows, add = [i for i in range(self.grid.count()) if self.grid.item(i).isSelected() and i not in gone], False
        self._select_rows(rows, add)

    def _select_without_place(self):
        rows = [i for i, e in enumerate(self.view) if not e.get("place")]
        self._select_rows(rows)
        self.status.emit(f"Selected {len(rows)} photo{'s' if len(rows) != 1 else ''} without a place.")

    def set_place(self, place):
        """Give the selected photos this (latitude, longitude), or take away the one given by hand."""
        sel = [e for e in self._selected() if place or (e.get("place") or (0, 0, False))[2]]
        self._save_places([self._all_files([e]) for e in sel], lambda _f: place, "put" if place else "removed")

    def undo_place(self):
        if self._place_undo and not self.placing:
            photos, before = self._place_undo.pop()
            self._save_places(photos, before.get, "undone")

    def _save_places(self, photos, place_of, what):
        if not photos:
            return
        if self.placing:
            self.status.emit("The last change of place is still being saved.")
            return
        self.placing = len(photos)

        def work():
            try:
                res = PL.put_many(photos, place_of)
            except Exception as e:
                core.alog(f"Library: saving places failed: {e}", "error", exc=True)
                res = {}, {}, [(str(photos[0][0]), str(e))]
            self.bridge.message.emit("place_done", (*res, photos, what))
        threading.Thread(target=work, daemon=True, name="library-place").start()

    def _place_done(self, now, before, failed, photos, what):
        self.placing = 0
        for e in getattr(self, "entries", []):
            if str(e["path"]) in now:
                e["place"] = now[str(e["path"])]
        bad = {f for f, _e in failed}
        done = [[f for f in files if str(f) not in bad] for files in photos]
        done = [files for files in done if files]
        if what != "undone" and done:
            self._place_undo.append((done, before))
            del self._place_undo[:-10]
        self.map_page.undo_btn.setVisible(bool(self._place_undo))
        n = len(done)
        text = {"put": f"Put {n} photo{'s' if n != 1 else ''} on the map.",
                "removed": f"Took away the place of {n} photo{'s' if n != 1 else ''}.",
                "undone": f"{n} photo{'s have their' if n != 1 else ' has its'} old place back."}[what]
        if failed:
            text = f"Couldn't save the place in {len(failed)} file{'s' if len(failed) != 1 else ''}: " \
                   f"{Path(failed[0][0]).name}, {failed[0][1]}" + (" (the others are in the log)." if len(failed) > 1 else ".")
            for f, err in failed:
                core.alog(f"Library: couldn't save the place of {f}: {err}", "error")
        core.alog(f"Library: place {what} for {n} photos")
        self.status.emit(text)
        self._refresh_map()

    # ================================================================ people
    def show_people(self):
        """The People window, for the photos that are open here."""
        place = self._place()
        files = [e["path"] for e in getattr(self, "entries", []) if Path(e["path"]).suffix.lower() not in H.VIDEO_EXTS]
        self.people_window = w = PeopleDialog(self, self.people, files, self._place_name(place) if place else "")
        w.showPhotos.connect(self.find_keyword)
        w.changed.connect(self._people_changed)
        w.exec()
        w.deleteLater()

    def _people_done(self, text, warn):
        self._people_changed()
        self.status.emit(text)
        self.notice.emit("People", text, time.time() - self.people.t0, warn)

    def _people_changed(self):
        """Names were given or taken away: the search and the details follow."""
        names_in = PP.store().names_in if PP.is_on() else lambda _files: []
        for e in getattr(self, "entries", []):
            e["people"] = names_in(self._all_files([e]))
        self._show_albums()
        self._update_items(getattr(self, "entries", []))

    # ================================================================ similar photos
    def find_similar(self):
        entries = [e for e in getattr(self, "entries", []) if Path(e["path"]).suffix.lower() not in H.VIDEO_EXTS]
        if self.sim_busy or len(entries) < 2:
            if len(entries) < 2:
                self.sim_lbl.setText("Open a folder with at least two photos first.")
            return
        self.sim_busy = True
        self.sim_btn.setEnabled(False)
        strict = self.sim_box.currentText()
        byname = {str(e["path"]): e for e in entries}
        sigs, folder = self._sigs, self._place()

        def key(p):
            try:
                st = os.stat(p)
                return f"{p}|{st.st_size}|{int(st.st_mtime)}"
            except OSError:
                return p

        def work():
            t0 = time.time()
            try:
                keyed = {key(p): p for p in byname}
                groups = LB.similar_groups(list(keyed), lambda k: RU.load_rgb(keyed[k], LB.SIM_SIDE), strict,
                                           progress=lambda i, n: self.bridge.message.emit("sim_progress", (i, n))
                                           if i % 10 == 0 or i == n else None, sigs=sigs)
                for g in groups:
                    for d in g:
                        d["path"] = keyed[d["path"]]
                self.bridge.message.emit("sim_done", (folder, groups, len(byname), time.time() - t0, ""))
            except Exception as ex:
                self.bridge.message.emit("sim_done", (folder, [], len(byname), time.time() - t0, str(ex)))

        threading.Thread(target=work, daemon=True, name="library-similar").start()

    def _similar_done(self, folder, groups, n, secs, err):
        self.sim_busy = False
        self.sim_btn.setEnabled(True)
        if folder != self._place():
            self.sim_lbl.setText(f"The search was for {self._place_name(folder)}. Click Find to search here.")
            return
        if err:
            self.sim_lbl.setText(f"Couldn't finish: {err}")
            return
        self.sim_groups = groups
        self.sim = {str(d["path"]): (gi, d["best"]) for gi, g in enumerate(groups) for d in g}
        extra = sum(len(g) - 1 for g in groups)
        self.sim_keep_btn.setEnabled(bool(groups))
        self.sim_stack_btn.setEnabled(bool(groups))
        if groups:
            self.sim_lbl.setText(f"{len(groups)} set{'s' if len(groups) != 1 else ''} of similar photos among {n} "
                                 f"({extra} could go), {secs:.0f} s. Shown grouped, sharpest first; pick a "
                                 f"different keeper by selecting it before 'Reject all but...'.")
            self.show_box.setCurrentText("Similar photos (last search)")
            self.search.clear()
            self.lens_bar.choice.clear()
        else:
            self.sim_lbl.setText(f"No similar photos among {n} ({secs:.0f} s).")
        core.alog(f"Library: similar-photo search found {len(groups)} sets in {n} photos")
        self.refresh()

    def reject_similar(self):
        if not self.sim_groups:
            return
        chosen = {str(e["path"]) for e in self._selected()}
        byname = {str(e["path"]): e for e in getattr(self, "entries", [])}
        losers = []
        for g in self.sim_groups:
            names = [str(d["path"]) for d in g]
            picked = [p for p in names if p in chosen]
            keep = set(picked) if picked else {names[0]}
            losers += [byname[p] for p in names if p not in keep and p in byname and byname[p]["rating"] >= 0]
        if not losers:
            self.sim_lbl.setText("Nothing to reject - the others are already rejected.")
            return
        ans = QtWidgets.QMessageBox.question(
            self, "Reject similar photos",
            f"Rate {len(losers)} photo{'s' if len(losers) != 1 else ''} 'rejected', keeping one per set?\n\n"
            "Nothing is deleted or moved: it's a rating in the .xmp sidecar (Darktable reads it too), and "
            "Clear under Rating takes it back.")
        if ans != QtWidgets.QMessageBox.Yes:
            return
        saved = self._save_in_sidecars(losers, lambda e: {"rating": -1})
        failed = len(losers) - len(saved)
        self.sim_lbl.setText(f"Rejected {len(saved)} photos, kept one per set."
                             + (f" {failed} couldn't be saved." if failed else ""))
        core.alog(f"Library: rejected {len(saved)} similar photos")

    # ================================================================ hand-offs
    def compare(self):
        n = len(self._selected())
        if n < 2:
            self.status.emit("Select two or more photos to compare (Ctrl+click or Shift+click).")
            return
        self.view_large()
        if n > CP.MOST:
            self.status.emit(f"Comparing the first {CP.MOST} of the {n} selected photos.")

    def view_large(self, full_screen=False):
        """The selected photos in a window of their own: one, or side by side."""
        sel = self._selected()
        if not sel:
            self.status.emit("Select a photo first.")
            return
        self.viewer = CP.open_viewer(self, self._in_view_order(sel), self.view, self.rate_entries, self.openInDevelop.emit, full_screen)

    def slideshow(self):
        """The selected photos one after the other; with one or none selected, all that are shown,
        from the selected one on."""
        sel = self._selected()
        ids = {id(e) for e in sel}
        if len(sel) > 1:
            photos = [e for e in self.view if id(e) in ids]
        elif all(e["rating"] < 0 for e in self.view):       # looking through the rejected ones
            photos = list(self.view)
        else:
            photos = [e for e in self.view if e["rating"] >= 0 or id(e) in ids]
        start = next((i for i, e in enumerate(photos) if id(e) in ids), 0)
        if not photos:
            self.status.emit("There are no photos to show here.")
            return
        self.show_window = SS.open_slideshow(self, photos, start)
        if len(sel) < 2:
            self.show_window.ended.connect(self._after_slideshow)

    def _after_slideshow(self, entry):
        """Select the photo the slideshow stopped at."""
        it = self.items.get(str(entry["path"]))
        if it is not None:
            self.grid.setCurrentItem(it)
            self.grid.scrollToItem(it)

    def open_develop(self):
        sel = self._selected()
        if sel:
            self.openInDevelop.emit(str(sel[-1]["path"]))

    def show_in_folder(self):
        sel = self._selected()
        if not sel:
            return
        p = sel[-1]["path"]
        if os.name == "nt":
            import subprocess
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            from .settings_tab import open_folder
            open_folder(p.parent)

    def send_gimp(self):
        sel = self._selected()
        files = []
        for e in sel:
            tifs = [o for o in e["edited"] + e["outputs"] if o.suffix.lower() in (".tif", ".tiff", ".png", ".jpg")]
            files.append(str(tifs[0] if tifs else e["path"]))
        if files:
            self.sendToGimp.emit(files)

    def print_photos(self):
        from . import printing as PR
        self.main.develop.flush_settings()                     # the open photo's edit counts as it is now
        order = {str(e["path"]): i for i, e in enumerate(self.view)}
        self.main.printing.open(*PR.items(sorted(self._selected(), key=lambda e: order[str(e["path"])])))

    def clean_selected(self):
        """Queue the selected photos for cleaning, one set per filter tag so each
        gets the RAW white balance for its filter."""
        sel = self._selected()
        if not sel:
            return
        cleanable = {f for e in sel for f in (e["path"], e["twin"]) if f and Path(f).suffix.lower() in core.CLEANABLE_EXTS}
        if not cleanable:
            self.status.emit("Clean can't be used on this kind of photo yet." if len(sel) == 1 else
                             "Clean can't be used on these kinds of photos yet.")
            return
        clean = self.main.clean
        base = clean.settings()
        if not base.get("output"):
            QtWidgets.QMessageBox.information(self, "Clean", "Set the output folder in the Clean tab first.")
            return
        n_cleaned = sum(1 for e in sel if e["outputs"])
        has_raw = any(H.is_raw(Path(f)) for e in sel for f in [e["path"]] + ([e["twin"]] if e["twin"] else []))
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("Clean selected")
        lay = QtWidgets.QVBoxLayout(d)
        info = QtWidgets.QLabel()
        info.setWordWrap(True)
        lay.addWidget(info)
        raw_only = QtWidgets.QCheckBox("RAW files only (skip the JPEG of RAW+JPEG pairs and other JPEGs)")
        raw_only.setToolTip("A filter's white balance only changes RAW files; JPEGs would come out the same")
        raw_only.setVisible(has_raw)
        again = QtWidgets.QCheckBox(f"Clean again the {n_cleaned} already cleaned - replaces their cleaned copies "
                                    "(originals are never touched)")
        again.setVisible(n_cleaned > 0)
        again.setChecked(not base.get("skip_existing"))
        lay.addWidget(raw_only)
        lay.addWidget(again)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Add to queue")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)

        def groups_now():
            groups = {}
            for e in sel:
                files = [f for f in (e["path"], e["twin"]) if f in cleanable]
                if raw_only.isChecked():
                    files = [f for f in files if H.is_raw(Path(f))]
                if files:
                    wb = LB.wb_for(next((f for f in files if H.is_raw(Path(f))), files[0]), e["tag"])
                    groups.setdefault((e["tag"], wb), []).extend(str(f) for f in files)
            return groups

        def describe():
            lines = []
            for (tag, wb), files in groups_now().items():
                lines.append(f"{len(files)} files ({LB.FILTERS.get(tag, ('Not tagged',))[0]}) - RAW white balance: "
                             f"{wb or base.get('raw_wb')}")
            info.setText("Add to the Clean queue:\n\n" + ("\n".join(lines) or "(nothing)") +
                         f"\n\nOutput: {base.get('output')}\nOther settings as in the Clean tab.")
        raw_only.toggled.connect(describe)
        describe()
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        groups = groups_now()
        if not groups:
            return
        for (tag, wb), files in groups.items():
            s = dict(base)
            if wb:
                s["raw_wb"] = wb
            if LB.gamut_for(tag) == "clip":           # NDVI is measured from the plain colours
                s["soft_gamut"] = False
            if n_cleaned:
                s["skip_existing"] = not again.isChecked()
            job = core.make_job(s, files)
            clean.runner.add_job(job)
        clean.refresh_queue()
        core.alog(f"Library: queued {sum(len(f) for f in groups.values())} files in {len(groups)} sets"
                  f"{' (RAW only)' if raw_only.isChecked() else ''}{' (clean again)' if n_cleaned and again.isChecked() else ''}")
        self.status.emit(f"Added {len(groups)} set{'s' if len(groups) != 1 else ''} to the Clean queue - "
                         "run it from the Clean tab.")

    # ================================================================ batch develop
    # ================================================================ copying edits between photos
    def copy_edit(self):
        """Hold the clicked photo's Develop settings, for pasting here or in Develop."""
        sel = self._selected()
        if not sel:
            self.status.emit("Select a photo first.")
            return
        dev = self.main.develop
        dev.flush_settings()
        path, own = BT.source_for(sel[-1])
        if own is None:
            self.status.emit(f"{Path(sel[-1]['path']).name} has no edit yet: open it in Develop first.")
            return
        dev.hold_settings({k: v for k, v in own.items() if k not in ("path", "when")}, path)
        self.status.emit(f"Copied the edit of {Path(path).name}. Select the photos to give it to and click "
                         "'Paste edit...'.")

    def paste_edit(self, sel=None):
        from . import edit_copy as EC
        from .develop_panels import PasteDialog
        sel = self._selected() if not isinstance(sel, list) else sel
        dev = self.main.develop
        if self.pasting:
            self.status.emit("The last paste is still running.")
            return
        if not dev._clip_settings:
            self.status.emit("Copy an edit first: select a photo you have edited and click 'Copy edit'.")
            return
        dev.flush_settings()
        source = dev._clip_settings
        todo = EC.targets(sel, dev._clip_path)
        if not todo:
            self.status.emit("Select the photos to give the edit to first." if not sel else
                             "That is the photo the edit comes from: select other photos.")
            return
        d = PasteDialog(self, dev._clip_name, source, len(todo), sum(1 for t in todo if t[2]))
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        parts = d.parts()
        self.pasting = len(todo)
        self.paste_btn.setEnabled(False)
        core.alog(f"Library: pasting the edit of {dev._clip_name} onto {len(todo)} photos ({', '.join(parts)})")

        def work():
            step = max(1, len(todo) // 20)
            res = EC.paste(todo, source, parts, lambda i, n: self.bridge.message.emit("paste_progress", (i, n))
                           if i % step == 0 else None)
            self.bridge.message.emit("paste_done", (res, len(todo)))
        threading.Thread(target=work, daemon=False, name="paste-edit").start()

    def _paste_done(self, res, n):
        from . import edit_copy as EC
        self.pasting = 0
        self.paste_btn.setEnabled(True)
        done = res["done"]
        text = f"Pasted the edit onto {len(done)} photo{'s' if len(done) != 1 else ''}."
        if res["same"]:
            text += f" {res['same']} already had it."
        labels = {p[0]: p[1].lower() for p in EC.PARTS}
        for part, k in res["left"].items():
            text += f" {k} kept without the {labels[part]}: placed for a photo of another size."
        if res["failed"]:
            text += f" {len(res['failed'])} failed - see the log."
            for p, err in res["failed"]:
                core.alog(f"Library: couldn't paste onto {p}: {err}", "error")
        self.batch_lbl.setText(text)
        self.status.emit(text)
        if done:
            self.pasted(done)

    def pasted(self, done):
        """These photos have another edit, {photo: (before, after)}: show it, and offer to undo it."""
        self._pastes.append(done)
        del self._pastes[:-10]
        self._edits_changed({p: after for p, (_b, after) in done.items()})
        self._show_unpaste()

    def undo_paste(self):
        from . import edit_copy as EC
        if not self._pastes or self.pasting or self.edit_files.busy:
            return
        self.main.develop.flush_settings()
        back, kept = EC.take_back(self._pastes.pop())
        text = f"{len(back)} photo{'s have their' if len(back) != 1 else ' has its'} own edit back."
        if kept:
            text += f" {len(kept)} edited again since then {'were' if len(kept) != 1 else 'was'} left as {'they are' if len(kept) != 1 else 'it is'}."
        self.batch_lbl.setText(text)
        self.status.emit(text)
        core.alog(f"Library: undid a paste ({len(back)} photos, {len(kept)} kept)")
        self._edits_changed(back)
        self._show_unpaste()

    def _show_unpaste(self):
        self.unpaste_btn.setVisible(bool(self._pastes))
        if self._pastes:
            self.unpaste_btn.setText("Undo edit file" if isinstance(self._pastes[-1], Given) else "Undo paste")

    def _edits_changed(self, now):
        """These photos ({path: edit or None}) have another edit: Develop, the marks and thumbnails follow."""
        self.main.develop.settings_written(now)
        photo_hub().looksChanged.emit(list(now))

    def _mark_edited(self, paths):
        """Show which of these photos have an edit now (also after a change in Develop)."""
        if not paths:
            return
        norm = lambda p: os.path.normcase(os.path.abspath(str(p)))
        keys = {norm(p) for p in paths}
        hit = []
        for e in getattr(self, "entries", []):
            files = [f for f in (e["path"], e["twin"], *e["outputs"]) if f]
            if keys & {norm(f) for f in files}:
                dev = any(DS.exists(f) for f in files)
                if dev != e["dev"]:
                    e["dev"] = dev
                    hit.append(e)
        if hit:
            self._update_items(hit)

    def batch_dialog(self, sel=None, mode=None):
        sel = self._selected() if sel is None else sel
        if not sel:
            QtWidgets.QMessageBox.information(self, "Develop selected", "Select some photos first "
                                              "(Ctrl+A selects every photo shown).")
            return
        if self.batch_left:
            QtWidgets.QMessageBox.information(self, "Develop selected", "A batch is already running.")
            return
        dev = self.main.develop
        dev.flush_settings()
        current = dev._snapshot()
        d = BatchDialog(self, len(sel), current, BT.RAW_ENGINES.get(current.get("engine")) == "darktable", mode,
                        dev._mark_photo)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        o = d.options()
        core.save_state({"batch_develop": {k: o[k] for k in ("mode", "fmt", "copy_wb", "tag_wb", "skip", "quality",
                                                             "size")}})
        EO.save(o["export"])
        dev.choices.set_options(o["export"])
        ext = BT.SAVE_FORMATS[o["fmt"]]
        todo, left = BT.plan(sel, current, o["mode"], o["copy_wb"], o["tag_wb"], o["out_dir"], ext, o["skip"],
                             BT.SIZES.get(o["size"], 0), o["export"])
        msg = [f"{len(todo)} photo{'s' if len(todo) != 1 else ''} will be developed into {o['out_dir']}."]
        if left["exists"]:
            msg.append(f"{left['exists']} already saved with that look - skipped.")
        if left["same"]:
            msg.append(f"{left['same']} left out: the RAW or JPEG of a photo that is developed already.")
        if left["no_settings"]:
            msg.append(f"{left['no_settings']} have no saved settings of their own - skipped.")
        if not todo:
            QtWidgets.QMessageBox.information(self, "Develop selected", "\n".join(msg))
            return
        looks = sorted({BT.look_slug(s) for _, s, _ in todo})
        msg.append("Looks: " + ", ".join(looks[:6]) + (" ..." if len(looks) > 6 else ""))
        if any(BT.RAW_ENGINES.get(s.get("engine")) == "darktable" for _, s, _ in todo):
            msg.append("Some RAW files use Darktable: about 8 s each"
                       + (f", {o['workers']} at a time." if o["workers"] > 1 else "."))
        if not EO.plain(o["export"]):
            msg.append("Saved with: " + EO.describe(o["export"]) + ".")
        msg.append("Original photos are never changed.")
        if QtWidgets.QMessageBox.question(self, "Develop selected", "\n\n".join(msg)) != QtWidgets.QMessageBox.Yes:
            return
        mp = core.load_settings().get("map")
        mp = mp if mp and Path(mp).is_file() else None
        dt = dev.darktable() if any(BT.RAW_ENGINES.get(s.get("engine")) == "darktable" for _, s, _ in todo) else None
        self.batch_stop.clear()
        self.batch_left = len(todo)
        self.batch_btn.setEnabled(False)
        self.batch_stop_btn.setEnabled(True)
        self._batch_out = o["out_dir"]
        self._batch_t0 = time.time()
        core.alog(f"Batch develop: {len(todo)} photos -> {o['out_dir']} ({o['mode']}, {o['fmt']})")
        n = len(todo)

        self._batch_unsure = unsure = []

        def work():
            done, failed = BT.develop_many(
                todo, mp, dt, self.batch_stop,
                lambda i, n_, src, err: self.bridge.message.emit("batch_progress", (i, n_, str(src), err, n_ - i)),
                workers=o["workers"], quality=o["quality"], long_edge=BT.SIZES.get(o["size"], 0),
                options=o["export"], unsure=unsure)
            self.bridge.message.emit("batch_done", (done, failed, n))
        threading.Thread(target=work, daemon=True, name="batch-develop").start()

    def _batch_stop(self):
        self.batch_stop.set()
        self.batch_stop_btn.setEnabled(False)
        self.batch_lbl.setText("Stopping after the photo being developed...")

    def _batch_done(self, done, failed, n):
        self.batch_left = 0
        self.batch_btn.setEnabled(True)
        self.batch_stop_btn.setEnabled(False)
        stopped = len(done) + len(failed) < n
        text = f"Developed {len(done)} of {n} photos" + (" (stopped)" if stopped else "") + \
            (f", {len(failed)} failed - see the log" if failed else "") + "."
        odd = len(getattr(self, "_batch_unsure", ()))
        if odd:
            text += f" {odd} {'has' if odd == 1 else 'have'} masks that may be wrong - see the log."
        self.batch_lbl.setText(text + f" Saved in {getattr(self, '_batch_out', '')}")
        self.status.emit(text)
        core.alog(f"Batch develop: {text}")
        self.notice.emit("Develop selected stopped" if stopped else "Develop selected finished",
                         text + f"\nSaved in {getattr(self, '_batch_out', '')}",
                         time.time() - getattr(self, "_batch_t0", time.time()), bool(stopped or failed))
        if done:
            self.load_folder()                    # show the new 'edited' marks

    # ================================================================ card import
    def import_dialog(self):
        cards = LB.card_folders()
        dest = core.load_state().get("import_dest") or str(Path(self._default_root()) / "Unprocessed")
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("Import from memory card")
        d.resize(620, 480)
        lay = QtWidgets.QVBoxLayout(d)
        lay.addWidget(QtWidgets.QLabel("Camera folders found on cards (tick the ones to import):"))
        lst = QtWidgets.QListWidget()
        for c in cards:
            try:
                n = len(LB.list_media(c))
            except OSError:
                n = 0
            it = QtWidgets.QListWidgetItem(f"{c}   ({n} photo{'s' if n != 1 else ''} and videos)")
            it.setData(Qt.UserRole, str(c))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if n else Qt.Unchecked)
            lst.addItem(it)
        if not cards:
            lst.addItem("No memory card with a DCIM folder found - insert the card and try again, "
                        "or add a folder below.")
        lay.addWidget(lst, 1)
        lay.addWidget(button("Add another folder...", lambda: self._add_import_folder(lst)))
        dest_edit = QtWidgets.QLineEdit(dest)
        lay.addWidget(hbox(QtWidgets.QLabel("Copy into"), dest_edit,
                           button("Browse...", lambda: self._pick_dir(dest_edit))))
        tag_box = QtWidgets.QComboBox()
        for k, v in LB.FILTERS.items():
            tag_box.addItem(v[0], k)
        lay.addWidget(hbox(QtWidgets.QLabel("Tag the new photos as"), tag_box, None))
        queue_chk = QtWidgets.QCheckBox("Then add the new photos to the Clean queue")
        queue_chk.setChecked(True)
        lay.addWidget(queue_chk)
        lay.addWidget(hint("Photos keep their camera folder (e.g. 123NCD90). A photo already in your folders "
                           "(same size and content, whatever its name) is skipped. Nothing on the card is "
                           "changed or deleted."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Check for new photos")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        srcs = [lst.item(i).data(Qt.UserRole) for i in range(lst.count())
                if lst.item(i).data(Qt.UserRole) and lst.item(i).checkState() == Qt.Checked]
        dest = dest_edit.text().strip()
        if not srcs or not dest:
            return
        core.save_state({"import_dest": dest})
        self._import_opts = (dest, tag_box.currentData(), queue_chk.isChecked())
        self.status.emit("Looking for new photos on the card...")

        def work():
            try:
                todo, dup = LB.plan_import(srcs, dest, progress=lambda i, n, name: (i % 20 == 0) and
                                           self.bridge.message.emit("status", f"Comparing {i} of {n} ({name})..."))
                self.bridge.message.emit("import_plan", (todo, dup))
            except Exception as e:
                core.alog(f"Library: import check failed: {e}", "error", exc=True)
                self.bridge.message.emit("status", f"Import check failed: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _add_import_folder(self, lst):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder to import")
        if d:
            it = QtWidgets.QListWidgetItem(d)
            it.setData(Qt.UserRole, d)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            lst.addItem(it)

    def _pick_dir(self, edit):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Copy into", edit.text())
        if d:
            edit.setText(d)

    def _import_planned(self, todo, dup):
        if not todo:
            QtWidgets.QMessageBox.information(self, "Import", f"Nothing new: all {len(dup)} photos are already "
                                                              "in your folders.")
            self.status.emit("Import: nothing new.")
            return
        size = sum(f.stat().st_size for f, _ in todo) / 1e9
        folders = sorted({d.parent.name for _, d in todo})
        if QtWidgets.QMessageBox.question(
                self, "Import", f"Copy {len(todo)} new photo{'s' if len(todo) != 1 else ''} ({size:.1f} GB) into "
                f"{', '.join(folders)}?\n{len(dup)} already in your folders will be skipped.") \
                != QtWidgets.QMessageBox.Yes:
            return
        self.import_stop.clear()
        self.importing = len(todo)
        self._import_t0 = time.time()

        def work():
            done = []
            try:
                LB.copy_files(todo, progress=lambda i, n, name: self.bridge.message.emit(
                    "status", f"Copying {i + 1} of {n} ({name})..."), stop=self.import_stop, done=done)
                self.bridge.message.emit("import_done", (done, len(dup)))
            except Exception as e:
                core.alog(f"Library: import failed: {e}", "error", exc=True)
                self.bridge.message.emit("import_failed", (plain_reason(e), list(done)))
        threading.Thread(target=work, daemon=True).start()

    def _import_done(self, done, ndup):
        dest, tag, queue_it = self._import_opts
        core.alog(f"Library: imported {len(done)} files into {dest} ({ndup} duplicates skipped)")
        if tag:
            LB.tags().set(done, tag)
            photo_hub().looksChanged.emit(done)
        msg = f"Imported {len(done)} photo{'s' if len(done) != 1 else ''} ({ndup} already there skipped)."
        self.notice.emit("Card import finished", msg, time.time() - getattr(self, "_import_t0", time.time()), False)
        folders = sorted({p.parent for p in done})
        self._after_import(folders)
        self.status.emit(msg)
        self._find_unknown(self._mains(done), lambda: self._queue_import(done, tag, msg) if queue_it else None)

    @staticmethod
    def _mains(files):
        """Without the JPEGs of RAW+JPEG pairs."""
        by = {}
        for f in map(Path, files):
            by.setdefault(f.parent, []).append(f)
        return [main for fs in by.values() for main, _twin in LB.pair_up(fs)]

    def _queue_import(self, done, tag, msg):
        """The imported photos go to the Clean queue once their lens is known."""
        done = [f for f in done if Path(f).suffix.lower() in core.CLEANABLE_EXTS]
        if done:
            clean = self.main.clean
            s = clean.settings()
            if s.get("output"):
                if LB.gamut_for(tag) == "clip":
                    s["soft_gamut"] = False
                groups = {}
                for f in done:
                    groups.setdefault(LB.wb_for(f, tag), []).append(str(f))
                for wb, files in groups.items():
                    clean.runner.add_job(core.make_job(dict(s, raw_wb=wb) if wb else s, files))
                clean.refresh_queue()
                msg += " Added to the Clean queue."
            else:
                msg += " (Set the Clean output folder to queue them.)"
        self.status.emit(msg)

    def _after_import(self, folders):
        """Show the folders the import made or added to: re-read the tree from disk
        and open the first one (also after an import that stopped part-way)."""
        if folders and not self._inside_root(folders[0]):
            # imported outside the library: the import folder joins the library
            dest = Path(getattr(self, "_import_opts", (folders[0].parent,))[0])
            self.add_root(str(dest))
        self.refresh_folders(select=folders[0] if folders else None)
        if folders:
            self.lens_bar.choice.clear()                   # the new photos are to be seen
            self._before = None
            self.open_folder(folders[0])
        else:
            self.load_folder()
