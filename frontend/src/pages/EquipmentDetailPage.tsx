import { useState } from "react";
import { EquipmentOperations,IncidentWorkspace } from "@/features/analyst/AnalystPanels";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { maintenanceApi } from "@/shared/api/maintenance";
import { managementApi } from "@/shared/api/management";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { formatDate } from "@/shared/lib/format";
import { useSiteDateTime } from "@/shared/lib/useSiteDateTime";
import { PageHeader } from "@/shared/ui/PageHeader";
import { Card, CardHeader } from "@/shared/ui/Card";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { Modal } from "@/shared/ui/Modal";
import { InfoItem, InfoList } from "@/shared/ui/InfoList";
import { Icon } from "@/shared/ui/Icon";
import { useSession } from "@/shared/session/SessionContext";
import { Disclosure } from "@/shared/ui/Disclosure";
import { canOpenSection, hasPermission } from "@/shared/lib/roles";
import { DEMO_MODE } from "@/shared/api/request";
import { ComponentPanel } from "@/features/equipment/ComponentPanel";
import {
  extractScheduleProvenance,
  ProvisionalBadge,
  ProvisionalOriginNotice,
} from "@/features/equipment/ProvisionalOrigin";
import { JourneySteps, type JourneyStep } from "@/shared/ui/JourneySteps";
import { EquipmentEditor } from "@/pages/ServiceSettingsPage";
import {
  EquipmentStateBadge,
  OriginBadge,
} from "@/shared/ui/StatusBadge";

