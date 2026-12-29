// The screens. They know the engine only as unveil.Phone, so they can be tested without a phone.
plugins {
    id("com.android.library")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Unveil's own icon
val made = layout.buildDirectory.dir("unveil/res").get().asFile
val pictures by tasks.registering(Sync::class) {
    from(rootDir.parentFile.resolve("icon.png")) { into("drawable-nodpi") }
    into(made)
}
tasks.configureEach { if (name != "pictures" && name != "clean") dependsOn(pictures) }

android {
    namespace = "unveil"
    compileSdk = 36
    defaultConfig { minSdk = 29 }
    sourceSets.getByName("main") { res.srcDir(made) }
    buildFeatures { compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions { unitTests { isIncludeAndroidResources = true } }
}
kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    api(platform("androidx.compose:compose-bom:2025.10.00"))
    api("androidx.compose.material3:material3")
    api("androidx.activity:activity-compose:1.11.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}

tasks.withType<Test>().configureEach {
    // tests/engine.py is run with this Python: python3, or one that has Unveil's libraries
    environment("UNVEIL_PYTHON", System.getenv("UNVEIL_PYTHON") ?: "python3")
    systemProperty("unveil.android", rootDir.path)
    System.getProperties().forEach { (k, v) -> if ("$k".startsWith("robolectric.")) systemProperty("$k", v) }   // such as a mirror
    maxHeapSize = "3g"
    outputs.upToDateWhen { false }
    testLogging { events("failed", "standardOut"); exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
}
