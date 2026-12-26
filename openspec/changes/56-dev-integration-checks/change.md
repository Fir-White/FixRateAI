## 56 — Восстановление проверок интеграции `dev` после слияния Done-задач

### Why

После слияния PR #41 и Done-задач (#25, #29, #45, #47, #48, #50) в `dev` интеграционная проверка выявила два дефекта:
- маршрут `POST /api/v1/maintenance/workbooks/{book_id}/versions/{version}/restore` не был добавлен в инструменты ассистента и нарушал покрытие `test_assistant_capabilities.py`;
- PostgreSQL-сценарии `test_document_clarifications.py` (включая `test_issue29_*` и проверку сохранения уточнений) не создавали учебного исполнителя в `training_site_workers` и не передавали `roster_key`, поэтому учебная выдача нарядов падала с `409` в чистом окружении `verify.py`.

### What Changes

- В `backend/app/assistant/capabilities.py` зарегистрирован инструмент `workbook_version_restore` (`POST .../versions/{version}/restore`, роль `chief_engineer`, режим записи с подтверждением, предварительным чтением версии).
- Обновлён `contracts/assistant-tools.json` генератором `scripts/assistant_capabilities.py --write`.
- В `scripts/assistant_acceptance_matrix.py` добавлены явные acceptance-спецификации для всех операций, пришедших в `dev` с #25/#29/#45/#47/#48/#50 (включая `workbook_version_restore`); `contracts/assistant-acceptance.json` перегенерирован.
- В `backend/app/integration/document_clarifications.py` исправлен SQL сброса унаследованного уточнения: убрана проверка `:rule_id IS NOT NULL` над nullable-параметром без типа (нулевой `rule_id` больше не вызывает ошибку PostgreSQL при сбросе).
- В `tests/backend/test_document_clarifications.py` добавлен общий помощник `_add_training_worker`, используемый сценариями учебной выдачи; существующий тест #29 получает `roster_key` из `training-plan`, согласованно меняет вид ТО и отметку строки 9 для v3, а «чужой» ручной наряд создаётся с `training_segment` на учебном объекте. Два теста, проверявшие отсутствие оборудования после загрузки маршрута, обновлены под подтверждённое поведение #29: из трёх дочерних точек маршрута создаются 3 предварительные карточки.
- Добавлены `openspec/changes/56-dev-integration-checks/tasks.md`.

### Impact

- Контракты API и схема БД не меняются; миграций нет.
- Изменены интеграционные тесты, реестр инструментов ассистента, его сгенерированные контракты и acceptance-матрица.

### Verification

- `py -3.11 scripts/verify.py --agent-only --pytest-target ...`: **250 passed, 11 skipped** (22 файла: ассистент/приёмка, документы и уточнения, календарь, учебные планы, выгрузка, реестр, книги Excel); `architecture`, `orchestration_scenarios`, `compileall`, `pip_check` — PASS.
- `npm --prefix frontend run typecheck`, целевые Vitest (`EquipmentRegistry`, `TrainingBoardReplacement`, `UndoPlanPanel` — 8 passed), `npm --prefix frontend run build` — PASS.
- `pre-commit run --files ...` — PASS.
