## Задачи

- [x] Создать `rules/` (README + github-board, git-workflow, review, documentation, reporting, security, testing, code-style) — единый стиль правил команды, адаптированный под FixRate AI.
- [x] Создать `openspec/` (AGENTS.md, project.md, changes/README.md, archive, 8 спек возможностей).
- [x] Создать `llm-wiki/` только с актуальным контекстом FixRate AI (README, concept, business-rules, glossary, scenarios, decisions, meetings, runbooks).
- [x] Добавить `scripts/gh-project.ps1`, обновить `.env.example`, добавить `.pre-commit-config.yaml`, установить `pre-commit` и хук.
- [x] Обновить `AGENTS.md` разделами о доске, правилах, llm-wiki и OpenSpec.
- [x] Настроить доску `Fir-White/projects/1`: добавлено поле `Ревьюер`; существующие виды (`Backlog`, `Priority board`, `Team items`, `Roadmap`, `My items`, `Порядок работ`) покрывают Kanban/таблицу/«мои задачи»; `Priority` — встроенное поле GitHub (настройка опций через API недоступна, приоритет ведётся метками `priority:*` по правилам команды).
- [x] Создать метки `priority: high|normal|low`; мигрированы метки всех открытых issues (#5–#31), старые P1–P4/`Блокирует пилот` удалены; #29/#30 оставлены, назначены `krangras` на задачи без исполнителя.
- [x] Проверить скрипт на доске: `-List`, `-Create`, `-Status "In progress"`, `-Reviewer`/`-Unassign` (команды `-RemoveCard` и `-Assign` не запускались на живой доске).
- [x] Провести целевые проверки: синтаксис PowerShell, `pre-commit validate-config` и `pre-commit install`, загрузка YAML, проверка ссылок и кодировки файлов, сверка issues/доски.
- [x] Зафиксировать фактические результаты в `change.md` и отчёте.
