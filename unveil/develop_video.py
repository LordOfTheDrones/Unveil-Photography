"""Videos in the Develop tab: moving through one, cutting it and saving it."""
from __future__ import annotations

import copy
import threading
import time
from pathlib import Path

from PySide6 import QtWidgets

from . import core
from . import video as V
from .core import C
from ir_files import plain_reason


class VideoPart:
    """Part of DevelopTab (develop_tab.py), which holds the state these methods work on."""

    # ================================================================ videos
    def _video_mode(self, on):
        self.vid_row.setVisible(on)
        self._size_allowed()
        for sec in (self.sec_spots, self.sec_dust, self.sec_flat, self.sec_crop, self.sec_lens):
            sec.setEnabled(not on)
            sec.setToolTip("Spots, crop and lens correction are for photos (Detail, masks and the look work on "
                           "videos)" if on else "")
        if on:
            self.toggle_spot_tool(False)
            if self.crop_mode:
                self._leave_crop_mode(reprep=False)
        self.fmt_box.setEnabled(not on)
        self.fmt_box.setToolTip("Videos are saved as MP4 (H.264)" if on else "")
        if self._video_stop is None:
            self.save_btn.setText("Save video as..." if on else "Save as...")

    def _vid_label(self, pos):
        m = self.src_info.get("video") or {}
        fps = m.get("fps") or 24
        s = pos / fps
        self.vid_lbl.setText(f"{int(s // 60)}:{s % 60:04.1f}  (frame {pos + 1} of {m.get('frames', 0)})")

    def _cur_path(self):
        return str(Path(self.src_info["path"])) if getattr(self, "src_info", None) else ""

    def trim(self):
        """[first, last] frame to save of the open video, or None for all of it."""
        return self._trims.get(self._cur_path()) if self.is_video() else None

    def _set_trim(self, which):
        if not self.is_video():
            return
        n = (self.src_info.get("video") or {}).get("frames", 0)
        key = self._cur_path()
        if which is None:
            self._trims.pop(key, None)
        else:
            t = list(self._trims.get(key) or [0, max(0, n - 1)])
            t[which] = self.vid_slider.value()
            if t[0] > t[1]:                          # start after the end (or the other way): move the other
                t[1 - which] = t[which]
            self._trims[key] = t
        self._show_trim()
        self.autosave_timer.start()
        self.undo_timer.start()

    def _show_trim(self):
        t = self.trim()
        m = (self.src_info.get("video") or {}) if getattr(self, "src_info", None) else {}
        fps = m.get("fps") or 24
        if not t:
            self.trim_lbl.setText("")
            self.trim_clear_btn.setEnabled(False)
            return
        f = lambda k: f"{int(k / fps // 60)}:{k / fps % 60:04.1f}"
        self.trim_lbl.setText(f"saves {f(t[0])}-{f(t[1] + 1)} ({(t[1] - t[0] + 1) / fps:.1f} s)")
        self.trim_clear_btn.setEnabled(True)

    def _vid_slider_moved(self, pos):
        if self.is_video():
            self._vid_label(pos)
            if not self.vid_slider.isSliderDown():
                self.vid_timer.start()              # clicks and arrow keys: show it after a pause

    def _seek(self, pos):
        """Show another frame of the video (settings stay as they are)."""
        if not self.is_video():
            return
        self.vid_timer.stop()
        self.seek_token += 1
        token, path = self.seek_token, self.src_info["path"]

        def work():
            try:
                img = V.read_frame(path, pos)
                self.bridge.message.emit("video_frame", (token, pos, img))
            except Exception as e:
                core.alog(f"Develop: couldn't read frame {pos} of {path}: {e}", "warning")
                self.bridge.message.emit("render_error", e)
        threading.Thread(target=work, daemon=True).start()

    def _show_video_frame(self, token, pos, img):
        if token != self.seek_token or not self.is_video() or img.shape != self.src.shape:
            return
        self.src = self.base = self.base_lc = img
        self._lc_key = None
        self.src_info["frame"] = pos
        self.src_ver += 1
        self.levels = {}
        self.request(True)

    def _save_video_dialog(self):
        src = Path(self.src_info["path"])
        look = self._look_slug()
        stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
        out = core.load_settings().get("output")
        out_dir = Path(out) / "Color" if out else src.parent
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            out_dir = src.parent
        ff = V.ffmpeg()
        ext = V.out_suffix(src, ff)
        if not ff:
            self.status.emit("ffmpeg isn't set up (Settings tab): the video will be saved without sound.")
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save video with this look",
                                                     str(out_dir / f"{stem}_{look}{ext}"),
                                                     f"Video (*{ext});;All files (*)")
        if not f:
            return
        if Path(f).resolve() in (src.resolve(), Path(self.src_info.get("original") or src).resolve()):
            QtWidgets.QMessageBox.critical(self, "Save", "Choose a different name - the video itself is never "
                                                         "overwritten.")
            return
        steps = C.build_steps(self._eff_params(self.params), self.action_steps)
        ctx, params = self._ctx(steps), copy.deepcopy(self.params)
        self._saving = f
        self._video_stop = threading.Event()
        stop = self._video_stop
        self.save_btn.setText("Stop video export")
        self.gimp_btn.setEnabled(False)
        core.alog(f"Develop: saving video {src} -> {f}")
        n = (self.src_info.get("video") or {}).get("frames", 0)
        trim = self.trim()
        if trim:
            n = trim[1] - trim[0] + 1
        self.status.emit(f"Saving the video ({n} frames)...")

        def work():
            t0 = time.time()
            try:
                ctx.update(V.video_context(src, params))
                note = V.export(src, f, steps, ctx, stop=stop, trim=trim,
                                progress=lambda d, n_: self.bridge.message.emit("video_progress", (d, n_, t0)))
                self.bridge.message.emit("video_saved", (f, note, time.time() - t0))
            except Exception as e:
                core.alog(f"Develop: video save failed: {e}", "error", exc=True)
                self.bridge.message.emit("video_saved", (f, f"failed: {plain_reason(e, src)}", time.time() - t0))
        threading.Thread(target=work, daemon=True, name="video-export").start()

    def _video_saved(self, f, note, secs):
        self._saving = None
        self._video_stop = None
        self.save_btn.setEnabled(True)
        self.gimp_btn.setEnabled(True)
        self._video_mode(self.is_video())
        if note == "stopped":
            self.status.emit("Video export stopped - nothing was saved.")
        elif note.startswith("failed"):
            self.status.emit(f"Saving the video {note} - details in the log.")
        else:
            self.status.emit(f"Saved {Path(f).name} ({secs:.0f} s) in {Path(f).parent}" + (f" - {note}" if note else ""))
        core.alog(f"Develop: video {f}: {note or 'saved'} in {secs:.1f}s")
        if note == "stopped":
            self.notice.emit("Video export stopped", "Nothing was saved.", secs, True)
        elif note.startswith("failed"):
            self.notice.emit("Video export failed", f"{Path(f).name}: {note}", secs, True)
        else:
            self.notice.emit("Video export finished", f"Saved {Path(f).name}" + (f" - {note}" if note else ""),
                             secs, False)

    def send_to_gimp(self):
        """Save this photo with its look as a 16-bit TIFF in <output>/GIMP and open it in GIMP."""
        self.flush_settings()
        if self.src is None:
            QtWidgets.QMessageBox.information(self, "GIMP", "Open a photo first.")
            return
        if not self._noise_settled("Send to GIMP"):
            return
        src = Path(self.src_info["path"])
        look = self._look_slug()
        stem = src.stem[:-6] if src.stem.endswith("_clean") else src.stem
        out = core.load_settings().get("output")
        out_dir = Path(out) / "GIMP" if out else src.parent / "GIMP"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.status.emit(f"Can't make the folder {out_dir}: {plain_reason(e)}.")
            return
        ext = ".ora" if self.layers_chk.isChecked() else ".tif"
        f = out_dir / f"{stem}_{look}{ext}"
        if f.resolve() == src.resolve():
            f = out_dir / f"{stem}_{look}_2{ext}"
        job = self._save_job()
        job["legend"] = False                     # GIMP gets just the photo
        self.gimp_btn.setEnabled(False)
        self._saving = str(f)

        def work():
            try:
                self._write(job, f, src)
                self.bridge.message.emit("to_gimp", str(f))
            except Exception as e:
                core.alog(f"Develop: send to GIMP failed: {e}", "error", exc=True)
                self.bridge.message.emit("save_error", e)
        self.status.emit("Saving a 16-bit TIFF for GIMP...")
        threading.Thread(target=work, daemon=True).start()
