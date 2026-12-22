# Runbooks и рабочие указатели

Здесь нет копий секретов и приватных данных. Runbook'и ведутся в канонических документах; при инциденте добавляй короткую запись в этот каталог со ссылкой.

| Задача | Документ |
| --- | --- |
| Архитектура и границы сервисов | `docs/ARCHITECTURE.md`, `docs/service/INDEX.md` |
| Разработка, структура, контракты | `docs/service/development.md` |
| Проверки и команды | `docs/service/verification.md`, `scripts/verify.py`, `scripts/verify_web.py` |
| Сценарии и UX-правила | `docs/service/user-experience.md`, `docs/design/UX_AUDIT.md` |
| Производительность | `docs/service/performance.md` |
| Роли и доступы | `docs/service/roles.md`, `backend/app/security/permissions.py` |
| Runtime, AI/ML, секреты | `docs/service/runtime.md`, `docs/service/data_security_tl04.md` |
| Процесс команды | `AGENTS.md`, `rules/`, `openspec/`, `llm-wiki/` |

## Локальный запуск и стенды

- Быстрый старт: `README.md`, `scripts/start_local.py`, `compose.yaml`.
- Preview-стенд и его доступы — только локально в каталоге `var/preview-*/` (значения не публикуются в git и чат).
- Перед проверкой UI/Excel используй временную PostgreSQL и тестовые копии; production не трогай.

## Инциденты

- Инцидент/дефект → issue на доске с меткой приоритета и change в `openspec/changes/`; после исправления — правило в `rules/`, если дефект типовой.
