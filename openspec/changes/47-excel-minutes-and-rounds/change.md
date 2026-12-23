## 47 — Подтверждённые правила минут (60/48/30) и обходов 2/сутки

### Why

На созвоне с заказчиком 23.12.2026 подтверждены два правила расчёта по реальным Excel-графикам:
1. Числа `60`, `48`, `30` в столбце «Нормо-часы» — это **минуты**, а не часы (раньше парсер умножал их на 60 и получал `3600 / 2880 / 1800 мин`).
2. Для обходов с периодичностью `2/сутки` указанное время дано **на один проход** — суточная нагрузка должна учитывать 2 прохода в день (даже если в ячейке дня стоит одиночная отметка вида `ТО1`, а не `день\nночь`).

### What Changes

- Вынесен новый компактный модуль `backend/app/document_analysis/duration_units.py`:
  - `is_minutes_header()` — распознаёт заголовки колонок в минутах (`мин`, `мин.`, `(мин)`, `минуты`, `min`), а не только `.endswith("мин")`;
  - `cell_to_minutes()` — для столбца «Нормо-часы» трактует значения `>= 24` (`60`, `48`, `30`) как минуты по подтверждённому правилу 23.12.2026, сохраняя малые значения (`0.5`, `1`) в часах;
  - `daily_passes_for_mark()` — для `2/сутки` формирует 2 прохода (`день`, `ночь`) на каждый отмеченный день, даже при одиночной отметке `ТО1` (для `день\nночь` сохраняет явные проходы без удвоения).
- В `backend/app/document_analysis/source_calendar.py` подключён `duration_units.py`, добавлена прозрачная заметка в `review` при чтении значений `>= 24` из «Нормо-часы» как минут, а подсчёт `executions` в `frequency_check` учитывает реальное число суточных проходов.
- Обновлён `docs/product/OPEN_QUESTIONS.md` (`Q-01`, `Q-06`, `Q-19`, `C-02`, `C-12`, `C-15`).
- Обновлены устаревшие ожидания в `tests/backend/test_document_books.py` и `tests/backend/test_document_clarifications.py`, добавлены регрессионные тесты в `tests/backend/test_excel_module_invariants.py` (включая проверку на реальном файле `data/customer/techical_service_schedule.xlsx` и расчёт суточной нагрузки для `2/сутки`).

### Impact

- Затрагивает `backend/app/document_analysis/duration_units.py`, `backend/app/document_analysis/source_calendar.py`, `docs/product/OPEN_QUESTIONS.md`, `tests/backend/test_excel_module_invariants.py`, `tests/backend/test_document_books.py`, `tests/backend/test_document_clarifications.py`.
- Контракты API и схема БД не меняются; исходный `.xlsx` и SHA-256 остаются неизменяемыми.
- Единицы в UI (`SourceCalendar.tsx`, `TrainingBoard.tsx`) и выгрузке (`export.xlsx`) уже подписаны однозначно (`мин` / `ч`).
