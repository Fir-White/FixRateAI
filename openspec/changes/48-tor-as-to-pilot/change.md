## 48 — Уточнять вид ТО для ТОР/ТОр на пилоте

### Why

На созвоне 23.12.2026 зафиксировано: `ТОР`/`ТОр` — ремонтные работы, на пилоте их можно учитывать как плановое ТО. Автоматически сводить `ТОР` к абстрактному `TO` нельзя: непонятно, к какому именно виду ТО относится строка — `ТО1`, `ТО2` или `ТО3`, а инженер не может подтвердить правило. Поэтому система должна явно спросить вид ТО (или исключение как ремонта) и запомнить ответ.

**Вне объёма пилота:** ранний вывод оборудования в ремонт (раньше планового срока) и изменение приоритета/очерёдности начала работ — предмет будущего изменения договора (отдельная discovery-задача).

### What Changes

- Вынесена политика видов ТО в `backend/app/document_analysis/maintenance_kinds.py`:
  - `normalize_maintenance_kind()` сохраняет различение `ТОР`/`ТОр` от `ТО1`/`ТО2`/`ТО3` (не сводит их молча к `TO`);
  - `is_tor_kind()` распознаёт `ТОР`/`ТОр`/`ТО-р` и смешанные начертания;
  - `tor_clarification()` формирует одну блокирующую карточку `maintenance_kind` на все строки `ТОР`/`ТОр` в листе с вариантами `Плановое ТО1`, `Плановое ТО2`, `Плановое ТО3`, `Оставить как ТОР (ремонт, вне графика ТО)` и явным указанием, что автоматически вид ТО не выбирается;
  - `tor_review_note()` фиксирует в замечаниях исходный код строк и ограничение по раннему ремонту.
- В `backend/app/document_analysis/source_calendar.py` строки `ТОР`/`ТОр` больше не пропускаются как стандартные: до выбора они получают блокирующую карточку уточнения и причину `Требует уточнения вида ТО (ТОР/ТОр)`, остаются в `excluded` и не попадают в `tasks`, расчёт и планирование. Остальные неизвестные коды (`ТО9`, `ТО2*` и т.п.) по-прежнему получают отдельные карточки «Нестандартный код».
- После выбора инженера через существующий механизм `clarifications`:
  - `Плановое ТО1/ТО2/ТО3` переопределяет строки на выбранный вид ТО; строки участвуют в расчёте и планировании как выбранное ТО;
  - `Оставить как ТОР (ремонт, вне графика ТО)` исключает строки как ремонт с понятной причиной;
  - решение запоминается (`site_clarification_rules`) и применяется к аналогичным строкам и следующим версиям книги;
  - до выбора строки остаются в исходном виде и требуют уточнения, а не молчаливого `TO`.
- В `backend/app/integration/source_operations.py` неразрешённые `ТОР`/`ТОр` не синхронизируются в `maintenance_types`/`operation_templates`: код `TOP` в справочнике не создаётся; привязка операции выполняется по действующему плану после подтверждения или авто-применённого правила (`bind_clarified_school_operations`, `register_school_source`). Перед изменением уточнения берётся `catalog:{site}`-блокировка в том же порядке, что у загрузки/плана.
- В `backend/app/document_analysis/clarifications.py` сохранена синхронизация `_rule_applies()` с нормализованными кодами `to/to1/to2/to3`, чтобы подтверждённые правила не применялись повторно к уже классифицированным строкам.
- Обновлены `docs/product/OPEN_QUESTIONS.md` (`Q-19`), тесты `tests/backend/test_excel_module_invariants.py` и `tests/backend/test_document_clarifications.py` (до подтверждения строки отсутствуют в `tasks` и не создают `TOP`; после выбора `ТО2` привязка идёт к `TO2`; правило применяется к версии 2).
- `PARSER_VERSION` поднят до `6`, чтобы инвалидировать кэшированные планы прежнего промежуточного поведения `5` (включая стенд) и старые планы `4`.

### Impact

- Затрагивает `backend/app/document_analysis/source_calendar.py`, новый `backend/app/document_analysis/maintenance_kinds.py`, `backend/app/document_analysis/clarifications.py`, `backend/app/integration/document_clarifications.py`, `backend/app/integration/source_operations.py`, `docs/product/OPEN_QUESTIONS.md`, `tests/backend/test_excel_module_invariants.py`, `tests/backend/test_document_clarifications.py`.
- Контракты API и схема БД не меняются; используются существующие `maintenance_kind`-уточнения и `site_clarification_rules`.
- Исходный `.xlsx` и SHA-256 неизменяемы; права/аудит/идемпотентность уточнений сохраняются.
- Связано с #29, #48 (rework 24.12.2026); ограничение по раннему ремонту и очерёдности остаётся вне объёма.

### Проверка

- `py -3.11 -m pytest tests/backend/test_excel_module_invariants.py tests/backend/test_periodicity.py tests/backend/test_document_semantics.py -q` — **49 passed** (unit-проверки, включая новые утверждения: до выбора `ТОР`/`ТОр` нет в `tasks`, строки в `excluded` с причиной и `planning=false`, после выбора `ТО2` participating rows планируются).
- `py -3.11 scripts/verify.py --agent-only --pytest-target tests/backend/test_document_clarifications.py::test_issue48_tor_clarification_choice_is_saved_and_used tests/backend/test_excel_module_invariants.py tests/backend/test_periodicity.py tests/backend/test_document_semantics.py` — **50 passed**, все проверки verify (initdb, fresh schema, architecture, orchestration, compileall, pip_check) пройдены.
- Селективный прогон `test_document_clarifications.py`, `test_document_books.py`, `test_document_calendar.py`, `test_document_worker.py`, `test_document_analysis_api.py` — **107 passed, 4 failed, 6 skipped**; 4 падения — известные базовые падения `test_document_clarifications.py` на `7858b582` (подтверждено отдельным прогоном на базе), не связаны с #48.
- API+PostgreSQL-тест подтвердил: до выбора строки 4–5 отсутствуют в `tasks`, остаются в `excluded` с причиной; в `site_source_operations` у них `operation_template_id IS NULL`, в `maintenance_types` нет кода `TOP`; после `Плановое ТО2` строки дают `kind=ТО2`, привязываются к шаблону `TO2`, правило сохраняется и применяется к версии 2 без `registry_issue` и без кода `TOP`.
- Ограничение: полный `tests/backend/test_document_clarifications.py` содержит 4 известных падения на базовом `7858b582` (не связаны с #48 и воспроизводятся без изменений); изменённые сценарии проверены отдельным целевым прогоном.
