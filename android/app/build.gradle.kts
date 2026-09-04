import java.util.Properties

// Adresse und Token der eigenen Installation gehoeren nicht in den Quelltext.
// Wer sie fest einbauen moechte, legt sie in `local.properties` ab (nicht
// eingecheckt); fehlen sie, startet die App mit leeren Feldern.
val localProps = Properties().apply {
    rootProject.file("local.properties").takeIf { it.exists() }
        ?.inputStream()?.use { load(it) }
}
fun localProp(key: String) = (localProps.getProperty(key) ?: "").trim()

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "net.stenograf.ime"
    compileSdk = 35

    defaultConfig {
        applicationId = "net.stenograf.ime"
        // OGG/Opus in MediaRecorder gibt es ab API 29.
        minSdk = 29
        targetSdk = 35
        versionCode = 9
        versionName = "0.9"

        buildConfigField("String", "DEFAULT_URL", "\"${localProp("steno.url")}\"")
        buildConfigField("String", "DEFAULT_TOKEN", "\"${localProp("steno.token")}\"")
    }

    buildFeatures { buildConfig = true }

    buildTypes {
        release { isMinifyEnabled = false }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}
