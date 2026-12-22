package ru.fixrate.field

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

internal val wireJson = Json { ignoreUnknownKeys = true }

@Serializable
data class Profile(
    val userId: String, val siteId: String, val role: String, val name: String,
    val siteName: String = "", val email: String = "", val timezone: String = "UTC",
    val permissionProfile: String? = null, val permissions: List<String> = emptyList(),
    val workbookEditorOrigin: String? = null,
)

@Serializable
data class Account(val origin: String, val profile: Profile) {
    val key: String get() = "$origin\u0000${profile.userId}\u0000${profile.siteId}".toByteArray().sha256()
    internal val screenKey: String get() = "$key:${profile.role}"
}

@Serializable
data class Session(val account: Account, val cookie: String, val csrf: String, val expiresAt: Long)

@Serializable
data class Site(@SerialName("site_id") val id: String, val name: String, val role: String)

@Serializable
data class Task(
    val id: String, val revision: Long, val state: String, val title: String, val equipmentName: String,
    val instructions: String? = null, val mandatoryDueDate: String? = null,
    val scheduledStart: String? = null, val equipmentId: String? = null,
    val lateAcceptanceBlocked: Boolean = false, val isOverdue: Boolean = false,
    val requiredActs: List<String> = emptyList(), val measurementRequirements: List<Measurement> = emptyList(),
    val code: String = "", val operationCode: String = "", val activeExecutionId: String? = null,
)

@Serializable
data class Measurement(
    @SerialName("parameter_code") val code: String, val unit: String,
    val required: Boolean = true, val phases: List<String> = listOf("before", "after"),
)

@Serializable
data class Reading(
    @SerialName("equipment_id") val equipmentId: String,
    @SerialName("parameter_code") val code: String, val value: String, val unit: String,
    @SerialName("measured_at") val measuredAt: String, val phase: String,
)

@Serializable
data class Actual(
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("performed_at") val performedAt: String? = null,
    @SerialName("person_hours") val personHours: String? = null,
)

@Serializable
data class PhotoPolicy(
    val before: Int, val after: Int,
    @SerialName("view_key") val viewKey: String? = null,
    @SerialName("view_note") val viewNote: String? = null,
)

@Serializable
data class Check(
    val id: String, val text: String, val required: Boolean = false, val photoRequired: Boolean = false,
    val answerKind: String = "text", val unit: String? = null, val answer: String? = null,
    val photoPolicy: PhotoPolicy? = null,
) {
    val requiresPhoto: Boolean get() = photoPolicy?.let { it.before > 0 || it.after > 0 } ?: photoRequired
}

@Serializable
data class ServerPhoto(val id: String, val phase: String, val viewKey: String, val checklistItemId: String)

@Serializable
data class Act(val id: String, val kind: String? = null, val verified: Boolean = false, val url: String? = null)

@Serializable
data class Execution(
    val id: String, val attemptNumber: Int, val state: String, val narrative: String = "",
    val checklist: List<Check> = emptyList(), val photos: List<ServerPhoto> = emptyList(),
    val acts: List<Act> = emptyList(), val actual: Actual? = null, val readings: List<Reading> = emptyList(),
)

@Serializable
data class Decision(val executionId: String, val verdict: String, val reason: String)

@Serializable
data class Bundle(
    val task: Task, val execution: Execution? = null, val allowedActions: List<String> = emptyList(),
    val plannedChecklist: List<Check> = emptyList(), val decision: Decision? = null,
    val actualRequired: Boolean = false,
)

@Serializable
data class LocalPhoto(
    val id: String, val itemId: String, val phase: String, val viewKey: String, val sha256: String,
    val actKind: String? = null,
)

@Serializable
internal data class Capture(
    val accountKey: String, val taskId: String, val id: String,
    val item: String, val phase: String, val view: String, val act: String? = null,
    val baseRevision: Long = 0, val executionId: String? = null,
) {
    fun isFor(draft: Draft) = draft.baseRevision == baseRevision && draft.executionId == executionId
}

@Serializable
enum class Step { START, SAVE, PHOTO, SUBMIT }

@Serializable
data class IntentRecord(
    val step: Step, val revision: Long, val executionId: String? = null,
    val photoId: String? = null, val knownFiles: Set<String> = emptySet(),
)

@Serializable
data class Draft(
    val baseRevision: Long, val executionId: String? = null, val start: Boolean = false,
    val narrative: String? = null, val answers: Map<String, String?> = emptyMap(),
    val actual: Actual? = null, val readings: List<Reading>? = null,
    val photos: List<LocalPhoto> = emptyList(), val submit: Boolean = false,
    val queued: Boolean = false, val intent: IntentRecord? = null, val problem: String? = null,
) {
    val hasText: Boolean get() = narrative != null || answers.isNotEmpty() || actual != null || readings != null
}

@Serializable
data class Entry(val bundle: Bundle, val draft: Draft? = null)

fun Bundle.checklist(draft: Draft? = null): List<Check> =
    if (draft?.start == true || execution == null) {
        plannedChecklist.ifEmpty { execution?.checklist.orEmpty() }.map { it.copy(answer = null) }
    } else execution.checklist

