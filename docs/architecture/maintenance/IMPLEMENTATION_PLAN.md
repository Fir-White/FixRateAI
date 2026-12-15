# План реализации: сначала объект, затем проверяемый месяц

> **15.12.2026.** Ниже сохранён исходный проект, не отчёт о готовности. Реализованные этапы, ограничения и фактические номера миграций — в [срезе ветки](../../releases/2026-12-15-document-intelligence.md); открытые задачи — в [плане](../../PLAN.md).

Первый результат — пополнение объекта разнородными документами в любом порядке без создания плана. Второй — перенос, расчёт и повтор месяца на существующем монолите FastAPI/SQLAlchemy/PostgreSQL, React/Vite, Android WebView, существующих workers и OR-Tools. [Спецификация решения](TARGET_ARCHITECTURE.md) · [API](API_CONTRACTS.md) · [Матрица](ARCHITECTURE_ACCEPTANCE.md). Уточнение об универсальном наполнении — требование владельца сверх исходной трассировки 2.0. Это будущие задачи, не внесённые изменения кода.

Пути относительно интегрированного дерева E из [аудита](ARCHITECTURE_AUDIT.md). `B=backend/app`, `F=frontend/src/features/planning`, `T=tests/backend`. Новый файл помечен `+`. Номера SQL выдавать после сверки всех веток. Каждая строка ниже — отдельный проверяемый результат, не большой одновременный rewrite.

## Условия всех шагов

* Сначала воспроизвести требование независимой фикстурой и зафиксировать ожидаемый отказ нового сценария; для работающих функций сохранить зелёный baseline. После изменения — целевой повтор, негативные случаи и review diff. Коммит при согласованном сохранении итерации по правилам AGENTS.
* DTO в `B/schemas`, маршруты в `B/integration`, регистрация в `B/main.py`; новый API одновременно в `B/assistant/capabilities.py`, транспорте и `contracts/assistant-tools.json` через `scripts/assistant_capabilities.py --write`. Перегенерировать затронутые схемы, не редактировать экспорт руками. Проверять `T/test_assistant_capabilities.py` и реальный вызов с подтверждением. Не использовать профиль из тестового скрипта как разрешение.
* Только изолированная БД. До использования `scripts/verify.py` и `scripts/verify_web.py` сверить flags и effective profile: в отдельных scripts есть legacy defaults. Для разрешённого тестового экземпляра с уже выставленными правами целевой запуск `python -m pytest -q tests/backend/test_workspace_composition.py tests/backend/test_workspace_selection.py` и соответствующие файлы шага. Без проверенной изоляции не запускать. Мобильный viewport не заменяет WebView.

## Очерёдность

### 0. Закрепить основу — MVP-14, PLN-00/15/22, FR-2618

- [ ] Зафиксировать список файлов и хеши D/E, включая новые модули, тесты и 052–054. По согласованию интегрировать именно проверенный срез, а не только d6036a8. Проверить порядок миграций по полным именам, fresh, upgrade и повтор seed в копии. Восстановить тестовое окружение по lock проекта, не править приложение ради ошибки загрузки pytest.
- [ ] Выполнить `T/test_planning_workspaces.py`, `test_workspace_composition.py`, `test_workspace_selection.py`, `tests/web/e2e/planning-workspace.spec.ts`. Сверить старые snapshots и выбранную версию. Зафиксировать фактический профиль и карту gates ГИ/инженер/руководитель/техник. Выход: воспроизводимая база, отрицательный выпуск при отсутствии права; вопрос согласующего передан владельцу.

### 1. Вход документов объекта — после 0, MVP-02/03, PLN-04/23–29, FR-2604

- [ ] `B/integration/workbooks.py`, + `B/integration/workbook_analysis.py`, + `B/schemas/document_analysis.py`, SQL runs/blocks. `POST /document-analyses`: сохранить точные байты и запуск атомарно, не использовать latest для дубликата оригинала, не проводить старую синхронизацию. В `frontend/src/pages/PlanningPage.tsx` добавить режим documents и переиспользуемый вход из объекта.
- [ ] + `T/test_document_analysis.py`: DI-01/08, проверка отзыва, повтора и открытия по URL без workspace. SQL: книга, версия, run и квитанция, отсутствие календарных эффектов. Старый путь `/workbooks` проходит прежние тесты.

