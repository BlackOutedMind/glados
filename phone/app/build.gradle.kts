plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.3.10"
    id("com.google.protobuf") version "0.9.6"
}

android {
    namespace = "glados.phone"
    compileSdk = 36
    ndkVersion = "28.2.13676358"

    defaultConfig {
        applicationId = "glados.phone"
        minSdk = 28
        targetSdk = 36
        versionCode = 2
        versionName = "1.1"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        // Phones are arm64. For an emulator: -Pabi=x86_64
        ndk { abiFilters += (findProperty("abi") as String?) ?: "arm64-v8a" }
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

    externalNativeBuild { cmake { path("src/main/cpp/CMakeLists.txt"); version = "3.22.1" } }
    packaging {
        jniLibs.useLegacyPackaging = true   // compressed, as the voice already makes the file large
        resources.excludes += setOf("**/*.proto", "META-INF/**")
    }
    // The wake word is read in place, so it can't be compressed.
    androidResources { noCompress += "tflite" }
    sourceSets["main"].assets.srcDirs("src/main/assets", "../../homeassistant/wakeword")
    // Made by ../convert.py. Without it the app is small, and Home Assistant sends her voice.
    if (findProperty("voice") != "no") sourceSets["main"].assets.srcDir("src/voice")
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all { it.maxHeapSize = "3g" }
    }
    lint { checkReleaseBuilds = false }
}

kotlin { compilerOptions { jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17 } }

protobuf {
    protoc { artifact = "com.google.protobuf:protoc:4.33.5" }
    generateProtoTasks { all().forEach { it.builtins { create("java") { option("lite") } } } }
}

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.preference:preference-ktx:1.2.1")
    implementation("androidx.media3:media3-exoplayer:1.9.2")
    implementation("com.google.protobuf:protobuf-javalite:4.33.5")
    implementation("com.google.ai.edge.litert:litert:1.4.1")
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.32.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    testImplementation("org.robolectric:robolectric:4.16")
    androidTestImplementation("androidx.test:runner:1.7.0")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    testImplementation("com.microsoft.onnxruntime:onnxruntime:1.32.0")
}
