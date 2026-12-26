import type {ShiftBudgetSummary} from '@/shared/api/draftPlans';
import {formatPersonHours} from '@/shared/lib/format';

export function formatShiftSeconds(value:string|null):string {
  if(value===null)return 'Неизвестно';
  const decimal=/^(\d+)(?:\.(\d+))?$/.exec(value);
  if(!decimal)return `${value} с`;
  const whole=BigInt(decimal[1]),fraction=decimal[2]?.replace(/0+$/,'')??'';
  const minutes=whole/60n,remainder=whole%60n;
  const seconds=`${remainder}${fraction?`.${fraction}`:''}`;
  if(!remainder&&!fraction)return `${formatPersonHours(minutes.toString())} мин`;
  return `${minutes?`${formatPersonHours(minutes.toString())} мин `:''}${formatPersonHours(seconds)} с`;
}

export function ShiftBudgetSummaryView({value}:{value:ShiftBudgetSummary}) {
  const facts=[
    ['Доступно до размещения',value.available_budget_seconds],
    ['Размещённые интервалы',value.assigned_seconds],
    ['Остаток фонда',value.remaining_budget_seconds],
    ['Превышение фонда',value.excess_seconds],
  ] as const;
  return <div role="group" aria-label="Сменный фонд всей версии" className="space-y-2 text-sm">
    <h4 className="font-semibold">Сменный фонд всей версии</h4>
    <p className="text-muted">Учитываются целиком смены, пересекающие горизонт расчёта. Фильтр месяца меняет только список дней.</p>
    <p>На смену: учётный — {formatPersonHours(String(value.accounted_minutes_per_shift))} мин; плановый — {formatPersonHours(String(value.planned_minutes_per_shift))} мин; резерв — {formatPersonHours(String(value.reserve_minutes_per_shift))} мин.</p>
    <dl className="grid gap-3 break-words sm:grid-cols-2">{facts.map(([label,seconds])=><div key={label}><dt className="text-muted">{label}</dt><dd className="font-semibold">{formatShiftSeconds(seconds)}</dd></div>)}</dl>
    <p className="text-muted">Смен: {value.shift_count}. Сотрудников с неполными данными: {value.unknown_workers}.</p>
    <p className="text-muted">{value.capacity_confirmed?'Фонд подтверждён.':'Фонд не подтверждён.'} Положительный остаток не заменяет проверку окон, бригад и готовности к выпуску.</p>
  </div>;
}
