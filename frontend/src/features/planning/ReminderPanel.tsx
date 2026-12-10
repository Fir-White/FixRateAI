import {useRef,useState} from 'react';
import {remindersApi,type ReminderCommand,type ReminderData} from '@/shared/api/reminders';
import {ApiError} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {formatDate} from '@/shared/lib/format';
import {Button} from '@/shared/ui/Button';
import {FormField,Input,Select} from '@/shared/ui/Form';
import {Callout} from '@/shared/ui/Callout';
import {ErrorState,LoadingState} from '@/shared/ui/States';

interface Props {scope:string;mayWrite:boolean;componentId?:string;sheetId?:string;sheetLabel?:string}
interface Form {enabled:boolean;recipient:string;sheet:string;lead:string;day:string;edge:string;confirmed:boolean}
interface Draft {form:Form;revision:number;attempt:ReminderCommand|null}
const uuid=(value:unknown):value is string=>typeof value==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
const integer=(value:string,max:number)=>/^[0-9]+$/.test(value)&&Number.isSafeInteger(Number(value))&&Number(value)<=max;
function command(form:Form,revision:number,component:boolean):Omit<ReminderCommand,'idempotency_key'>|null {
  if(form.recipient&&!uuid(form.recipient)||form.sheet&&!uuid(form.sheet))return null;
  if(component&&(form.lead!==''&&!integer(form.lead,1200)||form.day!==''&&(!integer(form.day,31)||Number(form.day)<1)||!['','clip','same_day'].includes(form.edge)))return null;
  if(component&&!!form.day!==!!form.edge)return null;
  if(form.enabled&&(!form.recipient||(component?(form.lead===''||!form.day||!form.edge):!form.sheet)))return null;
  return {expected_revision:revision,enabled:form.enabled,recipient_user_id:form.recipient||null,
    ...(component?{lead_time_months:form.lead===''?null:Number(form.lead),
      reminder_day:form.day?{day:Number(form.day),month_end_rule:form.edge as 'clip'|'same_day'}:null}:{sheet_id:form.sheet||null})};
}
function validDraft(value:unknown,component:boolean):value is Draft {
  if(!value||typeof value!=='object')return false;
  const row=value as Draft,f=row.form;
  if(!f||typeof f.enabled!=='boolean'||typeof f.confirmed!=='boolean'||!['recipient','sheet','lead','day','edge'].every(k=>typeof f[k as keyof Form]==='string')
    ||!Number.isSafeInteger(row.revision)||row.revision<0)return false;
  if(row.attempt===null)return true;
  const body=row.attempt;
  if(!body||!uuid(body.idempotency_key)||body.expected_revision!==row.revision)return false;
  const expected=command(f,row.revision,component);
  return !!expected&&Object.keys(body).length===Object.keys(expected).length+1
    &&Object.entries(expected).every(([key,v])=>JSON.stringify(v)===JSON.stringify(body[key as keyof ReminderCommand]));
}

