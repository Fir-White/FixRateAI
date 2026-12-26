# Контракты подготовки и расчёта

[Аудит](ARCHITECTURE_AUDIT.md) · [IR](DOCUMENT_INTELLIGENCE_ARCHITECTURE.md) · [Модель](DOMAIN_MODEL.md). Префикс `/api/v1/maintenance`; `W=/planning-workspaces/{workspace_id}`, `V=/workbooks/{book_id}/versions/{version}`, `D=/draft-plans/{draft_id}`. **E** — найдено в рабочем дереве Excel, не обещание для dev. **+** — проект расширения. JSON синтетический, digest иллюстративные.

## E. Переиспользуемые маршруты

|Метод и путь|Тело/ответ и назначение|
|---|---|
|POST `/workbooks`, GET `V`, GET `V/diff`|Существующие upload, `WorkbookVersion`, `WorkbookVersionDiff`; не пересылать base64 в анализ.|
|GET/POST `V/preparation`, POST `V/preparation/source`, `/preview` относительно preparation|Настройки, разбор и проверка. Не передавать старый confirmation_token из нового autosave.|
|GET/POST `V/preparation/row-links`, POST `…/row-links/preview`, GET/POST `…/row-links/{row}/norm-review`|Отдельная запись привязки и проверки нормы. Review гипотезы не эквивалентен этим командам.|
|GET/POST `/planning-workspaces`, GET/PATCH `W`|Список limit 1…25 + offset; create 201, read/update 200. `WorkspaceFields/Create/Update` в `schemas/planning_workspaces.py`.|
|POST `W/composition-preview`, POST `W/selected-plan`|`WorkspaceCompositionRequest` → scope + requirements; `WorkspaceSelectPlan` → ссылка того же происхождения, не применение solver.|
|POST `/planning-requirements/preview`, `/portfolio-plans/preview`, `/portfolio-plans`|`RequirementsRequest`, `PortfolioInput`, `SavePortfolio` → `DraftRecord` 201. В workspace не принимать произвольную подмену requirements.|
|POST `D/load-preview`, GET `/procurement/{draft_id}/versions/{plan_revision}`, PUT `…/lines`, GET `…/history`|Нагрузка и ведомость конкретной версии, собственная ревизия строк.|
|POST `D/optimization-runs`, GET `/optimization-runs/{run_id}`, POST `…/cancel`, `…/apply`|202 `OptimizationRun`; применение → новая версия.|
|POST `D/publication-proposals`, GET `/publication-proposals/{id}`, POST `…/approve`, `…/reject`, `…/publish`|201 предложение; решение и выпуск — разные команды. Не открывать полномочия по наличию маршрута.|

Пример `POST /planning-workspaces` (аналогично `intent:"transfer"`). UUID — серверные ссылки, site берётся из сессии.

```json
{
  "request_id":"10000000-0000-4000-8000-000000000001","expected_revision":0,
  "title":"Январь · вентиляция","intent":"calculate",
  "period":{"kind":"month","year":2027,"month":1},"system_ids":[],
  "source_refs":[{"book_id":"20000000-0000-4000-8000-000000000001","version":2,
    "source_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "sheet":"Январь","rows":[9,10]}]
}
```

Для неполных данных `period:null`, допустимы ссылки без rows. `PATCH W` передаёт `request_id`, `expected_revision≥1` и только изменяемые поля; пропуск сохраняет, `period:null` очищает период, список заменяется целиком. В E до 300 строк суммарно и ровно одна актуальная связь на каждую для строгой композиции. Не отдавать payload из текущей страницы как полную замену.

## +. Минимальный новый интерфейс

Все новые DTO строгие, лишние поля запрещены. UUID, версии int>0, SHA — 64 lowercase hex. `Command={request_id:UUID,expected_revision:int}` относится к конкретному изменяемому ресурсу. `Preview` не меняет БД. У чтения `private,no-store`, страницы 25 по умолчанию, cursor непрозрачен и связан с digest и фильтром.

