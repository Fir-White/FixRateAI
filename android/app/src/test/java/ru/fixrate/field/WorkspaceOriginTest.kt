package ru.fixrate.field

import org.junit.Assert.*
import org.junit.Test

class WorkspaceOriginTest {
    @Test fun `workspace navigation remains inside a single exact origin`() {
        val workspace = WorkspaceOrigin.parse("https://work.fixrate.test", false)
        assertTrue(workspace.contains("https://work.fixrate.test/executor"))
        assertTrue(workspace.contains("https://WORK.fixrate.test:443/quality"))
        assertFalse(workspace.contains("https://work.fixrate.test:8443/executor"))
        assertFalse(workspace.contains("https://external.fixrate.test/executor"))
        assertFalse(workspace.contains("http://work.fixrate.test/executor"))
        assertFalse(workspace.contains("https://name@work.fixrate.test/"))
        assertFalse(workspace.contains("file:///data/local/tmp/index.html"))
        assertFalse(workspace.contains("intent://work.fixrate.test"))
    }

    @Test fun `cleartext is limited to local debug servers`() {
        assertThrows(IllegalArgumentException::class.java) { WorkspaceOrigin.parse("http://127.0.0.1:8770", false) }
        val workspace = WorkspaceOrigin.parse("http://127.0.0.1:8770", true)
        assertTrue(workspace.contains("http://127.0.0.1:8770/login"))
        assertFalse(workspace.contains("http://127.0.0.1:8000/login"))
    }

    @Test fun `adopt only an unambiguous session and csrf cookie pair`() {
        val credentials = workspaceCredentials("pref=abc; fixrate_session=session-1; fixrate_csrf=csrf-2")
        assertEquals(WorkspaceCredentials("session-1", "csrf-2"), credentials)
        assertNull(workspaceCredentials("fixrate_csrf=csrf-2"))
        assertNull(workspaceCredentials("fixrate_session=one; fixrate_session=two; fixrate_csrf=csrf-2"))
        assertNull(workspaceCredentials("fixrate_session=one; fixrate_csrf=bad\nvalue"))
    }

    @Test fun `the bundled interface never serves API documents or another origin`() {
        val workspace = WorkspaceOrigin.parse("https://work.fixrate.test", false)
        fun asset(path: String, method: String = "GET", main: Boolean = true) =
            workspace.packagedAsset("https://work.fixrate.test$path", method, main)
        assertEquals("workspace/index.html", asset("/executor/tasks/43a2?step=photos"))
        assertEquals("workspace/index.html", asset("/quality"))
        assertEquals("workspace/assets/index-Z2Ab7.js", asset("/assets/index-Z2Ab7.js", main = false))
        assertNull(asset("/api/v1/tasks/43a2"))
        assertNull(asset("/equipment", method = "POST"))
        assertNull(asset("/planning", main = false))
        assertNull(asset("/attachments/protocol.pdf"))
        assertNull(asset("/assets/%2e%2e/index.html"))
        assertNull(workspace.packagedAsset("https://elsewhere.test/assets/index-Z2Ab7.js", "GET", false))
    }

    @Test fun `native saving only accepts permitted same-origin file sources`() {
        val workspace = WorkspaceOrigin.parse("https://work.fixrate.test", false)
        val id = "12345678-1234-4321-8321-123456789012"
        assertEquals(WorkspaceDownloadTarget.BLOB, workspace.downloadTarget("blob:https://work.fixrate.test/$id"))
        assertEquals(WorkspaceDownloadTarget.HTTP, workspace.downloadTarget("https://work.fixrate.test/api/v1/maintenance/registry/excel"))
        assertNull(workspace.downloadTarget("blob:https://elsewhere.test/$id"))
        assertNull(workspace.downloadTarget("blob:https://work.fixrate.test/api/v1/tasks"))
        assertNull(workspace.downloadTarget("https://work.fixrate.test/assets/index.js"))
        assertNull(workspace.downloadTarget("https://work.fixrate.test/api/v1/auth/session"))
        assertEquals(WorkspaceDownloadTarget.HTTP, workspace.downloadTarget("https://work.fixrate.test/api/v1/maintenance/workbooks/book/versions/3/xlsx"))
        assertEquals(WorkspaceDownloadTarget.HTTP, workspace.downloadTarget("https://work.fixrate.test/api/v1/maintenance/photos/photo/content"))
        assertNull(workspace.downloadTarget("https://work.fixrate.test:8443/api/v1/documents/x"))
        assertNull(workspace.downloadTarget("data:text/csv;base64,abc"))
    }

    @Test fun `extra workspace windows require a gesture from the configured site`() {
        val workspace = WorkspaceOrigin.parse("https://work.fixrate.test", false)
        assertTrue(workspace.allowsPopup("https://work.fixrate.test/executor/tasks/x", true))
        assertFalse(workspace.allowsPopup("https://work.fixrate.test/executor/tasks/x", false))
        assertFalse(workspace.allowsPopup("https://external.test/planning", true))
        assertFalse(workspace.allowsPopup("about:blank", true))
    }

    @Test fun `local workbook gateway uses a separate verified origin and never opens as a main frame`() {
        val workspace = WorkspaceOrigin.parse("http://127.0.0.1:8770", true)
        val office = "http://localhost:8092"
        val bridge = "$office/fixrate-office/"
        assertTrue(workspace.allowsWorkbookResource(bridge, office, false, true))
        assertTrue(workspace.allowsWorkbookResource("$office/web-apps/apps/api/documents/api.js", office, false, true))
        assertFalse(workspace.allowsWorkbookResource(bridge, office, true, true))
        assertFalse(workspace.allowsWorkbookResource(bridge, office, false, false))
        assertFalse(workspace.allowsWorkbookResource("http://localhost:9001/fixrate-office/", office, false, true))
        assertFalse(workspace.allowsWorkbookResource(bridge, "http://127.0.0.1:8092", false, true))
        assertFalse(workspace.allowsWorkbookResource(bridge, "$office/path", false, true))
        assertFalse(WorkspaceOrigin.parse("https://fixrate.test", true).allowsWorkbookResource(bridge, office, false, true))
    }
}
