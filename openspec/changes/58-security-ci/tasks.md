# Tasks — 58 (Проверки безопасности кода и зависимостей в CI)

- [x] Снять baseline Bandit, pip-audit и npm audit на `dev`.
- [x] Добавить CodeQL workflow с закреплёнными SHA действий для Python и JS/TS.
- [x] Добавить security workflow: Bandit, pip-audit (runtime и core lock), npm audit.
- [x] Исправить findings Bandit: defusedxml для XML, `usedforsecurity=False` для MD5, проверка схем URL, tempfile для heartbeat, обоснованные `# nosec` для контейнерных привязок и loopback.
- [x] Обновить уязвимые зависимости Python и frontend; зафиксировать остаточные исключения orjson/pillow в workflow и change.md.
- [x] Включить secret scanning, push protection и Dependabot security updates в настройках репозитория.
- [x] Добавить регрессионные тесты DTD/сущностей для XLSX/DOCX.
- [x] Завершить полный Vitest и зафиксировать итог в `docs/service/verification.md`.
- [x] Прогнать pre-commit и закоммитить изменения.
- [x] Открыть PR в `dev` и перевести #58 в `In review`.
