import type { ApiQueryCache } from '@/shared/lib/apiQueryCache';
import type { ChatAttachment } from '@/shared/api/assistant';

// A file selected on the workday opens the same private chat with its draft.
// Scope the handoff to the authenticated workspace and keep it in memory.
const transfers = new WeakMap<ApiQueryCache, { id: string; draft: string; rect?: DOMRectReadOnly; attachments?: ChatAttachment[] }>();

export function transferAssistantDraft(cache: ApiQueryCache | null, id: string, draft: string, rect?: DOMRectReadOnly, attachments?: ChatAttachment[]) {
  if (cache) transfers.set(cache, {id, draft, rect, attachments});
}

export function assistantTransfer(cache: ApiQueryCache | null, id: string) {
  const transfer = cache && transfers.get(cache);
  return transfer?.id === id ? transfer : undefined;
}

export function clearAssistantTransfer(cache: ApiQueryCache | null) {
  if (cache) transfers.delete(cache);
}

export const DEFAULT_STARTERS = [
  {label: 'Разобрать просрочки', prompt: 'Какие работы просрочены и с чего лучше начать?'},
  {label: 'Проверить загрузку', prompt: 'Проверь загрузку работников и ближайшие назначения.'},
  {label: 'Найти оборудование', prompt: 'Помоги найти оборудование и посмотреть его регламент.'},
];

export const EXECUTOR_STARTERS = [
  {label: 'Инструкция по ТО', prompt: 'Найди ближайшее назначенное мне ТО и покажи утверждённую инструкцию и чек-лист.'},
  {label: 'Прикрепить фото', prompt: 'Помоги прикрепить фото к заданию. Уточни задание, пункт чек-листа и этап фото, если я их не указал.'},
  {label: 'Оценить качество', prompt: 'По прикреплённому фото оцени видимые признаки выполнения работы и укажи, что по фото проверить нельзя.'},
];

export const taskStarters = (focus: string | null) => {
  const next = {label:"Что сделать дальше?",prompt:"Что мне осталось сделать по этому наряду? Используй только проверенные данные наряда."};
  switch (focus) {
    case "photos": return [
      {label:"Что сфотографировать?",prompt:"Какие фотографии нужны в этом наряде и какие обязательные снимки ещё не приложены?"},
      next,
    ];
    case "checklist": return [
      {label:"Какие пункты остались?",prompt:"Покажи незаполненные обязательные пункты чек-листа этого наряда и поясни, где сверить порядок работ."},
      next,
    ];
    case "report": return [
      {label:"Что не хватает в отчёте?",prompt:"Проверь комплектность черновика этого наряда и перечисли, чего ещё не хватает. Ничего не меняй и не отправляй."},
      next,
    ];
    case "rework": return [
      {label:"Почему вернули работу?",prompt:"Покажи причину возврата этого наряда и какие исправления прямо указал инженер."},
      next,
    ];
    default: return [
      {label:"Инструкция и безопасность",prompt:"Покажи утверждённую инструкцию и требования безопасности именно этого наряда, укажи доступный источник."},
      next,
    ];
  }
};
