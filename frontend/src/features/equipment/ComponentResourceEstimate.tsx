import { formatDate } from '@/shared/lib/format';
import type { NormativeReplacement } from '@/shared/types/registry';

const reasonText = {
  resource_limit_missing: 'Нет подтверждённого норматива ресурса',
  insufficient_readings: 'Нужно два показания наработки',
  non_positive_usage_rate: 'Два последних показания не подтверждают рост наработки',
  date_out_of_range: 'Расчёт выходит за допустимый диапазон дат',
  calendar_anchor_missing: 'Не указана опорная дата календарного ресурса',
  calendar_day_missing: 'В целевом месяце нет исходного числа; выбранное правило запрещает перенос',
} satisfies Record<NonNullable<NormativeReplacement['reason']>, string>;

export function ComponentResourceEstimate({estimate}: {estimate: NormativeReplacement}) {
  if(estimate.method==='calendar_lifecycle')return <>Календарная дата исчерпания: <time dateTime={estimate.due_on}>{formatDate(estimate.due_on)}</time>. Остаток: {estimate.remaining_days} календ. дн.{estimate.status==='exhausted'&&' Календарный ресурс исчерпан.'}</>;
  switch (estimate.status) {
    case 'estimated':
      return <>Расчётная дата исчерпания: <time dateTime={estimate.due_on}>{formatDate(estimate.due_on)}</time></>;
    case 'unknown':
      return <>Дата исчерпания неизвестна. {reasonText[estimate.reason]}.</>;
    case 'exhausted':
      return <>Нормативный ресурс исчерпан. Расчётная дата не определяется.</>;
    case 'removed':
      return <>Для снятой детали дата не рассчитывается.</>;
  }
}
