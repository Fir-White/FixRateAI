## 45 — Выгрузка актуального графика по дням с исполнителями

### Why

На созвоне с заказчиком 23.12.2026 понадобился Excel актуального графика: дата/смена, исполнитель, работы и оборудование по дням — для печати и загрузки в «Амелию». Сейчас в системе есть несколько разных выгрузок, и неочевидно, какая из них является рабочим графиком.

### What Changes

- В `backend/app/integration/training_plan_export.py` вынесена сборка `export.xlsx` из `training_plans.py` (god-файл не растёт).
- Добавлен лист **«По дням»** (первый и активный при открытии): плоская таблица без объединённых ячеек с колонками `Дата`, `Смена`, `Сотрудник`, `Начало`, `Окончание`, `Вид ТО`, `Работа`, `Оборудование / раздел`, `Точки`, `Окно, дни`, `Минуты по Excel`, `Длительность, мин`, `Строка Excel`, `Наряд ТО`, `Статус`; сортировка по дате/времени/сотруднику/строке; настройки печати A4 landscape, повтор заголовка, автофильтр и закрепление шапки.
- Учтены замечания к книге: в «Календарь ТО» добавлен столбец `Оборудование / раздел`; в «По дням» и «График» колонка `Точки` заполняется из `job.points` или перечня `parts` задания; в «Графике» и «Нарядах ТО» дата и время разнесены на `Дата`, `Начало`, `Окончание` без ISO-разделителя `T`; в «Основании» явно указаны статус предварительного сценарного расчёта, сценарное распределение исполнителей (возможная неравномерная нагрузка, без реальных смен/выходных) и отсутствие строк ТОР в текущей исходной книге.
- Существующие листы «Календарь ТО», «График», «Смены», «Основание», «Неразмещено», «Наряды ТО» и round-trip разбор сохранены.
- В `TrainingBoard` кнопка выгрузки подписана «Скачать Excel по дням»; в E2E-сценарий добавлена проверка скачивания файла.

### Impact

- Затрагивает `backend/app/integration/training_plan_days.py`, `backend/app/integration/training_plan_export.py`, `backend/app/integration/training_plans.py`, `frontend/src/features/planning/TrainingBoard.tsx`, тесты `tests/backend/test_training_plan_days.py`, `tests/backend/test_training_plan_export_api.py`, `tests/web/e2e/unified-excel-flow.spec.ts`.
- Контракт URL `/training-plan/export.xlsx?revision=N` и схема БД не меняются; добавляется новый лист в книгу.
- `openpyxl==3.1.5` и его зависимость `et-xmlfile==2.0.0` добавлены в runtime-зависимости (`requirements.txt`, `deploy/requirements-core.lock`): `build_export_workbook` уже использовал openpyxl, но в образе его не было, и выгрузка падала с `ModuleNotFoundError`.
- **Про формат «Амелии»:** в публичных материалах `info.amelia-st.ru` (включая страницы обучения и шаблона ППР) не опубликован шаблон импорта Excel; указан только факт импорта/экспорта и API. Точный шаблон/порядок колонок нужно запросить у заказчика или администратора их экземпляра Amelia. Лист «По дням» сделан плоской таблицей с одной строкой заголовков, чтобы его можно было сопоставить с шаблоном без объединённых ячеек.

### Проверка

- `py -3.11 scripts/verify.py --agent-only --pytest-target tests/backend/test_training_plan_days.py tests/backend/test_training_plan_export_api.py tests/backend/test_excel_module_invariants.py tests/backend/test_document_calendar.py` — **29 passed** (захватывает и регрессию существующего экспорта/round-trip); отчёт `reports/verification/verify-20261223-191418-959f4a70/results.json` (локально для solver-тестов доустановлен `requirements-solver.txt` в пользовательское окружение Python).
- `npm --prefix frontend run typecheck` — PASS; `npm --prefix frontend run build` — PASS; `npm --prefix frontend run test -- --run ../tests/web/unit/features/planning` — **214 passed**; `tests/web/tsconfig.json` — без ошибок.
- Playwright-сценарий скачивания добавлен в `tests/web/e2e/unified-excel-flow.spec.ts`; в этой сессии не запускался (нужен локальный стенд с E2E-фикстурами и паролем).
