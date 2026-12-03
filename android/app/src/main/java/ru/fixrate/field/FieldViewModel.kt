package ru.fixrate.field

import android.app.Application
import android.net.Uri
import androidx.core.content.FileProvider
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.viewModelScope
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
internal data class CaptureTicket(val uri: Uri?)

internal data class FieldUi(
    val entries: List<Entry> = emptyList(), val queue: List<Task> = emptyList(), val selected: Bundle? = null,
    val sites: List<Site> = emptyList(), val busy: Boolean = false, val notice: String? = null, val scope: String? = null,
)

internal class FieldViewModel(application: Application, private val saved: SavedStateHandle) : AndroidViewModel(application) {
    private val app = application as FieldApplication
    val identity = app.identity
    val ui = MutableStateFlow(FieldUi())
    val selected = saved.getStateFlow<String?>("task", null)
    val capture = MutableStateFlow<Capture?>(null)
    private var selectedAccount: String? = null

    init {
        viewModelScope.launch {
            combine(identity, app.store.changes) { current, _ -> current.account }.collect { account ->
                if (account?.screenKey != selectedAccount) {
                    if (selectedAccount != null) saved["task"] = null as String?
                    selectedAccount = account?.screenKey
                    ui.update { current ->
                        if (current.scope == selectedAccount) current else FieldUi(busy = current.busy, scope = selectedAccount)
                    }
                }
                val entries = if (account?.profile?.role == "executor") withContext(Dispatchers.IO) { app.store.list(account) } else emptyList()
                if (identity.value.account?.screenKey == account?.screenKey) {
                    ui.update { it.copy(entries = entries) }
                    capture.value = account?.let { app.store.pendingCapture(it) }
                }
            }
        }
    }

    fun login(origin: String, email: String, password: String, stayOnSite: Boolean, onSuccess: () -> Unit) = action {
        val base = serverOrigin(origin, BuildConfig.DEBUG)
        val known = identity.value.account
        val site = known?.profile?.siteId.takeIf { stayOnSite && known?.origin == base && known.profile.email.equals(email.trim(), true) }
        withContext(Dispatchers.IO) {
            app.network.withLock {
                val session = FieldApi(base).login(email.trim(), password, site)
                app.useIdentity(Identity(session.account, session))
            }
        }
        onSuccess()
        app.wakeSender()
        load()
    }

    fun refresh() = action { load() }

    fun openRecovery(id: String) {
        saved["task"] = id
    }

    private suspend fun load() {
        val active = identity.value.session ?: throw ApiFailure(401, "Для связи с сервером войдите снова.")
        val tasks = remote(active) { session, api ->
            val account = session.account
            when (account.profile.role) {
                "executor" -> {
                    val tasks = api.list(false)
                    app.store.prune(account, tasks.map { it.id }.toSet())
                    for (task in tasks) {
                        if (app.store.get(account, task.id) == null) app.store.cache(account, Bundle(task))
                    }
                    tasks
                }
                "chief_engineer" -> {
                    val queue = api.list(true).filter { it.state == "submitted" }
                    scoped(account) { it.copy(queue = queue) }
                    emptyList()
                }
                else -> emptyList()
            }
        }
        for (task in tasks.filter { it.state in setOf("assigned", "in_progress", "rework_required") }) {
            withContext(Dispatchers.IO) {
                if (identity.value.session != active) throw CancellationException("Workspace changed")
                val account = active.account
                val existing = app.store.get(account, task.id)
                if (existing?.draft == null && (existing?.bundle?.task?.revision ?: -1) <= task.revision &&
                    (existing?.bundle?.task?.revision != task.revision ||
                        existing.bundle.execution == null && existing.bundle.plannedChecklist.isEmpty() &&
                        existing.bundle.allowedActions.isEmpty())) {
                    val bundle = try { app.api(active).task(task.id) }
                    catch (e: ApiFailure) {
                        if (e.status in listOf(403, 404)) return@withContext
                        if (e.status == 401) app.network.withLock { app.expire(active) }
                        throw e
                    }
                    app.network.withLock {
                        if (identity.value.session != active) throw CancellationException("Workspace changed")
                        app.store.cache(account, bundle)
                    }
                }
            }
        }
        remote(active) { session, api ->
            try {
                val sites = api.sites()
                scoped(session.account) { it.copy(sites = sites) }
            }
            catch (e: ApiFailure) { if (e.status != 404) throw e }
        }
    }

    fun open(id: String) {
        saved["task"] = id
        ui.update { it.copy(selected = null, notice = null) }
        refreshTask(id)
    }

    fun refreshTask(id: String) {
        if (identity.value.session == null) return
        action {
            remote { session, api ->
                try {
                    val bundle = api.task(id)
                    if (session.account.profile.role == "executor") app.store.cache(session.account, bundle)
                    else if (selected.value == id) scoped(session.account) { it.copy(selected = bundle) }
                } catch (e: ApiFailure) {
                    if (e.status in listOf(403, 404)) {
                        val remaining = app.store.list(session.account).map { it.bundle.task.id }.filterNot { it == id }
                        app.store.prune(session.account, remaining.toSet())
                    }
                    throw e
                }
            }
        }
    }

