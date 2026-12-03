package ru.fixrate.field

import java.io.File
import java.util.UUID
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

internal val workspaceReportJson = Json(wireJson) { encodeDefaults = true }

@Serializable
internal data class WorkspaceReportTarget(val taskId: String, val revision: Long, val executionId: String)

@Serializable
internal data class WorkspaceReportText(
    val narrative: String, val answers: Map<String, String?>, val actual: Actual? = null, val readings: List<Reading> = emptyList(),
)

@Serializable
internal enum class WorkspaceReportAction { DRAFT, SYNC, SUBMIT }

internal class WorkspaceReport(private val store: FieldStore) {
    fun save(account: Account, target: WorkspaceReportTarget, text: WorkspaceReportText, action: WorkspaceReportAction): Entry =
        change(account, target, if (action == WorkspaceReportAction.SUBMIT) "submit" else "edit_report") { bundle, draft ->
            val ids = bundle.execution?.checklist.orEmpty().map { it.id }.toSet()
            check(text.narrative.length <= 32_000 && text.answers.all { (id, value) -> id in ids && (value?.length ?: 0) <= 4000 } &&
                text.readings.size <= 200) { "Проверьте заполнение отчёта." }
            val next = draft.copy(
                narrative = text.narrative, answers = text.answers,
                actual = text.actual?.let { Actual(it.startedAt?.ifBlank { null }, it.performedAt?.ifBlank { null },
                    it.personHours?.ifBlank { null }) } ?: Actual(),
                readings = text.readings,
                queued = action != WorkspaceReportAction.DRAFT, submit = action == WorkspaceReportAction.SUBMIT,
            )
            if (next.submit) {
                val issues = submissionIssues(bundle, next)
                check(issues.isEmpty()) { issues.joinToString("\n") }
            }
            next
        }

    fun stagePhoto(account: Account, target: WorkspaceReportTarget, item: String, phase: String, view: String,
                   import: (File) -> Unit): Entry =
        stage(account, target, "upload_photo", import) { bundle, id, hash ->
            evidence(bundle, id, item, phase, view, hash)
        }

    fun reserveCamera(account: Account, target: WorkspaceReportTarget, item: String, phase: String, view: String): Capture {
        val capture = Capture(account.key, target.taskId, UUID.randomUUID().toString(), item, phase, view.trim(),
            baseRevision = target.revision, executionId = target.executionId)
        change(account, target, "upload_photo") { bundle, draft ->
            evidence(bundle, capture.id, item, phase, view, "")
            check(draft.photos.size < 30) { "Сначала синхронизируйте вложения: лимит — 30." }
            check(store.reserveCapture(account, capture)) { "Сначала завершите предыдущую съёмку." }
            draft
        }
        return capture
    }

    fun finishCamera(account: Account, capture: Capture, import: (File) -> Unit): Entry {
        check(capture.accountKey == account.key && store.pendingCapture(account) == capture)
        val target = WorkspaceReportTarget(capture.taskId, capture.baseRevision, checkNotNull(capture.executionId))
        val entry = stage(account, target, "upload_photo", import, capture.id) { bundle, id, hash ->
            evidence(bundle, id, capture.item, capture.phase, capture.view, hash)
        }
        store.endCapture(account, capture.id)
        return entry
    }

    private fun evidence(bundle: Bundle, id: String, item: String, phase: String, view: String, hash: String): LocalPhoto {
        check(bundle.execution?.checklist?.any { it.id == item } == true && phase in setOf("before", "after") &&
            view.trim().length in 1..200) { "Проверьте пункт и ракурс снимка." }
        return LocalPhoto(id, item, phase, view.trim(), hash)
    }

    fun stageAct(account: Account, target: WorkspaceReportTarget, kind: String, import: (File) -> Unit): Entry =
        stage(account, target, "edit_report", import) { bundle, id, hash ->
            check(kind in bundle.task.requiredActs) { "Такой вид акта не указан в задании." }
            LocalPhoto(id, "", "other", "", hash, actKind = kind)
        }

    private fun stage(account: Account, target: WorkspaceReportTarget, action: String, import: (File) -> Unit,
                      captureId: String? = null, photo: (Bundle, String, String) -> LocalPhoto): Entry {
        val id = captureId ?: UUID.randomUUID().toString()
        val file = store.photoFile(account, target.taskId, id)
        var writeStarted = false
        try {
            return change(account, target, action, captureId) { bundle, draft ->
                if (captureId != null && draft.photos.any { it.id == id }) return@change draft
                check(draft.photos.size < 30) { "Сначала синхронизируйте вложения: лимит — 30." }
                val prepared = photo(bundle, id, "")
                writeStarted = true
                import(file)
                check(file.length() in 1..MAX_PHOTO_BYTES) { "Снимок пустой или превышает 10 МБ." }
                draft.copy(photos = draft.photos + prepared.copy(sha256 = file.sha256()))
            }
        } catch (error: Exception) {
            if (writeStarted) file.delete()
            throw error
        }
    }

    fun removePhoto(account: Account, target: WorkspaceReportTarget, id: String): Entry =
        change(account, target, "edit_report") { _, draft ->
            check(draft.photos.any { it.id == id })
            draft.copy(photos = draft.photos.filterNot { it.id == id })
        }.also { store.photoFile(account, target.taskId, id).delete() }

    private fun change(account: Account, target: WorkspaceReportTarget, action: String, captureId: String? = null, edit: (Bundle, Draft) -> Draft): Entry {
        check(account.profile.role == "executor") { "Отчёт доступен только исполнителю." }
        return checkNotNull(store.update(account, target.taskId) { entry ->
            val bundle = entry.bundle
            val draft = entry.draft ?: Draft(bundle.task.revision, bundle.execution?.id)
            val pending = store.pendingCapture(account)
            check(bundle.task.revision == target.revision && bundle.execution?.id == target.executionId &&
                draft.baseRevision == target.revision && draft.executionId == target.executionId &&
                "edit_report" in bundle.allowedActions && action in bundle.allowedActions &&
                bundle.execution?.state == "draft" && !draft.queued && draft.intent == null && draft.problem == null &&
                (if (captureId == null) pending?.taskId != target.taskId else pending?.id == captureId)) {
                "Отчёт изменился или больше недоступен для редактирования. Данные сохранены на устройстве."
            }
            entry.copy(draft = edit(bundle, draft))
        }) { "Откройте отчёт при наличии связи, чтобы сохранить задание на устройстве." }
    }
}