export function ReminderPanel(props:Props) {
  const [refresh,setRefresh]=useState(0);
  const query=useApiQuery(()=>remindersApi.read(props.componentId),[props.componentId,refresh]);
  return <details className="space-y-3 border-t border-line pt-4">
    <summary className="cursor-pointer font-semibold">Напоминания{props.componentId?' о календарной замене':' по ведомости'}</summary>
    <p className="text-sm text-muted">Только уведомление в системе, не заказ и не автоматическая замена. Дата и получатель задаются явно.</p>
    {query.status==='loading'&&<LoadingState/>}
    {query.status==='error'&&<ErrorState description={query.error} action={<Button variant="secondary" onClick={()=>setRefresh(n=>n+1)}>Повторить настройку</Button>}/>}
    {query.data&&<Settings key={`${props.scope}:${props.componentId??'procurement'}`} {...props} data={query.data} current={query.status==='success'}/>}
  </details>;
}
function Settings({data,current,...props}:Props&{data:ReminderData;current:boolean}) {
  const [latest,setLatest]=useState(data);
  const key=`fixrate.reminder-draft.v1:${props.scope}:${props.componentId??'procurement'}`;
  const [restored]=useState(()=>{
    const saved=data.settings;
    const fallback:Draft={form:{enabled:saved.enabled,recipient:saved.recipient_user_id??'',sheet:saved.sheet_id??'',
      lead:saved.lead_time_months==null?'':String(saved.lead_time_months),day:saved.reminder_day?String(saved.reminder_day.day):'',
      edge:saved.reminder_day?.month_end_rule??'',confirmed:false},revision:saved.revision,attempt:null};
    try {
      const raw=sessionStorage.getItem(key);
      if(raw&&raw.length<=16000) {
        const draft:unknown=JSON.parse(raw);
        if(validDraft(draft,!!props.componentId))return {draft:{...draft,form:{...draft.form,confirmed:false}},warning:''};
      }
      return {draft:fallback,warning:raw?'Повреждённый локальный ввод не восстановлен. Проверьте актуальную настройку.':''};
    }catch{return {draft:fallback,warning:'Локальное сохранение недоступно. Не обновляйте страницу до подтверждения сервера.'};}
  });
  const [draft,setDraft]=useState(restored.draft),[warning,setWarning]=useState(restored.warning);
  const [busy,setBusy]=useState(false),active=useRef(false),uncertain=useRef(!!restored.draft.attempt);
  const [error,setError]=useState(''),[saved,setSaved]=useState(false);
  const [reviewedRevision,setReviewedRevision]=useState<number|null>(null);
  const form=draft.form,pending=!!draft.attempt;
  const store=(next:Draft)=>{
    try{sessionStorage.setItem(key,JSON.stringify(next));setWarning('');}
    catch{setWarning('Не удалось сохранить ввод в браузере. Не обновляйте страницу.');}
    setDraft(next);
  };
  const change=(patch:Partial<Form>)=>{if(pending||active.current)return;store({...draft,form:{...form,...patch,confirmed:false}});setSaved(false);};
  const execute=async(body:ReminderCommand)=>{
    if(active.current)return;
    active.current=true;setBusy(true);setError('');setSaved(false);
    store({...draft,attempt:body});
    try{
      const result=await remindersApi.save(props.componentId,body);
      setLatest(result);
      setReviewedRevision(null);
      uncertain.current=false;store({...draft,revision:result.settings.revision,attempt:null,form:{...form,confirmed:false}});setSaved(true);
    }catch(failure){
      const definite=failure instanceof ApiError&&failure.status>=400&&failure.status<500&&failure.status!==408;
      if(!definite||uncertain.current)uncertain.current=true;
      else store({...draft,attempt:null,form:{...form,confirmed:false}});
      setError(failure instanceof Error?failure.message:'Не удалось сохранить настройку');
    }finally{active.current=false;setBusy(false);}
  };
  const reread=async()=>{
    if(active.current||pending)return;
    active.current=true;setBusy(true);setError('');setReviewedRevision(null);
    try{const result=await remindersApi.read(props.componentId);setLatest(result);setReviewedRevision(result.settings.revision);}
    catch(failure){setError(failure instanceof Error?failure.message:'Не удалось перечитать настройку');}
    finally{active.current=false;setBusy(false);}
  };
  const parsed=command(form,draft.revision,!!props.componentId);
  return <div className="space-y-3">
    <p>{latest.settings.enabled?'Напоминания включены':'Напоминания отключены'}</p>
    {!props.componentId&&<p className="text-sm">Выбранная сохранённая ведомость: {latest.context?`${latest.context.title} · версия ${latest.context.plan_revision}`:'не выбрана'}.
      На объекте используется только одна ведомость, альтернативы не суммируются.</p>}
    {latest.estimate&&<p className="text-sm">Исчерпание: {latest.estimate.target_on?formatDate(latest.estimate.target_on):'дата неизвестна'}.
      {latest.estimate.reminder_on?` Напоминание: ${formatDate(latest.estimate.reminder_on)}.`:' Дата напоминания неизвестна: проверьте опору ресурса и явное правило даты.'}</p>}
    {props.mayWrite?<form className="space-y-3" onSubmit={e=>{e.preventDefault();if(parsed&&form.confirmed&&current&&!pending&&!busy)void execute({...parsed,idempotency_key:crypto.randomUUID()});}}>
      {warning&&<Callout tone="danger">{warning}</Callout>}
      <fieldset disabled={busy||pending||!current} className="grid gap-3 sm:grid-cols-2">
        <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={form.enabled} onChange={e=>change({enabled:e.target.checked})}/>Включить напоминания</label>
        <FormField label="Получатель напоминаний"><Select value={form.recipient} onChange={e=>change({recipient:e.target.value})}>
          <option value="">Выберите действующего ГИ</option>
          {latest.recipients.map(person=><option key={person.user_id} value={person.user_id}>{person.full_name}</option>)}
        </Select></FormField>
        {!props.componentId?<div className="space-y-2 sm:col-span-2"><p>Ввод: {form.sheet===props.sheetId?props.sheetLabel:form.sheet?'Ранее выбранная ведомость':'ведомость не выбрана'}.</p>
          <Button type="button" variant="secondary" disabled={!props.sheetId} onClick={()=>change({sheet:props.sheetId??''})}>Выбрать эту ведомость</Button></div>:<>
          <FormField label="Опережение, календарных месяцев"><Input inputMode="numeric" value={form.lead} onChange={e=>change({lead:e.target.value})}/></FormField>
          <FormField label="День месяца напоминания"><Input inputMode="numeric" value={form.day} onChange={e=>change({day:e.target.value})}/></FormField>
          <FormField label="Конец месяца для напоминания"><Select value={form.edge} onChange={e=>change({edge:e.target.value})}>
            <option value="">Выберите правило</option><option value="clip">Последний день, если числа нет</option><option value="same_day">Только заданное число</option>
          </Select></FormField>
        </>}
        <label className="flex items-start gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={form.confirmed}
          onChange={e=>store({...draft,form:{...form,confirmed:e.target.checked}})}/>Подтверждаю настройку и получателя напоминаний</label>
      </fieldset>
      {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
      {pending&&<Callout>Ответ сервера не подтверждён. Повторяется только исходная настройка с прежним ключом.
        <Button type="button" disabled={busy||!current} onClick={()=>{if(draft.attempt)void execute(draft.attempt);}}>Повторить ту же настройку</Button></Callout>}
      {!pending&&<Button type="button" variant="secondary" disabled={busy||!current} onClick={()=>void reread()}>Перечитать настройку</Button>}
      {!pending&&reviewedRevision!==null&&<Callout>
        Прочитана редакция {reviewedRevision}. Ваш ввод сохранён отдельно. Проверьте текущую ведомость, включение и получателя выше:
        сохранение вашего ввода заменит эту настройку, но не ведомость и не ППР.
        <Button type="button" variant="secondary" disabled={busy} onClick={()=>{
          store({...draft,revision:reviewedRevision,form:{...form,confirmed:false}});setReviewedRevision(null);setSaved(false);
        }}>Согласовать мой ввод с редакцией {reviewedRevision}</Button>
      </Callout>}
      <Button type="submit" disabled={!current||busy||pending||!parsed||!form.confirmed}>Сохранить настройку напоминаний</Button>
      {saved&&<p role="status" aria-label="Настройка напоминаний сохранена">Настройка напоминаний сохранена.</p>}
    </form>:<p className="text-sm text-muted">Настройку изменяет главный инженер. У вас доступ только для чтения.</p>}
  </div>;
}
