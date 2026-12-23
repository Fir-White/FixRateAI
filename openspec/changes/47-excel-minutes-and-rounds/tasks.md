# Tasks — 47 (Подтверждённые правила минут и обходов 2/сутки)

- [x] Проверить `source_calendar.py`, `periodicity.py` и реальный файл `data/customer/techical_service_schedule.xlsx` на `60/48/30` и `2/сутки`.
- [x] Вынести правила единиц и суточных проходов в `backend/app/document_analysis/duration_units.py` и подключить в `source_calendar.py`.
- [x] Проверить однозначность подписей единиц (`мин` / `ч`) в UI и выгрузке `export.xlsx`.
- [x] Обновить `docs/product/OPEN_QUESTIONS.md` и оформить `openspec/changes/47-excel-minutes-and-rounds/`.
- [x] Обновить устаревшие ожидания и добавить регрессионные тесты на импорт, периодичность и расчёт нагрузки; прогнать проверки.
