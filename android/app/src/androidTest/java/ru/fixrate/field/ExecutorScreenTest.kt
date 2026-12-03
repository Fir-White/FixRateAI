package ru.fixrate.field

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.UUID
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ExecutorScreenTest {
    @get:Rule val compose = createEmptyComposeRule()

    @Test fun cachedReportIsVisibleWithoutLoginAndSurvivesActivityRecreation() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as FieldApplication
        val old = app.identity.value
        val account = Account("https://fixrate.invalid", Profile(UUID.randomUUID().toString(), "test-site", "executor", "Условный сотрудник"))
        val task = Task("test-ui", 7, "in_progress", "Проверка насоса без связи", "Тестовый насос")
        val execution = Execution("test-execution", 1, "draft", checklist = listOf(Check("test-check", "Осмотр")))
        val entry = Entry(Bundle(task, execution, listOf("edit_report", "upload_photo", "submit")),
            Draft(task.revision, execution.id, photos = listOf(LocalPhoto("p", "test-check", "before", "Сбоку", "test-hash"))))
        app.store.put(account, entry)
        app.identity.value = Identity(account)
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                compose.waitUntil(10_000) { compose.onAllNodesWithText(task.title).fetchSemanticsNodes().isNotEmpty() }
                compose.onNodeWithText(task.title).performClick()
                compose.onNodeWithText("Локальный черновик · 1 фото").assertIsDisplayed()
                compose.onNodeWithText("Для отправки нужен повторный вход.").assertIsDisplayed()
                scenario.recreate()
                compose.waitUntil(10_000) { compose.onAllNodesWithText("Локальный черновик · 1 фото").fetchSemanticsNodes().isNotEmpty() }
                compose.onNodeWithText("Локальный черновик · 1 фото").assertIsDisplayed()
                app.identity.value = Identity(account.copy(profile = account.profile.copy(siteId = "other-site")))
                compose.waitUntil(10_000) { compose.onAllNodesWithText("Мои задания").fetchSemanticsNodes().isNotEmpty() }
                compose.onNodeWithText(task.title).assertDoesNotExist()
            }
        } finally {
            app.identity.value = old
            File(File(app.noBackupFilesDir, "reports"), account.key).deleteRecursively()
        }
    }
}
