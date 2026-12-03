package ru.fixrate.field

import android.graphics.Bitmap
import android.graphics.Color
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.UUID
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class OfflineEvidenceTest {
    @Test fun photoCanBePreparedSavedAndReopenedWithoutAnApi() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val root = File(context.noBackupFilesDir, "test-${UUID.randomUUID()}").apply { mkdirs() }
        try {
            val source = File(root, "source.png")
            Bitmap.createBitmap(800, 600, Bitmap.Config.ARGB_8888).apply {
                eraseColor(Color.RED)
                source.outputStream().use { compress(Bitmap.CompressFormat.PNG, 100, it) }
                recycle()
            }
            val account = Account("https://fixrate.test", Profile("u1", "s1", "executor", "Тест"))
            val bundle = Bundle(Task("t1", 3, "in_progress", "ТО", "Насос"))
            val store = FieldStore(root)
            val file = store.photoFile(account, "t1", "p1")
            PhotoFiles.prepare(source, file)
            val photo = LocalPhoto("p1", "c1", "before", "front", file.sha256())
            store.put(account, Entry(bundle, Draft(3, "e1", photos = listOf(photo))))
            source.delete()
            val reopened = FieldStore(root)
            assertEquals(photo, reopened.get(account, "t1")?.draft?.photos?.single())
            assertEquals(photo.sha256, reopened.photoFile(account, "t1", "p1").sha256())
            assertTrue(file.length() in 1..10_485_760)
        } finally {
            root.deleteRecursively()
        }
    }
}
