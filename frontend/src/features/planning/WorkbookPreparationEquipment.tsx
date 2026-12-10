import { lazy, Suspense, useRef, useState } from 'react';
import { managementApi } from '@/shared/api/management';
import { todayAt } from '@/shared/lib/format';
import { hasPermission } from '@/shared/lib/roles';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import type { EquipmentRecord, ManagementCatalog, ServiceConfiguration } from '@/shared/types/management';
import { systemGroups, type SystemGroup } from '@/shared/types/registry';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { FormField, Input, Select } from '@/shared/ui/Form';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import type {PreparationSourceContext} from '@/shared/api/workbooks';
import {sourceProposal,WorkbookPreparationSource} from './WorkbookPreparationSource';

const ServiceEditor=lazy(()=>import('@/pages/ServiceSettingsPage').then(module=>({default:module.ServiceEditor})));

export function WorkbookPreparationEquipment({onCancel,onSaved,onBusy,sourceContext}:{
  onCancel:()=>void; onSaved:(assetCode:string)=>void; onBusy:(value:boolean)=>void;sourceContext?:PreparationSourceContext;
}) {
  const catalog=useApiQuery(managementApi.catalog,[],undefined,'workbook-preparation-equipment-catalog');
  if(catalog.status==='loading')return <LoadingState label="Загружаем инженерные системы"/>;
  if(catalog.status==='error')return <ErrorState description={catalog.error} action={<Button onClick={onCancel}>К настройкам</Button>}/>;
  return <EquipmentForm catalog={catalog.data} sourceContext={sourceContext} onCancel={onCancel} onSaved={onSaved} onBusy={onBusy}/>;
}

