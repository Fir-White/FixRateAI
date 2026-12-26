# 1.1 · остаточные дефекты и финальная приёмка

09.12.2026. Реестр не заменяет функциональный план. P1 — немедленный риск данных/прав/невозможность согласованного сценария; P2 — существенный дефект или пробел приёмки без доказанной порчи данных; P3 — ограничение/неполное доказательство. P2/P3 ниже не останавливают остальные этапы разработки. Выпуск требует отдельной оценки открытых пунктов.

| ID | Приоритет / состояние | Доказательство | Следующий шаг |
| --- | --- | --- | --- |
| QA-01 | P2 OPEN · router-регрессия | `spec11-policy-editor-ux-independent`:857PASS/5FAIL/262,15с; отдельно неизменённый router:5FAIL/20PASS/57,74с. Пять timeout5000:dispatcher navigation, director home, history, active section/logo, background/logout. Не названы flaky. | На комплексном рубеже локализовать/устранить стоимость CSS/accessibility traversal без увеличения timeout, skip или потери assertions. Не блокирует resource/procurement dev. |
| UX-01 | P2 PARTIAL · визуальный повтор | Независимый UX просмотрел29PNG и нашёл обрезание access-option320/390 и слабые ошибки. Код исправлен после RED2FAIL;39targetPASS, type0,4productioneditorPASS после исправления. Lead просмотрел320invalid/error-summary,390create-ready,1440uncertain/retry: короткий option читается, ошибка/сводка/кнопка повтора видимы. | Финальный независимый повтор, когда доступен профиль. Последний вызов: `Country, region, or territory not supported`; модель не заменялась. Собственный просмотр не независимая приёмка. |
| QA-02 | P3 OPEN · границы SQL-oracle | Mutation:11версий/8новых/8audit additions, исходные строки14таблиц сохранены,12таблиц равны. Проверены норматив/roots/segments/crew/locks/funds/commandSHA. Полный `validation_snapshot` и `month_summary` не являются самостоятельным эталоном в этом fixture. | Сверить на сквозном месячном сценарии и итоговой матрице; не объявлять всё планирование доказанным четырьмя editor-кейсами. |
| RES-01 | CLOSED · ограниченный lifecycle | UnitRED потериpending2FAIL/7PASS; поздний silent-CAS-rebase RED2FAIL/9PASS. Scoped stable cards/retained disabled list и закреплённые базы Resource/Reading/replacement; reviewer закрылP2. Независимый full901/type0 и production6PASS, включая A actual408→BUIreading→refetchA r2→exactA expected1/body/key. | Общая месячная/визуальная приёмка остаётся отдельной; API receipts не менялись. |
| RES-02 | CLOSED · ограниченный функциональный срез | Backend checkpoint a1065fa:117PG и отдельные13clockPASS; UI full922/type0/10production, в том числе install/replacement1440/768/390/320 actualcommit408→reload→exactretry, старая policy/readings/photoSHA и links сохранены; направленные reminders ранее приняты отдельно. После малого interlock — независимые35target/type0/2lifecyclePASS и отдельный1resourcePASS. | Общая месячная/визуальная приёмка отдельно. «Один запрос» — техническая атомарность, не норма клиента; measured rate сохранён, ручной fixed rate не установлен требованиями. |
| RES-03 | CLOSED · ограниченная reload-сохранность | Scoped raw+полный command/key/base/date до dispatch; replacement возвращается на снятой карточке, resource — поверх уже committed revision. RED writer/reader и межформенного interlock воспроизведены/исправлены; reviewer закрылP2. Независимый resource1440: dirtyreplacement→A408→reload→hidden submit0POST→Breading→A exact body/key/base1,1PASS5,3с/runner0;35target/type0 и2lifecyclePASS отдельно. | Не подменять этим общий UX/real UAT; собственный точный повтор доступен, новая операция той же детали заблокирована до разрешения pending. |
| UX-02 | P3 OPEN · среда | Browser plugin отсутствует, штатный production Playwright. Live Penpot/физический Android touch/SLO не проверены. Keyboard/tap в эмуляции и нативная прокрутка — только заявленные тесты. | Комплексный UX/доступность/производительность на финальном функциональном рубеже, без подмены эмуляции реальным UAT. |
| UAT-01 | P1 для реального допуска, не dev · OPEN | Новая клиентская книга и подтверждённые реальные нормы/фонды/состав круга/пилотные права отсутствуют; Q-03/05/06/07/08/09/13/16 сохраняются. | Проверка реальной книги и решений перед реальным ППР/UAT. Разработка и учебная проверка продолжаются на явных синтетических входах. |
| DOC-01 | P2 финальная воспроизводимость · OPEN | Чистые index-export backend049/050 проходят runtime targets, но штатный validator останавливается на UX_AUDIT→игнорируемый локальный Penpot HTML. Working runner PASS при локальном артефакте не доказывает чистый Git-export. | На финальном согласованном срезе исправить долговременную ссылку/публичный summary без помещения приватных кадров в Git и без ослабления validator. |