### 2. Карта областей и единый IR — после 1; MVP-03, AT-18–30, FR-2604

- [ ] `B/catalog_excel.py`, `B/workbook_cells.py`, `B/integration/workbook_preparation_source.py`, + `B/document_analysis/{ir,extract}.py`. Реализовать `extract(version,limits)` и единый accessor Evidence → Cell. В `B/integration/workbook_analysis.py` обработать очередь по образцу `B/optimization_worker.py`, без вызова solver.
- [ ] + `B/document_analysis/{semantic,gigachat,validate}.py`, + `T/test_semantic_provider.py`: GigaChat Max через `SemanticProvider.analyze`, синтетические map/extract по смешанным областям DI-02, строгая проверка, fallback без модели. Внешняя передача только при допуске и бюджете.
- [ ] + `T/test_document_extraction.py`: сверить SHA, 64 пары formula/cache, №6 и 12.12 с независимой матрицей, merge на границе, повтор worker, превышение бюджета, отсутствие исходящих запросов. Критерий — ни одной потерянной области без причины. Не ждать внешнего провайдера.

### 3. Сверка объекта, безопасные изменения и решения — после 2, MVP-02/03, PLN-01/03/24/26, FR-2605–2608

- [ ] + `B/document_analysis/reconcile.py`, + `B/integration/document_review.py`, SQL `document_decisions` и индекс ключей. Сначала записывать факты и вычислять diff без доменных эффектов, затем включить только согласованные операции по [политике](DOCUMENT_INTELLIGENCE_ARCHITECTURE.md). Подключить `B/integration/{registry,management,workbook_source_links,workbook_norm_review}.py` к повторной сверке. Журнал решений не зависит от W.
- [ ] + `T/test_document_review.py`, + `T/test_document_reconciliation.py`: DI-03…09, №01–10,14,15. Перестановки, две транзакции, опоздавший конфликт, отзыв, отклонённое решение, запрет активации. Выход этапа: ГИ загружает файлы без настройки, видит итог и существенные вопросы, все плановые таблицы неизменны.
- [ ] Для N:M внедрить дочерние цели 045 и общий reader во всех старых путях до разрешения записи. `F/WorkbookPreparationSource.tsx`, `WorkbookRowLinks.tsx`, `WorkbookNormReview.tsx` использовать в одной панели при наличии соответствующих доказательств. Проверить `T/test_workbook_preparation.py`.

### 4. Один расчётный состав — после 3, MVP-05, PLN-02/06/08–11/16/27, FR-2603/2609/2611

- [ ] `B/schemas/planning_workspaces.py`, `B/integration/{planning_workspaces,workspace_selection}.py`, SQL + context. Частичный PATCH без сброса пропусков. В `F/PlanningWorkspaceEntry.tsx` — очередь autosave и восстановление версии без grid sync. `T/test_planning_workspaces.py`, browser №19–20 и DI-10: вход из объекта, две вкладки, старый URL, потеря ответа и отзыв.

- [ ] `B/integration/{workbook_source_scope,workspace_composition,requirements,portfolio_plans,draft_plans,workspace_selection}.py`, + `B/scheduling/case_identity.py`. Общий eligibility для дня и периода, `resolve_workspace_scope` для явных bindings без повторной книги и точных строк. Выделить `resolve_cases(candidates, decisions, existing)` и сверить существующие alias. Расширить снимки без изменения старых digest. `F/WorkspaceComposition.tsx` показывает coverage и diff.
- [ ] `T/test_workspace_composition.py`, `test_recurrence.py`, `test_publication_evidence_compatibility.py`: №05–09,11,14,15. Проверить два SHA, смену редакции внутри месяца, чужой scope, фильтр, пустой набор и идентичность при переносе. Ни одного лишнего binding.

### 5. Перенос готовых позиций — после 4, MVP-03/05, AT-01/20–26, FR-2603/2609

- [ ] `B/integration/{workbook_schedule,workbook_mark_evidence,portfolio_plans}.py`, `B/schemas/{portfolio,draft_plans}.py`, `F/{WorkbookDataGrid,PortfolioPlans}.tsx`. Выделить чистое чтение исходных позиций. `transfer_digest`, сверка с точным подмножеством случаев, locked только при подтверждённых интервалах. Раздельные кнопки сохранения версии и выпуска.
- [ ] + `T/test_workspace_transfer.py`: №11–12, конфликт ручного размещения, отсутствие часов, фиксированный интервал, reload. SQL: нет run, work_orders, schedule_entries и новых регламентов. Вопрос владельца — выпуск ручного случая без правила; до решения только подготовка.