    fun closeTask() {
        saved["task"] = null as String?
        ui.update { it.copy(selected = null, notice = null) }
    }

    fun switchSite(site: Site) = action {
        remote { _, api ->
            val session = api.switchSite(site.id)
            app.useIdentity(Identity(session.account, session))
        }
        closeTask()
        app.wakeSender()
        load()
    }

    fun logout() = action {
        withContext(Dispatchers.IO) {
            app.network.withLock {
                val session = identity.value.session
                app.useIdentity(Identity())
                if (session != null) try { app.api(session).logout() } catch (_: IOException) { /* local logout is complete */ }
            }
        }
        closeTask()
    }

    fun begin(id: String) = local {
        val account = executor()
        app.store.update(account, id) { entry ->
            if (entry.draft == null && "start" in entry.bundle.allowedActions) {
                val draft = Draft(entry.bundle.task.revision, entry.bundle.execution?.id, start = true)
                entry.copy(draft = draft.copy(queued = entry.bundle.checklist(draft).isEmpty()))
            } else entry
        }
        app.wakeSender()
    }

    fun edit(id: String, change: (Draft) -> Draft) = local {
        val account = executor()
        updateEditable(account, id, change)
    }

    private fun updateEditable(account: Account, id: String, change: (Draft) -> Draft) {
        app.store.update(account, id) { entry ->
            val draft = entry.draft ?: Draft(entry.bundle.task.revision, entry.bundle.execution?.id)
            check(!draft.queued && draft.intent == null && (draft.start || "edit_report" in entry.bundle.allowedActions)) {
                "Отчёт сейчас недоступен для редактирования."
            }
            entry.copy(draft = change(draft))
        } ?: error("Задание не сохранено на устройстве.")
    }

    fun queue(id: String, submit: Boolean) = local {
        val account = executor()
        check(app.store.pendingCapture(account)?.taskId != id) { "Дождитесь сохранения снимка или отмените его прикрепление." }
        app.store.update(account, id) { entry ->
            val draft = entry.draft ?: Draft(entry.bundle.task.revision, entry.bundle.execution?.id)
            if (draft.queued) return@update entry
            if (!draft.start && "edit_report" !in entry.bundle.allowedActions) error("Отчёт недоступен.")
            if (draft.intent != null) error("Предыдущая отправка не подтверждена. Данные сохранены на устройстве.")
            if (submit) {
                val issues = submissionIssues(entry.bundle, draft)
                check(issues.isEmpty()) { issues.joinToString("\n") }
            }
            entry.copy(draft = draft.copy(submit = submit, queued = true, problem = null))
        }
        app.wakeSender()
    }

    fun retry(id: String) = local {
        val account = executor()
        check(app.store.pendingCapture(account)?.taskId != id) { "Сначала завершите прикрепление снимка." }
        app.store.update(account, id) { entry ->
            val draft = entry.draft ?: return@update entry
            entry.copy(draft = draft.copy(queued = true, problem = null))
        }
        app.wakeSender()
    }

    fun compareServer(id: String) = action {
        remote { session, api ->
            check(session.account.profile.role == "executor")
            val current = api.task(id)
            app.store.update(session.account, id) { entry ->
                val draft = requireNotNull(entry.draft)
                val restored = rebaseDraft(entry.bundle, current, draft)
                    ?: error("Нельзя безопасно сопоставить отчёты. Проверьте задание с главным инженером; фото остались на устройстве.")
                Entry(current, restored)
            }
            scoped(session.account) { it.copy(notice = "Черновик сверён. Проверьте фото и подтвердите отправку заново.") }
        }
    }

    fun removePhoto(task: String, id: String) = local {
        val account = executor()
        updateEditable(account, task) { draft -> draft.copy(photos = draft.photos.filterNot { it.id == id }) }
        app.store.photoFile(account, task, id).delete()
    }

    fun prepareCapture(task: String, item: String, phase: String, view: String, act: String?, camera: Boolean): CaptureTicket? {
        val account = identity.value.account?.takeIf { it.profile.role == "executor" } ?: return null
        return try {
            if (app.store.pendingCapture(account) != null) return null
            // Freeze the binding before giving an external activity access to the camera slot.
            updateEditable(account, task) { it }
            val draft = requireNotNull(app.store.get(account, task)?.draft)
            val target = Capture(account.key, task, UUID.randomUUID().toString(), item, phase, view.trim(), act,
                draft.baseRevision, draft.executionId)
            if (!app.store.reserveCapture(account, target)) return null
            capture.value = target
            val uri = if (camera) FileProvider.getUriForFile(app, "${app.packageName}.capture", rawCapture(target)) else null
            CaptureTicket(uri)
        } catch (e: Exception) {
            notice(e)
            null
        }
    }

    fun cameraFinished(success: Boolean) = finishCapture(null, success)
    fun pickerFinished(uri: Uri?) = finishCapture(uri, uri != null)
    fun hasRawCapture(target: Capture): Boolean = rawCapture(target).length() > 0

