package ru.fixrate.field

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class FieldStoreTest {
    @get:Rule val temp = TemporaryFolder()
    private val first = Account("https://fixrate.test", Profile("u1", "s1", "executor", "Тест"))

    @Test fun `draft and request survive reopening but are not visible to a different account`() {
        val root = temp.root
        val task = Task("t1", 7, "assigned", "ТО", "Насос")
        val draft = Draft(baseRevision = 7, queued = true, intent = IntentRecord(Step.START, 7))
        FieldStore(root).put(first, Entry(Bundle(task), draft))
        val store = FieldStore(root)
        assertEquals(draft, store.get(first, task.id)?.draft)
        assertTrue(store.list(first.copy(profile = first.profile.copy(userId = "u2"))).isEmpty())
        assertTrue(store.list(first.copy(profile = first.profile.copy(siteId = "s2"))).isEmpty())
        assertTrue(store.list(first.copy(origin = "https://other.test")).isEmpty())
    }

    @Test fun `deleting cache retains entries with unsent data`() {
        val store = FieldStore(temp.root)
        val task = Task("t1", 7, "assigned", "ТО", "Насос")
        store.put(first, Entry(Bundle(task)))
        store.put(first, Entry(Bundle(task.copy(id = "t2")), Draft(baseRevision = 7)))
        store.prune(first, emptySet())
        assertEquals(listOf("t2"), store.list(first).map { it.bundle.task.id })
    }

    @Test fun `camera slot survives process restart and is private to original user and site`() {
        val capture = Capture(first.key, "t1", "capture-1", "c1", "before", "Фронт", baseRevision = 7, executionId = "e1")
        assertTrue(FieldStore(temp.root).reserveCapture(first, capture))
        val store = FieldStore(temp.root)
        assertEquals(capture, store.pendingCapture(first))
        assertTrue(capture.isFor(Draft(7, "e1")))
        assertFalse(capture.isFor(Draft(7, "e2")))
        assertNull(store.pendingCapture(first.copy(profile = first.profile.copy(siteId = "s2"))))
        assertFalse(store.reserveCapture(first, capture.copy(id = "capture-2")))
        store.endCapture(first, "capture-2")
        assertEquals(capture, store.pendingCapture(first))
        store.endCapture(first, "capture-1")
        assertNull(store.pendingCapture(first))
    }
}
