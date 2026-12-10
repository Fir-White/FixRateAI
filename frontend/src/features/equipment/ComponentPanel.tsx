import { useRef,useState } from 'react';
import { registryApi } from '@/shared/api/registry';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import { hasPermission } from '@/shared/lib/roles';
import { todayAt, formatDate } from '@/shared/lib/format';
import { Button } from '@/shared/ui/Button';
import { Card, CardHeader } from '@/shared/ui/Card';
import { FieldCaption, Input, Select } from '@/shared/ui/Form';
import { FileInput } from '@/shared/ui/FileInput';
import { Callout } from '@/shared/ui/Callout';
import { LoadingState, ErrorState } from '@/shared/ui/States';
import { usageUnits, type CalendarResourcePolicy,type ComponentResourceUpdate,type ComponentInput, type InstalledComponent } from '@/shared/types/registry';
import {ApiError} from '@/shared/api/request';
import { ComponentResourceEstimate } from './ComponentResourceEstimate';
import {ReminderPanel} from '@/features/planning/ReminderPanel';

const message = (error: unknown) => error instanceof Error ? error.message : 'Не удалось сохранить';
const blank = (day: string): ComponentInput => ({ position_code: '', name: '', installed_on: day, part_number: null, serial_number: null, usage_unit: 'hour', initial_usage: '', resource_limit: null, resource_basis: null });

export function ComponentPanel({equipmentId, onChanged}: {equipmentId: string; onChanged?: () => void}) {
  const {profile}=useSession();
  return <ScopedComponentPanel key={`${profile?.userId}:${profile?.siteId}:${profile?.role}:${equipmentId}`} equipmentId={equipmentId} onChanged={onChanged}/>;
}

function ScopedComponentPanel({equipmentId,onChanged}:{equipmentId:string;onChanged?:()=>void}) {
  const {profile} = useSession();
  const [refresh, setRefresh] = useState(0);
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState('');
  const query = useApiQuery(() => registryApi.components(equipmentId), [equipmentId, refresh]);
  const snapshot=useRef<InstalledComponent[]>([]);
  if(query.status==='success')snapshot.current=query.data;
  const mayEdit = hasPermission(profile,'edit_equipment');
  const saved = () => { setRefresh(n => n + 1); setAdding(false); setNotice('Изменения сохранены'); onChanged?.(); };
  const today = todayAt(profile?.timezone ?? 'Asia/Yekaterinburg');
  return <section aria-label="Детали и наработка" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">Детали и наработка</h2>{mayEdit && <Button variant="secondary" onClick={() => {setAdding(!adding); setNotice('');}}>Установить деталь</Button>}</div>
    {notice && <Callout tone="success">{notice}</Callout>}
    {adding && <ComponentEditor initial={blank(today)} onCancel={() => setAdding(false)} onSave={async value => {await registryApi.install(equipmentId, value); saved();}}/>}
    {query.status === 'loading' && <LoadingState/>}
    {query.status === 'error' && <ErrorState description={query.error}/>}
    {query.status === 'success' && !query.data.length && <Callout>Детали пока не внесены. Укажите установленную деталь и её известную наработку. Норматив ресурса можно добавить при установке, если есть источник.</Callout>}
    {snapshot.current.map(part=><fieldset key={part.component_id} disabled={query.status!=='success'} className="min-w-0">
      <PartCard part={part} mayEdit={mayEdit} mayRecord={profile?.role !== 'director'} today={today} onSaved={saved}/>
    </fieldset>)}
  </section>;
}

