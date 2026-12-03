package ru.fixrate.field

import org.junit.Assert.*
import org.junit.Test

class ConflictTest {
    private val task = Task("t1", 3, "in_progress", "ТО", "Насос")
    private val report = Execution("e1", 1, "draft", checklist = listOf(Check("c1", "Осмотр", answer = "старый")))
    private val base = Bundle(task, report, listOf("edit_report", "upload_photo", "submit"))
    private val photo = LocalPhoto("p1", "c1", "before", "front", "hash")
    private val draft = Draft(3, "e1", photos = listOf(photo), submit = true)

    @Test fun `checking new server state preserves photos but does not repeat consent to submit`() {
        val updated = base.copy(task = task.copy(revision = 5), execution = report.copy(narrative = "добавлено отдельно"))
        val rebased = rebaseDraft(base, updated, draft)
        assertEquals(5L, rebased?.baseRevision)
        assertEquals(listOf(photo), rebased?.photos)
        assertFalse(rebased!!.submit)
        assertFalse(rebased.queued)
    }

    @Test fun `checking new server state never overwrites a changed field or changes attempt`() {
        val updated = base.copy(task = task.copy(revision = 5),
            execution = report.copy(checklist = listOf(report.checklist[0].copy(answer = "другой ответ"))))
        assertNull(rebaseDraft(base, updated, draft.copy(answers = mapOf("c1" to "локальный ответ"))))
        assertNull(rebaseDraft(base, updated.copy(execution = report.copy(id = "e2")), draft))
        assertNull(rebaseDraft(base, updated, draft.copy(intent = IntentRecord(Step.PHOTO, 3, "e1", "p1"))))
    }
}
