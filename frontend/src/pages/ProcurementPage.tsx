import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { readQueries } from "@/shared/api/readQueries";
import { procurementApi } from "@/shared/api/procurement";
import { DEMO_MODE } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { todayAt } from "@/shared/lib/format";
import { hasPermission } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import { Button } from "@/shared/ui/Button";
import { Card, CardHeader } from "@/shared/ui/Card";
import { PageHeader } from "@/shared/ui/PageHeader";
import { Callout } from "@/shared/ui/Callout";
import { FieldCaption, Input, Select } from "@/shared/ui/Form";
import { EmptyState, ErrorState, LoadingState } from "@/shared/ui/States";
import { Table, Td, Th, Tr } from "@/shared/ui/Table";
import { ConnectionRequired } from "@/shared/ui/ConnectionRequired";
import { FormErrors, revealField, sectionErrors, type FieldError } from "@/features/settings/SectionForm";
import type { ProcurementItem, ProcurementItemInput } from "@/shared/types/procurement";

const failure = (error: unknown) => error instanceof Error ? error.message : "Не удалось сохранить";
const PAGE_SIZE = 25;
const COMMON_UNITS = ["шт", "комплект", "м", "кг", "л"];

function requestKey() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, char => {
    const value = Math.floor(Math.random() * 16);
    return (char === "x" ? value : (value & 0x3) | 0x8).toString(16);
  });
}

export function ProcurementPage() {
  return DEMO_MODE ? (
    <ConnectionRequired
      title="Закупки"
      description="Годовой список оборудования по объекту и году."
      capabilities={["Выбор объекта и года", "Позиции к закупке с количеством и единицей", "Сохранённая ссылка на список"]}
    />
  ) : (
    <LiveProcurementPage />
  );
}