function ComponentEditor({initial, onSave, onCancel}: {initial: ComponentInput; onSave: (value: ComponentInput) => Promise<void>; onCancel: () => void}) {
  const [value, setValue] = useState(initial); const [busy, setBusy] = useState(false); const [error, setError] = useState('');
  const field = (key: keyof ComponentInput, label: string, type = 'text', required = false) => <label className="space-y-1 text-sm"><FieldCaption>{label}</FieldCaption><Input aria-label={label} type={type} required={required} value={value[key] ?? ''} step={type === 'number' ? '0.001' : undefined} min={type === 'number' ? 0 : undefined} onChange={e => setValue({...value, [key]: e.target.value || null})}/></label>;
  return <Card><CardHeader title="Установленная деталь"/><form className="space-y-4 p-5" onSubmit={async e => {e.preventDefault(); if(busy)return; setBusy(true); setError(''); try {await onSave(value);} catch(error){setError(message(error));} finally{setBusy(false);}}}>
    <fieldset disabled={busy} className="grid gap-4 sm:grid-cols-2">
      {field('position_code', 'Позиция в оборудовании', 'text', true)}{field('name', 'Название детали', 'text', true)}
      {field('part_number', 'Артикул детали')}{field('serial_number', 'Серийный номер детали')}{field('installed_on', 'Дата установки', 'date', true)}
      <label className="space-y-1 text-sm"><FieldCaption>Единица наработки</FieldCaption><Select aria-label="Единица наработки" value={value.usage_unit} onChange={e => setValue({...value, usage_unit: e.target.value as ComponentInput['usage_unit']})}><option value="hour">Часы</option><option value="cycle">Циклы</option><option value="km">Километры</option></Select></label>
      {field('initial_usage', 'Наработка при установке', 'number', true)}{field('resource_limit', 'Норматив ресурса, если известен', 'number')}{field('resource_basis', 'Источник норматива ресурса', 'text', value.resource_limit !== null)}
    </fieldset><p className="text-sm text-muted">Позиция обозначает место детали, например «Подшипник двигателя 1». Новое показание — суммарная наработка этой детали, включая начальное значение.</p>
    {error && <p role="alert">{error}</p>}<div className="flex flex-wrap gap-3"><Button type="submit" disabled={busy}>Сохранить деталь</Button><Button variant="ghost" type="button" disabled={busy} onClick={onCancel}>Отмена</Button></div>
  </form></Card>;
}

type PartAction = 'reading' | 'replace' | 'edit' | 'reminder';

