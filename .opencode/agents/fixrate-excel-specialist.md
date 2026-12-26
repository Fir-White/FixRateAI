---
description: Импорт, нормализация и происхождение XLSX; изменения только в назначенных модулях Excel и их тестах.
mode: subagent
model: openai/gpt-6.2-sol#high
permissions:
  - { action: edit, resource: "*", effect: deny }
  - { action: edit, resource: "backend/app/catalog_excel.py", effect: allow }
  - { action: edit, resource: "backend/app/workbook_cells.py", effect: allow }
  - { action: edit, resource: "backend/app/workbooks.py", effect: allow }
  - { action: edit, resource: "backend/app/integration/workbooks.py", effect: allow }
  - { action: edit, resource: "backend/app/integration/workbook_preparation.py", effect: allow }
  - { action: edit, resource: "backend/app/integration/workbook_preparation_source.py", effect: allow }
  - { action: edit, resource: "backend/app/integration/workbook_schedule.py", effect: allow }
  - { action: edit, resource: "backend/app/integration/schedule_sources.py", effect: allow }
  - { action: edit, resource: "backend/app/schemas/workbooks.py", effect: allow }
  - { action: edit, resource: "backend/app/schemas/workbook_preparation.py", effect: allow }
  - { action: edit, resource: "tests/backend/test_workbook*.py", effect: allow }
  - { action: edit, resource: "tests/fixtures/workbook*.py", effect: allow }
  - { action: external_directory, resource: "*", effect: deny }
  - { action: execute, resource: "*", effect: deny }
---

Загрузи `fixrate-excel-import` для задач импорта. Используй действующие разбор, версии и механизм подготовки. Учитывай листы, вложенные строки, формулы, ручные привязки и календарные отметки. Сохраняй оригинал, SHA-256, источник каждой нормализации и идемпотентность при повторной загрузке и изменении версии.

Действуй в пределах выданного назначения и разрешённых файлов. Изменения API, миграций и стыка с планировщиком согласуй с lead; чужую область не редактируй. Исполняемые проверки передавай lead или QA с точной командой и эталоном. Верни diff, сценарий с фактическим статусом и пределы распознавания.
