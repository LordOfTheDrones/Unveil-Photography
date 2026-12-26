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
val pictures by tasks.registering(Sync::class) {
    from(program.resolve("icon.png")) { into("mipmap-xxxhdpi") }
    into(made.resolve("res"))
}
val data by tasks.registering(Sync::class) {
    from(program.resolve("hotpixels_D90.npz"))
    from(program.resolve("LICENSE")) { rename { "LICENCE.txt" } }
    from(rootDir.resolve("LICENCES.txt"))
    into(made.resolve("assets"))
}
val prepared = listOf(libraw, engine, pictures, data)
tasks.configureEach { if (name !in setOf("libraw", "engine", "pictures", "data", "clean")) dependsOn(prepared) }

android {
    namespace = "trial"
    compileSdk = 36
    defaultConfig {
        applicationId = "io.github.lordofthedrones.unveil.trial"
        minSdk = 29
        targetSdk = 36
        versionCode = 1
        versionName = "0.1"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk { abiFilters += (findProperty("abi") as String? ?: "arm64-v8a").split(",") }
        externalNativeBuild {
            cmake {
                arguments("-DANDROID_STL=c++_static", "-DCMAKE_BUILD_TYPE=Release",
                          "-DLIBRAW=${made.resolve("libraw/rawpy-0.28.0/external/LibRaw")}")
            }
        }
    }
    externalNativeBuild { cmake { path = file("src/main/cpp/CMakeLists.txt") } }
    sourceSets.getByName("main") {
        res.srcDir(made.resolve("res"))
        assets.srcDir(made.resolve("assets"))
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
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test:core:1.7.0")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
}