export function EquipmentDetailPage() {
  const formatDateTime=useSiteDateTime();
  const { profile } = useSession();
  const canCompare = canOpenSection(profile?.role, "comparisons");
  const mayEdit = !DEMO_MODE && hasPermission(profile, "edit_equipment");
  const tasksPath = profile?.role === "executor" ? "/executor" : canOpenSection(profile?.role, "tasks") ? "/tasks" : null;
  const { equipmentId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [refresh, setRefresh] = useState(0);
  const [editingPassport, setEditingPassport] = useState(false);
  const query = useApiQuery(
    () => maintenanceApi.getEquipment(equipmentId),
    [equipmentId, refresh],
    undefined,
    `equipment-detail:${equipmentId}`,
  );

  if (query.status === "loading") {
    return <LoadingState label="Загрузка карточки оборудования" />;
  }

  if (query.status === "error") {
    return (
      <ErrorState
        description={query.error}
        action={
          <Link to="/equipment" className={buttonClassName("secondary")}>
            Вернуться в реестр
          </Link>
        }
      />
    );
  }

  const { equipment, history } = query.data;
  const executor = profile?.role === "executor";
  const passport = <Card>
    <CardHeader
      title="Паспорт оборудования"
      action={mayEdit ? <Button type="button" variant="secondary" onClick={() => setEditingPassport(true)}>Редактировать</Button> : undefined}
    />
    <InfoList className="grid gap-x-6 gap-y-5 p-5 sm:grid-cols-2 sm:p-6">
      <InfoItem label="Тип" value={equipment.equipmentType} />
      <InfoItem label="Инвентарный номер" value={equipment.inventoryCode} mono/>
      <InfoItem label="Расположение" value={equipment.location} />
      <InfoItem label="Ввод в эксплуатацию" value={formatDate(equipment.commissionedOn)} />
      <InfoItem label="Последнее принятое ТО" value={formatDateTime(equipment.lastServiceAt)} />
      <InfoItem label="Следующий срок" value={formatDate(equipment.nextDueDate)} />
    </InfoList>
  </Card>;
  const historyPanel = <Card>
    <CardHeader title="Принятая история" description="Решения и даты по принятым работам."/>
    {history.length ? <ol className="divide-y divide-line">
      {history.map(event=><li key={event.id} className="flex gap-4 px-5 py-4 sm:px-6">
        <Icon name="check" size={16} className="mt-1 shrink-0 text-accent"/>
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-ink">{event.operation}</p>
          <p className="mt-1 text-sm text-muted">{event.taskCode} · проверил {event.engineer} · Выполнено {formatDateTime(event.performedAt)}</p>
          <p className="mt-1 text-sm text-muted">Принято {formatDateTime(event.acceptedAt)}
            {event.runtimeHours !== null ? ` · наработка ${event.runtimeHours} ч` : ""}
          </p>
        </div>
      </li>)}
    </ol> : <p className="px-5 py-8 text-sm text-muted">Принятых событий обслуживания ещё нет.</p>}
  </Card>;
  const steps: JourneyStep[] = [
    {id:"service",title:"Обслуживание",content:()=><div className="fr-work-grid">
      <div className="space-y-5">
        <Card className="p-5"><h2 className="font-semibold">Ближайшее обслуживание</h2><p className="mt-2 text-muted">{formatDate(equipment.nextDueDate)}</p>
          {equipment.activeOperation&&<p className="mt-2">{equipment.activeOperation}</p>}
        </Card>
        <EquipmentOperations equipmentId={equipmentId}/>
      </div>
      {passport}
    </div>},
    {id:"passport",title:"Паспорт",content:()=>passport},
    {id:"history",title:"История",content:()=>historyPanel},
    ...(!DEMO_MODE ? [{id:"components",title:"Детали",content:()=><ComponentPanel equipmentId={equipmentId}/>}]:[]),
  ];

  return (
    <div className="space-y-6">
      <Link
        to="/equipment"
        className="inline-flex items-center gap-2 text-sm font-semibold text-muted hover:text-ink"
      >
        <Icon name="back" size={18} />
        Реестр оборудования
      </Link>

      <PageHeader
        title={equipment.name}
        description={`${equipment.equipmentType} · ${equipment.location}`}
        actions={
          <>
            {mayEdit && (
              <Button type="button" variant="secondary" onClick={() => setEditingPassport(true)}>
                Редактировать
              </Button>
            )}
            {canCompare && <Link
              to={`/comparisons?equipment=${encodeURIComponent(equipmentId)}`}
              className={buttonClassName("secondary")}
            >
              Сравнить прогнозы
            </Link>}
            {tasksPath && <Link to={`${tasksPath}?equipment=${encodeURIComponent(equipmentId)}`} className={buttonClassName("primary")}>
              {profile?.role === "executor" ? "Мои задания" : "Очередь заданий"}
            </Link>}
          </>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <EquipmentStateBadge state={equipment.state} />
        <OriginBadge origin={equipment.dataOrigin} />
        {equipment.assetKind === "zone" && (
          <span className="rounded-full border border-line bg-white/[0.04] px-2.5 py-0.5 text-xs text-muted">
            Зона обслуживания
          </span>
        )}
        {equipment.assetKind === "equipment" && (
          <span className="rounded-full border border-accent/30 bg-accent/10 px-2.5 py-0.5 text-xs text-accent">
            Оборудование
          </span>
        )}
        {equipment.inventoryStatus === "provisional_from_schedule" && (
          <ProvisionalBadge />
        )}
        <span className="text-xs text-muted">
          Ревизия {equipment.revision} · {equipment.siteName}
        </span>
      </div>

      <ProvisionalOriginNotice provenance={extractScheduleProvenance(equipment)} />

      <JourneySteps key={equipmentId} label="Карточка оборудования" steps={steps} numbered={false}
        value={params.get("view")??(executor?"passport":"service")}
        onChange={view=>setParams(previous=>{const next=new URLSearchParams(previous);next.set("view",view);return next;})}/>
      <Disclosure title="Дефекты и обращения по оборудованию"><IncidentWorkspace equipmentId={equipmentId}/></Disclosure>
      {mayEdit && (
        <EquipmentPassportEditModal
          equipmentId={equipmentId}
          open={editingPassport}
          onClose={() => setEditingPassport(false)}
          onSaved={() => {
            setEditingPassport(false);
            setRefresh((v) => v + 1);
          }}
        />
      )}
    </div>
  );
}

function EquipmentPassportEditModal({
  equipmentId,
  open,
  onClose,
  onSaved,
}: {
  equipmentId: string;
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const editQuery = useApiQuery(
    () =>
      open
        ? Promise.all([managementApi.catalog(), managementApi.getEquipment(equipmentId)])
        : Promise.resolve(null),
    [equipmentId, open],
  );

  return (
    <Modal
      open={open}
      title="Редактировать паспорт оборудования"
      description="Изменение инвентарного номера, названия, системы, расположения, даты ввода и состояния."
      onClose={onClose}
    >
      {editQuery.status === "loading" && <LoadingState label="Загрузка параметров оборудования" />}
      {editQuery.status === "error" && <ErrorState description={editQuery.error} />}
      {editQuery.status === "success" && editQuery.data && (
        <div className="space-y-4">
          <ProvisionalOriginNotice provenance={extractScheduleProvenance(editQuery.data[1])} compact />
          <EquipmentEditor
            key={editQuery.data[1].revision}
            initial={editQuery.data[1]}
            catalog={editQuery.data[0]}
            mayEdit
            onSaved={() => onSaved()}
          />
        </div>
      )}
    </Modal>
  );
}
