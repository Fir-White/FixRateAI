package ru.fixrate.field

import java.io.IOException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class SyncEngineTest {
    @get:Rule val temp = TemporaryFolder()
    private val account = Account("https://fixrate.test", Profile("u1", "s1", "executor", "Тест"))
    private val task = Task("t1", 7, "in_progress", "ТО", "Насос")
    private val photo = LocalPhoto("p1", "c1", "before", "front", "test-hash")
    private val report = Execution("e1", 1, "draft", checklist = listOf(Check("c1", "Тест")))
    private val initial = Bundle(task, report, listOf("edit_report", "upload_photo", "submit"))

    @Test fun `lost photo response is reconciled after restart without a second upload`() {
        val store = FieldStore(temp.root)
        val api = Remote(initial).apply { dropResponse = true }
        store.put(account, Entry(initial, Draft(7, "e1", photos = listOf(photo), queued = true)))
        assertEquals(SyncResult.RETRY, SyncEngine(store, api).send(account, "t1"))
        assertEquals(Step.PHOTO, store.get(account, "t1")?.draft?.intent?.step)
        assertEquals(SyncResult.DONE, SyncEngine(FieldStore(temp.root), api).send(account, "t1"))
        assertEquals(1, api.uploads)
        assertNull(store.get(account, "t1")?.draft)
    }

    @Test fun `new revision never receives a pending upload automatically`() {
        val store = FieldStore(temp.root)
        val api = Remote(initial.copy(task = task.copy(revision = 8)))
        store.put(account, Entry(initial, Draft(7, "e1", photos = listOf(photo), queued = true)))
        assertEquals(SyncResult.BLOCKED, SyncEngine(store, api).send(account, "t1"))
        assertEquals(0, api.uploads)
        assertEquals(listOf(photo), store.get(account, "t1")?.draft?.photos)
    }

    @Test fun `pending evidence is not sent into a different attempt`() {
        val store = FieldStore(temp.root)
        val api = Remote(initial.copy(execution = report.copy(id = "e2")))
        store.put(account, Entry(initial, Draft(7, "e1", photos = listOf(photo), queued = true)))
        assertEquals(SyncResult.BLOCKED, SyncEngine(store, api).send(account, "t1"))
        assertEquals(0, api.uploads)
    }

    @Test fun `session expiry preserves the queue for the same identity`() {
        val store = FieldStore(temp.root)
        val api = Remote(initial).apply { expired = true }
        val draft = Draft(7, "e1", photos = listOf(photo), queued = true)
        store.put(account, Entry(initial, draft))
        assertEquals(SyncResult.AUTH, SyncEngine(store, api).send(account, "t1"))
        assertEquals(draft, store.get(account, "t1")?.draft)
        api.expired = false
        assertEquals(SyncResult.DONE, SyncEngine(store, api).send(account, "t1"))
    }

    @Test fun `offline start attaches evidence to the newly created own attempt and submits last`() {
        val store = FieldStore(temp.root)
        val assigned = Bundle(task.copy(state = "assigned"), allowedActions = listOf("start"), plannedChecklist = report.checklist)
        val api = Remote(assigned)
        store.put(account, Entry(assigned, Draft(7, start = true, photos = listOf(photo), submit = true, queued = true)))
        assertEquals(SyncResult.DONE, SyncEngine(store, api).send(account, "t1"))
        assertEquals(listOf(Step.START, Step.PHOTO, Step.SUBMIT), api.steps)
        assertEquals("submitted", store.get(account, "t1")?.bundle?.execution?.state)
    }

    private inner class Remote(var remote: Bundle) : ReportRemote {
        var dropResponse = false
        var expired = false
        var uploads = 0
        val steps = mutableListOf<Step>()
        override fun task(id: String): Bundle {
            if (expired) throw ApiFailure(401, "")
            return remote
        }
        override fun photoHash(id: String): String = "test-hash"
        override fun apply(id: String, intent: IntentRecord, draft: Draft): Bundle {
            check(intent.revision == remote.task.revision)
            steps += intent.step
            val revised = remote.task.copy(revision = intent.revision + 1)
            remote = when (intent.step) {
                Step.START -> initial.copy(task = revised.copy(state = "in_progress"))
                Step.PHOTO -> {
                    uploads++
                    remote.copy(task = revised, execution = remote.execution!!.copy(
                        photos = listOf(ServerPhoto("server-p1", photo.phase, photo.viewKey, photo.itemId))
                    ))
                }
                Step.SUBMIT -> remote.copy(task = revised.copy(state = "submitted"), execution = remote.execution!!.copy(state = "submitted"))
                Step.SAVE -> error("Unexpected write")
            }
            if (dropResponse) { dropResponse = false; throw IOException("response lost") }
            return remote
        }
    }
}
