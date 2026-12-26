import { useDeferredValue, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { registryApi } from '@/shared/api/registry';
import { readQueries } from '@/shared/api/readQueries';
import { isShortString, useWorkspaceState } from '@/shared/lib/workspaceState';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import { canOpenSection, hasPermission } from '@/shared/lib/roles';
import { Button, buttonClassName } from '@/shared/ui/Button';
import { FieldCaption, Input, Select } from '@/shared/ui/Form';
import { Disclosure } from '@/shared/ui/Disclosure';
import { Callout } from '@/shared/ui/Callout';
import { LoadingState, ErrorState, EmptyState } from '@/shared/ui/States';
import { systemGroups, usageUnits, type RegistryItem, type RegistrySystem, type SystemGroup } from '@/shared/types/registry';
import { RegistryExcel } from './RegistryExcel';
import { ComponentResourceEstimate } from './ComponentResourceEstimate';
import {
  extractScheduleProvenance,
  formatSourceLocation,
  ProvisionalBadge,
  ProvisionalOriginNotice,
} from './ProvisionalOrigin';
import './registry.css';

const failure = (error: unknown) => (error instanceof Error ? error.message : 'Не удалось сохранить');

function formatSystemLabel(sys?: RegistrySystem | null) {
  if (!sys) return 'Прочее оборудование';
  if (sys.system_group === 'electricity') return 'Электроснабжение';
  if (sys.system_group === 'water') return 'Водоснабжение';
  if (sys.system_group === 'air') return 'Вентиляция и кондиционирование';
  return sys.name
    .replace(/^Система\s+Электроснабжения/i, 'Электроснабжение')
    .replace(/^Система\s+Водоснабжения/i, 'Водоснабжение')
    .replace(/^Система\s+Вентиляции/i, 'Вентиляция')
    .replace(/^Система\s+/i, '');
}

function systemDotTone(group?: SystemGroup | null) {
  if (group === 'electricity') return 'bg-[#e5a94c]';
  if (group === 'water') return 'bg-[#5bb8e6]';
  if (group === 'air') return 'bg-[#65d8ca]';
  return 'bg-muted';
}

export function EquipmentRegistry({ siteName, siteId }: { siteName?: string; siteId?: string }) {
  const { profile } = useSession();
  const [refresh, setRefresh] = useState(0);
  const [kindFilter, setKindFilter] = useState<'all' | 'equipment' | 'zone'>('all');
  const [search, setSearch] = useWorkspaceState('registry.search', '', isShortString);
  const [selectedId, setSelectedId] = useState<string>('');
  const [page,setPage]=useState(0);
  const [collapsedSystems, setCollapsedSystems] = useState<Record<string, boolean>>({});
  const [detailTab, setDetailTab] = useState<'services' | 'components' | 'docs'>('services');

  const mayEdit = hasPermission(profile, 'edit_equipment');
  const mayManage = hasPermission(profile, 'site_access');
  const query = useApiQuery(readQueries.registry.load, [siteId ?? profile?.siteId, refresh], undefined, readQueries.registry.key);
  const systems = query.data?.registry.systems ?? [];
  const all = query.data?.registry.items ?? [];
  const needle = useDeferredValue(search.trim().toLocaleLowerCase('ru'));
  const systemIndex = useMemo(() => new Map(systems.map(system => [system.id, system])), [systems]);

  const items = useMemo(() => {
    return all.filter(item => {
      const kind = item.properties?.asset_kind === 'zone' ? 'zone' : 'equipment';
      if (kindFilter !== 'all' && kind !== kindFilter) return false;
      if (!needle) return true;
      const sysName = systemIndex.get(item.system_id)?.name ?? '';
      return [item.name, item.asset_code, item.location, sysName].join(' ').toLocaleLowerCase('ru').includes(needle);
    });
  }, [all, kindFilter, needle, systemIndex]);

  const lastPage=Math.max(0,Math.ceil(items.length/50)-1);
  const current=Math.min(page,lastPage);
  const pageItems=useMemo(()=>items.slice(current*50,current*50+50),[items,current]);
  const groupedBySystem = useMemo(() => {
    const map = new Map<string, { system: RegistrySystem | null; items: RegistryItem[] }>();
    for (const item of pageItems) {
      const sys = systemIndex.get(item.system_id) ?? null;
      const key = sys?.id ?? '__unclassified__';
      const entry = map.get(key) ?? { system: sys, items: [] };
      entry.items.push(item);
      map.set(key, entry);
    }
    return [...map.entries()];
  }, [pageItems, systemIndex]);

  const activeItem = useMemo(
    () => pageItems.find(i => i.equipment_id === selectedId) ?? pageItems[0] ?? null,
    [pageItems, selectedId],
  );
  const activeSystem = activeItem ? systemIndex.get(activeItem.system_id) : undefined;
  const toggleSystem = (id: string) => setCollapsedSystems(prev => ({ ...prev, [id]: !prev[id] }));

  return (
    <div className="space-y-4">
      {/* Stitch Screen 4 Slim Header Bar */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1a2a31] pb-3.5">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold tracking-tight text-ink sm:text-[22px]">Инженерная модель объекта</h1>
          {query.status === 'success' && (
            <span className="rounded-md border border-[#1a2a31] bg-[#142329] px-2.5 py-0.5 text-xs font-medium text-muted tabular-nums">
              {systems.length} систем · {all.length} узлов
            </span>
          )}
        </div>
        {mayEdit && (
          <Link to="/settings/equipment" className={buttonClassName('secondary')}>
            + Добавить оборудование
          </Link>
        )}
      </header>

      {query.status === 'loading' && <LoadingState />}
      {query.status === 'error' && <ErrorState description={query.error} />}
      {query.status === 'success' && (
        <>
          {!all.length ? (
            <EmptyState
              title="Модель объекта пока пуста"
              description="Загрузите Excel-график в разделе «Документы» или добавьте оборудование вручную."
            />
          ) : (
            <div className="grid gap-6 lg:grid-cols-[310px_minmax(0,1fr)] lg:items-start">
              {/* Left Pane: Clean, Intuitive Engineering Tree */}
              <aside className="rounded-xl border border-[#1a2a31] bg-[#101c22] overflow-hidden">
                <div className="border-b border-[#1a2a31] p-3.5 space-y-3">
                  <Input
                    aria-label="Поиск систем и узлов"
                    value={search}
                    onChange={e => {setPage(0);setSearch(e.target.value);}}
                    placeholder="Поиск по названию или коду (ГРЩ, ВД-001)…"
                    className="h-9 text-xs"
                  />
                  <div className="grid grid-cols-3 gap-1 rounded-lg bg-[#091115] p-1 text-[11.5px]">
                    {([
                      ['all', `Все · ${all.length}`],
                      ['equipment', `Узлы · ${all.filter(i => i.properties?.asset_kind !== 'zone').length}`],
                      ['zone', `Зоны · ${all.filter(i => i.properties?.asset_kind === 'zone').length}`],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => {setPage(0);setKindFilter(key);}}
                        className={`rounded-md py-1.5 font-medium transition tabular-nums ${
                          kindFilter === key
                            ? 'bg-[#142329] text-accent shadow-xs'
                            : 'text-muted hover:text-ink'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="max-h-[680px] overflow-y-auto p-3 space-y-2.5 scroll-boundary">
                  <div className="flex items-center justify-between px-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
                    <span className="truncate">{siteName || profile?.siteName || 'Текущий объект'}</span>
                    <span className="tabular-nums">{items.length}</span>
                  </div>
                  {lastPage>0&&<div className="flex justify-between text-sm">
                    <button disabled={!current} onClick={()=>setPage(current-1)}>Назад</button>
                    {current+1} / {lastPage+1}
                    <button disabled={current===lastPage} onClick={()=>setPage(current+1)}>Далее</button>
                  </div>}
                  {!items.length&&<p>Нет совпадений</p>}
                  {groupedBySystem.map(([sysKey, bucket]) => {
                    const collapsed = !!collapsedSystems[sysKey];
                    const sysLabel = formatSystemLabel(bucket.system);
                    return (
                      <div key={sysKey} className="space-y-1">
                        <button
                          type="button"
                          onClick={() => toggleSystem(sysKey)}
                          aria-expanded={!collapsed}
                          className="flex w-full items-center justify-between gap-2 rounded-lg bg-[#142329]/75 px-2.5 py-2 text-left text-xs font-semibold text-ink transition hover:bg-[#1b2d35]"
                        >
                          <span className="flex items-center gap-2 min-w-0">
                            <span className={`h-2 w-2 shrink-0 rounded-full ${systemDotTone(bucket.system?.system_group)}`} aria-hidden="true" />
                            <span className="truncate">{sysLabel}</span>
                          </span>
                          <span className="flex items-center gap-1.5 shrink-0 text-[11px] text-muted tabular-nums">
                            <span>{bucket.items.length}</span>
                            <span className={`inline-block text-[10px] transition-transform ${collapsed ? '-rotate-90' : ''}`}>▾</span>
                          </span>
                        </button>
                        {!collapsed && (
                          <ul className="ml-3 space-y-0.5 border-l border-[#1f323b] pl-2.5">
                            {bucket.items.map(item => {
                              const isSelected = activeItem?.equipment_id === item.equipment_id;
                              const isZone = item.properties?.asset_kind === 'zone';
                              return (
                                <li key={item.equipment_id}>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setSelectedId(item.equipment_id);
                                      setDetailTab('services');
                                    }}
                                    className={`flex w-full flex-col gap-0.5 rounded-lg px-2.5 py-2 text-left transition ${
                                      isSelected
                                        ? 'bg-[#113834] text-[#9bf0e4] ring-1 ring-[#65d8ca]/35'
                                        : 'text-ink-soft hover:bg-[#142329] hover:text-ink'
                                    }`}
                                  >
                                    <span className="text-[12.5px] font-medium leading-snug line-clamp-2">
                                      {item.name}
                                    </span>
                                    <span className="flex items-center justify-between gap-2 text-[10.5px]">
                                      <span className={`font-mono ${isSelected ? 'text-[#65d8ca]' : 'text-muted'}`}>
                                        {item.asset_code}
                                      </span>
                                      {isZone && (
                                        <span className="rounded bg-[#2f2210] px-1.5 py-0.2 text-[10px] font-medium text-[#f7d392]">
                                          Зона
                                        </span>
                                      )}
                                    </span>
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    );
                  })}
                </div>
              </aside>

              {/* Right Pane: Exact Stitch Screen 4 Detail View */}
              {activeItem && (
                <section className="min-w-0 space-y-5">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="space-y-1.5 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center gap-1.5 rounded-md bg-[#103228] px-2 py-0.5 text-xs font-medium text-[#9bf0cf]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[#4fd1a5]" aria-hidden="true" />
                          {activeItem.status === 'active'
                            ? 'В эксплуатации'
                            : activeItem.status === 'retired'
                            ? 'Списано'
                            : 'В ремонте'}
                        </span>
                        <span className="font-mono text-xs text-muted">{activeItem.asset_code}</span>
                        {extractScheduleProvenance(activeItem).isProvisional && <ProvisionalBadge />}
                      </div>
                      <h2 className="text-2xl font-semibold tracking-tight text-ink">{activeItem.name}</h2>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <Link
                        to={`/equipment/${encodeURIComponent(activeItem.equipment_id)}`}
                        className={buttonClassName('secondary')}
                      >
                        Редактировать
                      </Link>
                      {canOpenSection(profile?.role, 'planning') && (
                        <Link to="/planning" className={buttonClassName('primary')}>
                          В плане ТО
                        </Link>
                      )}
                    </div>
                  </div>

                  <ProvisionalOriginNotice provenance={extractScheduleProvenance(activeItem)} compact />

                  {/* Single Unified 6-Field Passport Card (exact Stitch Screen 4) */}
                  <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 sm:grid-cols-3">
                    <div>
                      <dt className="text-xs text-muted">Инженерная система</dt>
                      <dd className="mt-1 text-sm font-medium text-ink">{activeSystem?.name ?? '—'}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted">Расположение</dt>
                      <dd className="mt-1 text-sm font-medium text-ink">{activeItem.location || 'Не указано'}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted">Инвентарный номер</dt>
                      <dd className="mt-1 font-mono text-sm font-medium text-ink">{activeItem.asset_code}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted">Тип объекта</dt>
                      <dd className="mt-1 text-sm font-medium text-ink">
                        {activeItem.properties?.asset_kind === 'zone' ? 'Зона обслуживания' : 'Единица оборудования'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted">Источник данных</dt>
                      <dd className="mt-1 text-sm font-medium text-ink">
                        {(() => {
                          const prov = extractScheduleProvenance(activeItem);
                          const loc = formatSourceLocation(prov);
                          return loc ? `График ТО · ${loc}` : prov.isProvisional ? 'График ТО (Excel)' : 'Подтверждённый паспорт объекта';
                        })()}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-muted">Статус сверки инв. №</dt>
                      <dd
                        className={`mt-1 text-sm font-medium ${
                          activeItem.properties?.inventory_status === 'provisional_from_schedule'
                            ? 'text-[#e5a94c]'
                            : 'text-[#4fd1a5]'
                        }`}
                      >
                        {activeItem.properties?.inventory_status === 'provisional_from_schedule'
                          ? 'Предварительно из графика ТО'
                          : 'Подтверждён'}
                      </dd>
                    </div>
                  </dl>

                  {/* Underline Tabs */}
                  <div className="flex flex-wrap gap-6 border-b border-[#1a2a31] text-sm">
                    {([
                      ['services', 'Работы и регламенты'],
                      ['components', `Комплектующие (${activeItem.components.filter(p => !p.removed_on).length})`],
                      ['docs', 'Документы и импорт'],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => setDetailTab(key)}
                        className={`border-b-2 pb-2.5 font-medium transition ${
                          detailTab === key
                            ? 'border-accent text-accent'
                            : 'border-transparent text-muted hover:text-ink'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  {detailTab === 'services' && (
                    <div className="overflow-x-auto rounded-xl border border-[#1a2a31] bg-[#101c22]">
                      {!activeItem.services.length ? (
                        <div className="flex flex-wrap items-center justify-between gap-3 p-4 text-sm text-muted">
                          <span>Обслуживание этого узла ведётся по графику ТО (Excel) — подробная история нарядов доступна в карточке паспорта.</span>
                          <Link
                            to={`/equipment/${encodeURIComponent(activeItem.equipment_id)}`}
                            className="font-medium text-accent hover:underline"
                          >
                            Открыть историю нарядов →
                          </Link>
                        </div>
                      ) : (
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-[#1a2a31] text-muted">
                            <tr>
                              <th className="px-4 py-3 font-medium">Вид ТО</th>
                              <th className="px-4 py-3 font-medium">Наименование работы</th>
                              <th className="px-4 py-3 font-medium">Периодичность</th>
                              <th className="px-4 py-3 font-medium">Продолжительность</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#1a2a31]">
                            {activeItem.services.map(service => (
                              <tr key={service.binding_id} className="hover:bg-[#142329]/60">
                                <td className="px-4 py-3 font-mono font-semibold text-accent">{service.maintenance_type}</td>
                                <td className="px-4 py-3 font-medium text-ink">{service.title}</td>
                                <td className="px-4 py-3 text-muted">{service.source_text || 'Не указана'}</td>
                                <td className="px-4 py-3 font-mono text-ink-soft">
                                  {service.norm_value ?? '—'}{' '}
                                  {service.norm_unit === 'person_hour' ? 'чел.-ч' : service.norm_unit === 'elapsed_hour' ? 'ч' : ''}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </div>
                  )}

                  {detailTab === 'components' && (
                    <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 space-y-2.5">
                      {!activeItem.components.some(part => !part.removed_on) ? (
                        <p className="text-sm text-muted">Комплектующие и расходники для этого узла пока не внесены.</p>
                      ) : (
                        activeItem.components
                          .filter(part => !part.removed_on)
                          .map(part => (
                            <div
                              key={part.component_id}
                              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#1a2a31] bg-[#142329]/50 p-3 text-sm"
                            >
                              <div>
                                <strong className="text-ink">{part.name}</strong>
                                <p className="mt-0.5 text-xs text-muted">
                                  {Number(part.current_usage).toLocaleString('ru-RU')} {usageUnits[part.usage_unit]} ·{' '}
                                  {part.remaining_usage === null
                                    ? 'Ресурс не задан'
                                    : `остаток ${Number(part.remaining_usage).toLocaleString('ru-RU')} ${usageUnits[part.usage_unit]}`}
                                </p>
                              </div>
                              <div className="text-xs text-muted">
                                <ComponentResourceEstimate estimate={part.normative_replacement} />
                              </div>
                            </div>
                          ))
                      )}
                    </div>
                  )}

                  {detailTab === 'docs' && (
                    <div className="space-y-4">
                      {mayManage && (
                        <BuildingForm
                          timezone={profile?.timezone ?? 'Asia/Yekaterinburg'}
                          onSaved={() => setRefresh(n => n + 1)}
                        />
                      )}
                      {mayManage && <SystemGroups systems={systems} onSaved={() => setRefresh(n => n + 1)} />}
                      <RegistryExcel mayImport={mayManage} onSaved={() => setRefresh(n => n + 1)} />
                    </div>
                  )}

                  {/* Stitch Screen 4 Bottom Two Cards */}
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 space-y-2.5">
                      <h3 className="text-xs font-semibold text-ink">Связанная документация</h3>
                      <div className="space-y-1.5 text-xs">
                        <Link
                          to="/planning?mode=documents"
                          className="flex items-center justify-between gap-2 text-ink-soft hover:text-accent transition"
                        >
                          <span className="truncate">
                            {activeItem.properties?.source_sheet
                              ? `График ТО (Excel) · лист «${activeItem.properties.source_sheet}»`
                              : 'Библиотека документов объекта'}
                          </span>
                          <span className="text-muted">↗</span>
                        </Link>
                        <Link
                          to={`/equipment/${encodeURIComponent(activeItem.equipment_id)}`}
                          className="flex items-center justify-between gap-2 text-ink-soft hover:text-accent transition"
                        >
                          <span className="truncate">Паспорт узла {activeItem.asset_code}</span>
                          <span className="text-muted">↗</span>
                        </Link>
                      </div>
                    </div>

                    <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 space-y-2">
                      <h3 className="text-xs font-semibold text-ink">Ближайшее запланированное ТО</h3>
                      <div className="flex items-center justify-between gap-3">
                        <div className="min-w-0 text-xs">
                          <div className="font-medium text-ink">План ТО объекта · Январь 2027</div>
                          <div className="mt-0.5 truncate text-muted">{activeSystem?.name ?? 'Инженерная система'}</div>
                        </div>
                        <Link
                          to="/planning"
                          className="shrink-0 rounded-md bg-[#113834] px-2.5 py-1 text-xs font-medium text-[#9bf0e4] hover:bg-[#154540]"
                        >
                          Открыть план
                        </Link>
                      </div>
                    </div>
                  </div>
                </section>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function SystemGroups({ systems, onSaved }: { systems: RegistrySystem[]; onSaved: () => void }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  return (
    <details className="fr-rule-section">
      <summary>Группы инженерных систем</summary>
      <div className="space-y-3 p-4">
        {systems.map(system => (
          <label className="registry-tools text-sm" key={system.id}>
            <span>
              {system.name} · {system.code}
              {!system.is_active ? ' (неактивна)' : ''}
            </span>
            <Select
              aria-label={`Группа системы ${system.name}`}
              value={system.system_group ?? ''}
              disabled={!!busy}
              onChange={async e => {
                setBusy(system.id);
                setError('');
                try {
                  await registryApi.classify(
                    system.id,
                    system.revision,
                    (e.target.value || null) as SystemGroup | null,
                  );
                  onSaved();
                } catch (err) {
                  setError(failure(err));
                } finally {
                  setBusy('');
                }
              }}
            >
              <option value="">Без группы</option>
              {Object.entries(systemGroups).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
        ))}
        {error && <p role="alert"><Callout tone="danger">{error}</Callout></p>}
      </div>
    </details>
  );
}

function BuildingForm({ timezone, onSaved }: { timezone: string; onSaved: () => void }) {
  const [name, setName] = useState('');
  const [address, setAddress] = useState('');
  const [zone, setZone] = useState(timezone);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  return (
    <Disclosure title="Добавить здание">
      <form
        className="space-y-3"
        onSubmit={async e => {
          e.preventDefault();
          if (busy) return;
          setBusy(true);
          setError('');
          try {
            await registryApi.createBuilding({ name, address: address || null, timezone: zone });
            setName('');
            setAddress('');
            setNotice('Здание создано и доступно в списке.');
            onSaved();
          } catch (err) {
            setError(failure(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-3">
          <label className="text-sm">
            <FieldCaption>Название здания</FieldCaption>
            <Input aria-label="Название здания" required value={name} onChange={e => setName(e.target.value)} />
          </label>
          <label className="text-sm">
            <FieldCaption>Адрес здания</FieldCaption>
            <Input aria-label="Адрес здания" value={address} onChange={e => setAddress(e.target.value)} />
          </label>
          <label className="text-sm">
            <FieldCaption>Часовой пояс здания</FieldCaption>
            <Input aria-label="Часовой пояс здания" required value={zone} onChange={e => setZone(e.target.value)} />
          </label>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        <Button variant="secondary" type="submit" disabled={busy}>
          Создать здание
        </Button>
      </form>
    </Disclosure>
  );
}
