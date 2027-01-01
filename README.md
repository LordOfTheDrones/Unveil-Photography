# Unveil

Unveil is a desktop program for cleaning, reviewing, developing and colouring **infrared photos and videos**. It was made for a full-spectrum (IR-converted) Nikon D90, and also works with other cameras' RAW, JPEG, TIFF and video files. It runs on Windows 10/11 and Linux (Fedora, Debian/Ubuntu) with Python 3.10 or newer.

## What it does

| Tab | What's there |
|---|---|
| **Library** | Folder tree and thumbnails, ratings, colour labels, keywords, text search, sorting, buttons to show or hide each lens and filter, albums, smart albums that fill themselves, stacks for bursts, batch rename, filter tags (720nm, 590nm, full spectrum, UV, ...), import from a memory card, similar-photo finder, a map of where photos were taken, slideshow, printing, Clean / Develop selected photos. |
| **Clean** | Hot-pixel removal with a per-camera map (always-hot and sometimes-hot photosites), per-photo detection at high ISO, cleaning queue, output as TIFF and DNG. |
| **Review** | Blur check with per-camera models you can train, bursts, face focus check, spot check. |
| **Develop** | One panel per tool, looks shown as previews of your own photo, draggable before / after, undo and redo. RAW development (its own engine or Darktable in the background), infrared looks (Aerochrome, Kolari IR Chrome / Candy Chrome, NDVI, night sky and nebula, film looks, UV), white balance, tone, masks and brushes, spots, dust and red-eye removal, lens correction, crop, noise reduction, HDR JPEGs, printing. Send to GIMP and back. |
| **Combine** | Night burst merge (align and average hand-held shots, optional 1.5x/2x drizzle, no AI), HDR, panorama, night-sky stacking with darks and flats, UV + visible / bee view / tricolour blends. |
| **Settings** | Updates and other versions of Unveil, outside programs (Darktable, GIMP, ffmpeg), graphics card, data folder, self-test, desktop notifications, hot-pixel map training from your own photos. |

## Install

**Windows:** download the repository (Code > Download ZIP), unzip it anywhere, and double-click `Install_Unveil.bat`. A setup window opens: it finds or installs Python, installs the libraries in `requirements.txt`, offers ffmpeg, Darktable and GIMP (all optional), and makes Start menu and desktop shortcuts. Then start Unveil from the shortcut or `Start_Unveil.bat`.

**Linux:** in a terminal in this folder, run `bash install.sh` (see [README-Linux.md](README-Linux.md)).

`README.txt` is the full user guide, with what's new in each version.

## Files

- `Unveil.pyw`: starts the program. `unveil/` holds the windows and tabs.
- `engine/ir_*.py`: the engines (hot-pixel cleaning, colour, blur check, burst merge, lens, noise, tone, astro, NDVI, film, map training, ...). `ir_hotpixel_fix.py` also works from the command line.
- `hotpixels_D90.npz`: the D90's hot-pixel map.
- `Models/`: the face model used by the blur check, Find blemishes and People, and starting blur models.
- `tools/wording/`: a page in the browser for changing the program's wording, with pictures of its windows (`tools/Edit_wording.bat`).
- `tests/run_tests.py`: the self-test (`tools/Run_tests.bat`). It doesn't touch your photos or settings. `tests/photo_test.py` tries the program on copies of your own photos (Settings > Self-test).

Your settings, looks, queue, blur models and remembered edits live in `%APPDATA%\IR Hotpixel Cleaner` (Linux: `~/.config/ir-hotpixel-cleaner`), not in this folder. No photos are stored in this repository.

## Versions

Every release is a tagged commit, starting with the Tk program it grew out of (`v0.9-tk`) and going up to the latest Unveil release. See the repository's tags, or `git log` for what changed in each.

## Licence

Unveil is free software under the GNU General Public License v3.0; see [LICENSE](LICENSE).

## Third-party parts

