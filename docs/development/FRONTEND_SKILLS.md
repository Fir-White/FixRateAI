# Навыки frontend для FixRate AI

Настройка проверена 7 декабря 2026 года в текущем рабочем дереве. Codex CLI 0.174.0-alpha.17 обнаружил все шесть навыков по `skills/list` с `forceReload: true`. Все записи имеют `scope: repo` и `enabled: true`, ошибок разбора нет. Новый подагент также увидел шесть записей в доступном каталоге. Отдельный временный сеанс Codex получил `impeccable` явным вызовом и выбрал метод `harden` для проверки потери ответа при сохранении. [Обнаружение](../../reports/frontend-skill-audit/codex-discovery.json) · [Явный вызов](../../reports/frontend-skill-audit/codex-explicit-skill.json) · [Как Codex загружает навыки](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills).

## Установленные навыки

| Вызов | Источник | Когда применять |
| --- | --- | --- |
| `$frontend-app-builder` | [OpenAI Build Web Apps 0.1.2](https://github.com/openai/plugins/tree/981b02c0c44058b595f3b4180002c3ae3c806d40/plugins/build-web-apps/skills/frontend-app-builder) | Выбор и реализация новой визуальной концепции. Для существующего Excel действуют сценарии и утверждённый Penpot. |
| `$frontend-testing-debugging` | [OpenAI Build Web Apps 0.1.2](https://github.com/openai/plugins/tree/981b02c0c44058b595f3b4180002c3ae3c806d40/plugins/build-web-apps/skills/frontend-testing-debugging) | Воспроизведение UI-ошибок, проверка наблюдаемого результата и сохранение снимков. Когда Browser недоступен, используйте локальный Playwright. |
| `$frontend-design` | [Anthropic frontend-design](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/frontend-design) | Проектирование и критика композиции, типографики и экранных состояний. |
| `$vercel-react-best-practices` | [Vercel React Best Practices](https://github.com/vercel-labs/agent-skills/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb/skills/react-best-practices) | Архитектура React, загрузка модулей, запросы и производительность. Выбирайте правила для React/Vite SPA. |
| `$web-design-guidelines` | [Vercel Web Interface Guidelines 1.1.0](https://github.com/vercel-labs/agent-skills/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb/skills/web-design-guidelines) | Проверка доступности, семантики, фокуса, тем, мобильной геометрии и взаимодействия. Правила читаются из локального снимка. |
| `$impeccable` | [Impeccable 4.13.2](https://github.com/pbakaus/impeccable/releases/tag/skill-v4.13.2), проектная текстовая адаптация | По запросу выбирайте `critique`, `audit`, `polish`, `harden`, `layout`, `typeset`, `distill`, `adapt` или `optimize`. Для диагностики используйте Penpot, Playwright, CDP и штатные регрессии. |

Пять официальных папок побайтово совпали с проверенными архивами. Внутри этих папок только инструкции, справочники и метаданные. Снимок правил Vercel имеет SHA-256 `d246b026f4f29b5823a9cc857f9edf3d2507002e055e32040cadeaf3b38e0234`. Сопоставление двух выпусков React выявило 64 правила в OpenAI и 70 в Vercel. В Vercel присутствуют все 64 правила с обновлениями в трёх текстах. В каталоге оставлен один навык React. Stripe, Supabase и shadcn/ui не входят в стек FixRate. [Сверка установленного содержимого](../../reports/frontend-skill-audit/installed-integrity.json).

Для Impeccable проверены инструкции, npm-манифест, загрузчик, платформенные зависимости и механизм установки хуков. Штатный вариант может скачать и запустить Rust engine, добавить обработчики Codex и использовать сеть для проверок обновлений и статистики. Облачные функции требуют отдельного входа и согласия на обмен данными. Локальный `impeccable` содержит методики аудита. Движок, детектор, облачные функции и обработчики Impeccable отсутствуют. [Официальный установщик и ручная установка](https://github.com/pbakaus/impeccable#installation) · [Политика приватности](https://impeccable.style/privacy/).

## Проверенные инструменты

- Penpot MCP прочитал заданный файл и экспортировал кадры редактора 1440×900 и 390×844. Доски из указанного раздела содержат исходные растровые кадры. Изменения дизайна должны использовать существующие CSS-токены и сохранять связь с исходным кадром. [Реестр макетов](../design/UX_AUDIT.md).
- Playwright 1.64.1 уже установлен в frontend. Профиль CDP на синтетических данных в Chrome 158 прошёл при 1440×900, CPU ×1 и 390×844, CPU ×4. Нативная прокрутка составила 420 px в обоих случаях. Сохранены метрики JS heap, DOM, layout и выполнения. Целевой замер Excel проводится штатными сценариями на production-сборке. [Проба CDP](../../reports/frontend-skill-audit/performance-cdp-smoke.json) · [Бюджеты проекта](../service/performance.md) · [Playwright CDP](https://playwright.dev/docs/api/class-cdpsession).
- Axe-core 4.14.1 доступен в `.agents/tools/axe-core-4.14.1/axe.min.js` рядом с лицензией. Архив из официального npm сверён с SHA-512 из реестра, у пакета нет runtime-зависимостей и install-скриптов. Локальный offline-тест нашёл безымянную кнопку и подтвердил, что нарушение исчезло после добавления имени. Сетевых запросов было 0. Подключайте файл через `page.addScriptTag({path})` в тестовом браузере. Поведение клавиатуры и экранного диктора проверяйте отдельно. [Результат пробы](../../reports/frontend-skill-audit/axe-smoke.json) · [Релиз Deque](https://github.com/dequelabs/axe-core/releases/tag/v4.14.1) · [WAI-ARIA Grid](https://www.w3.org/WAI/ARIA/apg/patterns/grid/).
- Chrome DevTools Performance и дерево доступности дополняют Playwright. Проверенные сценарии не требуют нового browser MCP, замены `react-data-grid`, переноса темы или новой системы токенов. Текущие проектные хуки и их настройки оставлены в существующем контуре. [Руководство Chrome Performance](https://developer.chrome.com/docs/devtools/performance) · [Проектные проверки](../service/verification.md).

## Девять ролей

Роли описаны в `.codex/agents/`. Четыре существующих профиля переиспользованы, пять добавлены. У каждой роли есть отдельная зона проверки. Для работы по ТЗ Excel действует предел GPT-6.2 Sol High. В текущем окружении одновременно работают главный агент и до трёх подагентов. Запускайте роли волнами, а проверку релиза поручайте агенту, который не реализовывал проверяемую правку.

Все девять TOML разобраны и сверены с таблицей. Для `fixrate-release-auditor` отдельно проведена проба в обычном локальном сеансе CLI. Сценарий с пропущенной клавиатурной проверкой получил статус `NOT TESTED`. [Отчёт пробы](../../reports/frontend-skill-audit/codex-custom-role.json).

| Роль | Профиль | Навыки и результат |
| --- | --- | --- |
| Principal Frontend Engineer | `fixrate-frontend-principal` | `vercel-react-best-practices`, `fixrate-regression`. Архитектурные риски и сохранность контрактов. |
| Senior Product Designer | `fixrate-penpot-designer` | `fixrate-design`, `frontend-design`. Доска Penpot, иерархия и состояния. |
| Senior UX Designer | `fixrate-ux-architect` | `fixrate-ux-review`, `impeccable critique`. Роль, маршрут, первое действие, результат и восстановление. |
| Senior React Engineer | `fixrate-frontend-developer` | `vercel-react-best-practices`, `frontend-testing-debugging`. Реализация и проверка штатного пути. |
| Design System Architect | `fixrate-design-system` | `fixrate-design`, `frontend-design`, `impeccable layout/typeset`. Токены, компактность и повторное использование. |
| Accessibility Engineer | `fixrate-accessibility` | `web-design-guidelines`, Playwright, axe и ручная проверка клавиатуры. |
| Frontend Performance Engineer | `fixrate-frontend-performance` | `vercel-react-best-practices`, `impeccable optimize`, Playwright/CDP. Сопоставимые замеры и причины регрессий. |
| Visual QA Engineer | `fixrate-visual-reviewer` | `fixrate-visual-qa`, `frontend-testing-debugging`. Реальные снимки и повторная проверка изменений. |
| Независимый Release Auditor | `fixrate-release-auditor` | `fixrate-acceptance`. Матрица требований, повтор существенных замечаний и оценка ограничений. |

## Подтверждение применения

- `frontend-design` применён к production-кадру главного инженера 1440×900. Сопоставление с Penpot выявило резкий переход между белыми заливками и тёмной сеткой, частично скрытое значение I6 и вкладки вне первого экрана. I6 в исходном XLSX имеет тип «текст». `frontend-app-builder` применён к отдельному учебному брифу месячного графика. Выбран подход с матрицей на компьютере и повесткой дня на телефоне. [Кадр Excel](../../reports/excel-commercial/baseline-production/playwright/customer-schedule-workbooks-Книги-приёмки-·-2/desktop-sheet-summary.png).
- `frontend-testing-debugging` применён к падению загрузки контрольной книги. Сверка DOM и SHA-256 показала, что книга уже существовала в том же тестовом объекте. Интерфейс предложил версию 3, а тест ожидал версию 1. `vercel-react-best-practices` применён к прогреву маршрутов. Код ограничивает фоновые импорты и учитывает idle, скрытую вкладку и режим экономии трафика. [Журнал Playwright](../../logs/excel-commercial/baseline-production/browser_e2e.log) · [Прогрев маршрутов](../../frontend/src/features/navigation/WorkspaceModuleWarmup.tsx).
- Независимый рецензент применил `web-design-guidelines` к доступному имени кнопки полноэкранного режима и `impeccable layout` к кадру 360×800. Нативная кнопка имеет имя по состоянию и стиль фокуса. На снимке нижняя навигация частично перекрывает вкладки листов. Исходный браузерный прогон дал 19 успешных и 4 упавших сценария. Он зафиксировал состояние для продолжения ТЗ. [Кнопка редактора](../../frontend/src/features/planning/WorkbookEditorControls.tsx) · [Снимки прогона](../../reports/excel-commercial/baseline-production/playwright/).

## Повторная установка в другом рабочем дереве

`.agents/` и `.codex/` исключены из Git. Локальные установки, пользовательские роли и пробные артефакты относятся к текущему checkout. Для переноса проектных ролей и текстовой адаптации Impeccable скопируйте перечисленные TOML и `.agents/skills/impeccable/SKILL.md` из настроенного дерева. Для пяти официальных навыков используйте штатный установщик с теми же коммитами. Из корня нового checkout на Windows:

```powershell
$installer = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py'
$skills = Join-Path (Get-Location) '.agents/skills'
python $installer --repo openai/plugins --ref 981b02c0c44058b595f3b4180002c3ae3c806d40 --method download --dest $skills --path plugins/build-web-apps/skills/frontend-app-builder plugins/build-web-apps/skills/frontend-testing-debugging
python $installer --repo anthropics/skills --ref c82f95bc9d46711013adb11f692bcd915f559ce0 --method download --dest $skills --path skills/frontend-design
python $installer --repo vercel-labs/agent-skills --ref 5a37a6329fbad3666c3207392a6a7c0110e92efb --method download --dest $skills --path skills/react-best-practices skills/web-design-guidelines
```

Сверьте каталог навыков в новом сеансе из корня репозитория. Если открытая сессия держит старый каталог, выполните повторное обнаружение или перезапустите Codex. Для подтверждения сохраните результат `skills/list`, наблюдение из тестового задания и доказательство браузерного прогона. Проектный чекпоинт Excel ведётся в [журнале разработки](EXCEL_UX_PROGRESS.md). [Официальная настройка подагентов](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents).