## Подтверждённые критерии сменного editor

| Критерий | Состояние / доказательство |
| --- | --- |
| Явные unknown/daily/shift, минуты и charge без скрытого фонда; invalid блокирует текущий payload | PASS · pure/unit и production на1440/768/390/320. |
| Изменение условий создаёт r+1, сохраняет корни/сегменты/бригаду/locked | PASS · четыре UI-изменения870/860/850/840, независимый PostgreSQL-oracle. |
| Commit→408→повтор исходной команды не создаёт лишнюю версию | PASS · реальный commit, идентичные body/key, SQL ровно11версий после8 ожидаемых добавлений. |
| Новые UI-планы600/450, тот же норматив14ч, без автоматического размещения | PASS · четыре создания и независимый SQL. |
| Руководитель читает, запись403 сCSRF; история и исходные строки неизменны | PASS · PG46, editor4/read8production; read-only SQL14 unchanged/3версии. |
| Общая финальная регрессия и независимый UX | OPEN · QA-01/UX-01; последние full857PASS/5FAIL, прежний860PASS не переименован в результат после исправлений. |

Основные локальные артефакты: `reports/excel-end-to-end/spec11-policy-editor-ux-independent`, `…-web`, `…-read`; первичные browser/SQL logs — в соответствующих каталогах `logs/excel-end-to-end/`. Диагностика router — `spec11-router-target-diagnostic.log`, `reports/excel-end-to-end/spec11-router-cpu/`. Отменённый scoped-query эксперимент не входит в сохраняемый код; router-тесты восстановлены без изменения assertions.

10.12, UI ведомости: независимый full891PASS/94файла/170,56с, type0,4productionPASS320–1440; QA-01 не возник, но причинное устранение не доказано. Оба P2 identity-edit/pending replacement и P3 wire-restore воспроизведены RED и исправлены до этого набора. Lead просмотрел фактические кадры; live Penpot/независимый визуальный повтор и общие SLO остаются UX-01/02. Плотность карточек/отступы ведомости — к финальной шлифовке, без изменения данных и сценария.

10.12, product/scout сверили M09-18, FR-1401/1402 и DEMO-10: «показания вручную» не означает отдельную ручную политику темпа. Единицы, срок действия и приоритет fixed rate относительно measured_usage_rate не подтверждены; не добавлять defaults/новую команду ради прежней формулировки RES-02. Q-08 остаётся открытым.

## Подтверждённые критерии календарного ресурса

| Критерий | Состояние / доказательство |
| --- | --- |
|2160−1600=560 безвыдуманнойдаты;month/year/опора/clip/same_day/неизвестность/дниисчерпания |PASS ·35pure (30calendar+5outcomes),API/production1440/390.|
|Сохранение/CAS/receipt/права/аудит/показания;конкурентныйповтор/rollback/SQLstrictfloat |PASS ·199passed независимогонабора; единственныйmanifestFAILисправленбезизменениябизнескода.|
|Manifest иреальныйXLSXexport-preview-import сохраняютpolicy/source/meterfacts |PASS ·отдельныйнезависимый2PASS/8,65с, runner0. Это не«полный201PASS».|
|UIcalendar6months→15.07.2026;commit→408→samebody/key/r2;reload |PASS ·2production/6,2с,1440/390,4checks0;собственныйпросмотр3PNG,неindependentUX.|
|Не подтверждать очищениеpolicyпоотсутствующемуполюreadback |PASS ·reviewP2 воспроизведёнpureRED1FAIL/4PASS; присутствиеявныхполейтеперьобязательно,GREEN35.|
|Междетальнаяpending-сохранность,направленныенапоминания,установка/заменасcalendarpolicy и финальныйUX |OPEN ·RES-01/02,неблокируетследующийdev-срез.|
