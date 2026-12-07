package ru.fixrate.field

import kotlinx.serialization.json.jsonObject
import org.junit.Assert.*
import org.junit.Test

class ReportRulesTest {
    private val task = Task("t1", 7, "in_progress", "ТО", "Насос")
    private val check = Check("c1", "Осмотр", required = true, photoRequired = true, answerKind = "boolean")
    private val report = Execution("e1", 1, "draft", checklist = listOf(check), photos =
        listOf(ServerPhoto("server-id", "before", "front", "c1")))
    private val bundle = Bundle(task, report)
    private val photo = LocalPhoto("p1", "c1", "after", "front", "hash")

    @Test fun `a local after image can complete a server-side before image with the same angle`() {
        val draft = Draft(7, "e1", answers = mapOf("c1" to "done"), photos = listOf(photo))
        assertTrue(submissionIssues(bundle, draft).isEmpty())
        assertTrue(submissionIssues(bundle, draft.copy(photos = listOf(photo.copy(viewKey = "left")))).isNotEmpty())
    }

    @Test fun `a numeric before-only rule survives caching and does not ask for a legacy pair`() {
        val configured = wireJson.decodeFromString<Check>(
            """{"id":"c1","text":"Осмотр","photoRequired":true,"photoPolicy":{"before":1,"after":0,"view_key":"front"}}""",
        )
        val cached = wireJson.encodeToJsonElement(Check.serializer(), configured).jsonObject
        assertNotNull(cached["photoPolicy"])
        val configuredBundle = bundle.copy(execution = report.copy(checklist = listOf(configured)))
        assertTrue(submissionIssues(configuredBundle, Draft(7, "e1")).isEmpty())
        assertTrue(submissionIssues(configuredBundle.copy(execution = configuredBundle.execution!!.copy(
            photos = listOf(ServerPhoto("wrong-angle", "before", "left", "c1")),
        )), Draft(7, "e1")).isNotEmpty())
    }

    @Test fun `required answer cannot be marked not done or erased`() {
        for (answer in listOf("not_done", "", null)) {
            val draft = Draft(7, "e1", answers = mapOf("c1" to answer), photos = listOf(photo))
            assertTrue(submissionIssues(bundle, draft).isNotEmpty())
        }
    }

    @Test fun `two copies of the same local frame do not satisfy a numeric minimum of two`() {
        val configured = check.copy(required = false, photoPolicy = PhotoPolicy(before = 0, after = 2))
        val configuredBundle = bundle.copy(execution = report.copy(checklist = listOf(configured), photos = emptyList()))
        val duplicateIssues = submissionIssues(configuredBundle, Draft(7, "e1", photos = listOf(photo, photo.copy(id = "duplicate"))))
        assertTrue(duplicateIssues.isNotEmpty())
        assertTrue(duplicateIssues.first().contains("«после» 1/2"))
        assertTrue(duplicateIssues.first().contains("Повторяющийся файл засчитан один раз"))
        assertTrue(submissionIssues(configuredBundle, Draft(7, "e1", photos = listOf(photo, photo.copy(id = "different", sha256 = "different")))).isEmpty())
    }

    @Test fun `same local photo used in both before and after is rejected as a phase conflict`() {
        val configured = check.copy(required = false, photoPolicy = PhotoPolicy(before = 1, after = 1, viewKey = "front"))
        val configuredBundle = bundle.copy(execution = report.copy(checklist = listOf(configured), photos = emptyList()))
        val sameInBoth = listOf(
            LocalPhoto("p-before", "c1", "before", "front", "same-hash"),
            LocalPhoto("p-after", "c1", "after", "front", "same-hash"),
        )
        val issues = submissionIssues(configuredBundle, Draft(7, "e1", photos = sameInBoth))
        assertTrue(issues.isNotEmpty())
        assertTrue(issues.first().contains("одинаковый файл отмечен обеими фазами"))
        assertTrue(issues.first().contains("ракурс «front»"))
    }

    @Test fun `required acts can be attached offline as part of the same report`() {
        val withAct = bundle.copy(task = task.copy(requiredActs = listOf("test-act")))
        val draft = Draft(7, "e1", answers = mapOf("c1" to "done"), photos = listOf(photo))
        assertTrue(submissionIssues(withAct, draft).isNotEmpty())
        assertTrue(submissionIssues(withAct, draft.copy(photos = listOf(photo, photo.copy(id = "p2", actKind = "test-act")))).isEmpty())
    }
}
