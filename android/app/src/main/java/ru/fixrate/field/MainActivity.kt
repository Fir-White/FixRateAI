package ru.fixrate.field

import android.os.Bundle as ActivityState
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

class MainActivity : ComponentActivity() {
    private val model by viewModels<FieldViewModel>()

    override fun onCreate(savedInstanceState: ActivityState?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.BLACK),
        )
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val recoveryTask = intent.getStringExtra(EXTRA_RECOVERY_TASK).takeIf { callingActivity?.packageName == packageName }
        if (savedInstanceState == null) recoveryTask?.let(model::openRecovery)
        if (recoveryTask == null && model.identity.value.session != null) model.refresh()
        setContent {
            val colors = if (isSystemInDarkTheme()) darkColorScheme(
                primary = Color(0xFF90E8C5), onPrimary = Color(0xFF003827),
                background = Color(0xFF101B19), surface = Color(0xFF14211E),
            ) else lightColorScheme(
                primary = Color(0xFF006B54), onPrimary = Color.White,
                background = Color(0xFFF3F8F6), surface = Color(0xFFFFFFFF),
                secondaryContainer = Color(0xFFDBF1E8), onSecondaryContainer = Color(0xFF10382E),
            )
            MaterialTheme(colorScheme = colors) { FieldRoot(model, recoveryTask, ::finish) }
        }
    }

    internal companion object {
        const val EXTRA_RECOVERY_TASK = "recovery-task"
    }
}

@Composable
private fun FieldRoot(model: FieldViewModel, recoveryTask: String?, closeRecovery: () -> Unit) {
    val identity by model.identity.collectAsStateWithLifecycle()
    val currentUi by model.ui.collectAsStateWithLifecycle()
    val selected by model.selected.collectAsStateWithLifecycle()
    var signingIn by rememberSaveable { mutableStateOf(false) }
    var accountMenu by remember { mutableStateOf(false) }
    var logout by remember { mutableStateOf(false) }
    val account = identity.account
    val ui = if (account?.screenKey == currentUi.scope) currentUi
        else FieldUi(busy = currentUi.busy)
    val workspace = account != null && !signingIn
    val closeTask = if (recoveryTask == null) model::closeTask else closeRecovery
    BackHandler(workspace && selected != null, onBack = closeTask)
    BackHandler(signingIn && account != null) { signingIn = false }
    LaunchedEffect(workspace, account?.key, selected) {
        if (workspace && selected != null && account?.profile?.role == "chief_engineer" &&
            ui.selected == null && !ui.busy) model.refreshTask(selected!!)
    }

    Scaffold(
        containerColor = Color.Black,
        contentWindowInsets = WindowInsets.safeDrawing,
    ) { insets ->
        Column(Modifier.fillMaxSize().padding(insets).background(MaterialTheme.colorScheme.background).imePadding()) {
            if (!workspace) {
                LoginScreen(account, ui.busy, ui.notice, { origin, email, password ->
                    model.login(origin, email, password, signingIn) { signingIn = false }
                }, if (account != null) ({ signingIn = false }) else null)
                return@Column
            }
            checkNotNull(account)
            Surface(color = MaterialTheme.colorScheme.surface, tonalElevation = 2.dp) {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (selected != null) TextButton(onClick = closeTask, enabled = !ui.busy) { Text("‹ Назад") }
                    Column(Modifier.weight(1f).padding(start = 4.dp)) {
                        Text("FixRate", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                        Text(account.profile.siteName.ifBlank { "Рабочий объект" }, style = MaterialTheme.typography.bodySmall)
                    }
                    Box {
                        TextButton(onClick = { accountMenu = true }, enabled = !ui.busy) { Text("Профиль") }
                        DropdownMenu(expanded = accountMenu, onDismissRequest = { accountMenu = false }) {
                            DropdownMenuItem(text = { Text(account.profile.name) }, onClick = {}, enabled = false)
                            ui.sites.filter { it.id != account.profile.siteId }.forEach { site ->
                                DropdownMenuItem(text = { Text(site.name) }, onClick = { accountMenu = false; model.switchSite(site) })
                            }
                            if (identity.session == null) DropdownMenuItem(text = { Text("Войти снова") },
                                onClick = { accountMenu = false; signingIn = true })
                            DropdownMenuItem(text = { Text("Выйти") }, onClick = { accountMenu = false; logout = true })
                        }
                    }
                }
            }
            if (ui.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (identity.session == null) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Для отправки нужен повторный вход.", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    TextButton(onClick = { signingIn = true }) { Text("Войти") }
                }
            }
            if (logout) AlertDialog(onDismissRequest = { logout = false }, title = { Text("Выйти из FixRate?") },
                text = { Text("Локальные черновики сохранятся. Чтобы открыть и отправить их, войдите в ту же учётную запись и объект.") },
                confirmButton = { TextButton(onClick = { logout = false; model.logout() }) { Text("Выйти") } },
                dismissButton = { TextButton(onClick = { logout = false }) { Text("Отмена") } })

            when (account.profile.role) {
                "executor" -> {
                    val entry = ui.entries.firstOrNull { it.bundle.task.id == selected }
                    if (entry != null) ExecutorScreen(model, entry, ui, recovery = recoveryTask == selected)
                    else TaskList(false, ui, model)
                }
                "chief_engineer" -> {
                    val detail = ui.selected?.takeIf { it.task.id == selected }
                    if (selected != null && detail != null && identity.session != null) EngineerScreen(model, detail, ui)
                    else TaskList(true, ui, model)
                }
                else -> Column(Modifier.padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("Роль работает в веб-кабинете", style = MaterialTheme.typography.headlineSmall)
                    Text("Полевой клиент доступен исполнителям и главным инженерам. При необходимости выберите другой объект в профиле.")
                    ui.notice?.let { Note(it) }
                }
            }
        }
    }
}

