package ru.fixrate.field

import android.graphics.Bitmap
import android.graphics.Color
import android.net.ConnectivityManager
import android.os.ParcelFileDescriptor
import android.provider.Settings
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LocalBackendTest {
    @Test fun offlineEvidenceSurvivesReopenAndIsAcceptedByChiefEngineer() {
        val args = InstrumentationRegistry.getArguments()
        val port = args.getString("isolatedFixRatePort")?.toIntOrNull()
        val password = args.getString("syntheticPassword")
        assumeTrue(port != null && password != null)
        val origin = serverOrigin("http://10.0.2.2:$port", true)
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext.applicationContext as FieldApplication
        val old = app.identity.value
        val session = FieldApi(origin).login("fixrate-demo-1@example.test", checkNotNull(password))
        assertEquals("executor", session.account.profile.role)
        val account = session.account
        val storeRoot = File(app.noBackupFilesDir, "reports")
        val root = File(storeRoot, account.key).apply { mkdirs() }
        val store = app.store
        val api = FieldApi(origin, session) { (task, photo) -> store.photoFile(account, task, photo) }
        try {
            val task = api.list(false).single { "чистка учебного узла" in it.title }
            val bundle = api.task(task.id)
            assertTrue("start" in bundle.allowedActions)
            val check = bundle.plannedChecklist.single()
            val capture = { phase: String, color: Int ->
                val raw = File(root, "$phase.png")
                val bmp = Bitmap.createBitmap(800, 600, Bitmap.Config.ARGB_8888)
                try {
                    bmp.eraseColor(color)
                    raw.outputStream().use { assertTrue(bmp.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                } finally { bmp.recycle() }
                val staged = store.photoFile(account, task.id, phase)
                PhotoFiles.prepare(raw, staged)
                raw.delete()
                LocalPhoto(phase, check.id, phase, "Тестовый ракурс", staged.sha256())
            }
            val photos: List<LocalPhoto>
            fun airplane(on: Boolean) {
                val descriptor = instrumentation.uiAutomation.executeShellCommand("cmd connectivity airplane-mode ${if (on) "enable" else "disable"}")
                ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { it.readBytes() }
            }
            airplane(true)
            try {
                assertEquals(1, Settings.Global.getInt(app.contentResolver, Settings.Global.AIRPLANE_MODE_ON, 0))
                val connectivity = app.getSystemService(ConnectivityManager::class.java)
                val disconnectDeadline = System.nanoTime() + 8_000_000_000L
                while (connectivity.activeNetwork != null && System.nanoTime() < disconnectDeadline) Thread.sleep(100)
                assertNull("Emulator stayed connected in airplane mode", connectivity.activeNetwork)
                photos = listOf(capture("before", Color.RED), capture("after", Color.BLUE))
                val draft = Draft(task.revision, start = true, answers = mapOf(check.id to "done"),
                    narrative = "Синтетический отчёт с Android", photos = photos, submit = true, queued = true)
                assertTrue(submissionIssues(bundle, draft).isEmpty())
                store.put(account, Entry(bundle, draft))
                val reopened = FieldStore(storeRoot)
                assertEquals(draft, reopened.get(account, task.id)?.draft)
                assertTrue(photos.all { reopened.photoFile(account, task.id, it.id).isFile })
                app.useIdentity(Identity(account, session))
                app.wakeSender()
                assertTrue(store.get(account, task.id)?.draft?.queued == true)
            } finally { airplane(false) }

            // A connection can be reported before the local route is usable; the worker
            // may need to pass its 15 s and 30 s backoff delays after the radio reconnects.
            val deadline = System.nanoTime() + 90_000_000_000L
            while (store.get(account, task.id)?.draft?.queued == true && System.nanoTime() < deadline) {
                Thread.sleep(250)
            }
            val remaining = store.get(account, task.id)?.draft
            assertNull("Worker did not complete: ${remaining?.problem}", remaining)
            val sent = api.task(task.id)
            assertEquals("submitted", sent.task.state)
            assertEquals(2, sent.execution?.photos?.size)
            assertEquals(photos.map { it.sha256 }.toSet(), sent.execution!!.photos.map { api.photoHash(it.id) }.toSet())

            val chief = FieldApi(origin).login("fixrate-demo-chief_engineer@example.test", password)
            assertEquals("chief_engineer", chief.account.profile.role)
            val quality = FieldApi(origin, chief)
            assertTrue(quality.list(true).any { it.id == task.id })
            val inspected = quality.task(task.id)
            assertTrue("review" in inspected.allowedActions)
            val accepted = quality.review(inspected.task, inspected.execution!!.id, "accepted", "Синтетическая приёмка", "")
            assertEquals("accepted", accepted.task.state)
            assertEquals("accepted", api.task(task.id).decision?.verdict)
            quality.logout()
            api.logout()
        } finally {
            app.useIdentity(old)
            root.deleteRecursively()
        }
    }
}
