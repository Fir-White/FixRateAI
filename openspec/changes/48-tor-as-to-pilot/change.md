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
- В `backend/app/document_analysis/source_calendar.py` строки `ТОР`/`ТОр` больше не пропускаются как стандартные: они получают карточку уточнения и не считаются молча плановым ТО. Остальные неизвестные коды (`ТО9`, `ТО2*` и т.п.) по-прежнему получают отдельные карточки «Нестандартный код».
- После выбора инженера через существующий механизм `clarifications`:
  - `Плановое ТО1/ТО2/ТО3` переопределяет строки на выбранный вид ТО; строки участвуют в расчёте и планировании как выбранное ТО;
  - `Оставить как ТОР (ремонт, вне графика ТО)` исключает строки как ремонт с понятной причиной;
  - решение запоминается (`site_clarification_rules`) и применяется к аналогичным строкам и следующим версиям книги;
  - до выбора строки остаются в исходном виде и требуют уточнения, а не молчаливого `TO`.
- В `backend/app/document_analysis/clarifications.py` сохранена синхронизация `_rule_applies()` с нормализованными кодами `to/to1/to2/to3`, чтобы подтверждённые правила не применялись повторно к уже классифицированным строкам.
- Обновлены `docs/product/OPEN_QUESTIONS.md` (`Q-19`), тесты `tests/backend/test_excel_module_invariants.py` и `tests/backend/test_document_clarifications.py` (возвращён сценарий с `ТОр` и добавлен отдельный тест выбора/запоминания правила).
- `PARSER_VERSION` поднят до `6`, чтобы инвалидировать кэшированные планы прежнего промежуточного поведения `5` (включая стенд) и старые планы `4`.

### Impact

- Затрагивает `backend/app/document_analysis/source_calendar.py`, новый `backend/app/document_analysis/maintenance_kinds.py`, `backend/app/document_analysis/clarifications.py`, `docs/product/OPEN_QUESTIONS.md`, `tests/backend/test_excel_module_invariants.py`, `tests/backend/test_document_clarifications.py`.
- Контракты API и схема БД не меняются; используются существующие `maintenance_kind`-уточнения и `site_clarification_rules`.
- Исходный `.xlsx` и SHA-256 неизменяемы; права/аудит/идемпотентность уточнений сохраняются.
- Связано с #29, #48 (rework 24.12.2026); ограничение по раннему ремонту и очерёдности остаётся вне объёма.

### Проверка

- `python -m pytest tests/backend/test_excel_module_invariants.py tests/backend/test_periodicity.py tests/backend/test_document_semantics.py -q` — **49 passed**.
- `python scripts/verify.py --backend-only --pytest-target tests/backend/test_excel_module_invariants.py tests/backend/test_document_books.py tests/backend/test_periodicity.py tests/backend/test_document_calendar.py tests/backend/test_document_semantics.py tests/backend/test_document_worker.py tests/backend/test_document_analysis_api.py tests/backend/test_document_clarifications.py::test_issue48_tor_clarification_choice_is_saved_and_used` — **103 passed, 6 skipped**, включая fresh/upgrade-миграции, архитектурную проверку, orchestration, compileall и pip check.
- Отдельный API+PostgreSQL-тест подтвердил: карточка одна на строки 4–5 с вариантами ТО1/ТО2/ТО3/ремонт, выбор `Плановое ТО2` даёт `kind=ТО2`, сохраняет правило и автоматически применяется к версии 2.
- Ограничение: полный `tests/backend/test_document_clarifications.py` содержит 4 известных падения на базовом `7858b582` (не связаны с #48 и воспроизводятся без изменений); изменённый сценарий проверен отдельным целевым прогоном.
