export type BlockingOrderInfo = {
  code?: string | null;
  status: string;
  reason?: string | null;
};

export type PreviousOrdersSummary = {
  count: number;
  replaceable: number;
  blocking: number;
  version?: number | null;
  analysis_id?: string | null;
  blocking_orders?: BlockingOrderInfo[];
};

export function PreviousOrdersNotice({
  previousOrders,
  assigned,
}: {
  previousOrders?: PreviousOrdersSummary | null;
  assigned: boolean;
}) {
  if (!previousOrders || previousOrders.count <= 0 || assigned) return null;

  const verLabel = previousOrders.version ? ` (v${previousOrders.version})` : '';

  if (previousOrders.blocking > 0) {
    const items = previousOrders.blocking_orders ?? [];
    return (
      <div
        role="alert"
        className="space-y-1.5 rounded-lg border border-rose-400/40 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-100"
      >
        <p>
          <strong>Выдача новых нарядов заблокирована:</strong> по предыдущей версии книги{verLabel} уже начаты или
          имеют отчёты <strong>{previousOrders.blocking}</strong> из {previousOrders.count} нарядов. Старые наряды не
          будут отменены автоматически.
        </p>
        {items.length > 0 && (
          <ul className="list-disc pl-5 text-xs text-rose-200/90 space-y-0.5">
            {items.slice(0, 5).map((item, idx) => (
              <li key={`${item.code ?? 'order'}-${idx}`}>
                <strong className="text-rose-100">{item.code || 'Наряд'}</strong> — {item.reason || item.status}
              </li>
            ))}
            {previousOrders.blocking > 5 && <li>и ещё {previousOrders.blocking - 5}…</li>}
          </ul>
        )}
      </div>
    );
  }

  return (
    <div
      role="status"
      className="rounded-lg border border-amber-400/40 bg-amber-400/10 px-3.5 py-2.5 text-sm text-amber-100"
    >
      По предыдущей версии книги{verLabel} уже выдано <strong>{previousOrders.replaceable}</strong> не начатых
      нарядов. При выдаче нового плана они будут отозваны и заменены (история отменённых нарядов сохранится).
    </div>
  );
}