    private fun finishCapture(uri: Uri?, accepted: Boolean) {
        val active = identity.value.account ?: return
        val target = capture.value?.takeIf { it.accountKey == active.key } ?: app.store.pendingCapture(active) ?: return
        local {
            val raw = rawCapture(target)
            val account = executor()
            if (account.key != target.accountKey || app.store.pendingCapture(account)?.id != target.id) return@local
            try {
                if (accepted) {
                    val file = app.store.photoFile(account, target.taskId, target.id)
                    if (uri == null) PhotoFiles.prepare(raw, file)
                    else PhotoFiles.import(app.contentResolver, uri, app.captureDir, file)
                    val photo = LocalPhoto(target.id, target.item, target.phase, target.view, file.sha256(), target.act)
                    updateEditable(account, target.taskId) { draft ->
                        check(target.isFor(draft)) { "Попытка работы изменилась. Снимок нельзя прикрепить к другому отчёту." }
                        check(draft.photos.size < 30 || draft.photos.any { it.id == target.id }) { "Сначала синхронизируйте локальные снимки: лимит — 30." }
                        if (draft.photos.any { it.id == target.id }) draft else draft.copy(photos = draft.photos + photo)
                    }
                }
            } catch (e: Exception) {
                if (!raw.isFile) endCapture(account, target)
                throw e
            }
            endCapture(account, target)
        }
    }

    private fun endCapture(account: Account, target: Capture) {
        app.store.endCapture(account, target.id)
        rawCapture(target).delete()
        if (capture.value?.id == target.id) capture.value = null
    }

    private fun rawCapture(target: Capture) = File(app.captureDir, "${target.id.toByteArray().sha256()}.jpg")

    fun review(bundle: Bundle, verdict: String, reason: String, late: String) = action {
        remote { session, api ->
            check(session.account.profile.role == "chief_engineer" && "review" in bundle.allowedActions)
            val reportId = requireNotNull(bundle.execution?.id)
            try {
                val result = api.review(bundle.task, reportId, verdict, reason.trim(), late.trim())
                scoped(session.account) { current -> current.copy(selected = result, queue = current.queue.filterNot { it.id == bundle.task.id },
                    notice = if (verdict == "accepted") "Работа принята." else "Отчёт возвращён на доработку.") }
            } catch (e: IOException) {
                if (e !is ApiFailure || e.status == 409) {
                    val latest = api.task(bundle.task.id)
                    scoped(session.account) { current -> current.copy(selected = latest,
                        queue = if (latest.task.state == "submitted") current.queue else current.queue.filterNot { it.id == bundle.task.id }) }
                }
                throw e
            }
        }
    }

    fun verifyAct(bundle: Bundle, act: Act, reason: String) = action {
        remote { session, api ->
            val result = api.verifyAct(bundle.task, act, reason.trim())
            scoped(session.account) { it.copy(selected = result) }
        }
    }

    fun localPhoto(task: String, id: String): File? = identity.value.account?.let { app.store.photoFile(it, task, id) }
    suspend fun photo(id: String): ByteArray = remote { _, api -> api.photoBytes(id) }

    private fun executor(): Account = identity.value.account?.takeIf { it.profile.role == "executor" }
        ?: error("Действие доступно исполнителю.")

    private suspend fun <T> remote(expected: Session? = null, call: (Session, FieldApi) -> T): T = withContext(Dispatchers.IO) {
        app.network.withLock {
            val session = identity.value.session ?: throw ApiFailure(401, "Для связи с сервером войдите снова.")
            if (expected != null && session != expected) throw CancellationException("Workspace changed")
            try { call(session, app.api(session)) }
            catch (e: ApiFailure) {
                if (e.status == 401) app.expire(session)
                throw e
            }
        }
    }

    private fun action(run: suspend () -> Unit) {
        if (ui.value.busy) return
        ui.update { it.copy(busy = true, notice = null) }
        viewModelScope.launch {
            try { run() } catch (e: CancellationException) { throw e }
            catch (e: Exception) { notice(e) }
            finally { ui.update { it.copy(busy = false) } }
        }
    }

    private val localWrites = kotlinx.coroutines.sync.Mutex()
    private fun local(run: suspend () -> Unit) = viewModelScope.launch {
        try { localWrites.withLock { withContext(Dispatchers.IO) { run() } } }
        catch (e: CancellationException) { throw e }
        catch (e: Exception) { notice(e) }
    }

    private fun notice(e: Exception) {
        ui.update { it.copy(notice = when (e) {
            is ApiFailure -> e.message
            is IOException -> "Не удалось завершить действие. Проверьте связь или свободное место. Локальный отчёт не удалён."
            is IllegalArgumentException, is IllegalStateException -> e.message ?: "Действие недоступно."
            else -> "Не удалось завершить действие."
        }) }
    }

    private fun scoped(account: Account, transform: (FieldUi) -> FieldUi) {
        ui.update { transform(if (it.scope == account.screenKey) it else FieldUi(busy = it.busy, scope = account.screenKey)) }
    }
}
