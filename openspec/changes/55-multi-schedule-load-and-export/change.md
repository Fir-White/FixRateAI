## 55 — Учёт ранее загруженных графиков, общая загрузка и сводная выгрузка нарядов

### Why

При загрузке второго Excel-графика на тот же объект и месяц планировщик ранее считал его изолированно: занятость уже выданных нарядов и других активных графиков не вычиталась из фонда и не передавалась в CP-SAT, из-за чего конфликт всплывал только на этапе `assign` с общим `409`. Кроме того, в `TrainingBoard` отображалась загрузка только текущего графика, и не было единой выгрузки всех актуальных нарядов объекта.

### What Changes

- **Сводная занятость объекта и общая загрузка** (`backend/app/integration/site_schedule_load.py`, `backend/app/integration/training_plans.py`):
  - `collect_site_occupancy()` собирает активные `work_assignments` + `work_orders` (`status <> 'cancelled'`) и последние не отменённые/не заменённые `training_plan_versions` других графиков объекта за тот же месяц.
  - Исключаются собственные наряды текущего анализа и заменяемые не начатые наряды предыдущей версии той же книги/листа (исключён двойной учёт).
  - Черновики (`draft`) других графиков видны в расшифровке нагрузки, но не блокируют расчёт; утверждённые/сформированные планы (`approved`/`released`) и выданные наряды передаются в решатель как занятые интервалы и минуты.
  - `GET /training-plan` возвращает серверный расчёт `site_load` (`active_schedule_count`, `show_total_row`, `days` с `current_minutes`, `other_schedules_minutes`, `assigned_orders_minutes`, `draft_minutes`, `total_minutes`, `capacity_minutes`, `total_pct`, `overloaded`, `sources`).
- **CP-SAT с учётом занятых интервалов** (`backend/app/scheduling/training_plan.py`):
  - `optimize()`, `optimize_partial()` и `validate()` учитывают `busy_intervals` и `busy_minutes` по дням и слотам исполнителей.
  - При невозможности размещения из-за занятости других графиков/нарядов `optimize_partial()` возвращает честный частичный план с причиной `conflict_with_existing_assignments`.
- **Сводная выгрузка всех актуальных нарядов** (`backend/app/integration/site_orders_export.py`):
  - Новый эндпоинт `GET /api/v1/maintenance/work-orders/export-all.xlsx` (опциональный `month=YYYY-MM`; иначе — все месяцы).
  - Доступен только для `chief_engineer`, `engineer`, `director`, `dispatcher` строго по `v.principal.site_id`; защита от formula injection (`safe_excel_cell`).
  - Листы: «Все наряды», «Сводка» (с явным периодом выгрузки) и «Неразмещено» (при наличии неразмещённых работ в активных планах).
- **Интерфейс** (`frontend/src/features/planning/SiteLoadFooterRow.tsx`, `TrainingBoard.tsx`, `TasksPage.tsx`):
  - Под строкой «Загрузка смен (% от фонда)» при `site_load.show_total_row` выводится строка «Общая загрузка по всем графикам» с серверными процентами, подсказкой и расшифровкой в правой панели дня (с предупреждением при >100%).
  - Кнопка «Скачать все наряды» добавлена в `TrainingBoard` (за месяц) и в `TasksPage` (за все месяцы, скрыта для `executor`).

### Границы

- Существующие выпущенные наряды и планы других графиков не изменяются автоматически.
- Интеграция с «Амелией» и изменение одиночной выгрузки #45 (`training-plan/export.xlsx`) — вне объёма.
