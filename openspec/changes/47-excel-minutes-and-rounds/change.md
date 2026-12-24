## 47 — Подтверждённые правила минут (60/48/30) и обходов 2/сутки

### Why

На созвоне с заказчиком 23.12.2026 подтверждены два правила расчёта по реальным Excel-графикам:
1. Числа `60`, `48`, `30` в столбце «Нормо-часы» — это **минуты**, а не часы (раньше парсер умножал их на 60 и получал `3600 / 2880 / 1800 мин`).
2. Для обходов с периодичностью `2/сутки` указанное время дано **на один проход** — суточная нагрузка должна учитывать 2 прохода в день (даже если в ячейке дня стоит одиночная отметка вида `ТО1`, а не `день\nночь`).

### What Changes

- Вынесен новый компактный модуль `backend/app/document_analysis/duration_units.py`:
  - `is_minutes_header()` — распознаёт заголовки колонок в минутах (`мин`, `мин.`, `(мин)`, `минуты`, `в минутах`, `min`), не путая их с «минимальной» и «Нормо-часами»;
  - `cell_to_minutes()` — для столбца «Нормо-часы» трактует значения `>= 24` (`60`, `48`, `30`) как минуты по подтверждённому правилу 23.12.2026, сохраняя малые значения (`0.5`, `1`) в часах;
  - `daily_passes_for_mark()` — для `2/сутки` формирует 2 прохода (`день`, `ночь`) на каждый отмеченный день, даже при одиночной отметке `ТО1` (для `день\nночь` сохраняет явные проходы без удвоения);
  - `minutes_to_hours_text()` — переводит минуты в компактную подпись часов для вложенных точек комплексов.
- В `backend/app/document_analysis/source_calendar.py` подключён `duration_units.py`; `PARSER_VERSION` поднят до `6`, чтобы пересчитать сохранённые планы после изменения правил вложенных точек и заметок:
  - убрана противоречивая заметка «принят как исходный норматив в часах»; заметка сообщает о подтверждённом правиле и отдельно перечисляет строки со значениями `>= 24`, учтёнными в минутах (меньшие значения — как часы);
  - вложенные точки комплексов (`parts[].hours`) для `Нормо-часов` со значениями `>= 24` показываются и используются в часах после пересчёта из минут (например, `60 -> 1 ч`, `48 -> 0.8 ч`);
  - ветка `forced_window` для `2/сутки` больше не теряет второй проход при одиночной отметке;
  - подсчёт `executions` в `frequency_check` учитывает реальное число суточных проходов.
- В runtime-зависимости добавлены закреплённые `openpyxl==3.1.5` и `et-xmlfile==2.0.0` (`requirements.txt`, `deploy/requirements-core.lock`): без них `export.xlsx` падал с `ModuleNotFoundError`, и проверка единиц в выгрузке была недоступна (та же зависимость добавляется в PR #45/#51).
- Обновлён `docs/product/OPEN_QUESTIONS.md` (`Q-01`, `Q-06`, `Q-19`, `C-02`, `C-12`, `C-15`).
- Обновлены устаревшие ожидания в `tests/backend/test_document_books.py` и `tests/backend/test_document_clarifications.py`, добавлены регрессионные тесты в `tests/backend/test_excel_module_invariants.py`: реальный `data/customer/techical_service_schedule.xlsx`, расчёт `optimize()`, сложный комплекс с `Нормо-часами` и `forced_window`, а также `export.xlsx` с явными единицами и значениями.

### Impact

- Затрагивает `backend/app/document_analysis/duration_units.py`, `backend/app/document_analysis/source_calendar.py`, `docs/product/OPEN_QUESTIONS.md`, `requirements.txt`, `deploy/requirements-core.lock`, `requirements-test-excel.txt`, тесты `tests/backend/test_excel_module_invariants.py`, `tests/backend/test_document_books.py`, `tests/backend/test_document_clarifications.py`, `openspec/changes/47-excel-minutes-and-rounds/`.
- Контракты API и схема БД не меняются; исходный `.xlsx` и SHA-256 остаются неизменяемыми.
- Единицы в UI (`SourceCalendar.tsx`, `TrainingBoard.tsx`, `ClarificationsPanel.tsx`) и выгрузке (`export.xlsx`) подписаны однозначно; выгрузка проверяется тестом и доступна в runtime.

### Проверка

- `py -3.11 scripts/verify.py --agent-only --pytest-target tests/backend/test_excel_module_invariants.py tests/backend/test_document_books.py tests/backend/test_periodicity.py tests/backend/test_document_calendar.py tests/backend/test_document_semantics.py` — **72 passed, 6 skipped**; проверки initdb, миграции, architecture, orchestration_scenarios, compileall, pip_check — PASS; отчёт `reports/verification/verify-20261224-185358-b66511d5/results.json`; `pre-commit run --files ...` — Passed (ruff check).
- Живая проверка на стенде PR #52: `techical_service_schedule.xlsx` — строки 9–11 `60/48/30 мин`; синтетическая книга `2/сутки` — 9 работ, 336 мин, пик 156 мин; `График для проверки 12.12.26.xlsx` — 169 работ, 17 020 мин, две прохода `день/ночь`.
