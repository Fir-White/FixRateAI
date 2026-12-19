import { useState } from 'react';
import { request } from '@/shared/api/request';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { Input, Select } from '@/shared/ui/Form';
import { Modal } from '@/shared/ui/Modal';
import { ErrorState, LoadingState } from '@/shared/ui/States';

const API = '/api/v1/maintenance/annual-procurement';

type SourceKind = 'director_plan' | 'ppr' | 'resource_replacement';
type ItemStatus = 'planned' | 'ordered' | 'partially_received' | 'received';

type Supplier = {
  id: string;
  name: string;
  inn: string | null;
  contact: string | null;
  note: string | null;
};

type AnnualItem = {
  id: string;
  planYear: number;
  sourceKind: SourceKind;
  title: string;
  equipmentId: string | null;
  equipmentName: string;
  neededMonth: number;
  neededBy: string;
  leadTimeDays: number;
  orderBy: string;
  quantity: number;
  unit: string;
  unitPrice: number;
  plannedBudget: number;
  supplierId: string | null;
  supplierName: string | null;
  status: ItemStatus;
  orderedQty: number;
  orderedAmount: number;
  orderedAt: string | null;
  receivedQty: number;
  receivedAt: string | null;
  deficitQty: number;
  relatedWorkCode: string | null;
  note: string | null;
};

type AnnualResponse = {
  year: number;
  siteId: string;
  siteName: string;
  role: string;
  suppliers: Supplier[];
  items: AnnualItem[];
  summary: {
    totalItems: number;
    totalBudget: number;
    orderedAmount: number;
    deficitItems: number;
    partialItems: number;
    byMonth: { month: number; items: number; plannedBudget: number; orderedAmount: number; deficitItems: number }[];
  };
};

const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
const SOURCE_LABELS: Record<SourceKind, string> = {
  director_plan: 'План Руководителя',
  ppr: 'Подтверждённый ППР',
  resource_replacement: 'Замена по ресурсу',
};
const STATUS_LABELS: Record<ItemStatus, string> = {
  planned: 'Запланировано',
  ordered: 'Заказано',
  partially_received: 'Частично получено',
  received: 'Получено',
};

const rub = (n: number) => `${Math.round(n).toLocaleString('ru-RU')} ₽`;
const fmtDate = (iso: string) => iso.split('-').reverse().join('.');

