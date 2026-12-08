import type { ScheduleCheck } from '@/shared/api/workbooks';

const rubles = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB' });

function kopecks(value: string) {
  const [whole, fraction = ''] = value.split('.');
  return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'));
}

function formatRubles(value: bigint) {
  return rubles.formatToParts(value / 100n).map(part => part.type === 'fraction'
    ? String(value % 100n).padStart(2, '0') : part.value).join('');
}

export function ProcurementMonths({rows, incomplete}: {rows: NonNullable<ScheduleCheck['procurement']>; incomplete: boolean}) {
  const years = new Map<string, typeof rows>();
  for (const entry of rows) {
    const year = entry.month.slice(0, 4);
    const months = years.get(year);
    if (months) months.push(entry);
    else years.set(year, [entry]);
  }

  return <div className="grid gap-2">
    {incomplete && <p className="text-warning">В сумму входят только проверенные позиции.</p>}
    {[...years].map(([year, months]) => <details key={year} open={years.size === 1}>
      <summary>{year} · {formatRubles(months.reduce((sum, item) => sum + kopecks(item.rubles), 0n))}</summary>
      <ul>{months.map(item => <li key={item.month}>{item.month.slice(5)}.{year} · позиций {item.items} · {formatRubles(kopecks(item.rubles))}</li>)}</ul>
    </details>)}
  </div>;
}