function PartCard({part, mayEdit, mayRecord, today, onSaved}: {part: InstalledComponent; mayEdit: boolean; mayRecord: boolean; today: string; onSaved: () => void}) {
  const {profile}=useSession();
  const mayReadReminder=profile?.role==='chief_engineer'||profile?.role==='director';
  const [mode, setMode] = useState<PartAction | null>(null);
  const [opened, setOpened] = useState<Partial<Record<PartAction, true>>>({});
  const [replacementBase,setReplacementBase]=useState(part);
  const [reason, setReason] = useState(''); const [date, setDate] = useState(today);
  const unit = usageUnits[part.usage_unit];
  const calendar=part.calendar_resource,days='remaining_days' in part.normative_replacement?part.normative_replacement.remaining_days:null;
  const action = (kind: PartAction, label: string) => <Button variant={mode === kind ? 'secondary' : 'ghost'}
    aria-expanded={mode === kind} onClick={() => {
      if (!opened[kind]) {
        setOpened(previous => ({...previous, [kind]: true}));
        if(kind==='replace')setReplacementBase(part);
      }
      setMode(previous => previous === kind ? null : kind);
    }}>{label}</Button>;
  return <Card className="space-y-4 p-5"><div className="flex flex-wrap items-start justify-between gap-3"><div><h3 className="font-semibold">{part.name}</h3><p className="text-sm text-muted">{part.position_code} · {part.part_number || 'Без артикула'} · установлена {formatDate(part.installed_on)}</p></div><span className="text-sm">{part.removed_on ? `Снята ${formatDate(part.removed_on)}` : 'Установлена'}</span></div>
    <dl className="grid gap-3 sm:grid-cols-3"><div><dt className="text-xs text-muted">Наработка</dt><dd>{Number(part.current_usage).toLocaleString('ru-RU')} {unit}</dd></div><div><dt className="text-xs text-muted">Норматив ресурса</dt><dd>{calendar?`${calendar.count} календ. ${calendar.unit==='month'?'мес.':'лет'}`:part.resource_limit === null ? 'Не указан' : `${Number(part.resource_limit).toLocaleString('ru-RU')} ${unit}`}</dd></div><div><dt className="text-xs text-muted">Остаток ресурса</dt><dd className={part.resource_state === 'exhausted' ? 'text-danger' : ''}>{calendar?days==null?'Дата неизвестна':`${days} календ. дн.`:part.remaining_usage === null ? 'Нет норматива' : `${Number(part.remaining_usage).toLocaleString('ru-RU')} ${unit}`}</dd></div></dl>
    {calendar&&<p className="text-sm text-muted">Опора: {calendar.anchor_on?formatDate(calendar.anchor_on):'не указана'}. {calendar.month_end_rule==='clip'?'Отсутствующее число ограничивается концом целевого месяца.':'Без исходного числа в целевом месяце дата остаётся неизвестной.'} Календарный срок не переводится в часы эксплуатации.</p>}
    {part.resource_basis && <p className="text-xs text-muted">Источник: {part.resource_basis}</p>}
    <div className="space-y-1 border-t border-line pt-3 text-sm">
      <p><ComponentResourceEstimate estimate={part.normative_replacement}/></p>
      {calendar?<p className="text-muted">Оценка по явной календарной политике, не прогноз отказа и не автоматический наряд.</p>:part.normative_replacement.status === 'estimated' && <p className="text-muted">Оценка по двум последним показаниям, не прогноз отказа и не обязательный срок замены.</p>}
    </div>
    {part.removal_reason && <p className="text-sm">Причина снятия: {part.removal_reason}</p>}
    {!part.removed_on && <>
      <div className="flex flex-wrap gap-2">
        {mayRecord && action('reading', 'Внести наработку')}
        {mayEdit && action('edit', 'Параметры ресурса')}
        {mayEdit && action('replace', 'Заменить деталь')}
        {mayReadReminder && action('reminder', 'Напоминание о замене')}
      </div>
      {mayEdit && opened.edit && <div hidden={mode !== 'edit'}><ResourceForm part={part} onSaved={onSaved}/></div>}
      {mayRecord && opened.reading && <div hidden={mode !== 'reading'}><ReadingForm part={part} onSaved={onSaved}/></div>}
      {mayReadReminder&&opened.reminder&&<div hidden={mode!=='reminder'} inert={mode!=='reminder'}>
        <ReminderPanel scope={`${profile?.userId}:${profile?.siteId}:${profile?.role}`} mayWrite={profile?.role==='chief_engineer'} componentId={part.component_id}/>
      </div>}
      {mayEdit && opened.replace && <div hidden={mode !== 'replace'} className="space-y-3 border-t border-line pt-4"><label className="block text-sm"><FieldCaption>Дата замены</FieldCaption><Input aria-label="Дата замены" type="date" value={date} max={today} onChange={e => setDate(e.target.value)}/></label><label className="block text-sm"><FieldCaption>Причина замены</FieldCaption><Input aria-label="Причина замены" required value={reason} onChange={e => setReason(e.target.value)}/></label><ComponentEditor key={date} initial={{...blank(date), position_code: replacementBase.position_code, name: replacementBase.name, part_number: replacementBase.part_number, usage_unit: replacementBase.usage_unit, resource_limit: replacementBase.resource_limit, resource_basis: replacementBase.resource_basis}} onCancel={() => {setMode(null); setOpened(previous => ({...previous, replace: undefined})); setDate(today); setReason('');}} onSave={async replacement => {if(!reason.trim())throw new Error('Укажите причину замены'); await registryApi.replace(part.component_id, {expected_revision: replacementBase.revision, removed_on: date, reason, replacement}); onSaved();}}/></div>}
    </>}
    <details><summary className="cursor-pointer text-sm">История наработки · {part.readings.length}</summary><div className="mt-3 space-y-3">{part.readings.map(reading => <div key={reading.reading_id} className="border-t border-line pt-3 text-sm"><p>{new Date(reading.measured_at).toLocaleString('ru-RU')} · {Number(reading.usage_value).toLocaleString('ru-RU')} {unit}</p><p className="text-muted">{reading.note}</p>{reading.photo_url && <a href={reading.photo_url} target="_blank" rel="noreferrer" className="text-accent underline">Открыть фотографию показания</a>}</div>)}</div></details>
  </Card>;
}