### 6. Маршрут, условия и расчёт — после 4, до выпуска обеих веток; MVP-04/06, PLN-05/07/10/13/17/21, FR-2609/2610

- [ ] `B/scheduling/{generator,recurrence,draft_validator,optimization,shift_ledger,plan_load}.py`, `B/integration/{assignment,optimization,plan_load}.py`, `B/schemas/draft_plans.py`. Реализовать совместимый route_v1, проверку смещений, deadline и предпочтений, общий preflight размера, обе оси времени. `F/PlanLoadPanel.tsx`, `frontend/src/pages/WorkforceSettingsPage.tsx` — профиль и разбор остатка. Не менять веса без согласования.
- [ ] `T/test_optimization.py`, `test_shift_ledger.py`, `test_plan_load.py`, `test_director_plan_load.py`: F-C/D/F/G/H/J, №13,16,17. Отдельно 500/501, две смены через полночь, global booking, исторический snapshot. Для маршрута без реальной цели действует ограничение [модели](DOMAIN_MODEL.md); необходимость расширения согласовать до допуска такого выпуска.

### 7. Защитить выдачу и ведомость — после 5–6, MVP-06/09/10, AT-08–14/27, FR-2611/2612/2614/2615

- [ ] `B/integration/{publication,regulation_publication,workbook_schedule,calendar,procurement,procurement_estimate}.py`, `B/scheduling/publication.py`, `F/{PublicationPanel,DemandWorkspace}.tsx`. Включить общий guard идентичности и блокировки для всех writers. Точный snapshot условий, шаги маршрута, diff ведомости, запрет публикации stale/partial. Сохранить историю и существующие проверки.
- [ ] `T/test_publication_workbook_races.py`, `test_publication_workbook_freshness.py`, `test_portfolio_publication.py`, `test_procurement_api.py`, `test_procurement_sql.py`, `tests/web/e2e/portfolio-publication.spec.ts`. Проверить F-I, конфликт двух планов и объектов. Положительная выдача только при уже разрешённой роли; отсутствие такой роли — BLOCKED для положительного теста, не основание ослабить guard.

### 8. Повторить месяц — после 4 и 6–7, MVP-05/09, PLN-16/18–20, FR-2601/2608/2611

- [ ] `B/integration/{planning_workspaces,workspace_composition}.py`, `F/PlanningWorkspaceEntry.tsx`: `next-period-preview`, проверенный basis в create, применимость прежних решений и профиля. `T/test_planning_workspaces.py` и `tests/web/e2e/planning-workspace.spec.ts`: новый месяц без повторного ввода, истёкшая редакция, разовая закупка и замена детали. Критерий: только diff и новые пробелы.

### 9. Проверить оба процесса вместе — после 8; MVP-11/14, PLN-12/20, AT-17/30, FR-2616–2618

- [ ] На отложенных синтетических книгах сравнить семантический и локальный режимы, проверить ограничения повторов и метрики. №01–04,10,18: выдуманное число, неверный anchor, отзыв допуска, отказ провайдера. Подтвердить, что одинаковые принятые факты дают один вход solver при любом порядке загрузки.
- [ ] Повторить [всю матрицу](ARCHITECTURE_ACCEPTANCE.md), замеры `docs/service/performance.md`, desktop/mobile/WebView, журнал каждого ограничения и независимое воспроизведение. Не принимать 2.0 по числу пройденных unit-тестов.

## Миграция и остановка

На каждом SQL-шаге: инвентаризация зависимостей и конфликтов, проверенная резервная копия и пробное восстановление на отдельной БД, additive expand с nullable полями и индексами, проверка старого чтения, версия reader, только затем writer. Без массового backfill решений по сходству. Проверить соответствие FK, ограничений и числа/подписей исторических записей. Скрыть новый вход и остановить claim перед откатом; сохранить уже записанные версии. При наличии N:M или route_v1 не возвращать несовместимый writer: оставить совместимый reader и запрет записи, исправить вперёд. Восстановление копии — только по отдельному согласованию и с учётом последующих записей. Удаление прежних путей — отдельное решение после доказательства отсутствия потребителей.
