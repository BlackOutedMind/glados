plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.3.10"
}

android {
    namespace = "glados.assistant"
    compileSdk = 36

    defaultConfig {
        applicationId = "glados.assistant"
        minSdk = 31
        targetSdk = 36
        versionCode = 2
        versionName = "1.1"
        // Phones are arm64. For an emulator: -Pabi=x86_64
        ndk { abiFilters += (findProperty("abi") as String?) ?: "arm64-v8a" }
        // A fixed version, checked against its hash in BrainFile.kt.
        val brain = (findProperty("brain") as String?)
            ?: "https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm/resolve/c6a1202a829ddd234650c1adaebfa7215c935c8b/gemma-4-E2B-it.litertlm"
        buildConfigField("String", "BRAIN_URL", "\"$brain\"")
        // Only for trying the download from a server without encryption.
        manifestPlaceholders["cleartext"] = brain.startsWith("http:")
    }

    signingConfigs {
        // An update only installs over an app signed with the same key. See README.md.
        create("own") {
            System.getenv("GLADOS_KEYSTORE")?.let { file ->
                storeFile = file(file)
                storePassword = System.getenv("GLADOS_KEYSTORE_PASSWORD")
                keyAlias = "glados"
                keyPassword = storePassword
            }
        }
    }

    buildTypes {
        debug { applicationIdSuffix = ".debug" }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs[if (System.getenv("GLADOS_KEYSTORE") != null) "own" else "debug"]
        }
    }

    buildFeatures { buildConfig = true }
    packaging {
        jniLibs.useLegacyPackaging = true   // compressed, as the voice already makes the file large
        resources.excludes += "META-INF/**"
    }
    // Her voice comes from phone/convert.py --app. Without it she only writes.
    if (findProperty("voice") != "no") sourceSets["main"].assets.srcDir("src/voice")
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all {
            it.maxHeapSize = "3g"
            // Gemma's library needs Java 25, which is newer than what Gradle 8 runs on: -PtestJava=/path/to/jdk25/bin/java
            findProperty("testJava")?.let { java -> it.executable = java as String }
        }
    }
    lint { checkReleaseBuilds = false }
}

kotlin { compilerOptions { jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17 } }

// The tests run Gemma on this computer, for which there is another edition of the library.
configurations.matching { it.name.endsWith("UnitTestRuntimeClasspath") }.configureEach { exclude(group = "com.google.ai.edge.litertlm", module = "litertlm-android") }

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.preference:preference-ktx:1.2.1")
    implementation("androidx.media3:media3-exoplayer:1.9.2")
    implementation("androidx.media3:media3-session:1.9.2")
    implementation("com.google.ai.edge.litertlm:litertlm-android:0.21.0")
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.32.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16")
    testImplementation("com.microsoft.onnxruntime:onnxruntime:1.32.0")
    testImplementation("com.google.ai.edge.litertlm:litertlm-jvm:0.21.0")
}
