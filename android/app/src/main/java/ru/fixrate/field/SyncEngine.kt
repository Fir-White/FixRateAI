package ru.fixrate.field

import java.io.IOException
import java.time.OffsetDateTime

interface ReportRemote {
    fun task(id: String): Bundle
    fun photoHash(id: String): String
    fun apply(id: String, intent: IntentRecord, draft: Draft): Bundle
}

enum class SyncResult { DONE, RETRY, AUTH, BLOCKED }

class SyncEngine(private val store: FieldStore, private val remote: ReportRemote) {
    fun send(account: Account, id: String): SyncResult {
        try {
            while (true) {
                val entry = store.get(account, id) ?: return SyncResult.DONE
                val draft = entry.draft?.takeIf { it.queued } ?: return SyncResult.DONE
                val current = remote.task(id)
                if (current.task.id != id) throw IOException("Неверный ответ сервера")
                val intent = draft.intent
                if (intent != null && current.task.revision > intent.revision) {
                    if (!reconciled(current, entry, draft, intent)) return conflict(account, id)
                    applyResult(account, id, current, draft, intent)
                    continue
                }
                if (current.task.revision != draft.baseRevision || current.execution?.id != draft.executionId) {
                    return conflict(account, id)
                }
                val photo = draft.photos.firstOrNull()
                val step = when {
                    draft.start -> Step.START
                    draft.hasText -> Step.SAVE
                    photo != null -> Step.PHOTO
                    draft.submit -> Step.SUBMIT
                    else -> {
                        store.put(account, Entry(current))
                        return SyncResult.DONE
                    }
                }
                val requiredAction = if (step == Step.PHOTO && photo?.actKind != null) "edit_report" else step.action
                if (requiredAction !in current.allowedActions) return conflict(account, id)
                val command = intent ?: IntentRecord(step, current.task.revision, current.execution?.id,
                    photo?.id.takeIf { step == Step.PHOTO }, current.execution.fileIds())
                if (command.step != step) return conflict(account, id)
                val writing = draft.copy(intent = command)
                if (intent == null) store.put(account, Entry(current, writing))
                val result = remote.apply(id, command, writing.payload(current))
                if (result.task.id != id || result.task.revision != command.revision + 1 ||
                    (step == Step.START && (result.execution == null || result.execution.id == command.executionId ||
                        "edit_report" !in result.allowedActions)) ||
                    (step != Step.START && result.execution?.id != command.executionId) ||
                    (step == Step.SUBMIT && result.execution?.state != "submitted")) {
                    throw IOException("Не удалось подтвердить изменение")
                }
                applyResult(account, id, result, writing, command)
            }
        } catch (e: ApiFailure) {
            return when (e.status) {
                401 -> SyncResult.AUTH
                408, 425, 429, 500, 502, 503, 504 -> SyncResult.RETRY
                409 -> conflict(account, id, e.message, clearIntent = true)
                404, 403 -> conflict(account, id, "Задание больше недоступно. Несинхронизированные данные сохранены.")
                else -> conflict(account, id, e.message, clearIntent = true)
            }
        } catch (_: IOException) {
            return SyncResult.RETRY
        }
    }

    private fun reconciled(current: Bundle, entry: Entry, draft: Draft, command: IntentRecord): Boolean {
        val report = current.execution ?: return false
        if (command.step == Step.SUBMIT) return report.id == command.executionId && report.state == "submitted"
        if (current.task.revision != command.revision + 1 || "edit_report" !in current.allowedActions) return false
        if (command.step == Step.START) return report.id != command.executionId &&
            report.attemptNumber == (entry.bundle.execution?.attemptNumber ?: 0) + 1 &&
            report.checklist.map { it.id }.toSet().containsAll(draft.photos.filter { it.actKind == null }.map { it.itemId })
        if (report.id != command.executionId) return false
        return when (command.step) {
            Step.SAVE -> {
                val intended = draft.payload(entry.bundle)
                intended.narrative == report.narrative && intended.answers.all { (key, value) ->
                    report.checklist.any { it.id == key && it.answer == value }
                } && sameActual(intended.actual, report.actual) &&
                    intended.readings.orEmpty().map(::readingKey).toSet() == report.readings.map(::readingKey).toSet()
            }
            Step.PHOTO -> {
                val photo = draft.photos.singleOrNull { it.id == command.photoId } ?: return false
                val matches = if (photo.actKind == null) {
                    report.photos.filter { it.checklistItemId == photo.itemId && it.phase == photo.phase &&
                        it.viewKey == photo.viewKey }.map { it.id }
                } else report.acts.filter { it.kind == photo.actKind }.map { it.id }
                val newId = matches.filterNot { it in command.knownFiles }.singleOrNull() ?: return false
                remote.photoHash(newId) == photo.sha256
            }
            else -> false
        }
    }

