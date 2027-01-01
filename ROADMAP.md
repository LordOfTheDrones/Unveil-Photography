# Unveil roadmap

What is planned to close the gaps with [Lightcraft IR](https://github.com/irchrome/lightcraft), from reading both programs' code in December 2026. Nothing here is started unless it says so. Sizes are rough: **S** a contained change, **M** touches several parts, **L** a project of its own.

Stages go in order, one pull request per item. "Beyond" marks items Lightcraft IR doesn't have yet either.

## Already closed

- Strong infrared colours keep their gradients in Develop, and wider Temperature / Tint (#1)
- Undo and redo, look previews on your own photo, filmstrip, and a tool strip instead of one long column (#2)

## Stage 1: Finish infrared colour

- [x] Temperature and Tint follow the colours you see after a channel swap. Saved edits keep their look. (S-M)
- [x] Save your own RAW white balance per camera and filter, from a grey card or foliage, and use it when a photo is tagged. Today the filter values come from a Nikon D90 only. (M)
- [x] Clean and Combine keep strong colours the way Develop does. (M)

Needs: RAW files per camera and filter, ideally with a grey card shot.

## Stage 2: See infrared colour while browsing

- [x] Thumbnails in the Library, Review and filmstrip show your edit, or a quick look for the filter tag, instead of the camera's red JPEG. (M, beyond)
- [x] Compare two or more photos side by side with linked zoom, and a full-screen view. (M)

Needs: a folder of mixed infrared RAWs, some edited.

## Stage 3: Hotspots

- [x] Pick the flat field automatically from camera, lens, aperture and filter tag. (S, 1.33)
- [x] Manual hotspot correction for photos without calibration shots: size, brightness and colour, with a button that measures the colour from the photo. (M, beyond)
- [x] Hotspot checker: tell from test shots at several apertures how strong a lens and filter's hotspot is, and from which aperture. (M, beyond, 1.33)
- [x] Learn a lens and filter's hotspot from ordinary photos, without test shots. (M, beyond, 1.34)
- [ ] Learn a lens from the same scene photographed at several apertures on a tripod: the scene cancels out, so the brightness gets as reliable as the colour. (M, beyond)
- [x] Send photos from the Library to the hotspot, lens and hot-pixel lists. (S, beyond, 1.37)
- [x] Infrared light leaks in the camera or lens: find them on photos taken with the lens cap on. (M, beyond, 1.38)
- [x] Take a light leak out of photos, with maps made from lens-cap shots. (M, beyond, 1.39)
- [x] Cleaning takes out hot pixels, hotspot and light leak in one go, for the photos that need it, and says which photos can train the maps. (L, beyond, 1.39)
- [x] Your own lenses, for those a camera doesn't recognise: asked for after an import, with a search for a profile, and each learned by itself. (M, beyond, 1.40)
- [x] Cleaning takes off a hotspot without a flat field for the exact zoom position and aperture, by measuring how much of the nearest one is in the photo. (M, beyond, 1.41)
- [ ] Take the hotspot out of DNGs too when cleaning. A trial in the RAW data came close to what TIFFs get. (M, beyond)
- [ ] Hot-pixel maps that know the exposure time, so that weak hot pixels in long exposures are taken off instead of guessed. (M-L, beyond)
- [ ] Without a map: find hot pixels from 1% too bright instead of 3% in long exposures, and fill them in from all neighbours. (S, beyond)
- [x] Hotspot cleaning checked on ordinary outdoor photos (f/3.5 to f/22), and changed so that dark things in the middle don't stay blue. (M, asked for by Nemo, 1.46)
- [ ] The same for the automatic flat field in Develop, as a choice: it still divides, so that saved edits keep their look. (M)

Needs: test shots of an evenly lit target, three each at f/4, f/8, f/11, f/16 and f/22 with one lens, zoom setting and filter; for light leaks, an ordinary long exposure that shows one.

## Stage 4: Missing editing controls

- [x] Point curve and per-channel curves (M)
- [x] Colour grading wheels, and picking a single colour to adjust (M)
- [x] Vignette, defringe, and grain and halation as sliders (S-M)
- [x] Amount slider for looks (S)
- [x] A look for each mask, blended where masks meet, with mask presets and a colour for grey infrared (L, asked for by Nemo, beyond, 1.48)
- [x] Aerochrome: skin protection and separate foliage control (M)
- [x] Paint where skin protection applies, so clothes and doors near skin colour keep the look (S-M, beyond)
- [x] Black and white straight from the sensor data, for more detail in monochrome infrared (L)
- [x] Paint over an area to fill it from its surroundings, without AI (M-L)

## Stage 5: Workflow

- [x] Saved versions of an edit, and a history list that survives closing the photo (M)
- [x] Apply an edit to many photos without exporting them, choosing which settings to copy (M)
- [x] Keywords on one or many photos, and text search in the Library (M)
- [x] Albums (M)
- [x] Batch rename (M)
- [x] Keywords that other programs saved inside a JPEG or in `DSC_0001.xmp`, and keywords in exported files (S-M)
- [x] Keywords inside CR3 and HEIC files, and star ratings that other programs saved inside a photo or in `DSC_0001.xmp` (S)
- [x] Clean: Stop works at once, and only finished photos are saved and counted. (S, asked for by Nemo, 1.51.1)
- [x] Clean: a log with pictures that shows what is being cleaned, how far it is and what was done to each photo. (M, asked for by Nemo, 1.51.1)
- [x] Clean: a choice to keep the computer awake while it works. (S, asked for by Nemo, 1.51.1)
- [x] Clean: fine detail stays in photos with little noise. (S, asked for by Nemo, 1.52)
- [x] Open HEIC and HIF photos, Canon's 10-bit HDR ones too: Library, Review, Develop, Combine (M, 1.50)
- [ ] HEIC and HIF, later: clean them (hot pixels, hotspot), open them in the phone app, and use the extra brightness of an HDR photo for an HDR export (M)
- [x] Export: colour space, sharpening, watermark and metadata choices (M)
- [x] Customisable shortcuts (S-M)
- [x] After a crash of Unveil or the computer, offer to restore the open work in the tabs (M, 1.26)
- [ ] Restore, later: windows that were open on top of the tabs (Print, Rename, People), the zoom, and going on by itself with cleaning or developing that was cut off (M)
- [x] Filter the Library by lens and filter tag: a search that finds them, and toggles to show or hide each lens and filter, also combined; sorting by date, filter, lens and rating. (M, asked for by Nemo, 1.42)
- [x] The Library works like Darktable's and Lightcraft's: adjustable thumbnails with clickable stars and marks, headings, a bar with rating, order and size, browsing by date, buttons for camera, stars, label, aperture, focal length and ISO, a second order, going on after a rating, and side panels that hide. (L, asked for by Nemo, 1.44)
- [x] As in Darktable and Lightcraft: albums that fill themselves from saved filters (smart albums), also to use as saved sets of filter buttons on any folder (M, 1.49)
- [x] Stacks of photos that belong together, such as bursts, opened and closed with a click (M, 1.49)
- [ ] Library, later: stacks of brackets by their exposure, sent to Combine in one go; smart albums with dates that move along, such as the last 30 days (M)
- [x] The Library shows one large photo or, for culling, 2 to 6 side by side in place of the thumbnails; the arrow keys, ratings and linked zoom go along to the next photo (M, asked for by Nemo, 1.45)
- [ ] Library, later: search by value, such as iso:>800 or rating:3; undo for ratings and labels; Darktable's keys for the photo under the mouse (M)

## Optional extras

Not part of the parity goal. Kept here so they aren't lost; no order or date.

- [x] Develop's filmstrip follows the Library: its order, filters, search and albums; stars, filter tags, adjustable size, and the next photo decoded ahead (M, asked for by Nemo, 1.43)
- [ ] Albums: put an album's photos in your own order by dragging
- [x] MIDI controller support
- [x] Slideshow
- [x] Maps: photos where they were taken, and placing photos by hand (M)
- [ ] Maps, later: places from a GPS track (GPX) by the time a photo was taken, a "No place" choice under Show, and hand-given places in exported files
- [x] Print: photos per page, sizes, captions, sharpening for paper, paper profiles, or a PDF
- [x] HDR display and export
- [x] Red-eye correction, also for pupils that glow in infrared (S)

## Skins

- [x] Skins: neutral greys from black to white besides Unveil's own colours, and what is behind the photo, in a list at the top right of the window (1.23)
- [ ] Your own skin: choose the greys and the highlight colour yourself (S)
- [ ] A key that goes through the colours behind the photo (S)

## start-up check and self-test

Built in 1.21. Only Pythons the AI features can't run on get the warning; 3.11 to 3.14 start as usual.

- [x] Python version check when Unveil starts: warn when Python 3.13 isn't installed, or Unveil isn't running on it. If it is installed, a screen offers two choices: restart in Python 3.13 for the AI features, or go on with the current Python with the AI features and their menu switched off. (M)
- [x] Self-test in the background, or hidden, the first time Unveil has fully opened, instead of in a window of its own, with a pop-up that shows its progress and says when it is done (M)
- [x] Self-test on your own photos: choose a folder with about 10 photos (RAW and JPEG pairs, one at high ISO, one with sky, portraits of two or more people), and it also runs what it can of the Windows checklist on copies of them: RAW noise reduction, masks, blemishes, People, copying edits, HDR export, renaming, albums, map places, printing to PDF, and finding Darktable and GIMP. The photos stay on the computer. How results look, paper, HDR screens, MIDI controllers and dragging with the mouse stay manual. (M)
- [ ] Self-test, later: more of the Windows checklist on your own photos, such as skin protection, red eyes and the slideshow (M)

## Later: a tidier program folder and a real installer

On a branch of its own, once the open pull requests are merged, because it moves files that they change.

- [x] Rename `Install.bat` to `Install_Unveil.bat` (S)
- [x] Put the Python scripts (`ir_*.py`) in a sub-folder, `engine`, so that the folder shows mainly what the user needs (M)
  - Shortcuts, `Start_Unveil.bat`, the GIMP plugin and `install.sh` must keep working, and so must saved settings and edits.
  - Someone who unpacks an update over an old folder keeps the old scripts: those mustn't be used by mistake, and setup should offer to clear them away, as it does with the old `Install.bat`.
- [x] An installer with a window of its own instead of a command prompt: what it will do, choices to tick (Python 3.13, ffmpeg, Darktable, GIMP, shortcuts), progress, and a Start Unveil button at the end (L). Made with PowerShell and WPF, which every Windows 10 and 11 has.
- [x] Update from inside Unveil (Settings > Updates): look on GitHub for a newer version, change between stable, preview, single features and released versions, and go back, with settings, edits and logs kept (M, asked for by Nemo, 1.53)
- [ ] Updates, later: download only the files that changed instead of all 25 MB, and replace libraries that are in use (S)
- [ ] Setup, later: offer to put Unveil in a folder of its own, so that it doesn't stay in Downloads, and an uninstaller in Windows' list of programs (M)
- [ ] A signed setup program, put off for now (M)
  - Signing: Windows already warns about the unsigned `Install.bat`. Batch files can't be signed, a built setup program can. SignPath Foundation signs open-source projects for free if they accept them (needs a release, a signing policy on the project page, an uninstaller, and only open-source parts); Azure Artifact Signing is about $10 a month, for individuals only in the USA and Canada. Either way the warnings can go on until enough people have installed it. Only the Microsoft Store has none from the start. (Checked December 2026.)

## Later: a tool to edit all the wording

For a pass over the wording of the whole program, by hand.

- [x] A web page on the user's own computer that lists all the text in Unveil (buttons, labels, tips, messages, setup) by window, with search, a box to edit each one, and a quick picture of how it looks in the program (L)
  - The pictures come from the real window, drawn without a screen as in the tests, at 1500 x 1000 and 1100 x 760, so that text that no longer fits is seen at once.
  - The changes go back into the code from a list that can be looked through first. Parts that are filled in, such as a number or a file name, must stay whole, and the page warns when one is missing.
  - Text that isn't only wording is left out or marked: names that are saved in edits and settings, such as looks and choices. The tests that look for a changed text have to change with it.
  - Built in 1.29.0: `tools/Edit_wording.bat`. The texts stay in the code. `python tools/wording/edit_wording.py --put LIST` puts a saved list in, and names what is left to do by hand.
- [ ] Not in it yet: the text of the Android app and of `install.sh` (S)
- [ ] To be decided: move the texts to one file, which would also make translations possible (L)

## Later: a performance sweep

One pass over what feels slow in the whole program, measured on Windows before and after.

- [x] Less memory and time for cleaning, opening and saving RAW photos, with the same results (1.27, M)
  - Measured on 4 cores, Linux: cleaning six RAW photos one at a time to TIFF took 23 s and 2.3 GB, now 15 s and 1.0 GB. Developing and saving a 24-megapixel RAW took 2.5 GB, now 1.7 GB. Not measured on Windows.
- [x] Faster cleaning with the same picture: saving TIFFs, the hotspot and the search for hot pixels (1.52, S)
  - Measured on 4 cores, Linux: 12 CR3s to TIFF took 44 s, now 25 s; without a hotspot 31 s, now 20 s. Not measured on Windows.
- [ ] Camera data in cleaned photos without ExifTool, which takes about 0.7 s for each photo (M)
- [ ] Changing the skin (M)
  - 1.23.1 colours what is on screen first: 0.31 s became 0.13 s on Linux. On Windows 1.23.0 felt slow, and 1.23.1 has not been measured there.
  - Nearly all that is left is Qt going over all of the window's 2,255 parts twice. Fewer parts would help, such as making a tab or a Develop panel only when it is first opened, which would also make Unveil start sooner.

## Android

- [x] A small trial app: open a RAW photo, use a look, save a JPEG, and show the time and memory on the phone (M)
  - Unveil's engine in Python inside an Android app with an interface of its own. RAW files need a small replacement for rawpy, which has no Android build.
  - Built in the folder `android`, made and tested by GitHub on an emulator. On a Pixel 9 Pro XL a 24-megapixel CR3 opens and is cleaned in 3.8 s, so cleaning can stay in the app.
- [x] The first proper app: open, clean, looks, white balance, channel swaps, light and colour sliders, undo, save as JPEG (1.28, L)
  - Edits are kept for each photo in the app, and photos opened before are on the start screen.
- [x] Edits that move between the phone and the PC, both ways (1.51, M)
  - By file (`.unveil`), for one or many photos. What one side can't do is said, and kept for the way back.
- [ ] Edits by themselves over the home network, without handling a file (L)
- [ ] The photo's saved versions in an edit file too; now only the edit it has (S)
- [x] Crop, straighten and tilt, curves, colour grading, effects and detail (1.30, M)
- [x] Masks (brush, gradient, ellipse, range) and retouching (1.30, L)
- [x] Smart masks: sky, subject, background and objects (1.31, M)
- [x] A sky mask that works on photos taken at night, on the phone and on the PC (1.32, M)
- [ ] The rest of Develop: the tone equalizer, single colours, protecting skin, lens correction (L)
- [ ] The Library: folders, ratings and keywords (L)
- [ ] Saving as TIFF or HDR, and more than one photo at once (M)
- [x] One permanent key that signs the app, so each version installs over the last one (S)
- [ ] A place to get updates of the app from (S)

## Look at later: AI features

Lightcraft IR does these with AI models. To be decided separately: model size, licences and speed.

- [x] Object, subject, sky and background masks (Develop > Masks)
- [x] Masks for every part of an outdoor photo: clear sky, clouds, plants, ground, walls, poles and wires, water, people, with the sky model Unveil already has (L, asked for by Nemo, 1.48)
- [x] Mark the masks that may be wrong, with the doubtful places on the photo (M, asked for by Nemo, 1.54)
- [ ] One click on a doubtful place to give it to another mask, such as from walls to plants (M)
- [ ] The same masks in the Android app (M)
- [ ] Split a part further: one tree from the next, a road from the path beside it, a fence from a house (M)
- [ ] Follow wires where they cross trees and buildings, not only against the sky (M)
- [ ] Masks from typed words, such as "fence" (needs another 349 MB model)
- [x] Update those masks when an edit is copied to another photo
- [x] Model-based noise reduction: NIND as an optional download, and High quality without AI, for RAW files in Develop (1.20.0)
- [ ] AI noise reduction: use the graphics card when there is one, and offer it for JPEG and TIFF photos
- [ ] AI noise reduction on the RAW data (Okeinla, GPLv3, 109 MB): in a trial it kept far more detail than Normal, at about 25 s a photo (L)
- [ ] AI defringe
- [x] Face detection and recognition, including the blemish finder: Find blemishes in Retouch, People in the Library (P)
- [ ] People, later: names in the .xmp file and in exported files, and faces marked on the photo
- [ ] "Find Subject" in lens blur