function ResourceForm({part,onSaved}:{part:InstalledComponent;onSaved:()=>void}) {
  const [base,setBase]=useState(part),[replaceInput,setReplaceInput]=useState(false);
  const [limit,setLimit]=useState(part.resource_limit??'');const [basis,setBasis]=useState(part.resource_basis??'');const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const [mode,setMode]=useState<'meter'|'calendar'>(part.calendar_resource?'calendar':'meter');
  const [count,setCount]=useState(part.calendar_resource?String(part.calendar_resource.count):'');
  const [unit,setUnit]=useState<CalendarResourcePolicy['unit']|''>(part.calendar_resource?.unit??'');
  const [anchor,setAnchor]=useState(part.calendar_resource?.anchor_on??'');
  const [edge,setEdge]=useState<CalendarResourcePolicy['month_end_rule']|''>(part.calendar_resource?.month_end_rule??'');
  const [pending,setPending]=useState(false),active=useRef(false),uncertain=useRef(false),attempt=useRef<ComponentResourceUpdate|null>(null);
  const valid=mode==='meter'?(!limit||!!basis.trim()):/^[0-9]+$/.test(count)&&Number.isSafeInteger(Number(count))&&Number(count)>0&&!!unit&&!!edge&&!!basis.trim();
  const execute=async(body:ComponentResourceUpdate)=>{
    if(active.current)return;active.current=true;setBusy(true);setError('');
    try{const receipt=await registryApi.updateComponent(part.component_id,body);setBase(receipt);attempt.current=null;uncertain.current=false;setPending(false);onSaved();}
    catch(failure){const definite=failure instanceof ApiError&&failure.status>=400&&failure.status<500&&failure.status!==408;
      if(!definite||uncertain.current){attempt.current=body;uncertain.current=true;setPending(true);}setError(message(failure));}
    finally{active.current=false;setBusy(false);}
  };
  return <form className="space-y-3 border-t border-line pt-4" onSubmit={async event=>{
    event.preventDefault();if(busy||pending||!valid)return;
    const calendar:CalendarResourcePolicy|null=mode==='calendar'?{format_version:1,count:Number(count),unit:unit as CalendarResourcePolicy['unit'],anchor_on:anchor||null,month_end_rule:edge as CalendarResourcePolicy['month_end_rule']}:null;
    await execute({expected_revision:base.revision,name:base.name,part_number:base.part_number,serial_number:base.serial_number,
      resource_limit:mode==='meter'?limit||null:null,resource_basis:basis||null,calendar_resource:calendar,idempotency_key:crypto.randomUUID()});
  }}><fieldset disabled={busy||pending} className="grid gap-3 sm:grid-cols-2">
    <label className="text-sm"><FieldCaption>Учёт ресурса</FieldCaption><Select aria-label="Учёт ресурса" value={mode} onChange={e=>setMode(e.target.value as 'meter'|'calendar')}><option value="meter">По наработке</option><option value="calendar">Календарный</option></Select></label>
    {mode==='meter'?<label className="text-sm"><FieldCaption>Норматив ресурса, {usageUnits[part.usage_unit]}</FieldCaption><Input aria-label="Уточнённый норматив ресурса" type="number" min="0.001" step="0.001" value={limit} onChange={event=>setLimit(event.target.value)}/></label>:<>
      <label className="text-sm"><FieldCaption>Срок календарного ресурса</FieldCaption><Input aria-label="Срок календарного ресурса" inputMode="numeric" value={count} onChange={e=>setCount(e.target.value)}/></label>
      <label className="text-sm"><FieldCaption>Единица календарного ресурса</FieldCaption><Select aria-label="Единица календарного ресурса" value={unit} onChange={e=>setUnit(e.target.value as typeof unit)}><option value="">Укажите единицу</option><option value="month">Календарные месяцы</option><option value="year">Календарные годы</option></Select></label>
      <label className="text-sm"><FieldCaption>Опорная дата ресурса</FieldCaption><Input aria-label="Опорная дата ресурса" type="date" value={anchor} onChange={e=>setAnchor(e.target.value)}/></label>
      <label className="text-sm"><FieldCaption>Правило конца месяца</FieldCaption><Select aria-label="Правило конца месяца" value={edge} onChange={e=>setEdge(e.target.value as typeof edge)}><option value="">Укажите правило</option><option value="clip">Конец целевого месяца</option><option value="same_day">Только исходное число</option></Select></label>
      <p className="text-sm text-muted sm:col-span-2">Дата установки не подставляется автоматически. Без опорной даты известен норматив, но дата исчерпания неизвестна. Показания наработки сохраняются.</p>
    </>}
    <label className="text-sm"><FieldCaption>Источник норматива ресурса</FieldCaption><Input aria-label="Источник уточнённого норматива" required={mode==='calendar'||!!limit} value={basis} onChange={event=>setBasis(event.target.value)}/></label>
    </fieldset>{error&&<p role="alert">{error}</p>}
    {base.revision!==part.revision&&!pending&&<Callout>Параметры изменились с редакции {base.revision} до {part.revision}.
      Введённые значения не перенесены на новую редакцию автоматически.
      <Button type="button" variant="secondary" disabled={busy} onClick={()=>setReplaceInput(true)}>Загрузить актуальные параметры ресурса</Button>
    </Callout>}
    {replaceInput&&!pending&&<Callout>Введённые параметры будут заменены актуальными серверными значениями.
      <Button type="button" disabled={busy} onClick={()=>{
        setBase(part);setLimit(part.resource_limit??'');setBasis(part.resource_basis??'');setMode(part.calendar_resource?'calendar':'meter');
        setCount(part.calendar_resource?String(part.calendar_resource.count):'');setUnit(part.calendar_resource?.unit??'');
        setAnchor(part.calendar_resource?.anchor_on??'');setEdge(part.calendar_resource?.month_end_rule??'');setReplaceInput(false);setError('');
      }}>Заменить ввод параметрами ресурса</Button>
      <Button type="button" variant="secondary" disabled={busy} onClick={()=>setReplaceInput(false)}>Продолжить мой ввод</Button>
    </Callout>}
    {pending&&<><Callout>Результат записи неизвестен. Поля заблокированы; повторяется только исходная команда с прежним ключом.</Callout><Button type="button" disabled={busy} onClick={()=>{if(attempt.current)void execute(attempt.current);}}>Повторить сохранение ресурса</Button></>}
    <Button type="submit" disabled={busy||pending||!valid}>Сохранить ресурс</Button></form>;
}

