## 50 — Происхождение предварительного оборудования из графика ТО

### Why

На созвоне с заказчиком 23.12.2026 и на демо возник вопрос: откуда в реестре появляется оборудование без инвентарного номера (`ЭЛ-…`) и чем оно отличается от подтверждённого паспорта объекта. `source_operations.py::_sync_schedule_equipment` создаёт предварительные карточки (`inventory_status=provisional_from_schedule`) из строк-точек графика ТО, и их происхождение должно быть явно видно пользователю.

### What Changes

- **Backend:**
  - В `backend/app/integration/source_operations.py` при создании/обновлении предварительной карточки в `properties` пишется `imported_at`.
  - В `backend/app/integration/projections.py` в DTO карточки оборудования добавлены поля `sourceSheet`, `sourceRow`, `sourceAnalysisId`, `importedAt`; для старых карточек без `imported_at` дата берётся из `workbook_analysis_runs.created_at` по `analysis_id`.
  - В `backend/app/integration/management.py` и `registry.py` `created_at` в ответах оборудования заполняется из `properties.imported_at`, а для старых предварительных карточек — из даты анализа (`schedule_import_dates`), без изменения контракта создания/редактирования оборудования и схемы БД.
- **Frontend:**
  - Создан общий компонент `frontend/src/features/equipment/ProvisionalOrigin.tsx` (`ProvisionalBadge`, `ProvisionalOriginNotice`, `extractScheduleProvenance`, `formatSourceLocation`, `scheduleAnalysisUrl`); ссылка передаёт лист в параметре `sheet`, который читает `DocumentAnalysis.tsx`.
  - В **реестре** (`EquipmentRegistry.tsx`): метка «Предварительно из графика ТО», лист, строка, дата, ссылка на анализ графика (`/documents?analysis=...&tab=excel&excelRow=...&sheet=...`), пояснение и фильтр происхождения (`Все` / `Подтверждённый реестр` / `Предварительно из графика ТО`).
  - В **дереве объекта** (`EquipmentTree.tsx`): метка «Предварительно из графика ТО», плашка происхождения со ссылкой на анализ и детальный «Источник данных» (лист, строка, дата).
  - В **карточке оборудования и редакторе паспорта** (`EquipmentDetailPage.tsx`): метка «Предварительно из графика ТО» и плашка происхождения со ссылкой на строку в анализе графика; логика ручного создания оборудования не изменена.
- **Тесты:** добавлен UI-тест в `tests/web/unit/features/equipment/EquipmentRegistry.test.tsx`.

### Impact

- Затрагивает `backend/app/integration/projections.py`, `backend/app/integration/management.py`, `frontend/src/shared/types/domain.ts`, `frontend/src/shared/types/management.ts`, `frontend/src/features/equipment/ProvisionalOrigin.tsx`, `frontend/src/features/equipment/EquipmentRegistry.tsx`, `frontend/src/features/equipment/EquipmentTree.tsx`, `frontend/src/pages/EquipmentDetailPage.tsx`, `tests/web/unit/features/equipment/EquipmentRegistry.test.tsx`.
- Схема БД и поведение ручного создания оборудования не меняются.