fun submissionIssues(bundle: Bundle, draft: Draft): List<String> = buildList {
    val report = bundle.execution.takeUnless { draft.start }
    val checks = bundle.checklist(draft)
    if (checks.isEmpty()) add("Чек-лист недоступен. Обновите задание при связи.")
    val checksById = checks.associateBy { it.id }
    val localEvidence = draft.photos.filter { it.actKind == null && it.phase in setOf("before", "after") && it.sha256.isNotBlank() }
    val localPhasesBySha = localEvidence.groupBy { it.sha256 }.mapValues { (_, list) -> list.map { it.phase }.toSet() }
    val localSlotsBySha = mutableMapOf<String, MutableSet<Pair<String, String>>>()
    for (photo in localEvidence) {
        val policy = checksById[photo.itemId]?.photoPolicy ?: continue
        val requiredCount = if (photo.phase == "before") policy.before else policy.after
        if (requiredCount > 0 && (policy.viewKey == null || photo.viewKey == policy.viewKey)) {
            localSlotsBySha.getOrPut(photo.sha256) { mutableSetOf() }.add(photo.itemId to photo.phase)
        }
    }
    for (check in checks) {
        val answer = if (check.id in draft.answers) draft.answers[check.id] else check.answer
        if (check.required && (answer.isNullOrBlank() || check.answerKind == "boolean" && answer != "done")) {
            add("Обязательный ответ: ${check.text}")
        }
        if (check.requiresPhoto) {
            val server = report?.photos.orEmpty().filter { it.checklistItemId == check.id }
            val local = draft.photos.filter { it.actKind == null && it.itemId == check.id }
            val policy = check.photoPolicy
            if (policy != null) {
                val matchingServer = server.filter { policy.viewKey == null || it.viewKey == policy.viewKey }
                val matchingLocal = local.filter { policy.viewKey == null || it.viewKey == policy.viewKey }
                val phaseConflict = matchingLocal.any { (localPhasesBySha[it.sha256]?.size ?: 0) > 1 }
                val itemConflict = matchingLocal.any { (localSlotsBySha[it.sha256]?.size ?: 0) > 1 }
                val validLocal = matchingLocal.filter {
                    (localPhasesBySha[it.sha256]?.size ?: 0) <= 1 && (localSlotsBySha[it.sha256]?.size ?: 0) <= 1
                }
                val uniqueLocal = validLocal.distinctBy { it.phase to it.sha256 }
                val duplicatedPhases = validLocal.groupBy { it.phase }
                    .filterValues { list -> list.size > list.distinctBy { it.sha256 }.size }.keys
                val beforeCount = matchingServer.count { it.phase == "before" } + uniqueLocal.count { it.phase == "before" }
                val afterCount = matchingServer.count { it.phase == "after" } + uniqueLocal.count { it.phase == "after" }
                val deficits = buildList {
                    if (beforeCount < policy.before) add("«до» $beforeCount/${policy.before}")
                    if (afterCount < policy.after) add("«после» $afterCount/${policy.after}")
                }
                if (deficits.isNotEmpty()) {
                    val details = buildString {
                        append("Не хватает уникальных фото: ${check.text} — ${deficits.joinToString(", ")}")
                        policy.viewKey?.let { append(" (ракурс «$it»)") }
                        if (phaseConflict) append(". Переснимите фото «до» и «после»: одинаковый файл отмечен обеими фазами")
                        if (itemConflict) append(". Один и тот же файл отмечен в разных пунктах; нужны отдельные кадры")
                        if (("before" in duplicatedPhases && beforeCount < policy.before) ||
                            ("after" in duplicatedPhases && afterCount < policy.after)) {
                            append(". Повторяющийся файл засчитан один раз; добавьте отдельный снимок")
                        }
                        append(".")
                    }
                    add(details)
                }
            } else {
                val angles = server.map { it.phase to it.viewKey } + local.map { it.phase to it.viewKey }
                if (angles.none { (phase, angle) -> phase == "before" && ("after" to angle) in angles }) {
                    add("Нужна пара «до/после» одного ракурса: ${check.text}")
                }
            }
        }
    }
    val actual = draft.actual ?: report?.actual
    if (bundle.actualRequired && (actual?.startedAt.isNullOrBlank() || actual?.performedAt.isNullOrBlank() ||
            actual?.personHours?.toBigDecimalOrNull()?.signum() != 1)) {
        add("Укажите фактические даты начала, завершения и трудозатраты.")
    }
    val readings = draft.readings ?: report?.readings.orEmpty()
    for (requirement in bundle.task.measurementRequirements.filter { it.required }) {
        for (phase in requirement.phases) {
            if (readings.none { it.code == requirement.code && it.phase == phase && it.unit == requirement.unit &&
                    it.value.toBigDecimalOrNull() != null && it.measuredAt.isNotBlank() }) {
                add("Нужно показание ${requirement.code} (${if (phase == "before") "до" else "после"}).")
            }
        }
    }
    for (kind in bundle.task.requiredActs) {
        if (report?.acts.orEmpty().none { it.kind == kind } && draft.photos.none { it.actKind == kind }) {
            add("Прикрепите акт: $kind.")
        }
    }
}
