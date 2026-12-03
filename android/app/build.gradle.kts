plugins {
    id("com.android.application") version "8.11.1"
    kotlin("android") version "2.2.10"
    kotlin("plugin.compose") version "2.2.10"
    kotlin("plugin.serialization") version "2.2.10"
}

android {
    namespace = "ru.fixrate.field"
    compileSdk = 36
    defaultConfig {
        applicationId = "ru.fixrate.field"
        minSdk = 26
        targetSdk = 36
        versionCode = 12
        versionName = "0.2.10"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        manifestPlaceholders["allowLocalHttp"] = "false"
        manifestPlaceholders["debugOfflineEntry"] = "false"
    }
    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
            manifestPlaceholders["allowLocalHttp"] = "true"
            manifestPlaceholders["debugOfflineEntry"] = "true"
        }
    }
    buildFeatures { compose = true; buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin { jvmToolchain(17) }

val workspaceDist = providers.gradleProperty("workspaceDist")
val workspaceAssets = layout.buildDirectory.dir("generated/fixrateWorkspaceAssets")
val prepareWorkspaceAssets by tasks.registering(Sync::class) {
    workspaceDist.orNull?.let { directory ->
        val dist = file(directory)
        from(dist) {
            include("index.html", "assets/**")
            exclude("**/*.map")
        }
        doFirst {
            check(dist.resolve("index.html").isFile && dist.resolve("assets").isDirectory) {
                "workspaceDist must point to a built FixRate frontend distribution."
            }
        }
    }
    into(workspaceAssets.map { it.dir("workspace") })
}
android.sourceSets.getByName("main").assets.srcDir(workspaceAssets)
tasks.named("preBuild") { dependsOn(prepareWorkspaceAssets) }

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.08.00"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.2")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.9.2")
    implementation("androidx.core:core-ktx:1.16.0")
    implementation("androidx.exifinterface:exifinterface:1.4.1")
    implementation("androidx.work:work-runtime-ktx:2.10.3")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.9.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation(platform("androidx.compose:compose-bom:2025.08.00"))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