`A=/document-analyses/{analysis_id}` в текущем site. Вход не требует `edit_plan`, месяца, типа, колонок, режима AI или выбора целевой сущности. Не использовать `planning_workspace_commands` для анализа. Серверный сценарий загрузки вызывает общее хранение оригинала и постановку анализа в одной транзакции. Для этого выделить внутреннюю часть `store_original` под авторизованным `_edit`, не вызывать собственный HTTP API. Старый POST `/workbooks` сохраняет старый контракт.

Для нескольких файлов тот же multipart принимает повторяющееся поле `file`, один `request_id` и возвращает 202 `{items:[…]}` с тем же ответом на каждый уникальный SHA. Ограничить число и суммарный размер до чтения, проверить каждый файл и полностью откатить при отказе регистрации пакета. В квитанции — упорядоченный перечень версий и запусков. Перед автоматическими доменными изменениями дождаться разбора всего пакета; при неполном анализе или отмене сохранить факты, пропустить автозапись и показать причину. Историческая версия доступна для анализа и сравнения, но не служит основанием автозаписи. Для новых документов не вызывать `link_registry_rows` до общей сверки. Ярлык `other` сам по себе не даёт права на просмотр: для смешанных книг проверять доступ ко всем областям при скачивании, diff и открытии сетки; при частичном доступе давать только разрешённую проекцию. Проверить также старые URL и assistant до допуска таких загрузок.

|Метод и путь|Вход → выход|Проверка и эффект|
|---|---|---|
|POST `/document-analyses`|multipart `file,request_id` или JSON `request_id,book_id,version,source_sha256` для существующей версии → 202 `analysis_id,book_id,version,source_sha256,state,revision`|`edit_source_workbook`, проверки файла и допуска. Версия соответствует входным байтам, даже если latest новее. Тот же ключ и тело возвращают квитанцию. Для повторного запуска новый ключ; использовать пригодные блоки.|
|GET `/document-analyses`, GET `A`|→ 200 страница запусков или `state,mode,blocks_total,blocks_finished,failed,issues,revision,review_revision,summary`|Проверить право на книгу, редактирование и видимость каждого результата. `POST A/cancel` с Command по revision запуска → 200; завершённые эффекты не откатываются.|
|GET `A/review?cursor=…&filter=blocking`, GET `A/changes`|→ 200 `review_revision,items,next_cursor,coverage`|Вопросы или фактический diff, включая поздно найденные связи. Не раскрывать закрытые домены через сводные числа. Переход к координате исходника по V.|
|POST `A/review/preview`|`ReviewInput` → 200 `preview_sha256,affected,total,exceptions,blocked,next_cursor`|Право на интерпретацию исходников и чтение целей. Страницы одного diff.|
|POST `A/review`|`ReviewInput + request_id + preview_sha256` → 200 `review_revision,decision_ids,invalidated`|Одна транзакция решений объекта и повторной сверки. `write_binding` не допускается этим DTO. Привязка, утверждение и ответственное изменение оборудования — отдельные существующие команды в той же панели.|
|POST `W/next-period-preview`|`expected_revision,period:WorkspacePeriod(month)` → 200 `basis_digest,retained,expired,changed,missing,proposed_fields`|edit_plan и все необходимые чтения; без исходного доступа не раскрывать книгу. Создание через POST `/planning-workspaces` с + `basis:{workspace_id,revision,basis_digest}` и выбранными полями; сервер заново сравнивает diff.|

**+ PATCH W**: необязательный `preparation_context` из [модели](DOMAIN_MODEL.md), подмножества обновляются явно, неизвестные поля запрещены. `selection={binding_ids:UUID[],claims:[{analysis_id,subject_id}],excluded:[{subject_id,reason}]}`. Только подтверждённые цели участвуют в расчёте; при N:M сверять весь набор. Ограничения E на refs не обходить через claims. `pending_fields` — типизированный allowlist черновых значений, без произвольного HTML, файлов и секретов. При смене состава сначала показать добавления/исключения, проверить ожидаемый digest; фильтр и сортировка — только GET.

