package ru.fixrate.field

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class WorkspaceReportTest {
    @get:Rule val temp = TemporaryFolder()
    private val account = Account("https://fixrate.test", Profile("worker", "site", "executor", "Тест"))
    private val task = Task("task", 7, "in_progress", "ТО", "Насос")
    private val bundle = Bundle(task, Execution("attempt", 1, "draft", checklist = listOf(Check("check", "Осмотр"))),
        listOf("edit_report", "upload_photo", "submit"))
    private val target = WorkspaceReportTarget("task", 7, "attempt")

    @Test fun `photo and edits are durable before they enter the worker queue`() {
        val store = FieldStore(temp.root)
        store.cache(account, bundle)
        val reports = WorkspaceReport(store)
        val bytes = byteArrayOf(1, 2, 3)
        reports.stagePhoto(account, target, "check", "after", "front") { it.writeAtomic(bytes) }
        reports.save(account, target, WorkspaceReportText("Готово", mapOf("check" to "done")), WorkspaceReportAction.DRAFT)
        val reopened = FieldStore(temp.root)
        val draft = requireNotNull(reopened.get(account, task.id)?.draft)
        assertFalse(draft.queued)
        assertEquals("Готово", draft.narrative)
        assertEquals(mapOf("check" to "done"), draft.answers)
        val photo = draft.photos.single()
        assertEquals(bytes.sha256(), photo.sha256)
        assertArrayEquals(bytes, reopened.photoFile(account, task.id, photo.id).readBytes())
        assertNull(reopened.get(account.copy(profile = account.profile.copy(siteId = "other")), task.id))
    }

    @Test fun `stale attempts and queued drafts cannot be overwritten`() {
        val store = FieldStore(temp.root)
        store.cache(account, bundle)
        val reports = WorkspaceReport(store)
        val text = WorkspaceReportText("Готово", mapOf("check" to "done"))
        assertThrows(IllegalStateException::class.java) {
            reports.save(account, target.copy(executionId = "other"), text, WorkspaceReportAction.SYNC)
        }
        assertNull(store.get(account, task.id)?.draft)
        reports.save(account, target, text, WorkspaceReportAction.SYNC)
        assertThrows(IllegalStateException::class.java) {
            reports.save(account, target, text.copy(narrative = "Не перезаписывать"), WorkspaceReportAction.DRAFT)
        }
        assertEquals("Готово", store.get(account, task.id)?.draft?.narrative)
    }

    @Test fun `revoked photo action does not read or persist the file`() {
        val store = FieldStore(temp.root)
        store.cache(account, bundle.copy(allowedActions = listOf("edit_report")))
        assertThrows(IllegalStateException::class.java) {
            WorkspaceReport(store).stagePhoto(account, target, "check", "before", "front") {
                fail("A photo without permission must not be imported")
            }
        }
        assertNull(store.get(account, task.id)?.draft)
    }

    @Test fun `a required act can be saved from the same report and counted for submission`() {
        val store = FieldStore(temp.root)
        store.cache(account, bundle.copy(task = task.copy(requiredActs = listOf("Акт"))))
        val reports = WorkspaceReport(store)
        reports.stageAct(account, target, "Акт") { it.writeAtomic(byteArrayOf(1, 2, 3)) }
        assertTrue(reports.save(account, target,
            WorkspaceReportText("", emptyMap()), WorkspaceReportAction.SUBMIT).draft?.submit == true)
        assertEquals("Акт", FieldStore(temp.root).get(account, task.id)?.draft?.photos?.single()?.actKind)
    }

    @Test fun `camera reservation survives reopening and only the bound account and attempt can save it`() {
        val store = FieldStore(temp.root)
        store.cache(account, bundle)
        val capture = WorkspaceReport(store).reserveCamera(account, target, "check", "before", "Side")
        val reopened = FieldStore(temp.root)
        val reports = WorkspaceReport(reopened)
        assertEquals(capture, reopened.pendingCapture(account))
        assertThrows(IllegalStateException::class.java) {
            reports.finishCamera(account.copy(profile = account.profile.copy(siteId = "other")), capture) {
                fail("Do not read an image from another account")
            }
        }
        assertThrows(IllegalStateException::class.java) {
            reports.save(account, target, WorkspaceReportText("", emptyMap()), WorkspaceReportAction.SUBMIT)
        }
        val result = reports.finishCamera(account, capture) { it.writeAtomic(byteArrayOf(1, 2, 3)) }
        val photo = result.draft!!.photos.single()
        assertEquals(listOf("check", "before", "Side"), listOf(photo.itemId, photo.phase, photo.viewKey))
        assertNull(reopened.pendingCapture(account))
        assertFalse(result.draft!!.queued)
        assertArrayEquals(byteArrayOf(1, 2, 3), reopened.photoFile(account, task.id, photo.id).readBytes())
    }
}
