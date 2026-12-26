## 58 — Проверки безопасности кода и зависимостей в CI

### Why

В CI выполнялись тесты, линт и сборка, но не было автоматических проверок безопасности исходников и зависимостей: Bandit не запускался, аудит Python/Node-зависимостей не выполнялся, CodeQL отсутствовал, а в настройках репозитория были выключены secret scanning, push protection и Dependabot security updates. Baseline на `dev` (`9c9b25e3`) показал:

- Bandit (`-ll -ii`): **25 findings** (2 HIGH, 23 MEDIUM) — разбор XML через `xml.etree`/`minidom`, MD5 без `usedforsecurity=False`, `urlopen` с динамическими URL, намеренное прослушивание `0.0.0.0` и временные файлы в контейнерных скриптах;
- `pip-audit --no-deps`: **39 записей** в `requirements.txt` (filelock 4.2.5 — 30, orjson 3.13.0 — 8, pillow 13.0.0 — 1); в `deploy/requirements-core.lock` дополнительно устаревшие `opentelemetry-api==1.45.1` и `pillow==12.3.0` (42 исправленных + 1 неисправленная запись);
- `npm audit` (full, включая dev): **4 уязвимости** — все в dev-зависимостях: vite 6.4.5 critical, jsdom/parse5 high, semver moderate.

### What Changes

- **Новые workflow** (все действия закреплены на commit SHA, как в `release.yml`):
  - `.github/workflows/codeql.yml` — CodeQL для `python` и `javascript-typescript` (`build-mode: none`) на push/PR в `main` и `dev`, weekly schedule и `workflow_dispatch`; `github/codeql-action` закреплён на `v4.39.7` (`536ab0cf61cdc964bbc218ac93b5274e7c297b2c`).
  - `.github/workflows/security.yml` — Bandit 1.9.4 (`-r backend ml_service scripts -x '*/tests/*,*/node_modules/*' -ll -ii`), pip-audit 2.10.1 по `requirements.txt` и `deploy/requirements-core.lock` (Python 3.12), `npm audit --audit-level=low` (все зависимости, включая dev) на push/PR в `main` и `dev`, weekly schedule и `workflow_dispatch`.
  - Существующий `release.yml` не изменялся.
- **Исправления по Bandit:**
  - добавлен закреплённый `defusedxml==0.7.1` в `requirements.txt` и `deploy/requirements-core.lock`;
  - разбор XLSX/DOCX/XML переведён на `defusedxml` с `forbid_dtd=True`: `catalog_excel.py`, `instruction_files.py`, `integration/source_import.py`, `workbook_cells.py`, а также `scripts/export_erd.py` и `scripts/validate_artifacts.py` (доверенные draw.io-артефакты);
  - MD5 для детерминированных идентификаторов/признаков помечен `usedforsecurity=False` (`integration/demo.py`, `ml_service/app/forecast/features.py`);
  - для внешних URL в скриптах добавлена проверка схемы (`https` для релизных ассетов, `http/https` для Ollama) и точечные `# nosec B310` для loopback-проверок; путь heartbeat worker вынесен в `tempfile.gettempdir()`; намеренное прослушивание `0.0.0.0` в контейнерных entrypoint-скриптах помечено `# nosec B104`.
- **Зависимости:**
  - `requirements.txt`: `filelock==4.2.5` → `4.3.0` (исправляет все 30 записей); `langsmith==0.16.0` → `0.18.3`, `langgraph-checkpoint-postgres==3.2.1` → `3.3.0`, `langgraph-sdk==0.4.14` → `0.4.17` с заменой транзитивного `orjson==3.13.0` на `meteorjson==3.13.0` (orjson полностью удалён);
  - `deploy/requirements-core.lock`: `opentelemetry-api==1.45.2`, `pillow==13.0.0`, `langsmith==0.18.3`, `langgraph-checkpoint-postgres==3.3.0`, `langgraph-sdk==0.4.17`, `meteorjson==3.13.0`, `orjson` удалён;
  - `frontend`: `vite` 6.4.5 → 6.4.6 (critical), `semver` 6.3.1 → 6.3.2 (moderate), `jsdom` 26.1.0 → 31.3.0 / `parse5` 7.3.0 → 8.1.1 (high); в `tests/web/setup.ts` зафиксировано прежнее поведение `matchMedia`.
