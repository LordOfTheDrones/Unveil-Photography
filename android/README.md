# Unveil test for Android

A small app that shows how Unveil's engine does on a phone: open a RAW photo or a JPEG, choose a look,
save a JPEG, and read the time and memory each step took. It uses the same engine as the PC (`../engine`
and the parts of `../unveil` without a window); nothing is copied by hand.

- `app/src/main/python/unveil_phone.py`: what the app asks of the engine. Runs on a computer too.
- `app/src/main/python/rawpy.py` and `app/src/main/cpp`: LibRaw for Android, in place of rawpy.
- `app/src/main/java/trial`: the screen.
- `tests`: a made-up RAW file, and the test on an emulator that compares the phone's photos with a computer's.

GitHub builds it (`.github/workflows/android.yml`) and keeps `Unveil-test.apk` with the run. To build it
yourself you need the Android SDK and NDK, Java 17 or newer, Gradle 8.14 and Python 3.13:

    cd android && gradle :app:assembleDebug

It needs a 64-bit phone with Android 10 or newer. Licences: `LICENCES.txt`, also in the app.
