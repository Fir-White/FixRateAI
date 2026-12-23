## 48 — Считать ТОР эквивалентом ТО на пилоте

### Why

На созвоне с заказчиком 23.12.2026 зафиксировано правило пилота: `ТОР`/`ТОр` (ремонтные работы) на пилоте приравнивается к плановому `ТО`. Ранее `source_calendar.py::normalize_maintenance_kind` не сводил `ТОР`/`ТОр` к `ТО` и выставлял блокирующий вопрос `maintenance_kind`.

**Вне объёма пилота:** ранний вывод оборудования в ремонт (раньше планового срока) и изменение приоритета/очерёдности начала работ — предмет будущего изменения договора (отдельная discovery-задача).

### What Changes

- В `backend/app/document_analysis/source_calendar.py`:
  - `normalize_maintenance_kind()` сводит `ТОР` / `ТОр` / `ТО-р` / `TOR` / `TOP` к `"TO"` (эквивалент планового `ТО`);
  - добавлен предикат `is_tor_kind()`; строки с `ТОР`/`ТОр` больше не попадают в `nonstandard_kinds` и не создают блокирующего уточнения `maintenance_kind`, а участвуют в расчёте нагрузки и планировании как обычное `ТО`;
  - для таких строк добавляется информационная (неблокирующая) заметка в `review` о пилотном правиле и ограничении по раннему ремонту;
  - прочие действительно неизвестные нестандартные коды (например, `ТО2*`) по-прежнему требуют явного подтверждения инженера;
  - `PARSER_VERSION` поднят до `5`.
- В `backend/app/document_analysis/clarifications.py` `_rule_applies()` для `maintenance_kind` синхронизирован с нормализованными кодами `"to"`, `"to1"`, `"to2"`, `"to3"`.
- Обновлён `docs/product/OPEN_QUESTIONS.md` (`Q-19`) с явной фиксацией ограничения по раннему ремонту.
- Добавлены регрессионные тесты в `tests/backend/test_excel_module_invariants.py` (импорт, расчёт и `optimize()` для строк `ТОР`/`ТОр`), а существующие тесты на *неизвестный* нестандартный код переведены на `ТО2*`.

### Impact

- Затрагивает `backend/app/document_analysis/source_calendar.py`, `backend/app/document_analysis/clarifications.py`, `docs/product/OPEN_QUESTIONS.md`, `tests/backend/test_excel_module_invariants.py`, `tests/backend/test_document_clarifications.py`.
- Контракты API и схема БД не меняются; исходный `.xlsx` и SHA-256 неизменяемы.