function LiveProcurementPage() {
  const { profile, switchSite } = useSession();
  const [params, setParams] = useSearchParams();
  const [refresh, setRefresh] = useState(0);
  const [notice, setNotice] = useState("");
  const [editor, setEditor] = useState<ProcurementItem | null | undefined>(undefined);
  const [error, setError] = useState("");
  const switching = useRef(false);
  const mayEdit = hasPermission(profile, "edit_procurement");
  const today = todayAt(profile?.timezone ?? "Asia/Yekaterinburg");
  const currentYear = Number(today.slice(0, 4));
  const requestedYear = Number(params.get("year"));
  const year = Number.isInteger(requestedYear) && requestedYear >= 2000 && requestedYear <= 2100 ? requestedYear : currentYear;
  const page = Math.max(1, Number(params.get("page")) || 1);
  const sites = useApiQuery(readQueries.sites.load, [], undefined, readQueries.sites.key);
  const registry = useApiQuery(readQueries.registry.load, [], undefined, readQueries.registry.key);
  const plan = useApiQuery(readQueries.procurement(year).load, [profile?.siteId, year, refresh], undefined, readQueries.procurement(year).key);
  const yearOptions = Array.from(new Set([...Array.from({ length: 7 }, (_, index) => currentYear - 1 + index), year])).sort((left, right) => left - right);

  useEffect(() => {
    if (!profile?.siteId || sites.status !== "success") return;
    if (switching.current) return;
    const requestedSite = params.get("site");
    const accessible = requestedSite ? sites.data.some(site => site.site_id === requestedSite) : false;
    if (requestedSite && requestedSite !== profile.siteId && accessible && !switching.current) {
      switching.current = true;
      void switchSite(requestedSite, `/procurement?site=${encodeURIComponent(requestedSite)}&year=${year}`);
      return;
    }
    const next = new URLSearchParams(params);
    let changed = false;
    if (!requestedSite || (requestedSite !== profile.siteId && !accessible)) {
      next.set("site", profile.siteId);
      changed = true;
    }
    if (params.get("year") !== String(year)) {
      next.set("year", String(year));
      changed = true;
    }
    if (changed) setParams(next, { replace: true });
  }, [params, profile?.siteId, setParams, sites, switchSite, year]);

  if (sites.status === "error") return <ErrorState description={sites.error} />;
  if (plan.status === "loading" || sites.status === "loading") return <LoadingState label="Загрузка годового списка" />;
  if (plan.status === "error") return <ErrorState description={plan.error} />;

  const items = plan.data.items;
  const pages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const currentPage = Math.min(page, pages);
  const visible = items.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);
  const equipment = registry.data?.registry.items ?? [];

  function updateParam(changes: Record<string, string | null>) {
    setParams(previous => {
      const next = new URLSearchParams(previous);
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      return next;
    });
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Закупки"
        description="Годовой список оборудования по объекту. На нём строится расчёт потребности и сроков закупки; бюджет и поставщики — следующие шаги."
      />
      {notice && <Callout tone="success">{notice}</Callout>}
      {error && <p role="alert"><Callout tone="danger">{error}</Callout></p>}
      <Card className="space-y-4 p-5">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <label className="space-y-1 text-sm">
            <FieldCaption>Объект</FieldCaption>
            <Select aria-label="Объект" value={profile?.siteId ?? ""} disabled={!sites.data?.length}
              onChange={async event => {
                const siteId = event.target.value;
                if (!siteId || siteId === profile?.siteId) return;
                setError("");
                try { await switchSite(siteId, `/procurement?site=${encodeURIComponent(siteId)}&year=${year}`); }
                catch (problem) { setError(failure(problem)); }
              }}>
              {(sites.data ?? []).map(site => <option key={site.site_id} value={site.site_id}>{site.name}</option>)}
            </Select>
          </label>
          <label className="space-y-1 text-sm">
            <FieldCaption>Год</FieldCaption>
            <Select aria-label="Год" value={year} onChange={event => updateParam({ year: event.target.value, page: null })}>
              {yearOptions.map(value => <option key={value} value={value}>{value}</option>)}
            </Select>
          </label>
          <div className="flex items-end gap-2">
            <Button variant="secondary" disabled={year <= 2000} onClick={() => updateParam({ year: String(year - 1), page: null })}>Предыдущий год</Button>
            <Button variant="secondary" disabled={year >= 2100} onClick={() => updateParam({ year: String(year + 1), page: null })}>Следующий год</Button>
          </div>
          {mayEdit && <div className="flex items-end justify-end"><Button onClick={() => { setNotice(""); setEditor(null); }}>Добавить позицию</Button></div>}
        </div>
        <p className="text-xs text-muted">Ссылка на список хранит объект и год: её можно сохранить и открыть повторно. Время объекта: {profile?.timezone}.</p>
        {!mayEdit && <Callout>Список доступен для просмотра. Изменять годовой список может главный инженер или администратор объекта.</Callout>}
      </Card>

      {items.length === 0 ? (
        <EmptyState title={`На ${year} год список пока пуст`} description={mayEdit ? "Добавьте первую позицию: оборудование из реестра или отдельную закупку." : "Позиции появятся, когда главный инженер внесёт годовой список."} />
      ) : (
        <Card className="overflow-hidden">
          <CardHeader title={`Список оборудования на ${year} год`} description={`${items.length} поз.`} />
          <Table label={`Годовой список оборудования на ${year} год`} minWidth={880}>
            <thead><tr><Th>Позиция</Th><Th>Оборудование</Th><Th>Количество</Th><Th>Единица</Th><Th>Примечание</Th>{mayEdit && <Th><span className="sr-only">Действия</span></Th>}</tr></thead>
            <tbody>
              {visible.map(item => (
                <Tr key={item.item_id}>
                  <Td><strong className="text-ink">{item.name}</strong></Td>
                  <Td>{item.equipment_id ? <Link className="text-accent underline" to={`/equipment/${encodeURIComponent(item.equipment_id)}`}>{item.equipment_asset_code ?? item.equipment_name}</Link> : <span className="text-muted">Без привязки к реестру</span>}</Td>
                  <Td>{Number(item.quantity).toLocaleString("ru-RU", { maximumFractionDigits: 3 })}</Td>
                  <Td>{item.unit}</Td>
                  <Td>{item.note || <span className="text-muted">—</span>}</Td>
                  {mayEdit && <Td><Button variant="ghost" size="sm" onClick={() => { setNotice(""); setEditor(item); }}>Изменить</Button></Td>}
                </Tr>
              ))}
            </tbody>
          </Table>
          {items.length > PAGE_SIZE && (
            <nav aria-label="Страницы годового списка" className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-4">
              <p className="text-sm text-muted" aria-live="polite">{(currentPage - 1) * PAGE_SIZE + 1}–{Math.min(currentPage * PAGE_SIZE, items.length)} из {items.length} · Страница {currentPage} из {pages}</p>
              <div className="flex gap-2">
                <Button variant="secondary" disabled={currentPage === 1} onClick={() => updateParam({ page: String(currentPage - 1) })}>Предыдущая страница</Button>
                <Button variant="secondary" disabled={currentPage === pages} onClick={() => updateParam({ page: String(currentPage + 1) })}>Следующая страница</Button>
              </div>
            </nav>
          )}
        </Card>
      )}

      {editor !== undefined && (
        <ItemEditor
          key={editor?.item_id ?? "new"}
          initial={editor}
          equipment={equipment}
          onClose={() => setEditor(undefined)}
          onSave={async input => {
            if (editor) await procurementApi.update(editor.item_id, { ...input, expected_revision: editor.revision });
            else await procurementApi.create(year, { ...input, idempotency_key: requestKey() });
            setEditor(undefined);
            setNotice(editor ? "Позиция обновлена" : "Позиция добавлена в годовой список");
            setRefresh(n => n + 1);
          }}
        />
      )}
    </div>
  );
}

