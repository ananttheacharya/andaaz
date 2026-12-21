import java.net.URI

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "app.andaaz"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.andaaz"
        minSdk = 26
        targetSdk = 35
        versionCode = 8 // v1.0.0 and v1.0.1 shipped as 1, v1.0.2 as 3, v1.0.3 as 4, v1.0.4 as 5, v1.0.5 as 6, v1.0.6 as 7
        versionName = "1.0.7"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        // Emulator default reaches the PC's localhost; for a phone: -Pandaaz.api=http://<pc-lan-ip>:8000
        // OpenCV ships native code per ABI: phones (arm64) and the emulator (x86_64) only, to keep the APK small.
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
        val api = (project.findProperty("andaaz.api") ?: "http://10.0.2.2:8000").toString()
        buildConfigField("String", "API_BASE_URL", "\"$api\"")
        // Shared-recipe links (http://<server>/r/<token>, docs/share-links.md) open the app.
        URI(api).let { u ->
            manifestPlaceholders["apiScheme"] = u.scheme
            manifestPlaceholders["apiHost"] = u.host
            manifestPlaceholders["apiPort"] = (if (u.port > 0) u.port else if (u.scheme == "https") 443 else 80).toString()
        }
        // Laptop AI bowl worker (tools/bowl_ai.py), reached over USB: adb reverse tcp:8001 tcp:8001
        // Cognito app client from the andaaz stack's UserPoolClientId output; empty = API without sign-in.
        buildConfigField("String", "COGNITO_CLIENT_ID", "\"${project.findProperty("andaaz.cognitoClient") ?: ""}\"")
        buildConfigField("String", "BOWL_AI_URL", "\"${project.findProperty("andaaz.bowlAi") ?: "http://127.0.0.1:8001"}\"")
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    // Run the same phone-frame regression on desktop OpenCV and the device's native library.
    sourceSets.getByName("test").kotlin.directories.add("src/replay/java")
    sourceSets.getByName("androidTest").apply {
        kotlin.directories.add("src/replay/java")
        assets.directories.add("src/test/resources")
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.navigation.compose)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    debugImplementation(libs.compose.ui.tooling)

    implementation(libs.camerax.core)
    implementation(libs.camerax.camera2)
    implementation(libs.camerax.lifecycle)
    implementation(libs.camerax.video)
    implementation(libs.camerax.view)

    implementation(libs.media3.exoplayer)
    implementation(libs.media3.ui)
    implementation(libs.coil.compose)
    implementation(libs.opencv)
    implementation(libs.okhttp) // WebSocket to the live voice companion (/live/voice)
    implementation(libs.arcore) // depth for the bowl scan; optional: phones without it keep the assumed katori
    testImplementation(libs.junit)
    testImplementation(libs.opencv.desktop)
    androidTestImplementation("androidx.test:runner:1.5.2")
    androidTestImplementation("androidx.test.ext:junit:1.1.5")
}
