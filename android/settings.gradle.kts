pluginManagement {
    repositories {
        google()
        mavenCentral {
            if (providers.environmentVariable("GITHUB_ACTIONS").orNull == "true") {
                setUrl("https://maven-central.storage-download.googleapis.com/maven2")
            }
        }
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral {
            if (providers.environmentVariable("GITHUB_ACTIONS").orNull == "true") {
                setUrl("https://maven-central.storage-download.googleapis.com/maven2")
            }
        }
    }
}
rootProject.name = "FixRateAndroid"
include(":app")
