#!/bin/bash
# Install the app and its test on the emulator, run the test, and fetch the screenshots and messages.
set -u
app=io.github.lordofthedrones.unveil
out=android/app/build/outputs/apk
adb install -r $out/release/app-release.apk && adb install -r $out/androidTest/release/app-release-androidTest.apk || exit 1
adb logcat -c
adb shell am instrument -w $app.test/androidx.test.runner.AndroidJUnitRunner | tee result.txt
adb logcat -d -s UnveilTest Unveil python.stdout python.stderr AndroidRuntime lowmemorykiller DEBUG | tail -150
adb shell content query --uri content://media/external/images/media --projection _display_name:relative_path:_size:is_pending
adb pull /sdcard/Android/data/$app/files/shots shots
grep -q "^OK (3 tests)" result.txt