function ItemEditor({ initial, equipment, onClose, onSave }: {
  initial: ProcurementItem | null;
  equipment: { equipment_id: string; name: string; asset_code: string }[];
  onClose: () => void;
  onSave: (value: ProcurementItemInput) => Promise<void>;
}) {
  const [value, setValue] = useState<ProcurementItemInput>(initial ? {
    equipment_id: initial.equipment_id,
    name: initial.name,
    quantity: String(initial.quantity),
    unit: initial.unit,
    note: initial.note,
  } : { equipment_id: null, name: "", quantity: "1", unit: "шт", note: null });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [errors, setErrors] = useState<FieldError[]>([]);
  const set = (part: Partial<ProcurementItemInput>) => setValue(current => ({ ...current, ...part }));

  function chooseEquipment(equipmentId: string) {
    const selected = equipment.find(item => item.equipment_id === equipmentId);
    const previous = equipment.find(item => item.equipment_id === value.equipment_id);
    const replaceName = selected && (!value.name.trim() || value.name === previous?.name);
    set({ equipment_id: equipmentId || null, name: replaceName && selected ? selected.name : value.name });
  }

  return (
    <Card>
      <CardHeader title={initial ? "Изменить позицию" : "Новая позиция годового списка"} description="Количество хранится с точностью до тысячных." />
      <form noValidate className="space-y-4 p-5" onSubmit={async event => {
        event.preventDefault();
        if (busy) return;
        const invalid = sectionErrors(event.currentTarget);
        setErrors(invalid);
        if (invalid.length) { revealField(invalid[0].field); return; }
        setBusy(true); setError("");
        try {
          await onSave({ ...value, name: value.name.trim(), unit: value.unit.trim(), note: value.note?.trim() || null });
        } catch (problem) {
          setError(failure(problem));
        } finally {
          setBusy(false);
        }
      }}>
        <FormErrors errors={errors} />
        <fieldset disabled={busy} className="grid gap-4 sm:grid-cols-2">
          <label className="space-y-1 text-sm sm:col-span-2">
            <FieldCaption>Оборудование из реестра, если позиция к нему относится</FieldCaption>
            <Select aria-label="Оборудование из реестра" value={value.equipment_id ?? ""} onChange={event => chooseEquipment(event.target.value)}>
              <option value="">Без привязки к реестру</option>
              {equipment.map(item => <option key={item.equipment_id} value={item.equipment_id}>{item.asset_code} · {item.name}</option>)}
            </Select>
          </label>
          <label className="space-y-1 text-sm sm:col-span-2">
            <FieldCaption>Наименование позиции</FieldCaption>
            <Input aria-label="Наименование позиции" required maxLength={256} value={value.name} onChange={event => set({ name: event.target.value })} placeholder="Например, насос Grundfos CR 10-4" />
          </label>
          <label className="space-y-1 text-sm">
            <FieldCaption>Количество к закупке</FieldCaption>
            <Input aria-label="Количество к закупке" type="number" inputMode="decimal" required min="0.001" max="1000000000" step="0.001" value={value.quantity} onChange={event => set({ quantity: event.target.value })} />
          </label>
          <label className="space-y-1 text-sm">
            <FieldCaption>Единица</FieldCaption>
            <Input aria-label="Единица" required maxLength={64} list="procurement-units" value={value.unit} onChange={event => set({ unit: event.target.value })} />
            <datalist id="procurement-units">{COMMON_UNITS.map(unit => <option key={unit} value={unit} />)}</datalist>
          </label>
          <label className="space-y-1 text-sm sm:col-span-2">
            <FieldCaption>Примечание, если нужно</FieldCaption>
            <textarea aria-label="Примечание" className="min-h-20 w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm" maxLength={2000} value={value.note ?? ""} onChange={event => set({ note: event.target.value || null })} />
          </label>
        </fieldset>
        {error && <div role="alert"><Callout tone="danger">{error}</Callout></div>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy}>{busy ? "Сохранение…" : initial ? "Сохранить позицию" : "Добавить в список"}</Button>
          <Button variant="secondary" disabled={busy} onClick={onClose}>Отмена</Button>
        </div>
        <p className="text-xs text-muted">Количество и единица — исходные данные для расчёта закупки. Остатки, сроки поставки и бюджет здесь не выдумываются.</p>
      </form>
    </Card>
  );
}
