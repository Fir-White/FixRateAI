# Задачи по change #29

- [x] Загрузка и версионирование `.xlsx` с неизменяемым оригиналом и SHA-256 (`workbooks.py`, `workbook_grid.py`, `workbook_cells.py`).
- [x] Разбор структуры таблиц, систем, оборудования, комплексов, периодичности и календарных отметок (`source_calendar.py`, `engineering.py`, `periodicity.py`).
- [x] Интерактивные уточнения, история решений и переиспользование правил по профилю документа (`clarifications.py`, `document_clarifications.py`, `ClarificationsPanel.tsx`, миграция `067`).
- [x] Автонаполнение и обновление реестра оборудования, комплектующих (`equipment_components`) и связей правил ТО (`rule_equipment`) без дублей при повторной загрузке (`document_effects.py`, `source_operations.py`).
- [x] Переход от распознанных данных к ячейке исходного документа и синхронизация правок Excel (`AnalysisExcelEditor.tsx`, `DocumentAnalysis.tsx`).
- [x] Планирование графика ТО (CP-SAT, частичный план с `unplaced`, чеклист оптимизации, `export.xlsx` round-trip, оценка достаточности `staffing`).
- [x] Актуализировать unit-тесты навигации (`tests/web/unit/app/mobile-navigation.test.tsx` — 19/19 passed).
- [x] Подключить фактическую доступность/отсутствия сотрудников (`availability_slots`) в документный планировщик (`scheduling/training_plan.py` + `training_plans.py`) с unit-тестами.
- [x] Прогнать полный набор автотестов бэкенда и фронтенда и обновить `docs/development/PROGRESS.md` и `docs/service/verification.md`.