export function AnnualProcurementBoard() {
  const [year, setYear] = useState(2027);
  const [sourceFilter, setSourceFilter] = useState<string>('all');
  const [refresh, setRefresh] = useState(0);
  const [addingItem, setAddingItem] = useState(false);
  const [addingSupplier, setAddingSupplier] = useState(false);
  const [orderingItem, setOrderingItem] = useState<AnnualItem | null>(null);
  const [receivingItem, setReceivingItem] = useState<AnnualItem | null>(null);

  const query = useApiQuery(
    () => request<AnnualResponse>(`${API}?year=${year}`),
    [year, refresh],
    undefined,
    `annual-procurement:${year}:${refresh}`,
  );

  if (query.status === 'loading') return <LoadingState label="Загружаем годовой план закупок…" />;
  if (query.status === 'error') return <ErrorState description={query.error} />;

  const data = query.data;
  const visibleItems = data.items.filter((i) => sourceFilter === 'all' || i.sourceKind === sourceFilter);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-muted">
            Год плана
            <Select
              aria-label="Год плана закупок"
              value={String(year)}
              onChange={(e) => setYear(Number(e.target.value))}
              className="w-28"
            >
              <option value="2026">2026</option>
              <option value="2027">2027</option>
              <option value="2028">2028</option>
            </Select>
          </label>
          <label className="flex items-center gap-2 text-xs text-muted">
            Источник
            <Select
              aria-label="Фильтр по источнику потребности"
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
              className="w-48"
            >
              <option value="all">Все источники ({data.items.length})</option>
              <option value="director_plan">План Руководителя</option>
              <option value="ppr">Подтверждённый ППР</option>
              <option value="resource_replacement">Замена по ресурсу</option>
            </Select>
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={() => setAddingSupplier(true)}>
            + Поставщик ({data.suppliers.length})
          </Button>
          <Button type="button" variant="primary" size="sm" onClick={() => setAddingItem(true)}>
            + Добавить позицию на {year} г.
          </Button>
        </div>
      </div>

      {/* KPI summary */}
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-2xl border border-line/70 bg-surface p-4">
          <dt className="text-xs text-muted">Бюджет закупок ({year} г.)</dt>
          <dd className="mt-1.5 text-2xl font-semibold text-ink tabular-nums">{rub(data.summary.totalBudget)}</dd>
          <p className="mt-1 text-xs text-muted">{data.summary.totalItems} позиций в плане</p>
        </div>
        <div className="rounded-2xl border border-line/70 bg-surface p-4">
          <dt className="text-xs text-muted">Фактически заказано</dt>
          <dd className="mt-1.5 text-2xl font-semibold text-accent tabular-nums">{rub(data.summary.orderedAmount)}</dd>
          <p className="mt-1 text-xs text-muted">
            {data.summary.totalBudget > 0
              ? `${Math.round((data.summary.orderedAmount / data.summary.totalBudget) * 100)}% годового бюджета`
              : 'Заказы ещё не размещены'}
          </p>
        </div>
        <div className="rounded-2xl border border-line/70 bg-surface p-4">
          <dt className="text-xs text-muted">Не обеспечено (дефицит)</dt>
          <dd className={`mt-1.5 text-2xl font-semibold tabular-nums ${data.summary.deficitItems > 0 ? 'text-amber-300' : 'text-accent'}`}>
            {data.summary.deficitItems}
          </dd>
          <p className="mt-1 text-xs text-muted">
            {data.summary.partialItems > 0
              ? `В т. ч. частичных поставок: ${data.summary.partialItems}`
              : 'Все заказанные позиции закрыты'}
          </p>
        </div>
        <div className="rounded-2xl border border-line/70 bg-surface p-4">
          <dt className="text-xs text-muted">Поставщиков в справочнике</dt>
          <dd className="mt-1.5 text-2xl font-semibold text-ink tabular-nums">{data.suppliers.length}</dd>
          <p className="mt-1 text-xs text-muted">Привязаны к позициям и срокам</p>
        </div>
      </dl>

      {/* Monthly budget breakdown */}
      {data.summary.byMonth.length > 0 && (
        <section className="rounded-2xl border border-line/70 bg-surface p-5 space-y-3">
          <h3 className="text-sm font-semibold text-ink">Прогноз закупок и бюджета по месяцам ({year} г.)</h3>
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
            {data.summary.byMonth.map((m) => (
              <div key={m.month} className="rounded-xl border border-line/60 bg-canvas-soft p-3 text-xs">
                <div className="flex items-center justify-between gap-1">
                  <span className="font-semibold text-ink">{MONTHS[m.month - 1]}</span>
                  <span className="text-muted">{m.items} поз.</span>
                </div>
                <p className="mt-1.5 text-sm font-semibold text-accent tabular-nums">{rub(m.plannedBudget)}</p>
                {m.deficitItems > 0 && (
                  <p className="mt-0.5 text-[11px] text-amber-300">Дефицит: {m.deficitItems} поз.</p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Annual procurement table */}
      <section className="overflow-hidden rounded-2xl border border-line/70 bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line/60 px-5 py-3.5">
          <h3 className="text-sm font-semibold text-ink">
            Позиции закупок · связка «Деньги — Люди — Время»
          </h3>
          <span className="text-xs text-muted">Дата заказа = Дата потребности − Срок поставки</span>
        </div>
        {visibleItems.length === 0 ? (
          <p className="p-6 text-sm text-muted">
            На {year} год позиций пока нет. Нажмите «+ Добавить позицию», чтобы запланировать оборудование или комплектующие.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[920px] text-left text-xs">
              <thead className="border-b border-line/60 bg-canvas-soft/60 text-[11px] uppercase tracking-wider text-muted">
                <tr>
                  <th className="px-4 py-3">Позиция и источник</th>
                  <th className="px-4 py-3">Сроки (заказ → поставка)</th>
                  <th className="px-4 py-3">Кол-во и обеспеченность</th>
                  <th className="px-4 py-3">Поставщик и бюджет</th>
                  <th className="px-4 py-3">Статус и действия</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line/50">
                {visibleItems.map((item) => {
                  const hasDeficit = item.deficitQty > 0;
                  return (
                    <tr key={item.id} className="hover:bg-white/[0.02]">
                      <td className="px-4 py-3.5 align-top">
                        <p className="text-sm font-semibold text-ink">{item.title}</p>
                        {item.equipmentName && <p className="mt-0.5 text-muted">Узел: {item.equipmentName}</p>}
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          <span className="rounded-full border border-line bg-canvas-soft px-2 py-0.5 text-[11px] text-ink-soft">
                            {SOURCE_LABELS[item.sourceKind]}
                          </span>
                          {item.relatedWorkCode && (
                            <span className="rounded-full border border-accent/30 bg-accent/10 px-2 py-0.5 font-mono text-[11px] text-accent">
                              Работа {item.relatedWorkCode}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 align-top tabular-nums">
                        <p className="font-semibold text-amber-300">Заказать до {fmtDate(item.orderBy)}</p>
                        <p className="mt-0.5 text-muted">
                          Нужно к {fmtDate(item.neededBy)} ({MONTHS[item.neededMonth - 1]})
                        </p>
                        <p className="mt-0.5 text-[11px] text-muted">Срок поставки: {item.leadTimeDays} дн.</p>
                      </td>
                      <td className="px-4 py-3.5 align-top tabular-nums">
                        <p className="text-sm font-semibold text-ink">
                          {item.quantity} {item.unit}
                        </p>
                        <p className="mt-0.5 text-muted">
                          Получено: <strong className="text-ink-soft">{item.receivedQty}</strong> из {item.quantity}
                        </p>
                        {hasDeficit ? (
                          <p className="mt-1 inline-block rounded-full border border-rose-400/35 bg-rose-400/10 px-2 py-0.5 text-[11px] font-medium text-rose-300">
                            Дефицит: {item.deficitQty} {item.unit}
                          </p>
                        ) : (
                          <p className="mt-1 inline-block rounded-full border border-accent/35 bg-accent/10 px-2 py-0.5 text-[11px] font-medium text-accent">
                            Обеспечено 100%
                          </p>
                        )}
                      </td>
                      <td className="px-4 py-3.5 align-top tabular-nums">
                        <p className="font-medium text-ink">{item.supplierName || 'Поставщик не выбран'}</p>
                        <p className="mt-0.5 text-sm font-semibold text-accent">{rub(item.plannedBudget)}</p>
                        <p className="mt-0.5 text-[11px] text-muted">{rub(item.unitPrice)} / {item.unit}</p>
                        {item.orderedAmount > 0 && (
                          <p className="mt-0.5 text-[11px] text-ink-soft">Заказ: {rub(item.orderedAmount)}</p>
                        )}
                      </td>
                      <td className="px-4 py-3.5 align-top">
                        <span
                          className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                            item.status === 'received'
                              ? 'border border-accent/40 bg-accent/15 text-accent'
                              : item.status === 'partially_received'
                                ? 'border border-amber-400/40 bg-amber-400/15 text-amber-300'
                                : item.status === 'ordered'
                                  ? 'border border-sky-400/40 bg-sky-400/15 text-sky-300'
                                  : 'border border-line bg-canvas-soft text-muted'
                          }`}
                        >
                          {STATUS_LABELS[item.status]}
                        </span>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {item.status === 'planned' && (
                            <Button type="button" size="sm" variant="secondary" onClick={() => setOrderingItem(item)}>
                              Оформить заказ
                            </Button>
                          )}
                          {item.status !== 'received' && (
                            <Button type="button" size="sm" variant="primary" onClick={() => setReceivingItem(item)}>
                              Приход
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <AddSupplierModal
        open={addingSupplier}
        onClose={() => setAddingSupplier(false)}
        onSaved={() => {
          setAddingSupplier(false);
          setRefresh((n) => n + 1);
        }}
      />
      <AddItemModal
        open={addingItem}
        year={year}
        suppliers={data.suppliers}
        onClose={() => setAddingItem(false)}
        onSaved={() => {
          setAddingItem(false);
          setRefresh((n) => n + 1);
        }}
      />
      <PlaceOrderModal
        item={orderingItem}
        suppliers={data.suppliers}
        onClose={() => setOrderingItem(null)}
        onSaved={() => {
          setOrderingItem(null);
          setRefresh((n) => n + 1);
        }}
      />
      <ReceiveModal
        item={receivingItem}
        onClose={() => setReceivingItem(null)}
        onSaved={() => {
          setReceivingItem(null);
          setRefresh((n) => n + 1);
        }}
      />
    </div>
  );
}

function AddSupplierModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState('');
  const [inn, setInn] = useState('');
  const [contact, setContact] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      await request(`${API}/suppliers`, {
        method: 'POST',
        body: JSON.stringify({ name: name.trim(), inn: inn.trim() || null, contact: contact.trim() || null }),
      });
      setName('');
      setInn('');
      setContact('');
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось сохранить поставщика.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title="Новый поставщик" onClose={onClose}>
      <form className="space-y-3 text-sm" onSubmit={submit}>
        <label className="block space-y-1">
          <span className="text-xs text-muted">Наименование поставщика *</span>
          <Input required value={name} onChange={(e) => setName(e.target.value)} placeholder="ООО «УралЭлектроСнаб»" />
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs text-muted">ИНН</span>
            <Input value={inn} onChange={(e) => setInn(e.target.value)} placeholder="6671012345" />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Контакт (телефон / email)</span>
            <Input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="+7 (343) 200-11-22" />
          </label>
        </div>
        {error && <Callout tone="danger">{error}</Callout>}
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={onClose}>Отмена</Button>
          <Button type="submit" disabled={busy}>{busy ? 'Сохранение…' : 'Сохранить'}</Button>
        </div>
      </form>
    </Modal>
  );
}

function AddItemModal({
  open,
  year,
  suppliers,
  onClose,
  onSaved,
}: {
  open: boolean;
  year: number;
  suppliers: Supplier[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [title, setTitle] = useState('');
  const [equipmentName, setEquipmentName] = useState('');
  const [sourceKind, setSourceKind] = useState<SourceKind>('director_plan');
  const [neededMonth, setNeededMonth] = useState('3');
  const [leadTimeDays, setLeadTimeDays] = useState('14');
  const [quantity, setQuantity] = useState('2');
  const [unit, setUnit] = useState('шт.');
  const [unitPrice, setUnitPrice] = useState('12500');
  const [supplierId, setSupplierId] = useState('');
  const [relatedWorkCode, setRelatedWorkCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      await request(`${API}/items`, {
        method: 'POST',
        body: JSON.stringify({
          plan_year: year,
          source_kind: sourceKind,
          title: title.trim(),
          equipment_name: equipmentName.trim() || null,
          needed_month: Number(neededMonth),
          lead_time_days: Number(leadTimeDays),
          quantity: Number(quantity),
          unit: unit.trim() || 'шт.',
          unit_price: Number(unitPrice),
          supplier_id: supplierId || null,
          related_work_code: relatedWorkCode.trim() || null,
        }),
      });
      setTitle('');
      setEquipmentName('');
      setRelatedWorkCode('');
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось добавить позицию.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} title={`Новая позиция плана закупок (${year} г.)`} onClose={onClose}>
      <form className="space-y-3 text-sm" onSubmit={submit}>
        <label className="block space-y-1">
          <span className="text-xs text-muted">Наименование оборудования / детали *</span>
          <Input required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Аккумуляторная батарея 12В 100Ач для ИБП" />
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs text-muted">Источник потребности</span>
            <Select value={sourceKind} onChange={(e) => setSourceKind(e.target.value as SourceKind)}>
              <option value="director_plan">План Руководителя</option>
              <option value="ppr">Подтверждённый ППР</option>
              <option value="resource_replacement">Замена по ресурсу</option>
            </Select>
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Узел / оборудование</span>
            <Input value={equipmentName} onChange={(e) => setEquipmentName(e.target.value)} placeholder="ГРЩ А / ИБП" />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Месяц потребности</span>
            <Select value={neededMonth} onChange={(e) => setNeededMonth(e.target.value)}>
              {MONTHS.map((m, idx) => <option key={m} value={String(idx + 1)}>{m}</option>)}
            </Select>
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Срок поставки (дней)</span>
            <Input type="number" min={0} max={365} value={leadTimeDays} onChange={(e) => setLeadTimeDays(e.target.value)} />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Количество *</span>
            <Input type="number" step="0.01" min={0.01} required value={quantity} onChange={(e) => setQuantity(e.target.value)} />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Единица</span>
            <Input value={unit} onChange={(e) => setUnit(e.target.value)} />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Цена за ед. (₽)</span>
            <Input type="number" step="0.01" min={0} value={unitPrice} onChange={(e) => setUnitPrice(e.target.value)} />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Поставщик</span>
            <Select value={supplierId} onChange={(e) => setSupplierId(e.target.value)}>
              <option value="">Не выбран</option>
              {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </Select>
          </label>
        </div>
        <label className="block space-y-1">
          <span className="text-xs text-muted">Связанный наряд (опционально)</span>
          <Input value={relatedWorkCode} onChange={(e) => setRelatedWorkCode(e.target.value)} placeholder="НР-2027-01-002" />
        </label>
        {error && <Callout tone="danger">{error}</Callout>}
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={onClose}>Отмена</Button>
          <Button type="submit" disabled={busy}>{busy ? 'Сохранение…' : 'Добавить в план'}</Button>
        </div>
      </form>
    </Modal>
  );
}

function PlaceOrderModal({
  item,
  suppliers,
  onClose,
  onSaved,
}: {
  item: AnnualItem | null;
  suppliers: Supplier[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [supplierId, setSupplierId] = useState(item?.supplierId ?? '');
  const [unitPrice, setUnitPrice] = useState(String(item?.unitPrice ?? 0));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!item || busy) return;
    setBusy(true);
    setError('');
    try {
      await request(`${API}/items/${encodeURIComponent(item.id)}/order`, {
        method: 'POST',
        body: JSON.stringify({
          supplier_id: supplierId || item.supplierId || null,
          ordered_qty: item.quantity,
          unit_price: Number(unitPrice) || item.unitPrice,
        }),
      });
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось зафиксировать заказ.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={item !== null} title="Оформить заказ у поставщика" onClose={onClose}>
      {item && (
        <form className="space-y-3 text-sm" onSubmit={submit}>
          <p className="font-semibold text-ink">{item.title} · {item.quantity} {item.unit}</p>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Поставщик</span>
            <Select value={supplierId || item.supplierId || ''} onChange={(e) => setSupplierId(e.target.value)}>
              <option value="">Не выбран</option>
              {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </Select>
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Фактическая цена за ед. (₽)</span>
            <Input type="number" step="0.01" min={0} value={unitPrice} onChange={(e) => setUnitPrice(e.target.value)} />
          </label>
          {error && <Callout tone="danger">{error}</Callout>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={onClose}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? 'Сохранение…' : 'Подтвердить заказ'}</Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

function ReceiveModal({
  item,
  onClose,
  onSaved,
}: {
  item: AnnualItem | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [qty, setQty] = useState('1');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!item || busy) return;
    setBusy(true);
    setError('');
    try {
      await request(`${API}/items/${encodeURIComponent(item.id)}/receive`, {
        method: 'POST',
        body: JSON.stringify({ received_qty: Number(qty) }),
      });
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось зафиксировать поступление.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={item !== null} title="Зафиксировать поступление на объект" onClose={onClose}>
      {item && (
        <form className="space-y-3 text-sm" onSubmit={submit}>
          <p className="font-semibold text-ink">{item.title}</p>
          <p className="text-xs text-muted">
            План: {item.quantity} {item.unit} · Уже получено: {item.receivedQty} {item.unit} · Остаток дефицита: {item.deficitQty} {item.unit}
          </p>
          <label className="block space-y-1">
            <span className="text-xs text-muted">Поступило сейчас ({item.unit})</span>
            <Input type="number" step="0.01" min={0.01} max={item.deficitQty || item.quantity} value={qty} onChange={(e) => setQty(e.target.value)} />
          </label>
          {error && <Callout tone="danger">{error}</Callout>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={onClose}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? 'Сохранение…' : 'Сохранить приход'}</Button>
          </div>
        </form>
      )}
    </Modal>
  );
}
