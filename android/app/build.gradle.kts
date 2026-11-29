plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "world.voidcraft.tldrack"
    // 37.1 is what the libraries in the catalog demand to compile against (Compose 1.13, core-ktx
    // 1.19, OkHttp 5.5). targetSdk below is a separate decision and stays where it was tested.
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }

    defaultConfig {
        // The phone-link plugin pushes its token to this id (`app_package`, phone_link/config.py).
        applicationId = "world.voidcraft.tldrack"
        minSdk = 29
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
    }

    // Only the debug build links: the Mac writes the token with `run-as`, which a release build refuses.
    // Why, and what that costs: README.md § Two limits.

    buildFeatures {
        compose = true
    }

    // Kotlin's jvmTarget follows targetCompatibility (AGP compiles the Kotlin itself), so this block
    // sets both. A target rather than jvmToolchain(17): a toolchain demands a JDK 17 on disk, and the
    // README installs Temurin 21, which compiles 17 bytecode just fine.
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)

    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel)
    implementation(libs.androidx.datastore.preferences)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.okhttp)

    testImplementation(libs.junit)
}