function ReadingForm({part, onSaved}: {part: InstalledComponent; onSaved: () => void}) {
  const [baseRevision,setBaseRevision]=useState(part.revision);
  const [value, setValue] = useState(part.current_usage); const [when, setWhen] = useState(() => {const now = new Date(); return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,16);});
  const [note, setNote] = useState(''); const [photo, setPhoto] = useState<File | null>(null); const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  return <form className="space-y-3 border-t border-line pt-4" onSubmit={async e => {e.preventDefault(); if(busy)return; setBusy(true); setError(''); try {const receipt=await registryApi.reading(part.component_id, {expected_revision: baseRevision, measured_at: new Date(when).toISOString(), usage_value: value, note}, photo);setBaseRevision(receipt.revision); onSaved();} catch(error){setError(message(error));} finally{setBusy(false);}}}>
    <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2"><label className="text-sm"><FieldCaption>Суммарная наработка, {usageUnits[part.usage_unit]}</FieldCaption><Input aria-label="Суммарная наработка" type="number" step="0.001" min={part.current_usage} required value={value} onChange={e => setValue(e.target.value)}/></label><label className="text-sm"><FieldCaption>Время показания по часам устройства</FieldCaption><Input aria-label="Время показания" type="datetime-local" required value={when} onChange={e => setWhen(e.target.value)}/></label><label className="text-sm sm:col-span-2"><FieldCaption>Источник и примечание к показанию</FieldCaption><Input aria-label="Примечание к показанию" required value={note} onChange={e => setNote(e.target.value)}/></label><div className="sm:col-span-2"><FileInput accept="image/jpeg,image/png,image/webp" aria-label="Фотография показания" onChange={e => setPhoto(e.target.files?.[0] ?? null)}/></div></fieldset>
    {error && <p role="alert">{error}</p>}
    {baseRevision!==part.revision&&<Callout>С момента начала ввода деталь изменилась. Актуальная наработка: {part.current_usage} {usageUnits[part.usage_unit]}.
      Проверьте своё измерение и основание; ввод не изменён.
      <Button type="button" variant="secondary" disabled={busy} onClick={()=>{setBaseRevision(part.revision);setError('');}}>Согласовать показание с редакцией {part.revision}</Button>
    </Callout>}
    <Button type="submit" disabled={busy}>{busy ? 'Сохранение…' : 'Сохранить показание'}</Button>
  </form>;
}