function EquipmentForm({catalog,onCancel,onSaved,onBusy,sourceContext}:{
  catalog:ManagementCatalog; onCancel:()=>void; onSaved:(assetCode:string)=>void; onBusy:(value:boolean)=>void;sourceContext?:PreparationSourceContext;
}) {
  const {profile}=useSession();
  const canCreateSystem=hasPermission(profile,'site_access');
  const canCreateEquipment=hasPermission(profile,'edit_equipment');
  const canEditService=hasPermission(profile,'edit_service');
  const canPublishService=hasPermission(profile,'approve_service');
  const [systems,setSystems]=useState(catalog.systems);
  const [systemId,setSystemId]=useState(systems.length?'':canCreateSystem?'new':'');
  const [group,setGroup]=useState<SystemGroup|''>('');
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [saved,setSaved]=useState<EquipmentRecord|null>(null);
  const [configure,setConfigure]=useState(false);
  const [configureOpened,setConfigureOpened]=useState(false);
  const [serviceDraft,setServiceDraft]=useState<ServiceConfiguration|null>(null);
  const sending=useRef(false);
  function complete() {
    if(saved)onSaved(saved.asset_code);
  }
  if(!canCreateEquipment)return <ErrorState title="Создание оборудования недоступно" description="Для выбранной роли доступна работа с существующими привязками."
    action={<Button onClick={onCancel}>К настройкам</Button>}/>;

  if(saved)return <div className="workbook-preparation__body">
    {configureOpened&&<div hidden={!configure} inert={!configure}><Suspense fallback={<LoadingState label="Открываем форму регламента"/>}>
    <ServiceEditor key={serviceDraft?.revision??'new'} initial={serviceDraft} sourceContext={sourceContext} today={todayAt(profile?.timezone??'Asia/Yekaterinburg')} catalog={catalog}
      systemId={saved.system_id} mayPublish={canPublishService} onClose={()=>setConfigure(false)}
      onSave={async data=>{
        onBusy(true);
        let enabled=false;
        try {
          const service=await managementApi.saveService(saved.equipment_id,data,serviceDraft?.binding_id);
          enabled=service.enabled;
          setServiceDraft(service);setConfigure(false);
        } finally {onBusy(false);}
        if(enabled)complete();
      }}/>
  </Suspense></div>}
    <div hidden={configure} inert={configure} className="space-y-3">
    <Callout tone="success">Оборудование «{saved.name}» добавлено на текущий объект.</Callout>
    <p className="text-sm text-muted">{serviceDraft?.enabled?'Регламент утверждён. Вернитесь к сопоставлению и явно выберите нужные строки.':serviceDraft?'Черновик регламента сохранён. Утвердите его, чтобы сопоставить работы с новой единицей.':
      'Для сопоставления работ с новой единицей нужен действующий регламент.'}</p>
    <div className="flex flex-wrap gap-2">
      {canEditService&&<Button onClick={()=>{setConfigureOpened(true);setConfigure(true);}}>{serviceDraft?.enabled?'Открыть регламент ТО':serviceDraft?'Открыть черновик ТО':'Настроить операцию ТО'}</Button>}
      <Button variant="secondary" onClick={complete}>К сопоставлению</Button>
    </div>
    </div>
  </div>;

  return <form className="workbook-preparation__body" onSubmit={async event=>{
    event.preventDefault();
    if(sending.current||!confirmed||!systemId)return;
    const fields=new FormData(event.currentTarget);
    const input=(key:string)=>String(fields.get(key)??'').trim();
    const name=input('equipment_name'),assetCode=input('asset_code');
    if(!name||!assetCode) {
      setError('Заполните название и инвентарный номер.');
      return;
    }
    sending.current=true;
    setError('');setBusy(true);onBusy(true);
    try {
      let chosen=systemId;
      if(chosen==='new'&&canCreateSystem) {
        const code=input('system_code'),systemName=input('system_name');
        if(!code||!systemName||!group)throw new Error('Заполните код, название и группу новой системы.');
        const created=await managementApi.createReference('systems',{code,name:systemName,system_group:group});
        chosen=created.id;
        setSystemId(chosen);
        setSystems(items=>[...items,{id:chosen,code,name:systemName,system_group:group}]);
      }
      setSaved(await managementApi.saveEquipment({
        system_id:chosen,equipment_type_id:null,parent_equipment_id:null,asset_code:assetCode,name,
        serial_number:null,commissioned_on:null,location:input('location')||null,status:'active',
        data_origin:fields.has('test')?'synthetic_demo':'customer',
      }));
    } catch(cause) {
      setError(cause instanceof Error?cause.message:'Не удалось создать оборудование.');
    } finally {
      sending.current=false;
      setBusy(false);onBusy(false);
    }
  }}>
    {sourceContext?<WorkbookPreparationSource source={sourceContext}/>:<Callout>Чтобы предложить сведения из Excel, вернитесь к сопоставлению и выберите «Добавить оборудование» у нужной исходной строки.</Callout>}
    {error&&<div role="alert"><Callout tone="warning">{error}</Callout></div>}
    <fieldset disabled={busy} className="workbook-preparation__block">
      <legend>Новое оборудование</legend>
      <div className="workbook-preparation__fields">
        <FormField label="Инвентарный номер"><Input name="asset_code" maxLength={128} required/></FormField>
        <FormField label="Название оборудования"><Input name="equipment_name" maxLength={256} required/></FormField>
        <FormField label="Помещение или место установки"><Input name="location" defaultValue={sourceProposal(sourceContext,'room')} maxLength={256}/></FormField>
        <FormField label="Инженерная система"><Select required value={systemId} onChange={event=>setSystemId(event.target.value)}>
          <option value="">Выберите систему</option>{systems.map(item=><option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}
          {canCreateSystem&&<option value="new">Создать инженерную систему</option>}
        </Select></FormField>
        {systemId==='new'&&<>
          <FormField label="Код новой системы"><Input name="system_code" required maxLength={80}/></FormField>
          <FormField label="Название новой системы"><Input name="system_name" required maxLength={256}/></FormField>
          <FormField label="Группа новой системы"><Select required value={group} onChange={event=>setGroup(event.target.value as SystemGroup)}>
            <option value="">Выберите группу</option>{Object.entries(systemGroups).map(([key,name])=><option key={key} value={key}>{name}</option>)}
          </Select></FormField>
        </>}
      </div>
      <label className="workbook-preparation__check"><input type="checkbox" name="test"/>Тестовое оборудование</label>
      <label className="workbook-preparation__check"><input type="checkbox" checked={confirmed}
        onChange={event=>setConfirmed(event.target.checked)}/>Подтверждаю добавление оборудования в реестр текущего объекта</label>
    </fieldset>
    <div className="flex flex-wrap gap-2">
      <Button type="submit" disabled={busy||!confirmed||!systemId}>{busy?'Добавляем…':'Добавить в реестр'}</Button>
      <Button variant="secondary" disabled={busy} onClick={onCancel}>К сопоставлению</Button>
    </div>
  </form>;
}
