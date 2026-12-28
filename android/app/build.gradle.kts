import java.net.URI
import java.security.MessageDigest

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

val program = rootDir.parentFile                             // Unveil itself: the engine comes from there
val made = layout.buildDirectory.dir("unveil").get().asFile

// LibRaw as the PC's rawpy has it, so that both read a RAW file alike
val rawpyFile = "rawpy-0.28.0.tar.gz"
val rawpyFrom = "https://files.pythonhosted.org/packages/84/17/d9b34cdf64b1377e4f9d070375674276a5f68954741849592eda81c67557/$rawpyFile"
val rawpySha = "3176c865b786dfec4e54251759f98e5a00733035f1f256e8c09909c59b5353d2"

val libraw by tasks.registering {
    val to = made.resolve("libraw")
    outputs.dir(to)
    doLast {
        val bytes = URI(rawpyFrom).toURL().readBytes()
        val sha = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
        check(sha == rawpySha) { "$rawpyFile isn't the file it should be" }
        val archive = temporaryDir.resolve(rawpyFile).apply { writeBytes(bytes) }
        copy { from(tarTree(resources.gzip(archive))); into(to) }
    }
}

// the engine and the parts of Unveil without a window, next to the app's own Python files
val engine by tasks.registering(Sync::class) {
    from(program.resolve("engine")) { include("*.py") }
    from(program.resolve("unveil")) { include("*.py"); into("unveil") }
    into(made.resolve("python"))
}
val data by tasks.registering(Sync::class) {
    from(program.resolve("hotpixels_D90.npz"), program.resolve("Models/face_detection_yunet_2023mar.onnx"),
        program.resolve("Models/sky_yolo26s_ade20k_fp16.onnx"), program.resolve("Models/sky_night_yolo26s_fp16.onnx"),
        program.resolve("Models/sam2.1_tiny_no_memory.npy"),
        program.resolve("Models/sky_yolo26s_LICENSE.txt"), program.resolve("Models/sam2.1_LICENSE.txt"))
    from(program.resolve("LICENSE")) { rename { "LICENCE.txt" } }
    from(rootDir.resolve("LICENCES.txt"))
    into(made.resolve("assets"))
}
// The Flet project's libraries that NumPy, OpenCV and Pillow need (C++, JPEG, TIFF...). They come in packages
// of their own, and Android only finds them among the app's own libraries.
val abis = (findProperty("abi") as String? ?: "arm64-v8a").split(",")
val libraries by tasks.registering {
    val to = made.resolve("jni")
    inputs.property("abis", abis)
    outputs.dir(to)
    doLast {
        for (abi in abis) {
            val wheels = temporaryDir.resolve(abi).apply { deleteRecursively(); mkdirs() }
            val pip = ProcessBuilder("python3.13", "-m", "pip", "download", "--quiet", "--no-deps", "--only-binary=:all:",
                "--python-version", "3.13", "--platform", "android_24_" + abi.replace("-", "_"), "--dest", wheels.path,
                "--extra-index-url", "https://pypi.flet.dev", "flet-libcpp-shared==27.3.13750724", "flet-libjpeg==3.2.1",
                "flet-libfreetype==2.15.0", "flet-libwebp==1.6.0", "flet-libtiff==4.7.2").inheritIO().start()
            check(pip.waitFor() == 0) { "The libraries for $abi can't be downloaded" }
            copy {
                wheels.listFiles()!!.forEach { from(zipTree(it)) { include("**/*.so") } }
                eachFile { path = name }
                includeEmptyDirs = false
                into(to.resolve(abi))
            }
        }
    }
}
val prepared = listOf(libraw, engine, data, libraries)
tasks.configureEach { if (name !in setOf("libraw", "engine", "data", "libraries", "clean")) dependsOn(prepared) }

// The same version as the PC program: the edits and colours are the same
val version = Regex("VERSION = \"([\\d.]+)\"").find(program.resolve("unveil/core.py").readText())!!.groupValues[1]

android {
    namespace = "unveil.app"
    compileSdk = 36
    defaultConfig {
        applicationId = "io.github.lordofthedrones.unveil"
        minSdk = 29
        targetSdk = 36
        versionCode = version.split(".").fold(0) { n, part -> n * 100 + part.toInt() }
        versionName = version
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk { abiFilters += abis }
        externalNativeBuild {
            cmake {
                arguments("-DANDROID_STL=c++_static", "-DCMAKE_BUILD_TYPE=Release",
                          "-DLIBRAW=${made.resolve("libraw/rawpy-0.28.0/external/LibRaw")}")
            }
        }
    }
    buildTypes.getByName("release") { signingConfig = signingConfigs.getByName("debug") }     // until there is a shop to sign for
    testBuildType = "release"                                                                // test what people get
    System.getenv("UNVEIL_TEST_KEY")?.let { signingConfigs.getByName("debug").storeFile = file(it) }
    externalNativeBuild { cmake { path = file("src/main/cpp/CMakeLists.txt") } }
    sourceSets.getByName("main") {
        assets.srcDir(made.resolve("assets"))
        jniLibs.srcDir(made.resolve("jni"))
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            // OpenCV for Android and Python 3.13 is built by the Flet project
            options("--extra-index-url", "https://pypi.flet.dev")
            install("numpy==2.5.4")
            install("opencv-python==5.0.0.93")
            install("pillow==13.0.0")
        }
    }
    sourceSets.getByName("main") { srcDir(made.resolve("python")) }
}

dependencies {
    implementation(project(":ui"))
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.32.0")      // runs the models of the smart masks
    androidTestImplementation(platform("androidx.compose:compose-bom:2025.10.00"))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
}