Пример для существующей версии, затем сводка завершённой сверки и элемент очереди. `summary` считает исходные факты отдельно от эффектов. Вызов не создаёт workspace.

```json
{
  "request":{"request_id":"10000000-0000-4000-8000-000000000002","book_id":"20000000-0000-4000-8000-000000000001","version":2,"source_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "accepted":{"analysis_id":"30000000-0000-4000-8000-000000000001","book_id":"20000000-0000-4000-8000-000000000001","version":2,"source_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","state":"queued","revision":1},
  "summary":{"recorded":18,"auto_applied":1,"unchanged":8,"waiting":2,"proposed":1,"denied":0,"unsupported":0},
  "item":{"subject_id":"n10","field":"scope","proposed":"point","reason":"Время указано у дочерней строки","refs":[{"analysis_id":"30000000-0000-4000-8000-000000000001","sheet":"Январь","address":"E10","raw":"0.33"}],"blocks":["estimate","place"],"decision_revision":0}
}
```

`ReviewInput`: `expected_revision` = `review_revision` анализа в URL, 1…300 различных `targets` с `subject_id,field,decision_revision` (0 при отсутствии), `action:accept|correct|reject|unknown`, `replacement` — полный payload соответствующего kind или Edge для correct, иначе null, `reason` 1…1000. Связанные свидетельства других книг вычисляет сервер, проверяет их версии и права, включает в digest. Исключения убрать явно и **повторить** preview. Для постраничного просмотра POST preview с тем же телом и query cursor. Пример записи:

```json
{
  "request_id":"10000000-0000-4000-8000-000000000003","expected_revision":2,
  "targets":[{"subject_id":"n10","field":"scope","decision_revision":0},{"subject_id":"n11","field":"scope","decision_revision":0}],
  "action":"accept","replacement":null,"reason":"Проверена область на каждую точку",
  "preview_sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
}
```

Принят только указанный field, не все поля узла. Сервер пересчитывает точный набор и значения, актёра, версии предметных целей, SHA, решения и исключения. Для исправления проверяет, что прочие поля не изменились. Нет выбора «все совпадающие сейчас». При конфликте хотя бы одной строки — rollback всего набора.

`A/changes` возвращает и решения по безопасным изменениям, например:

```json
{"review_revision":3,"items":[{"effect":"auto_applied","command":"equipment.update","field":"serial_number","before":null,"after":"SN-008","target_revision_before":7,"target_revision_after":8,"refs":[{"sheet":"Паспорт","address":"D8"}],"policy_version":"site-policy-1"}],"coverage":{"processed":1,"total":1},"next_cursor":null}
```

Это ответ, не входной контракт выполнения команды. Запрещены передаваемые клиентом `auto_apply`, `policy_version`, `actor` или название произвольного обработчика. Проверка свежести и разрешений — по [политике анализа](DOCUMENT_INTELLIGENCE_ARCHITECTURE.md). При поздней сверке `review_revision` меняется независимо от revision месячного плана.

## +. Расширить существующий preview, а не создавать API второго плана

`POST W/composition-preview {"expected_revision":3,"offset":0,"issue_offset":0}`. При продолжении — `expected_scope_sha256`. E возвращает `requirements_input,requirements_preview,selected_rows_count,unique_binding_count,scope_sha256,can_continue`. Добавить opt-in `projection:"preparation_v2"` для частичной проекции и transfer; старый DTO без поля сохраняет строгую семантику. Пример дополнительных полей ответа:

```json
{
  "coverage":{"selected":3,"evaluated":2,"unresolved":1,"known_person_minutes":"420","total_person_minutes":null},
  "actions":{"save":{"allowed":true},"compose":{"allowed":false,"codes":["NORM_MISSING"]},"publish":{"allowed":false,"codes":["INCOMPLETE_SCOPE","FORBIDDEN"]}},
  "issues":[{"code":"NORM_MISSING","subject_id":"n12","field":"value","blocks":["compose"],"action":"review"}],
  "can_continue":false
}
```

