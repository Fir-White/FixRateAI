## 46 — Права руководителя уровня главного инженера на пилоте

### Why

На январском пилоте участвуют три бизнес-роли: главный инженер, исполнитель и руководитель. По решению владельца (задача #46, созвон с заказчиком 23.12.2026) главный инженер управляет учётными записями, а руководитель временно приравнивается к главному инженеру. Прежняя граница «`director` только смотрит» сохраняется для `legacy`/`mvp`, поэтому пилотные права должны быть явным отдельным профилем с серверной проверкой, без переписывания сохранённой роли и истории.

### What Changes

- Вводится opt-in профиль `FIXRATE_PERMISSION_PROFILE=pilot`. Неизвестные значения отклоняются; `legacy` и `mvp` не меняются.
- В `pilot` роль `director` получает тот же набор гейтов `GATES`, что и `chief_engineer`: редактирование плана и исходной книги, таблицу нарядов, приёмку/возврат, регламенты, справочники, настройку GigaChat и `site_access` (учётные записи, роли, периоды работы, заявки, деактивация, сброс пароля). `approve_exception`, недоступный главному инженеру в оперативном профиле, не выдаётся и руководителю.
- Сохранённые роль, членство, авторство и `actor_role` в аудите не переписываются. `director` остаётся «Руководителем»; меняются только проверки прав, проекции и видимость действий.
- Серверные гарантии сохраняются: активная сессия/членство/объект, CSRF, ревизии, идемпотентность, аудит без паролей, запрет самодеактивации, защита последнего активного менеджера доступа (в `pilot` руководитель учитывается как менеджер), отзыв сессий, изоляция объектов. Проверки фонового редактора книги, анализа документов и уведомлений учитывают пилотную эквивалентность только при `pilot`.
- UI и меню используют серверный `permissionProfile`/`permissions`: руководитель в `pilot` получает разделы и действия главного инженера (документы, планирование, приёмка, команда, редактирование книги/плана/нарядов), для `legacy`/`mvp` сохраняется read-only меню.
- Ассистент: набор инструментов `available(app,'director')` в `pilot` совпадает с `chief_engineer`; контракт маршрутов не меняется.

### Impact

- Границы продукта: пилотное исключение зафиксировано в `PRODUCT_BOUNDARIES.md`, `OPEN_QUESTIONS.md` (`Q-07`, `Q-20`), `DECISIONS.md`, `llm-wiki/decisions.md` и [ADR](../../../docs/decisions/2026-12-26--pilot-director-chief-rights.md). Требуется решение владельца — получено в задаче #46; независимое ревью обязательно (RR-004: безопасность/роли).
- Код: `backend/app/security/permissions.py`, `security/sessions.py`, `integration/management.py`, `integration/workbook_editor.py`, `integration/document_worker.py`, `integration/document_analyses.py`, `integration/analyst.py`, `integration/workbooks.py`, `integration/assignments.py`, `integration/annual_procurement.py`, `integration/incidents.py`, `integration/scheduler.py`, `assistant/*`, frontend `shared/lib/roles.ts`, `shared/types/domain.ts`, guards/router/navigation/pages.
- Контракты/БД: внешние HTTP-контракты и схемы не меняются; миграция не требуется. Изменение поведения `mvp` ограничено исправлением явной матрицы прав для `annual_procurement` (главный инженер получает уже предназначенные ему гейты) и не меняет `legacy`-права; `director` в `mvp` остаётся read-only.
- Архитектурная граница: единый источник прав — `app.security.permissions`; SQL/транзакции остаются в integration/management; UI не заменяет серверные проверки. God-файлы не расширяются новой логикой.
- Security-чек-лист (RSec-008): аутентификация/сессии — без изменений, пилотный директор проходит те же проверки; RBAC — серверные гейты и тесты 403 для `legacy`/`mvp`; IDOR — объектная изоляция сохранена; CSRF — проверен негативным тестом; SQL — только параметризованные запросы, список ролей передаётся как bind-параметр; файлы/внешний ИИ — не затронуты; секреты/ПДн — пароли не логируются/не попадают в аудит; идемпотентность/гонки/отзыв доступа — сохранены, фоновый анализ отзывает доступ и проверен тестом; экранные проверки — новые unit-тесты UI и ассистента.

### Проверка

- Backend `verify-20261226-213401-7c73b9f3`: **18 passed** (`test_mvp_permissions.py`, `test_pilot_director_api.py`), fresh/upgrade схемы, `architecture`, `orchestration_scenarios`, `compileall`, `pip_check` — exit 0.
- Backend `verify-20261226-214402-d204ee2b`: **2 passed** (новые тесты фонового анализа под `pilot`/`mvp`), остальные проверки — exit 0.
- Backend `verify-20261226-214517-61871249`: **43 passed** (`test_workbook_editor.py`, `test_workbooks.py`, `test_management.py`), остальные проверки — exit 0.
- Backend `verify-20261226-215041-c6b351b0`: **29 passed** (`test_assistant_capabilities.py`, `test_service_approval_permissions.py`, `test_director_plan_load.py`), остальные проверки — exit 0.
- Backend `verify-20261226-220543-3ac16f91`: **158 passed** (`test_pilot_director_api.py` с защитой последнего менеджера и самодеактивацией, `test_mvp_permissions.py`, `test_authorization.py`, `test_roles_contracts.py`, `test_assistant_workflow_security.py`), остальные проверки — exit 0.
- Полный `scripts/verify.py --backend-only` запускался, но не завершён: остановлен 10-минутным лимитом инструмента на 28% (без падений в пройденной части); приоритетные security/регрессионные наборы выше пройдены отдельно.
- Промежуточный широкий прогон `verify-20261226-210246-5fd4806e`: 68 passed / 1 failed из-за устаревшего ожидания в `test_mvp_permissions.py` (в наборе инструментов `chief_engineer` в `mvp` добавились уже предназначенные ему `annual_procurement_*` после исправления permission-маппинга); ожидание обновлено, последующие прогоны зелёные.
- Frontend: `npm --prefix frontend run typecheck` — PASS; `npm --prefix frontend run build` — PASS. Vitest: 9 файлов / **76 passed** (pilot/mvp permissions, ServiceSettingsPage, TasksPagination, DemandWorkspace, PublicationPanel, PlanningPage, mobile-navigation, Sidebar) и 7 файлов / **50 passed** (ProfilePage, documentAnalysis, ComponentPanel, IncidentWorkspace, pilot/mvp permissions, ServiceSettingsPage). Новый тест пилотного руководителя в `WorkforceSettingsPage.test.tsx` проходит; остальные тесты этого файла падают из-за прежнего расхождения с разметкой dev (ожидают кнопки/заголовки старой версии экрана).
- Независимый reviewer/QA недоступны в этой сессии (`Missing bearer or basic authentication in header`); push/PR не выполнялись без отдельного разрешения владельца.