- `Models/face_detection_yunet_2023mar.onnx`: YuNet face detector from [OpenCV Zoo](https://github.com/opencv/opencv_zoo), copyright (c) 2020 Shiqi Yu, MIT licence. The licence text is in [Models/face_detection_yunet_LICENSE.txt](Models/face_detection_yunet_LICENSE.txt).
- `Models/sky_yolo26s_ade20k_fp16.onnx`: YOLO26 small, trained on ADE20K, by [Ultralytics](https://github.com/ultralytics/ultralytics), AGPL-3.0. Converted to ONNX and half precision for Unveil. `Models/sky_night_yolo26s_fp16.onnx` is the same model, trained further for Unveil to find starry skies, with photos from [Open Images V7](https://storage.googleapis.com/openimages/web/index.html) (CC BY 2.0); how, and which photos: `tools/sky_mask`. Notice and source: [Models/sky_yolo26s_LICENSE.txt](Models/sky_yolo26s_LICENSE.txt).
- `Models/sam2.1_tiny_no_memory.npy`: 256 numbers from the checkpoint of [Segment Anything 2.1](https://github.com/facebookresearch/sam2) (tiny), copyright Meta Platforms, Inc. and affiliates, Apache 2.0. See [Models/sam2.1_LICENSE.txt](Models/sam2.1_LICENSE.txt).
- Downloaded only when you ask for smart masks: Segment Anything 2.1 tiny (Apache 2.0, converted by [axinc-ai](https://github.com/axinc-ai/ailia-models)), Silueta, a smaller [U-2-Net](https://github.com/xuebinqin/U-2-Net) (Apache 2.0, from [rembg](https://github.com/danielgatis/rembg)'s releases), and [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT).
- AI noise reduction, downloaded only when asked for: the NIND denoise model by [Benoit Brummer](https://github.com/trougnouf/nind-denoise) (UCLouvain), GPL-3.0, packaged by [darktable-ai](https://github.com/darktable-org/darktable-ai). It runs in [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT), downloaded with it.
- Recognising people, off until turned on, downloads `face_recognition_sface_2021dec.onnx`: SFace by Yaoyao Zhong and others, from [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface), Apache 2.0 licence. It isn't included in this repository.
- The Photoshop action packs Unveil can read (Kolari Vision, Rob Shea) aren't included; see [Actions/README.md](Actions/README.md).
- Lens and noise profiles come from a local Darktable install (lensfun, noiseprofiles.json), when present.
- `unveil/world.npz`: coasts, lakes, borders and towns from [Natural Earth](https://www.naturalearthdata.com), public domain.
- The detailed map, off until turned on, is loaded from [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, available under the Open Database License.
- The Python libraries in [requirements.txt](requirements.txt) are installed separately, each under its own licence. So is [isal](https://github.com/pycompression/python-isal) (PSF licence, with Intel's ISA-L, BSD licence), which makes saving TIFFs quicker and is optional.
- HEIC and HIF photos are read by [pillow-heif](https://github.com/bigcat88/pillow_heif) (BSD-3-Clause), installed from PyPI. Its packages hold [libheif](https://github.com/strukturag/libheif) and [libde265](https://github.com/strukturag/libde265) (LGPL-3.0) and [x265](https://www.videolan.org/developers/x265.html) (GPL-2.0 or later), which fit Unveil's GPL-3.0.

## Credits

Ideas and published methods Unveil builds on, with its own code:

- [Lightcraft IR](https://github.com/irchrome/lightcraft): ideas for features and for the Develop layout; see [ROADMAP.md](ROADMAP.md).
- [Darktable](https://www.darktable.org): the ideas behind the sigmoid tone curve, the tone equalizer and the scopes.
- [lensfun](https://lensfun.github.io): the lens correction formulas and profile format. Its lens database (CC BY-SA 3.0, by the Lensfun contributors) can be downloaded for your own lenses, from the package [lensfunpy](https://pypi.org/project/lensfunpy/) (MIT).
- Tutorials and actions by Kolari Vision, LifePixel and Rob Shea: the starting points for many of the built-in looks. The looks are Unveil's own recreations.
- Published work: the guided filter and dark-channel haze removal (He et al.), the blur measure of Crete-Roffet et al. (2007), patch-based filling (Wexler, Shechtman and Irani, 2007) with PatchMatch (Barnes et al., 2009), and the ACES 1.3 Reference Gamut Compression curve.

Unveil is an independent project. It is not affiliated with, sponsored by or endorsed by Kolari Vision, LifePixel, Rob Shea, Adobe or anyone else named here or in the program. Their names only describe which filter, method or style a setting is meant for, and trademarks belong to their owners.
