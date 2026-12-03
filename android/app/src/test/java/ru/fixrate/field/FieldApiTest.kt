package ru.fixrate.field

import java.io.File
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class FieldApiTest {
    @get:Rule val temp = TemporaryFolder()

    @Test fun `release rejects cleartext and server URL cannot carry credentials or a path`() {
        assertThrows(IllegalArgumentException::class.java) { serverOrigin("http://127.0.0.1:8000", false) }
        assertThrows(IllegalArgumentException::class.java) { serverOrigin("https://user:pw@fixrate.test", false) }
        assertThrows(IllegalArgumentException::class.java) { serverOrigin("https://fixrate.test/path", false) }
        assertThrows(IllegalArgumentException::class.java) { serverOrigin("http://fixrate.test", true) }
        assertEquals("https://fixrate.test", serverOrigin(" HTTPS://FixRate.Test/ ", false))
    }

    @Test fun `login then sends a correctly scoped multipart photo with CSRF and revision`() {
        MockWebServer().use { server ->
            val origin = server.url("/").toString().trimEnd('/')
            server.enqueue(MockResponse().addHeader("Set-Cookie", "fixrate_session=session_123; Path=/; HttpOnly; Max-Age=28800")
                .setBody("""{"profile":{"userId":"u1","siteId":"s1","role":"executor","name":"Тест"},"csrfToken":"csrf_123"}"""))
            server.enqueue(MockResponse().setBody("""{"task":{"id":"t1","revision":8,"state":"in_progress","title":"ТО","equipmentName":"Насос"},"execution":{"id":"e1","attemptNumber":1,"state":"draft","photos":[{"id":"server-id","phase":"before","viewKey":"front","checklistItemId":"c1"}]}}"""))
            val file = File(temp.root, "photo.jpg").apply { writeText("evidence-bytes") }
            val session = FieldApi(origin).login("test@example.invalid", "test-password", "s1")
            assertEquals("s1", session.account.profile.siteId)
            val remote = FieldApi(origin, session) { file }
            val photo = LocalPhoto("p1", "c1", "before", "front",
                "3c2cc14b5c5beb243cf6ce364e02599dadd6ebccbd186c230f9f2139209ab7be")
            assertEquals(8L, remote.apply("t1", IntentRecord(Step.PHOTO, 7, "e1", "p1"), Draft(7, "e1", photos = listOf(photo))).task.revision)
            assertEquals("/api/v1/auth/login", server.takeRequest().path)
            val sent = server.takeRequest()
            assertEquals("/api/v1/maintenance/tasks/t1/photos", sent.path)
            assertEquals("fixrate_session=session_123", sent.getHeader("Cookie"))
            assertEquals("csrf_123", sent.getHeader("X-CSRF-Token"))
            val body = sent.body.readUtf8()
            assertTrue(body.contains("name=\"expected_revision\"") && body.contains("\r\n7\r\n"))
            assertTrue(body.contains("name=\"checklist_item_id\"") && body.contains("\r\nc1\r\n"))
            assertTrue(body.contains("Content-Type: image/jpeg") && body.contains("evidence-bytes"))
        }
    }
}