    private fun applyResult(account: Account, id: String, updated: Bundle, draft: Draft, command: IntentRecord) {
        val advanced = draft.copy(baseRevision = updated.task.revision, executionId = updated.execution?.id, intent = null)
        val next = when (command.step) {
            Step.START -> advanced.copy(start = false)
            Step.SAVE -> advanced.copy(narrative = null, answers = emptyMap(), actual = null, readings = null)
            Step.PHOTO -> advanced.copy(photos = draft.photos.filterNot { it.id == command.photoId })
            Step.SUBMIT -> advanced.copy(submit = false)
        }
        store.put(account, Entry(updated, next.takeIf { it.start || it.hasText || it.photos.isNotEmpty() || it.submit }))
        if (command.step == Step.PHOTO) command.photoId?.let { store.photoFile(account, id, it).delete() }
    }

    private fun conflict(account: Account, id: String, message: String? = null, clearIntent: Boolean = false): SyncResult {
        store.update(account, id) { entry ->
            entry.copy(draft = entry.draft?.let {
                it.copy(queued = false, intent = it.intent.takeUnless { clearIntent },
                    problem = message ?: "Задание изменилось на сервере. Локальные данные сохранены.")
            })
        }
        return SyncResult.BLOCKED
    }
}

private val Step.action: String get() = when (this) {
    Step.START -> "start"
    Step.SAVE -> "edit_report"
    Step.PHOTO -> "upload_photo"
    Step.SUBMIT -> "submit"
}

private fun Execution?.fileIds() = (this?.photos.orEmpty().map { it.id } + this?.acts.orEmpty().map { it.id }).toSet()
private fun Draft.payload(bundle: Bundle): Draft = copy(
    narrative = narrative ?: bundle.execution?.narrative.orEmpty(),
    actual = actual ?: bundle.execution?.actual,
    readings = readings?.filter { it.value.isNotBlank() && it.measuredAt.isNotBlank() } ?: bundle.execution?.readings.orEmpty(),
)

private fun at(value: String?): Any? = value?.let { runCatching { OffsetDateTime.parse(it).toInstant() }.getOrDefault(it) }
private fun decimal(value: String?): Any? = value?.toBigDecimalOrNull()?.stripTrailingZeros() ?: value
private fun sameActual(a: Actual?, b: Actual?) =
    at(a?.startedAt) == at(b?.startedAt) && at(a?.performedAt) == at(b?.performedAt) && decimal(a?.personHours) == decimal(b?.personHours)

private fun readingKey(r: Reading) = listOf(r.equipmentId, r.code, r.phase, r.unit, at(r.measuredAt), decimal(r.value))

internal fun rebaseDraft(base: Bundle, fresh: Bundle, draft: Draft): Draft? {
    if (draft.intent != null || draft.queued || draft.start || fresh.task.id != base.task.id ||
        fresh.task.revision < draft.baseRevision || "edit_report" !in fresh.allowedActions) return null
    val prior = base.execution ?: return null
    val current = fresh.execution?.takeIf { it.id == prior.id && it.id == draft.executionId && it.state == "draft" }
        ?: return null
    val oldChecks = prior.checklist.associateBy { it.id }
    val newChecks = current.checklist.associateBy { it.id }
    if (draft.answers.any { (id, value) ->
            val saved = newChecks[id] ?: return@any true
            saved.answer != oldChecks[id]?.answer && saved.answer != value
        }) return null
    if (draft.narrative != null && current.narrative != prior.narrative && current.narrative != draft.narrative) return null
    if (draft.actual != null && !sameActual(current.actual, prior.actual) && !sameActual(current.actual, draft.actual)) return null
    if (draft.readings != null && current.readings.map(::readingKey).toSet() != prior.readings.map(::readingKey).toSet()) return null
    if (draft.photos.any { if (it.actKind == null) it.itemId !in newChecks else it.actKind !in fresh.task.requiredActs }) return null
    return draft.copy(baseRevision = fresh.task.revision, submit = false, problem = null)
}
