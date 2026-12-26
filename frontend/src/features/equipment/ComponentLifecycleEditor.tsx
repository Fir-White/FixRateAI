import {useRef,useState} from 'react';
import {registryApi} from '@/shared/api/registry';
import {ApiError} from '@/shared/api/request';
import type {ComponentInput,InstalledComponent} from '@/shared/types/registry';
import {Button} from '@/shared/ui/Button';
import {Card,CardHeader} from '@/shared/ui/Card';
import {FieldCaption,Input,Select} from '@/shared/ui/Form';
import {Callout} from '@/shared/ui/Callout';
import {buildLifecycleAttempt,useLifecycleDraft,type LifecycleTarget,type LifecycleAttempt} from './componentLifecycleDraft';
import {serializeComponentForm,type ComponentForm} from './componentLifecycleForm';

interface Props {
  initial:ComponentInput;target:LifecycleTarget & {kind:'install'|'replace'};scope:string;equipmentId:string;today:string;removed?:boolean;
  onSaved:()=>void;onCancel:()=>void;
  onPendingChange?:(pending:boolean)=>void;
  blocked?:boolean;
}
export function ComponentLifecycleEditor({initial,target,scope,equipmentId,today,removed=false,blocked=false,onSaved,onCancel,onPendingChange}:Props) {
  const {value,setValue,clear,warning}=useLifecycleDraft(scope,target,initial);
  const form=value.form,pending=!!value.attempt;
  const [busy,setBusy]=useState(false),active=useRef(false),uncertain=useRef(pending);
  const [error,setError]=useState(''),[fresh,setFresh]=useState<InstalledComponent|null>(null);
  const [discard,setDiscard]=useState(false);
  const missingSource=removed||fresh?.removed_on!=null,replace=target.kind==='replace';
  const parsed=serializeComponentForm(form,target.kind);
  const change=(key:keyof ComponentForm,next:string)=>{
    if(active.current||pending||blocked)return;
    setValue({...value,form:{...form,[key]:next}});
  };
  const execute=async(attempt:LifecycleAttempt)=>{
    if(active.current||blocked&&!pending)return;
    active.current=true;setBusy(true);setError('');setValue({...value,attempt});onPendingChange?.(true);
    try{
      if(attempt.kind==='install')await registryApi.install(attempt.targetId,attempt.body);
      else if(attempt.kind==='replace')await registryApi.replace(attempt.targetId,attempt.body);
      else throw new Error('Неверный тип команды установки или замены');
      uncertain.current=false;clear();onPendingChange?.(false);onSaved();
    }catch(failure){
      const definite=failure instanceof ApiError&&failure.status>=400&&failure.status<500&&failure.status!==408;
      if(!definite||uncertain.current)uncertain.current=true;
      else {setValue({...value,attempt:null});onPendingChange?.(false);}
      setError(failure instanceof Error?failure.message:'Не удалось сохранить деталь');
    }finally{active.current=false;setBusy(false);}
  };
  const reread=async()=>{
    if(active.current||pending||blocked)return;
    active.current=true;setBusy(true);setError('');
    try{
      const rows=await registryApi.components(equipmentId),current=rows.find(row=>row.component_id===target.id);
      if(!current)throw new Error('Исходная деталь больше недоступна. Ввод сохранён; проверьте реестр и историю.');
      setFresh(current);
    }catch(failure){setError(failure instanceof Error?failure.message:'Не удалось перечитать деталь');}
    finally{active.current=false;setBusy(false);}
  };
  const field=(key:keyof ComponentForm,label:string,options:{date?:boolean;numeric?:boolean;required?:boolean}={})=><label className="space-y-1 text-sm">
    <FieldCaption>{label}</FieldCaption><Input aria-label={label} type={options.date?'date':'text'} inputMode={options.numeric?'decimal':undefined}
      max={key==='installedOn'?today:undefined} required={options.required} value={String(form[key])} onChange={e=>change(key,e.target.value)}/>
    {parsed.errors[key]&&<span className="block text-sm text-danger">{parsed.errors[key]}</span>}
  </label>;
  return <Card><CardHeader title={replace?'Новая деталь для замены':'Установленная деталь'}/>
    <form className="space-y-4 p-5" onSubmit={e=>{
      e.preventDefault();if(busy||pending||missingSource||blocked||!parsed.definition)return;
      const attempt=buildLifecycleAttempt(form,target,crypto.randomUUID());if(attempt)void execute(attempt);
    }}>
      <p className="text-sm text-muted">{replace?'Будет снят прежний экземпляр и установлен новый. История, показания и фотографии прежнего сохраняются. Норматив и опора новой детали не наследуются.':'Создаётся физический экземпляр детали. Начальная наработка не выводится из календарного срока.'}</p>
      {warning&&<Callout tone="danger">{warning}</Callout>}
      {missingSource&&<Callout>Исходная деталь уже снята. Сохранённый ввод доступен для проверки; новая замена запрещена.
        {pending?' Можно только повторить прежнюю команду с тем же ключом.':''}</Callout>}
      {blocked&&!pending&&<Callout>Сначала разрешите результат другой команды этой детали. Ввод сохранён, новая операция и согласование ревизии пока недоступны.</Callout>}
      <fieldset disabled={busy||pending||missingSource||blocked} className="grid gap-4 sm:grid-cols-2">
        {field('position','Позиция в оборудовании',{required:true})}{field('name','Название детали',{required:true})}
        {field('partNumber','Артикул детали')}{field('serialNumber','Серийный номер детали')}
        {field('installedOn',replace?'Дата замены':'Дата установки',{date:true,required:true})}
        {replace&&field('reason','Причина замены',{required:true})}
        <label className="space-y-1 text-sm"><FieldCaption>Единица наработки</FieldCaption><Select aria-label="Единица наработки" value={form.usageUnit} onChange={e=>change('usageUnit',e.target.value)}>
          <option value="hour">Часы</option><option value="cycle">Циклы</option><option value="km">Километры</option>
        </Select></label>
        {field('initialUsage','Наработка при установке',{numeric:true,required:true})}
        <label className="space-y-1 text-sm"><FieldCaption>Учёт ресурса новой детали</FieldCaption><Select aria-label="Учёт ресурса новой детали" value={form.mode} onChange={e=>change('mode',e.target.value)}>
          <option value="meter">По наработке</option><option value="calendar">Календарный</option>
        </Select></label>
        {form.mode==='meter'?field('limit','Норматив ресурса, если известен',{numeric:true}):<>
          {field('count','Срок ресурса новой детали',{numeric:true,required:true})}
          <label className="space-y-1 text-sm"><FieldCaption>Единица срока новой детали</FieldCaption><Select aria-label="Единица срока новой детали" value={form.calendarUnit} onChange={e=>change('calendarUnit',e.target.value)}>
            <option value="">Выберите единицу</option><option value="month">Календарные месяцы</option><option value="year">Календарные годы</option>
          </Select></label>
          {field('anchor','Опорная дата новой детали',{date:true})}
          <label className="space-y-1 text-sm"><FieldCaption>Конец месяца для новой детали</FieldCaption><Select aria-label="Конец месяца для новой детали" value={form.edge} onChange={e=>change('edge',e.target.value)}>
            <option value="">Выберите правило</option><option value="clip">Последний день, если числа нет</option><option value="same_day">Только исходное число</option>
          </Select></label>
          <p className="text-sm text-muted sm:col-span-2">Без явной опоры дата исчерпания неизвестна. Дата установки или замены не подставляется в календарный ресурс.</p>
        </>}
        {field('basis','Источник норматива ресурса',{required:form.mode==='calendar'||!!form.limit})}
      </fieldset>
      {error&&<p role="alert">{error}</p>}
      {pending&&<Callout>Результат команды неизвестен. Весь ввод, дата, исходная ревизия и ключ сохранены; новый payload не отправляется.
        <Button type="button" disabled={busy} onClick={()=>{if(value.attempt)void execute(value.attempt);}}>{replace?'Повторить ту же замену':'Повторить ту же установку'}</Button>
      </Callout>}
      {!pending&&replace&&<div className="space-y-2">
        <p className="text-sm text-muted">Ввод связан с исходной редакцией {form.baseRevision}. Он не переносится на свежую редакцию автоматически.</p>
        <Button type="button" variant="secondary" disabled={busy||blocked} onClick={()=>void reread()}>Перечитать исходную деталь</Button>
        {fresh&&!fresh.removed_on&&<Callout>Прочитана редакция {fresh.revision}: {fresh.name}, текущая наработка {fresh.current_usage}.
          Новый экземпляр и причина замены остаются вашим вводом.
          <Button type="button" disabled={busy||blocked} onClick={()=>{if(blocked)return;setValue({...value,form:{...form,baseRevision:fresh.revision}});setFresh(null);}}>Согласовать замену с редакцией {fresh.revision}</Button>
        </Callout>}
      </div>}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={busy||pending||missingSource||blocked||!parsed.definition}>Сохранить деталь</Button>
        <Button type="button" variant="secondary" disabled={busy||pending} onClick={onCancel}>Закрыть, сохранив ввод</Button>
        <Button type="button" variant="ghost" disabled={busy||pending} onClick={()=>setDiscard(true)}>Очистить ввод</Button>
      </div>
      {discard&&!pending&&<Callout>Локальный ввод будет удалён. Серверные экземпляры и история не изменятся.
        <Button type="button" disabled={busy} onClick={()=>{clear();setDiscard(false);setError('');}}>Удалить только локальный ввод</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={()=>setDiscard(false)}>Продолжить ввод</Button>
      </Callout>}
    </form>
  </Card>;
}
