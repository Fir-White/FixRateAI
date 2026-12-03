package ru.fixrate.field

import java.net.URI
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

internal class WorkspaceOrigin private constructor(val base: String) {
    private val origin = checkNotNull(base.toHttpUrlOrNull())

    fun contains(url: String): Boolean {
        val target = url.toHttpUrlOrNull() ?: return false
        return target.scheme == origin.scheme && target.host == origin.host && target.port == origin.port &&
            target.username.isEmpty() && target.password.isEmpty()
    }

    fun allowsPopup(opener: String, gesture: Boolean): Boolean = gesture && contains(opener)

    val supportsLocalWorkbook: Boolean get() = origin.scheme == "http" && origin.host == "127.0.0.1"

    fun allowsWorkbookResource(url: String, editorOrigin: String?, mainFrame: Boolean, allowLocalHttp: Boolean): Boolean {
        if (mainFrame || !allowLocalHttp || !supportsLocalWorkbook) return false
        val editor = editorOrigin?.toHttpUrlOrNull() ?: return false
        if (editor.scheme != "http" || editor.host != "localhost" || editor.username.isNotEmpty() ||
            editor.password.isNotEmpty() || editor.encodedPath != "/" || editor.query != null || editor.fragment != null) return false
        val target = url.toHttpUrlOrNull() ?: return false
        return target.scheme == editor.scheme && target.host == editor.host && target.port == editor.port &&
            target.username.isEmpty() && target.password.isEmpty()
    }

    fun packagedAsset(url: String, method: String, mainFrame: Boolean): String? {
        if (method != "GET" || !contains(url)) return null
        val path = runCatching { URI(url).rawPath }.getOrNull() ?: return null
        if (assetPath.matches(path)) return "workspace$path"
        val route = path.trimEnd('/')
        if (mainFrame && (route in entryRoutes || detailRoute.matches(route))) return "workspace/index.html"
        return null
    }

    fun downloadTarget(url: String): WorkspaceDownloadTarget? {
        val blob = url.startsWith("blob:")
        val target = url.removePrefix("blob:")
        if (!contains(target)) return null
        val uri = runCatching { URI(target) }.getOrNull() ?: return null
        if (blob) return WorkspaceDownloadTarget.BLOB.takeIf {
            uri.rawQuery == null && uri.rawFragment == null && blobPath.matches(uri.rawPath.orEmpty())
        }
        val path = uri.rawPath?.removePrefix("/api/v1/maintenance/") ?: return null
        return WorkspaceDownloadTarget.HTTP.takeIf { path in exportPaths || exportPath.matches(path) }
    }

    companion object {
        private val blobPath = Regex("/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
        private val exportPaths = setOf("registry/excel", "source/xlsx/export", "export.xlsx", "planning/order-table/export.xlsx")
        private val exportPath = Regex("(?:workbooks/[A-Za-z0-9_-]+/versions/[0-9]+/xlsx|" +
            "catalog-imports/[A-Za-z0-9_-]+/source|photos/[A-Za-z0-9_-]+(?:/content)?)")
        private val assetPath = Regex("/assets/[A-Za-z0-9_-]+\\.(?:js|css|woff2|svg|png|webp|ico)")
        private val detailRoute = Regex("/(?:executor/tasks|equipment|tasks|quality|comparisons)/[A-Za-z0-9_-]+")
        private val entryRoutes = setOf(
            "", "/login", "/register", "/setup", "/assistant", "/profile", "/more", "/director", "/executive",
            "/chief-engineer", "/engineer", "/admin", "/dispatcher", "/equipment", "/planning",
            "/settings/equipment", "/settings/workforce", "/my-shifts", "/calendar", "/tasks",
            "/comparisons", "/reports", "/quality", "/executor", "/executor/tasks", "/executor/reports",
        )

        fun parse(value: String, allowLocalHttp: Boolean) = WorkspaceOrigin(serverOrigin(value, allowLocalHttp))
    }
}

internal enum class WorkspaceDownloadTarget { BLOB, HTTP }

internal data class WorkspaceCredentials(val session: String, val csrf: String)

internal fun workspaceCredentials(header: String?): WorkspaceCredentials? {
    val values = header.orEmpty().split(';').mapNotNull {
        val parts = it.trim().split('=', limit = 2)
        if (parts.size == 2) parts[0] to parts[1] else null
    }
    val token = Regex("[\\w.~\\-]{1,512}")
    fun value(name: String) = values.filter { it.first == name }.singleOrNull()?.second?.takeIf(token::matches)
    return WorkspaceCredentials(value("fixrate_session") ?: return null, value("fixrate_csrf") ?: return null)
}
