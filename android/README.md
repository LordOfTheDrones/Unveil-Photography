# Unveil for Android

Open a RAW photo or a JPEG, clean it, choose a look, swap channels, change white balance, light and colour,
crop, use curves, effects and detail, retouch spots, change parts of it with masks, and save a JPEG in
Pictures/Unveil. It uses the same engine as the PC (`../engine` and the parts of `../unveil` without a window);
nothing is copied by hand. Edits go to the PC and
come back in edit files (`../unveil/edit_file.py`). The Library isn't in it yet.
Smart masks use the PC's AI models: the sky's is in the app, the others are downloaded when somebody asks for them.

- `ui`: the screens (Kotlin, Jetpack Compose). They only know the engine through `Phone.kt`.
- `app`: the app itself, which puts the screens and the engine together. ONNX Runtime, which runs the AI models,
  reports its use to Microsoft by default: that is switched off in `UnveilApp.kt` and `AndroidManifest.xml`.
  - `src/main/python/unveil_phone.py`: what the app asks of the engine. Runs on a computer too.
  - `src/main/python/rawpy.py` and `src/main/cpp`: LibRaw for Android, in place of rawpy.
- `tests`: a made-up RAW file, the engine for the screens' tests, and the test on an emulator that compares
  the phone's photos with a computer's.
- `signing`: the locked key that signs the app, so that a new version installs over the old one.

GitHub builds it (`.github/workflows/android.yml`) and keeps `Unveil.apk` with the run. To build it yourself
you need the Android SDK and NDK, Java 17 or newer, Gradle 8.14 and Python 3.13:

    python tests/reference.py app/src/androidTest/assets     # the made-up photo for the tests
    gradle :ui:testDebugUnitTest                              # the screens, on a computer
    gradle :app:assembleRelease

It needs a 64-bit phone with Android 10 or newer. Licences: `LICENCES.txt`, also in the app.