- **Явные ограничения:**
  - `pillow==13.0.0` — `CVE-2026-137940` (ImageMath divide/modulo на специально сформированном mode-I TIFF); `ImageMath` в проекте не импортируется и не используется, загрузки допускают только JPEG/PNG/WEBP, TIFF отклоняется. Upstream-исправления на дату проверки нет; исключение зафиксировано в `security.yml`.
- **Настройки репозитория:** через GitHub API включены `secret_scanning`, `secret_scanning_push_protection`, `dependabot_security_updates`. `secret_scanning_non_provider_patterns` и `secret_scanning_validity_checks` остались в статусе `disabled`.
- **Регрессионные тесты:** добавлены проверки отклонения DTD/сущностей для DOCX (`test_instruction_files.py`) и XLSX (`test_source_import.py`).
- **Security-чек-лист RSec-008:**
  - аутентификация и серверные права — не меняются (CI-only изменения и парсеры без новых операций);
  - объектная изоляция/IDOR — не применимо;
  - CSRF/CORS/cookies/заголовки — не применимо;
  - валидация входа и лимиты — лимиты XLSX/DOCX сохранены; XML-парсеры переведены на `defusedxml` с запретом DTD/сущностей;
  - SQL — не меняется;
  - загрузка файлов (zip/XML/path traversal) — усилен разбор OOXML, покрыт тестами XLSX/DOCX с DTD/сущностями;
  - SSRF/редиректы — внешние URL в скриптах проверяются по схеме; CI не обращается к production;
  - внешний ИИ/облако — не затрагивается;
  - секреты/логи/ПДн — секреты не добавляются; включены secret scanning и push protection;
  - идемпотентность/гонки/отзыв доступа — не применимо;
  - supply chain — версии зависимостей закреплены, действия — на SHA, добавлен аудит Python/Node и Bandit;
  - ревью владельца: задача поставлена и одобрена владельцем (issue #58); требуется независимое ревью PR, автор не мержит PR самостоятельно.

### Impact

- Публичные API, контракты и схема БД не меняются; миграций нет. `release.yml` не изменён, новые проверки живут в отдельных workflow.
- Усилен разбор XLSX/DOCX/XML (`defusedxml`, `forbid_dtd=True`) без изменения существующих лимитов размера/структуры и без исполнения формул.
- Обновлены перечисленные Python/Node-зависимости, включая транзитивную цепочку `langsmith`/`meteorjson` и тестовый DOM `jsdom`; production-зависимости frontend не менялись.
- Остаточные риски: единственное upstream-неисправленное advisory `pillow` `CVE-2026-137940` (исключение с обоснованием в workflow), а также зависимость полного pip-audit от сети/PyPI в CI.

### Проверка

- Bandit `-ll -ii` по `backend ml_service scripts` — **0 findings** (baseline 25).
- `pip-audit --no-deps --disable-pip --strict` с задокументированным ignore по `requirements.txt` и `deploy/requirements-core.lock` — **PASS** (`No known vulnerabilities found, 1 ignored`).
- `npm audit --audit-level=low` (полный, включая dev) — **0 vulnerabilities**; `npm ci --ignore-scripts` — PASS.
- Backend: `test_instruction_files.py`, `test_document_extraction.py`, `test_excel_module_invariants.py` — 36 passed (8 deselected DB-зависимых), `test_source_import.py` unit-набор — 5 passed; `ruff check --select E9,F63,F7,F82` — PASS; `compileall` — PASS; `validate_artifacts.py` — PASS.
- Frontend: `npm ci --ignore-scripts` — PASS; `npm run typecheck` — PASS; `npm run build` — PASS; `WorkbookWorkspace.test.tsx` — 14 passed; полный Vitest (`--maxWorkers=1 --pool=threads`) — **975 passed, 14 failed** в 3 предсуществующих файлах (подробности — в `docs/service/verification.md`).
- YAML новых workflow проверен парсером; commit SHA действий существуют.

### Ограничения проверки

- Локальный запуск `pip-audit` с полным разрешением зависимостей недоступен из-за Python 3.11 в локальном окружении (`networkx==3.7` требует Python 3.12); в CI используется Python 3.12 и полное разрешение. Локально проверен exact-pin аудит (`--no-deps --disable-pip`).
- `secret_scanning_non_provider_patterns` и `secret_scanning_validity_checks` остаются выключенными (недоступны настройкой репозитория на текущем плане).
- `pillow` `CVE-2026-137940` без upstream-исправления остаётся принятым риском до выхода новой версии.
