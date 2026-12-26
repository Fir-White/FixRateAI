import { readQueries } from "@/shared/api/readQueries";
import { lazy, Suspense, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { isShortString, useWorkspaceState } from "@/shared/lib/workspaceState";
import { Link } from "react-router-dom";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { PageHeader } from "@/shared/ui/PageHeader";
import { Card } from "@/shared/ui/Card";
import { EmptyState, ErrorState, LoadingState } from "@/shared/ui/States";
import { buttonClassName } from "@/shared/ui/Button";
import { FormField, Input, Select } from "@/shared/ui/Form";
import { Icon } from "@/shared/ui/Icon";
import { EquipmentTable } from "@/entities/equipment/EquipmentTable";
import type { EquipmentState } from "@/shared/types/domain";
import { useSession } from "@/shared/session/SessionContext";
import { isChiefEquivalent } from "@/shared/lib/roles";
import { DEMO_MODE } from "@/shared/api/request";
import { EquipmentRegistry } from "@/features/equipment/EquipmentRegistry";

type StateFilter = "all" | EquipmentState;
const ObjectWorks=lazy(()=>import('@/features/planning/ObjectWorks'));
const EquipmentTree=lazy(()=>import('@/features/equipment/EquipmentTree').then(m=>({default:m.EquipmentRegistry})));

export function EquipmentPage() {
  const { profile } = useSession();
  if(!DEMO_MODE&&profile&&isChiefEquivalent(profile))return <ObjectWorkspace siteName={profile.siteName} siteId={profile.siteId}/>;
  return !DEMO_MODE && profile?.role !== 'executor' ? <EquipmentRegistry/> : <LegacyEquipmentPage/>;
}

function ObjectWorkspace({siteName,siteId}:{siteName:string;siteId?:string}) {
  const registryQuery=useApiQuery(readQueries.registry.load,[siteId],undefined,readQueries.registry.key);
  const equipmentCount=registryQuery.data?.registry.items.length??0;
  const [params,setParams]=useSearchParams();
  const [chosenTab,setChosenTab]=useState<'equipment'|'works'|null>(null);
  const section=params.get('section');
  const activeTab=section==='equipment'||section==='works'||section==='registry'?section:chosenTab??(equipmentCount>0?'equipment':'works');
  function selectTab(tab:'equipment'|'works'){
    setChosenTab(tab);
    setParams(previous=>{const next=new URLSearchParams(previous);next.set('section',tab);return next;});
  }
  return <div className="space-y-5">
    <PageHeader title={siteName} actions={<Link className={buttonClassName('primary')} to="/planning?mode=documents">Загрузить документы</Link>}/>
    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Представление объекта">
        <button type="button" role="tab" aria-selected={activeTab==='equipment'} onClick={()=>selectTab('equipment')}
          className={`rounded-lg px-3.5 py-2 text-sm font-semibold transition ${activeTab==='equipment'?'bg-accent text-accent-ink':'bg-surface text-ink-soft hover:bg-surface-raised'}`}>
          Оборудование {registryQuery.status==='success'?`(${equipmentCount})`:''}
        </button>
        <button type="button" role="tab" aria-selected={activeTab==='works'} onClick={()=>selectTab('works')}
          className={`rounded-lg px-3.5 py-2 text-sm font-semibold transition ${activeTab==='works'?'bg-accent text-accent-ink':'bg-surface text-ink-soft hover:bg-surface-raised'}`}>
          Работы из графика
        </button>
        <Link role="tab" aria-selected={activeTab==='registry'} to="?section=registry" className="rounded-lg bg-surface px-3.5 py-2 text-sm">Реестр и экспорт</Link>
        <Link role="tab" to="/documents" className="rounded-lg bg-surface px-3.5 py-2 text-sm font-semibold text-ink-soft transition hover:bg-surface-raised">
          Документы объекта
        </Link>
      </div>
      <nav aria-label="Разделы объекта" className="flex flex-wrap gap-4 text-sm text-accent">
        <Link className="hover:underline" to="/settings/workforce">Сотрудники и смены</Link>
      </nav>
    </div>
    <Suspense fallback={<LoadingState/>}>{activeTab==='works'?<ObjectWorks/>:activeTab==='registry'?<EquipmentRegistry/>:<EquipmentTree siteId={siteId} siteName={siteName}/>}</Suspense>
  </div>;
}

function LegacyEquipmentPage() {
  const { profile } = useSession();
  const query = useApiQuery(readQueries.equipment.load, [], undefined, readQueries.equipment.key);
  const [search, setSearch] = useWorkspaceState("equipment.search", "", isShortString);
  const [stateFilter, setStateFilter] = useWorkspaceState<StateFilter>("equipment.filter", "all", (value): value is StateFilter => typeof value === "string" && ["all", "active", "out_of_service", "retired"].includes(value));

  const items = useMemo(() => {
    if (query.status !== "success") {
      return [];
    }
    const normalized = search.trim().toLowerCase();
    return query.data.filter((item) => {
      const matchesState =
        stateFilter === "all" || item.state === stateFilter;
      const matchesSearch =
        normalized.length === 0 ||
        [item.name, item.inventoryCode, item.equipmentType, item.location]
          .join(" ")
          .toLowerCase()
          .includes(normalized);
      return matchesState && matchesSearch;
    });
  }, [query.data, query.status, search, stateFilter]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Оборудование"
        description="Паспорт, регламенты и принятая история — в одном месте. Только оборудование доступного объекта."
        actions={(profile?.role === "admin" || profile?.role === "dispatcher") ? <Link className={buttonClassName("secondary")} to="/settings/equipment">
          <Icon name="plus" size={18} />
          Добавить
        </Link> : undefined}
      />

      <div className="equipment-toolbar">
        <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_15rem]">
          <FormField label="Поиск" htmlFor="equipment-search">
            <Input
              id="equipment-search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Название, номер, тип или расположение"
              leadingIcon={<Icon name="search" size={17} />}
            />
          </FormField>
          <FormField label="Состояние" htmlFor="equipment-state">
            <Select
              id="equipment-state"
              value={stateFilter}
              onChange={(event) =>
                setStateFilter(event.target.value as StateFilter)
              }
            >
              <option value="all">Все состояния</option>
              <option value="active">В эксплуатации</option>
              <option value="out_of_service">Выведено из эксплуатации</option>
              <option value="retired">Списано</option>
            </Select>
          </FormField>
        </div>
      </div>

      {query.status === "loading" ? <LoadingState /> : null}
      {query.status === "error" ? (
        <ErrorState description={query.error} />
      ) : null}
      {query.status === "success" && items.length === 0 ? (
        <EmptyState
          title={query.data.length?"Оборудование не найдено":"Нет доступного оборудования"}
          description={query.data.length?"Измените поисковый запрос или фильтр состояния.":"В текущем объекте или ваших назначениях нет доступных связей с оборудованием."}
        />
      ) : null}
      {query.status === "success" && items.length > 0 ? (
        <Card className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-5 py-3 sm:px-6">
            <p className="text-xs font-semibold text-muted">
              Найдено: {items.length}
            </p>
            <p className="text-xs text-muted/60">
              Данные текущего объекта
            </p>
          </div>
          <EquipmentTable items={items} />
        </Card>
      ) : null}
    </div>
  );
}