@Composable
private fun LoginScreen(
    account: Account?, busy: Boolean, notice: String?, login: (String, String, String) -> Unit, back: (() -> Unit)?,
) {
    var origin by rememberSaveable { mutableStateOf(account?.origin.orEmpty()) }
    var email by rememberSaveable { mutableStateOf(account?.profile?.email.orEmpty()) }
    var password by remember { mutableStateOf("") }
    LazyColumn(
        modifier = Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 24.dp, vertical = 28.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            Text("FIXRATE / ПОЛЕВОЙ КАБИНЕТ", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
            Spacer(Modifier.height(10.dp))
            Text("Работа на объекте", style = MaterialTheme.typography.headlineLarge)
            Text("Войдите и загрузите задания перед выездом. На объекте фото можно прикреплять без связи.",
                Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodyLarge)
        }
        item { Input(origin, { origin = it }, "Адрес сервера", !busy, KeyboardType.Uri) }
        item { Input(email, { email = it }, "Рабочая почта", !busy, KeyboardType.Email) }
        item {
            OutlinedTextField(password, { password = it.take(1024) }, Modifier.fillMaxWidth(), label = { Text("Пароль") },
                enabled = !busy, singleLine = true, visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done))
        }
        if (notice != null) item { Note(notice) }
        item {
            Button(onClick = {
                val secret = password
                password = ""
                login(origin, email, secret)
            }, enabled = !busy && origin.isNotBlank() && email.isNotBlank() && password.isNotEmpty(),
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp)) { Text(if (busy) "Подключение…" else "Войти") }
        }
        if (back != null) item { TextButton(onClick = back) { Text("Вернуться к локальным заданиям") } }
    }
}

@Composable
private fun TaskList(engineer: Boolean, ui: FieldUi, model: FieldViewModel) {
    var onlyLocal by rememberSaveable { mutableStateOf(false) }
    val pending = ui.entries.count { it.draft != null }
    val list = if (engineer) ui.queue else ui.entries.filter { !onlyLocal || it.draft != null }
        .sortedWith(compareBy<Entry> { it.draft == null }.thenBy { it.bundle.task.mandatoryDueDate.orEmpty() })
        .map { it.bundle.task }
    val drafts = ui.entries.associate { it.bundle.task.id to it.draft }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            Text(if (engineer) "Приёмка работ" else "Мои задания", style = MaterialTheme.typography.headlineMedium)
            Text(if (engineer) "Отчёты, ожидающие решения" else "Загрузите задания перед выездом, чтобы открыть их без связи.")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = model::refresh, enabled = !ui.busy) { Text("Обновить") }
                if (!engineer) FilterChip(onlyLocal, { onlyLocal = !onlyLocal }, label = { Text("На устройстве · $pending") })
            }
        }
        ui.notice?.let { item { Note(it) } }
        if (list.isEmpty() && !ui.busy) item {
            Note(if (engineer) "Нет отчётов для приёмки или список ещё не загружен." else
                if (onlyLocal) "На устройстве нет черновиков." else "Заданий нет. Обновите список при наличии связи.")
        }
        items(list, key = { it.id }) { task ->
            val draft = drafts[task.id]
            Card(onClick = { if (!engineer || !ui.busy) model.open(task.id) }, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    Text(status(task.state), color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge)
                    Text(task.title, style = MaterialTheme.typography.titleMedium)
                    Text(task.equipmentName)
                    task.mandatoryDueDate?.let { Text("Срок: ${displayDate(it)}", style = MaterialTheme.typography.bodySmall) }
                    if (draft != null) Text(draftLabel(draft), style = MaterialTheme.typography.labelMedium,
                        color = if (draft.problem == null) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
                }
            }
        }
    }
}

@Composable
internal fun Input(value: String, change: (String) -> Unit, title: String, enabled: Boolean = true,
    type: KeyboardType = KeyboardType.Text, multiline: Boolean = false) {
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), label = { Text(title) }, enabled = enabled,
        singleLine = !multiline, minLines = if (multiline) 3 else 1,
        keyboardOptions = KeyboardOptions(keyboardType = type))
}

@Composable
internal fun Note(text: String) {
    Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth()) {
        Text(text, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onSecondaryContainer)
    }
}

internal fun status(state: String) = when (state) {
    "assigned" -> "Назначено"
    "in_progress" -> "В работе"
    "submitted" -> "На приёмке"
    "rework_required", "rework" -> "На доработке"
    "accepted", "completed" -> "Принято"
    "cancelled" -> "Отменено"
    else -> "Запланировано"
}

internal fun draftLabel(draft: Draft): String = when {
    draft.problem != null -> "Требуется внимание · данные на устройстве"
    draft.queued && draft.submit -> "Ожидает отправки инженеру"
    draft.queued -> "Ожидает синхронизации"
    else -> "Локальный черновик · ${draft.photos.size} фото"
}

private val dateFormatter = DateTimeFormatter.ofPattern("dd MMM yyyy", Locale.forLanguageTag("ru"))
internal fun displayDate(value: String): String = runCatching { LocalDate.parse(value).format(dateFormatter) }.getOrDefault(value)
internal fun displayTime(value: String): String = runCatching {
    OffsetDateTime.parse(value).format(DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm XXX"))
}.getOrDefault(value)
