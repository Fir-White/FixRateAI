package ru.fixrate.field

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.OffsetDateTime
import java.time.LocalDateTime
import java.time.ZoneId
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun ExecutorScreen(model: FieldViewModel, entry: Entry, ui: FieldUi, recovery: Boolean = false) {
    val bundle = entry.bundle
    val task = bundle.task
    val draft = entry.draft
    val report = bundle.execution.takeUnless { draft?.start == true }
    val checks = bundle.checklist(draft)
    val editable = !recovery && (draft?.start == true || "edit_report" in bundle.allowedActions) && draft?.queued != true && draft?.intent == null
    var submitDialog by rememberSaveable(task.id) { mutableStateOf(false) }
    var launchError by remember(task.id) { mutableStateOf<String?>(null) }
    var remove by remember(task.id) { mutableStateOf<LocalPhoto?>(null) }
    var preview by remember(task.id) { mutableStateOf<EvidencePreview?>(null) }
    val pending by model.capture.collectAsStateWithLifecycle()
    val camera = rememberLauncherForActivityResult(remember { FieldCamera() }, model::cameraFinished)
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent(), model::pickerFinished)
    val acquire: (String, String, String, String?, Boolean) -> Unit = { item, phase, angle, act, takePhoto ->
        launchError = null
        try {
            val ticket = model.prepareCapture(task.id, item, phase, angle, act, takePhoto)
            if (ticket != null) {
                if (takePhoto) camera.launch(checkNotNull(ticket.uri))
                else picker.launch("image/*")
            } else {
                launchError = "Завершите или отмените предыдущий выбор фотографии."
            }
        } catch (_: ActivityNotFoundException) {
            model.cameraFinished(false)
            launchError = "Нет доступной камеры или приложения выбора файлов."
        }
    }

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        header(bundle)
        ui.notice?.let { item { Note(it) } }
        launchError?.let { item { Note(it) } }
        if (draft != null) item {
            Note(draft.problem ?: draftLabel(draft))
            if (draft.problem != null || draft.queued) TextButton(onClick = { model.retry(task.id) }) { Text("Повторить синхронизацию") }
            if ((recovery || draft.problem != null) && !draft.queued && draft.intent == null && !draft.start) {
                TextButton(onClick = { model.compareServer(task.id) }, enabled = !ui.busy) { Text("Сверить с сервером") }
            }
        }
        pending?.takeIf { it.accountKey == model.identity.value.account?.key }?.let { target -> item {
            if (target.taskId == task.id && model.hasRawCapture(target)) {
                Note("На устройстве остался снимок, который ещё не прикреплён.")
                TextButton(onClick = { model.cameraFinished(true) }) { Text("Восстановить снимок") }
            } else Note("Предыдущий выбор фотографии ещё не завершён.")
            if (target.taskId != task.id) {
                TextButton(onClick = { model.open(target.taskId) }) { Text("Открыть задание снимка") }
            } else TextButton(onClick = { model.cameraFinished(false) }) { Text("Отменить прикрепление") }
        } }
        if (!recovery && draft == null && "start" in bundle.allowedActions) item {
            Button(onClick = { model.begin(task.id) }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                Text(if (task.state == "rework_required") "Начать новую попытку" else "Начать работу")
            }
            if (checks.isEmpty()) Text("Для первого открытия чек-листа нужна связь.", Modifier.padding(top = 8.dp))
        }
        if (report == null && draft?.start != true && "start" !in bundle.allowedActions) item {
            Note("Чек-лист недоступен. Если связь есть, обновите задание.")
            TextButton(onClick = { model.refreshTask(task.id) }, enabled = !ui.busy) { Text("Обновить задание") }
        }
        if (report != null || draft?.start == true) {
            item { Section("Фотоотчёт", "Локальные фото видны сразу и не требуют интернета.") }
            if (editable && checks.isNotEmpty()) item("photo-form") { PhotoForm(task.id, checks, acquire) }
            items(draft?.photos.orEmpty(), key = { "local-${it.id}" }) { photo ->
                val check = checks.firstOrNull { it.id == photo.itemId }
                EvidenceRow(photo.actKind ?: "${phaseName(photo.phase)} · ${photo.viewKey}", check?.text ?: "Акт", "На устройстве",
                    { preview = EvidencePreview(photo.id, task.id) }, if (editable) ({ remove = photo }) else null)
            }
            items(report?.photos.orEmpty(), key = { "server-${it.id}" }) { photo ->
                EvidenceRow("${phaseName(photo.phase)} · ${photo.viewKey}",
                    checks.firstOrNull { it.id == photo.checklistItemId }?.text.orEmpty(), "На сервере",
                    { preview = EvidencePreview(photo.id) })
            }
            if (task.requiredActs.isNotEmpty()) item {
                Section("Акты", "Прикрепляйте снимок документа по нужному виду.")
                task.requiredActs.forEach { kind ->
                    val present = report?.acts.orEmpty().any { it.kind == kind } || draft?.photos.orEmpty().any { it.actKind == kind }
                    if (!present && editable) {
                        TextButton(onClick = { acquire("", "", "", kind, true) }) { Text("Снять акт: $kind") }
                        TextButton(onClick = { acquire("", "", "", kind, false) }) { Text("Выбрать акт: $kind") }
                    }
                }
                report?.acts.orEmpty().forEach { act ->
                    EvidenceRow(act.kind ?: "Акт", "", "На сервере", { preview = EvidencePreview(act.id) })
                }
            }
            item { Section("Чек-лист", "Отмечайте выполненное и сохраняйте замечания к работе.") }
            items(checks, key = { "check-${report?.id}-${it.id}" }) { check ->
                val answer = if (draft?.answers?.containsKey(check.id) == true) draft.answers[check.id] else check.answer
                CheckInput(check, answer, editable) { value -> model.edit(task.id) { it.copy(answers = it.answers + (check.id to value)) } }
            }
            if (bundle.actualRequired || task.measurementRequirements.isNotEmpty()) item("protocol-${report?.id}") {
                ProtocolEditor(task, report, draft, editable, model)
            }
            item("narrative-${report?.id}") {
                val narrative = draft?.narrative ?: report?.narrative.orEmpty()
                if (editable) {
                    EditField(narrative, "Комментарий к работе", multiline = true) { value ->
                        model.edit(task.id) { it.copy(narrative = value.take(10000)) }
                    }
                } else if (narrative.isNotBlank()) Note(narrative)
            }
            if (editable) item("send") {
                Button(onClick = { submitDialog = true }, modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp)) { Text("Отправить инженеру") }
                if (draft != null) OutlinedButton(onClick = { model.queue(task.id, false) }, modifier = Modifier.fillMaxWidth()) {
                    Text("Синхронизировать черновик")
                }
                Text("Без связи отправка останется в очереди. Не удаляйте приложение, пока отчёт не появится на приёмке.",
                    Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
    if (submitDialog) {
        val current = draft ?: Draft(task.revision, report?.id)
        val issues = submissionIssues(bundle, current)
        AlertDialog(onDismissRequest = { submitDialog = false }, title = { Text(if (issues.isEmpty()) "Передать отчёт инженеру?" else "Дополните отчёт") },
            text = { Column(Modifier.heightIn(max = 300.dp).verticalScroll(rememberScrollState())) {
                Text(if (issues.isEmpty()) "Отчёт будет передан после восстановления связи, когда сервер подтвердит все данные."
                    else issues.joinToString("\n\n"))
            } },
            confirmButton = { TextButton(onClick = { submitDialog = false; if (issues.isEmpty()) model.queue(task.id, true) }) {
                Text(if (issues.isEmpty()) "Поставить в очередь" else "Понятно")
            } },
            dismissButton = if (issues.isEmpty()) ({ TextButton(onClick = { submitDialog = false }) { Text("Отмена") } }) else null)
    }
    remove?.let { photo ->
        AlertDialog(onDismissRequest = { remove = null }, title = { Text("Убрать фото из черновика?") },
            text = { Text("Файл ещё не отправлен на сервер.") },
            confirmButton = { TextButton(onClick = { remove = null; model.removePhoto(task.id, photo.id) }) { Text("Убрать") } },
            dismissButton = { TextButton(onClick = { remove = null }) { Text("Отмена") } })
    }
    preview?.let { PhotoDialog(model, it) { preview = null } }
}

@Composable
internal fun EngineerScreen(model: FieldViewModel, bundle: Bundle, ui: FieldUi) {
    val task = bundle.task
    val report = bundle.execution
    var reason by rememberSaveable(report?.id) { mutableStateOf("") }
    var late by rememberSaveable(report?.id) { mutableStateOf("") }
    var action by rememberSaveable(report?.id) { mutableStateOf<String?>(null) }
    var verify by remember(report?.id) { mutableStateOf<Act?>(null) }
    var verificationReason by rememberSaveable(report?.id) { mutableStateOf("") }
    var preview by remember(report?.id) { mutableStateOf<EvidencePreview?>(null) }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        header(bundle)
        ui.notice?.let { item { Note(it) } }
        item { TextButton(onClick = { model.refreshTask(task.id) }, enabled = !ui.busy) { Text("Обновить отчёт") } }
        if (report != null) {
            item {
                Section("Фото и акты", "Попытка №${report.attemptNumber}")
                if (report.photos.isEmpty()) Text("Снимки не приложены.")
            }
            items(report.photos, key = { it.id }) { photo ->
                EvidenceRow("${phaseName(photo.phase)} · ${photo.viewKey}",
                    report.checklist.firstOrNull { it.id == photo.checklistItemId }?.text.orEmpty(), "",
                    { preview = EvidencePreview(photo.id) })
            }
            items(report.acts, key = { it.id }) { act ->
                EvidenceRow(act.kind ?: "Акт", "", if (act.verified) "Проверен" else "Не проверен",
                    { preview = EvidencePreview(act.id) })
                if (!act.verified && "review" in bundle.allowedActions) {
                    TextButton(onClick = { verificationReason = ""; verify = act }, enabled = !ui.busy) { Text("Проверить акт") }
                }
            }
            item {
                Section("Результаты", report.narrative.ifBlank { "Исполнитель не оставил комментарий." })
                report.actual?.let {
                    it.startedAt?.let { text -> Text("Начало: ${displayTime(text)}") }
                    it.performedAt?.let { text -> Text("Завершение: ${displayTime(text)}") }
                    it.personHours?.let { value -> Text("Трудозатраты: $value чел·ч") }
                }
                report.readings.forEach { Text("${it.code} (${phaseName(it.phase)}): ${it.value} ${it.unit}") }
            }
            items(report.checklist, key = { it.id }) { check ->
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(check.text, style = MaterialTheme.typography.titleSmall)
                    Text(answerLabel(check), style = MaterialTheme.typography.bodyMedium)
                    val policy = check.photoPolicy
                    val itemPhotos = report.photos.filter { it.checklistItemId == check.id }
                    val beforeCount = itemPhotos.count { it.phase == "before" }
                    val afterCount = itemPhotos.count { it.phase == "after" }
                    if (policy != null) {
                        val rule = if (check.requiresPhoto) {
                            buildString {
                                append("Минимум фото: до — ${policy.before}, после — ${policy.after}")
                                policy.viewKey?.let { append(" · Ракурс: $it") }
                                policy.viewNote?.let { append(" · $it") }
                                append(" (приложено: до — $beforeCount, после — $afterCount)")
                            }
                        } else "Фото не требуются"
                        Text(rule, style = MaterialTheme.typography.bodySmall)
                    } else if (check.requiresPhoto) {
                        Text("Фото до и после с одного ракурса (приложено: до — $beforeCount, после — $afterCount)",
                            style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
            if ("review" in bundle.allowedActions) item {
                Section("Решение", "Основание обязательно для приёмки и возврата.")
                Input(reason, { reason = it.take(10000) }, "Основание решения", !ui.busy, multiline = true)
                if (task.isOverdue || task.lateAcceptanceBlocked) {
                    Input(late, { late = it.take(2000) }, "Причина поздней приёмки", !ui.busy, multiline = true)
                }
                Spacer(Modifier.height(8.dp))
                Button(onClick = { action = "accepted" }, enabled = !ui.busy && reason.isNotBlank(),
                    modifier = Modifier.fillMaxWidth()) { Text("Принять работу") }
                OutlinedButton(onClick = { action = "rejected" }, enabled = !ui.busy && reason.isNotBlank(),
                    modifier = Modifier.fillMaxWidth()) { Text("Вернуть на доработку") }
            }
        }
    }
    action?.let { verdict ->
        AlertDialog(onDismissRequest = { action = null }, title = { Text(if (verdict == "accepted") "Принять работу?" else "Вернуть отчёт?") },
            text = { Text(reason) },
            confirmButton = { TextButton(onClick = { action = null; model.review(bundle, verdict, reason, late) }) { Text("Подтвердить") } },
            dismissButton = { TextButton(onClick = { action = null }) { Text("Отмена") } })
    }
    verify?.let { act ->
        AlertDialog(onDismissRequest = { verify = null }, title = { Text("Подтвердить проверку акта?") },
            text = { Input(verificationReason, { verificationReason = it.take(2000) }, "Результат проверки") },
            confirmButton = { TextButton(onClick = { verify = null; model.verifyAct(bundle, act, verificationReason) },
                enabled = verificationReason.isNotBlank()) { Text("Подтвердить") } },
            dismissButton = { TextButton(onClick = { verify = null }) { Text("Отмена") } })
    }
    preview?.let { PhotoDialog(model, it) { preview = null } }
}

private fun LazyListScope.header(bundle: Bundle) {
    item("header") {
        val task = bundle.task
        Text(status(task.state), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
        Text(task.title, style = MaterialTheme.typography.headlineMedium)
        Text(task.equipmentName, style = MaterialTheme.typography.titleMedium)
        task.mandatoryDueDate?.let { Text("Срок: ${displayDate(it)}") }
        task.scheduledStart?.let { Text("План: ${displayTime(it)}") }
        task.instructions?.takeIf { it.isNotBlank() }?.let { Note(it) }
        bundle.decision?.takeIf { it.executionId == bundle.execution?.id }?.let {
            Note("${if (it.verdict == "accepted") "Работа принята" else "Причина доработки"}: ${it.reason}")
        }
    }
}

@Composable
private fun PhotoForm(task: String, checks: List<Check>, acquire: (String, String, String, String?, Boolean) -> Unit) {
    val initial = checks.firstOrNull { it.requiresPhoto } ?: checks.first()
    var itemId by rememberSaveable(task) { mutableStateOf(initial.id) }
    var view by rememberSaveable(task) { mutableStateOf(initial.photoPolicy?.viewKey ?: "Основной") }
    var phase by rememberSaveable(task) { mutableStateOf("before") }
    var selecting by remember { mutableStateOf(false) }
    val chosen = checks.firstOrNull { it.id == itemId } ?: checks.first()
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Добавить снимок", style = MaterialTheme.typography.titleMedium)
            Box {
                OutlinedButton(onClick = { selecting = true }, modifier = Modifier.fillMaxWidth()) { Text("Пункт: ${chosen.text}") }
                DropdownMenu(expanded = selecting, onDismissRequest = { selecting = false }) {
                    for (check in checks) DropdownMenuItem(text = { Text(check.text) },
                        onClick = { itemId = check.id; check.photoPolicy?.viewKey?.let { view = it }; selecting = false })
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(phase == "before", { phase = "before" }, label = { Text("До работы") })
                FilterChip(phase == "after", { phase = "after" }, label = { Text("После работы") })
            }
            Input(view, { view = it.take(200) }, "Ракурс пары")
            Button(onClick = { acquire(chosen.id, phase, view, null, true) }, enabled = view.isNotBlank(),
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp)) { Text("Снять фото") }
            OutlinedButton(onClick = { acquire(chosen.id, phase, view, null, false) }, enabled = view.isNotBlank(),
                modifier = Modifier.fillMaxWidth()) { Text("Выбрать фото") }
        }
    }
}

@Composable
private fun Section(title: String, subtitle: String) {
    Text(title, style = MaterialTheme.typography.titleLarge)
    Text(subtitle, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 4.dp, bottom = 8.dp))
}

@Composable
private fun EvidenceRow(title: String, subtitle: String, state: String, open: () -> Unit, remove: (() -> Unit)? = null) {
    OutlinedCard(Modifier.fillMaxWidth()) {
        Text(title, Modifier.padding(start = 14.dp, end = 14.dp, top = 12.dp), style = MaterialTheme.typography.titleSmall)
        if (subtitle.isNotBlank()) Text(subtitle, Modifier.padding(horizontal = 14.dp), style = MaterialTheme.typography.bodyMedium)
        if (state.isNotBlank()) Text(state, Modifier.padding(horizontal = 14.dp), style = MaterialTheme.typography.labelSmall)
        Row(Modifier.padding(horizontal = 6.dp)) {
            TextButton(onClick = open) { Text("Открыть снимок") }
            if (remove != null) TextButton(onClick = remove) { Text("Убрать") }
        }
    }
}

@Composable
private fun CheckInput(check: Check, answer: String?, editable: Boolean, update: (String?) -> Unit) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        val label = check.text + if (check.required) " *" else ""
        if (!editable) {
            Text(label, style = MaterialTheme.typography.titleSmall)
            Text(answerLabel(check.copy(answer = answer)))
        } else if (check.answerKind == "boolean") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(answer == "done", onCheckedChange = { update(if (it) "done" else "not_done") })
                Text(label)
            }
            if (!check.required) TextButton(onClick = { update(if (answer == "not_applicable") null else "not_applicable") }) {
                Text(if (answer == "not_applicable") "Не применимо · сбросить" else "Не применимо")
            }
        } else {
            Text(label, style = MaterialTheme.typography.titleSmall)
            EditField(answer.orEmpty(), if (check.unit == null) "Ответ" else "Показание · ${check.unit}",
                if (check.answerKind == "number") KeyboardType.Decimal else KeyboardType.Text) {
                update(it.take(4000).let { value -> if (check.answerKind == "number") value.replace(',', '.') else value })
            }
        }
        val policy = check.photoPolicy
        if (policy != null && check.requiresPhoto) {
            Text("Минимум фото: до — ${policy.before}, после — ${policy.after}.", style = MaterialTheme.typography.bodySmall)
            policy.viewKey?.let { Text("Ракурс: $it", style = MaterialTheme.typography.bodySmall) }
            policy.viewNote?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        } else if (policy != null) {
            Text("Фото не требуются.", style = MaterialTheme.typography.bodySmall)
        } else if (check.requiresPhoto) {
            Text("Два фото: до и после с одного ракурса.", style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun EditField(current: String, label: String, type: KeyboardType = KeyboardType.Text, multiline: Boolean = false,
    update: (String) -> Unit) {
    var value by remember { mutableStateOf(current) }
    OutlinedTextField(value, { value = it; update(it) }, Modifier.fillMaxWidth(), label = { Text(label) },
        singleLine = !multiline, minLines = if (multiline) 3 else 1, keyboardOptions = KeyboardOptions(keyboardType = type))
}

@Composable
private fun ProtocolEditor(task: Task, report: Execution?, draft: Draft?, editable: Boolean, model: FieldViewModel) {
    val zone = runCatching { ZoneId.of(model.identity.value.account?.profile?.timezone ?: "UTC") }.getOrDefault(ZoneId.of("UTC"))
    val now = { OffsetDateTime.now(zone).withNano(0).toString() }
    val actual = draft?.actual ?: report?.actual ?: Actual()
    Section("Фактическое выполнение", "Укажите время и показания по методике задания.")
    if (editable) {
        TimestampField("Начало", actual.startedAt, zone) { timestamp ->
            model.edit(task.id) { it.copy(actual = (it.actual ?: actual).copy(startedAt = timestamp)) }
        }
        TimestampField("Завершение", actual.performedAt, zone) { timestamp ->
            model.edit(task.id) { it.copy(actual = (it.actual ?: actual).copy(performedAt = timestamp)) }
        }
        EditField(actual.personHours.orEmpty(), "Трудозатраты, чел·ч", KeyboardType.Decimal) { hours ->
            model.edit(task.id) { it.copy(actual = (it.actual ?: actual).copy(personHours = hours.replace(',', '.').ifBlank { null })) }
        }
    } else {
        actual.startedAt?.let { Text("Начало: ${displayTime(it)}") }
        actual.performedAt?.let { Text("Конец: ${displayTime(it)}") }
        actual.personHours?.let { Text("Трудозатраты: $it чел·ч") }
    }
    val readings = draft?.readings ?: report?.readings.orEmpty()
    val equipment = task.equipmentId ?: return
    for (requirement in task.measurementRequirements) for (phase in requirement.phases) key(requirement.code, phase) {
        val reading = readings.firstOrNull { it.code == requirement.code && it.phase == phase && it.equipmentId == equipment }
        val label = "${requirement.code}, ${requirement.unit} · ${phaseName(phase)}"
        fun currentReading(r: Reading) = r.code == requirement.code && r.phase == phase && r.equipmentId == equipment
        if (editable) {
            EditField(reading?.value.orEmpty(), label, KeyboardType.Decimal) { value ->
                val parsed = value.replace(',', '.')
                val readingTime = now()
                model.edit(task.id) {
                    val prior = it.readings ?: report?.readings.orEmpty()
                    val existing = prior.firstOrNull(::currentReading)
                    val others = prior.filterNot(::currentReading)
                    it.copy(readings = if (parsed.isBlank()) others else others + Reading(equipment, requirement.code,
                        parsed, requirement.unit, existing?.measuredAt ?: readingTime, phase))
                }
            }
            if (reading != null) TimestampField("Время измерения", reading.measuredAt, zone) { timestamp ->
                model.edit(task.id) {
                    it.copy(readings = (it.readings ?: report?.readings.orEmpty()).map { r ->
                        if (currentReading(r)) r.copy(measuredAt = timestamp) else r
                    })
                }
            }
        } else reading?.let { Text("$label: ${it.value}") }
    }
}

@Composable
private fun TimestampField(label: String, value: String?, zone: ZoneId, update: (String) -> Unit) {
    val context = LocalContext.current
    Text("$label: ${value?.let(::displayTime) ?: "не указано"}", style = MaterialTheme.typography.bodyMedium)
    Row {
        TextButton(onClick = { update(OffsetDateTime.now(zone).withNano(0).toString()) }) { Text("Сейчас") }
        TextButton(onClick = {
            val seed = value?.let { runCatching { OffsetDateTime.parse(it).atZoneSameInstant(zone) }.getOrNull() }
                ?: OffsetDateTime.now(zone).atZoneSameInstant(zone)
            DatePickerDialog(context, { _, year, month, day ->
                TimePickerDialog(context, { _, hour, minute ->
                    update(LocalDateTime.of(year, month + 1, day, hour, minute).atZone(zone).toOffsetDateTime().toString())
                }, seed.hour, seed.minute, true).show()
            }, seed.year, seed.monthValue - 1, seed.dayOfMonth).apply {
                datePicker.maxDate = System.currentTimeMillis()
            }.show()
        }) { Text("Выбрать дату и время") }
    }
}

private fun answerLabel(check: Check) = when (check.answer) {
    null, "" -> "Без ответа"
    "done" -> if (check.answerKind == "boolean") "Выполнено" else check.answer
    "not_done" -> if (check.answerKind == "boolean") "Не выполнено" else check.answer
    "not_applicable" -> if (check.answerKind == "boolean") "Не применимо" else check.answer
    else -> listOfNotNull(check.answer, check.unit).joinToString(" ")
}

private fun phaseName(phase: String) = if (phase == "before") "До работы" else "После работы"
private data class EvidencePreview(val id: String, val localTask: String? = null)

@Composable
private fun PhotoDialog(model: FieldViewModel, preview: EvidencePreview, close: () -> Unit) {
    val image by produceState<Result<Bitmap>?>(null, preview) {
        value = try {
            val bytes = if (preview.localTask == null) model.photo(preview.id) else withContext(Dispatchers.IO) {
                requireNotNull(model.localPhoto(preview.localTask, preview.id)).readBytes()
            }
            Result.success(withContext(Dispatchers.Default) {
                val dims = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, dims)
                var sample = 1
                while (maxOf(dims.outWidth, dims.outHeight) / sample > 1700) sample *= 2
                requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size,
                    BitmapFactory.Options().apply { inSampleSize = sample }))
            })
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) { Result.failure(e) }
    }
    AlertDialog(onDismissRequest = close, title = { Text("Снимок отчёта") }, text = {
        val bitmap = image?.getOrNull()
        when {
            image == null -> CircularProgressIndicator()
            bitmap != null -> Image(bitmap.asImageBitmap(), contentDescription = "Фотоотчёт",
                modifier = Modifier.fillMaxWidth().heightIn(max = 440.dp), contentScale = ContentScale.Fit)
            else -> Text("Не удалось открыть фото. Для серверного снимка необходима связь.")
        }
    }, confirmButton = { TextButton(onClick = close) { Text("Закрыть") } })
}

internal class FieldCamera : ActivityResultContracts.TakePicture() {
    override fun createIntent(context: Context, input: Uri): Intent = super.createIntent(context, input).apply {
        clipData = ClipData.newRawUri("FixRate", input)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
    }
}
