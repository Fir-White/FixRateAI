# changes/

Каталог активных изменений OpenSpec. Структура:

```
changes/
└── <номер issue>-<slug>/
    ├── change.md     (Why / What Changes / Impact / Проверка)
    ├── tasks.md      (чек-лист задач)
    └── specs/        (spec-дельта: capability/spec.md)
```

Каждое изменение привязано к issue на GitHub Projects: **номер change = номер issue** (`31-...` для issue #31). Нельзя создавать change без issue и issue без change (правило RB-005 в `rules/github-board.md`).

После merge PR, закрывающего issue, папка change переносится в `archive/`. Ссылки из `project.md` и задач обновляются по RG-008.

Новые правила дописываются в `rules/` по формату `rules/README.md`, знания — в `llm-wiki/`. Не копируй сюда длинную историю разработки: только актуальное изменение.