Неполный результат не отправлять в SavePortfolio. После решения или выбора самостоятельного scope сервер возвращает строгий `requirements_input`; все bindings обязательны и проверены (E max 500, отдельно от сегментов). `PortfolioInput.workspace_scope` для новых transfer получает + `transfer_digest`, проверяется на сервере по решениям; фактические позиции читаются сервером, не из доверенного массива клиента. Обновить также `workspace_selection._origin` и повторные проверки `source_snapshot`, старые входы без поля неизменны. Пример нормативного `POST /portfolio-plans` после `POST /portfolio-plans/preview` с телом `input`:

```json
{
  "input":{
    "kind":"portfolio",
    "requirements":{"starts_on":"2027-01-01","ends_on":"2027-01-31","binding_ids":["40000000-0000-4000-8000-000000000001"],"include_regulations":true,"catalog":null},
    "policy":{"format_version":2,"capacity_status":"unknown","access_status":"unknown"},
    "workspace_scope":{"workspace_id":"50000000-0000-4000-8000-000000000001","expected_revision":4,"scope_sha256":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"}
  },
  "preview_sha256":"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
  "idempotency_key":"10000000-0000-4000-8000-000000000004","title":"Январь","reason":"Состав проверен"
}
```

`preview_sha256` из `input_sha256` результата; `scope_sha256` из композиции. Неизвестный фонд не разрешает оптимизацию. После подтверждения условий в актуальной версии последовательность отдельных тел (номера условны, брать из ответов):

```json
{
  "start":{"expected_revision":2,"idempotency_key":"10000000-0000-4000-8000-000000000005","options":{"grid_minutes":15,"time_limit_seconds":10}},
  "apply":{"expected_revision":2,"kind":"optimized","reason":"Проверены окна и состав"},
  "select":{"request_id":"10000000-0000-4000-8000-000000000006","expected_revision":5,"draft_id":"60000000-0000-4000-8000-000000000001","plan_revision":3},
  "proposal":{"kind":"portfolio","expected_revision":3,"idempotency_key":"10000000-0000-4000-8000-000000000007","reason":"Проверена версия","scope_note":"Выбранная вентиляция","profiles":[],"regulations":[]}
}
```

Пустые supplements допустимы только при достаточности действующих профилей. E `ApplyOptimization` повторно использует applied_revision того же run/kind, другой kind → 409. `PublicationDecision={expected_digest,reason}`; `PublishApproved={expected_digest,approval_token:UUID,idempotency_key:UUID}`. Токен только в защищённом поле, никогда в LLM. При потере ответа решения сначала перечитать proposal; не повторять согласование вслепую.

## Ошибки, права и parity

Для новых операций `detail` структурирован; старые строковые HTTPException адаптировать на клиенте, не менять одномоментно.

```json
{"detail":{"code":"PREVIEW_STALE","message":"Изменились две привязки","current_revision":6,"changed":["links"],"retryable":false,"action":"refresh_diff","trace_id":"tr-102"}}
```

401 — заново войти; 403 — действие недоступно; 404 — ссылка отсутствует или вне site; 409 — `REVISION_CONFLICT|PREVIEW_STALE|REQUEST_REUSED|PLAN_STALE`, сохранить локальный ввод и сверить изменения; 422 — неверная область, тип, размер состава или `SEGMENT_LIMIT` с actual/limit; 413 — размер загрузки; 429/503 — временная недоступность, повтор той же команды с тем же ключом. Статус job `partial` не ошибка HTTP. Сбой модели не превращает валидный документ в 422.

Для **каждой** операции добавить capability и транспорт в `backend/app/assistant/`, аргументы и readback, `scripts/assistant_capabilities.py --write` → `contracts/assistant-tools.json`. Вложения только личные. Ассистент видит разрешённые резюме, не произвольное содержимое книги. Запись после подтверждения того же digest, повторная авторизация перед исполнением; подтверждение чата не подменяет согласование публикации. Проверить `tests/backend/test_assistant_capabilities.py`, пустой набор, смену объекта/роли, чужую V, повтор и потерю ответа. [Транзакции](TARGET_ARCHITECTURE.md).
