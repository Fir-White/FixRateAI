import { useRef,useState } from 'react';
import { publicationApi as api,type ExecutionCheck,type ExecutionProfile,type PublicationProposal,type PublicationChange,type RegulationSupplement } from '@/shared/api/publication';
import { PolicySummary } from './PolicyFields';
import type { DraftRecord } from '@/shared/api/draftPlans';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { formatDateTime } from '@/shared/lib/format';
import { photoPolicyLabel } from '@/shared/lib/evidence';
import { Button } from '@/shared/ui/Button';
import { FieldCaption,Input,Select,Textarea } from '@/shared/ui/Form';
import { ErrorState,LoadingState } from '@/shared/ui/States';
import { Callout } from '@/shared/ui/Callout';
import { PlanningPages } from './PlanningChoices';
import { Link } from 'react-router-dom';
import { buttonClassName } from '@/shared/ui/Button';
import { invalidateApiQueries } from '@/shared/lib/apiQueryCache';
import { isOperationalProfile } from '@/shared/lib/roles';
import { useSession } from '@/shared/session/SessionContext';

const states={prepared:'Ожидает утверждения',approved:'Утверждено',rejected:'Отклонено',published:'Опубликовано'};
const empty=(row_number:number):ExecutionProfile=>({row_number,instructions:'',safety_notes:'',methodology_ref:'',engineer_note:'',checklist:[]});
const failure=(e:unknown)=>e instanceof Error?e.message:'Не удалось выполнить действие';
const photoNote=({photo_policy:policy,photo_required}:ExecutionCheck)=>policy
  ? ` · ${photoPolicyLabel(policy)}${policy.view_key?` · Ракурс: ${policy.view_key}`:''}${policy.view_note?` · ${policy.view_note}`:''}`
  : photo_required?' · Фото до и после':'';

export default function PublicationPanel({record,mayEdit,mayApprove,timezone}:{record:DraftRecord;mayEdit:boolean;mayApprove:boolean;timezone:string}) {
  const {profile}=useSession();
  const [editing,setEditing]=useState(false),[profiles,setProfiles]=useState<Record<number,ExecutionProfile>>({}),[reason,setReason]=useState(''),[scope,setScope]=useState('');
  const [proposal,setProposal]=useState<PublicationProposal|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[refresh,setRefresh]=useState(0),[offset,setOffset]=useState(0);
  const [uncertain,setUncertain]=useState(false);
  const retry=useRef<{body:string;key:string}|null>(null);
  const [regulations,setRegulations]=useState<Record<string,RegulationSupplement>>({});
  const portfolio=record.source_kind==='portfolio';
  const history=useApiQuery(()=>api.list(record.draft_id,offset),[record.draft_id,offset,refresh]);
  const run=async(fn:()=>Promise<PublicationProposal>)=>{if(busy)return;setBusy(true);setError('');try{setProposal(await fn());setRefresh(n=>n+1);}catch(e){setError(failure(e));}finally{setBusy(false);}};
  return <section className="min-w-0 space-y-4 rounded-xl border border-line p-4" aria-label="Утверждение и публикация плана">
    <h4 className="font-semibold">Утверждение и публикация</h4>
    <p className="text-sm">{portfolio?'Инструкции и чек-листы действующих регламентов берутся из сохранённой версии. Проверьте их и дополните меры безопасности. Для строк Excel подготовьте процедуру отдельно.':'Подготовьте инструкции и чек-листы.'} Уполномоченный согласующий проверяет состав, часы, даты и бригады. Утверждение предложения и публикация — отдельные действия. Только публикация создаёт задания и уведомляет исполнителей.</p>
    {!mayApprove&&<Callout><p>У вашей учётной записи нет права утверждать и выпускать этот план.</p>
      {isOperationalProfile(profile)?<p>В текущем профиле полномочия согласующего не настроены. Требуется отдельное согласование прав; название роли не разрешает выпуск.</p>:
        <p>Утверждение выполняет уполномоченный согласующий с доступом к этому объекту.</p>}
      <p>{mayEdit?'Можно продолжать подготовку черновика и сохранить предложение без выпуска.':'Доступен просмотр сохранённых предложений.'}</p>
    </Callout>}
    <Callout>Утверждается выбранный состав и горизонт. Остальные строки каталога не считаются готовыми. Действующие задания сохраняются; повторная выдача уже опубликованных обязательств блокируется.</Callout>
    {mayEdit&&<Button variant="secondary" disabled={busy||uncertain} aria-expanded={editing} onClick={()=>setEditing(v=>!v)}>Подготовить предложение к публикации</Button>}
    {editing&&mayEdit&&<fieldset disabled={busy||uncertain} className="min-w-0 space-y-4"><legend className="sr-only">Подготовка инструкций и состава</legend>
      <Profiles id={record.draft_id} revision={record.revision} values={profiles} onChange={profile=>setProfiles(p=>({...p,[profile.row_number]:profile}))}/>
      {portfolio&&<Regulations id={record.draft_id} revision={record.revision} values={regulations} onChange={value=>setRegulations(p=>({...p,[value.binding_id]:value}))}/>}
      <label className="block"><FieldCaption>Состав и границы публикации</FieldCaption><Textarea aria-label="Состав и границы публикации" value={scope} maxLength={2000} onChange={e=>setScope(e.target.value)}/></label>
      <label className="block"><FieldCaption>Основание предложения</FieldCaption><Textarea aria-label="Основание предложения" value={reason} maxLength={2000} onChange={e=>setReason(e.target.value)}/></label>
      <Button disabled={!scope.trim()||!reason.trim()} onClick={()=>void run(()=>{
        const selected=Object.values(profiles).map(p=>({...p,checklist:p.checklist.filter(c=>c.text.trim())})).sort((a,b)=>a.row_number-b.row_number),supplements=Object.values(regulations).sort((a,b)=>a.binding_id.localeCompare(b.binding_id)),body=JSON.stringify({profiles:selected,regulations:supplements,reason,scope});
        if(retry.current?.body!==body)retry.current={body,key:crypto.randomUUID()};
        return api.prepare(record.draft_id,{expected_revision:record.revision,idempotency_key:retry.current!.key,reason,scope_note:scope,profiles:selected,...(portfolio?{kind:'portfolio' as const,regulations:supplements}:{})}).then(p=>{retry.current=null;setEditing(false);return p;});
      })}>Сохранить предложение на утверждение</Button>
    </fieldset>}
    {error&&<p role="alert">{error} Введённые данные сохранены в форме.</p>}
    {history.status==='loading'&&<LoadingState/>}{history.status==='error'&&<ErrorState description={history.error}/>}
    {history.status==='success'&&<><ul className="space-y-2" aria-label="История предложений">{history.data.items.map(item=><li key={item.proposal_id}><Button variant="ghost" disabled={busy||uncertain} onClick={()=>void run(()=>api.get(item.proposal_id))}>{formatDateTime(item.created_at,timezone)} · версия {item.base_revision} · {states[item.state]}</Button></li>)}</ul><PlanningPages offset={offset} total={history.data.total} onPage={setOffset}/></>}
    {proposal&&<Proposal key={proposal.proposal_id} value={proposal} mayApprove={mayApprove} timezone={timezone} busy={busy} run={run} uncertain={uncertain} setUncertain={setUncertain}/>}
  </section>;
}

function Regulations({id,revision,values,onChange}:{id:string;revision:number;values:Record<string,RegulationSupplement>;onChange:(value:RegulationSupplement)=>void}) {
  const [offset,setOffset]=useState(0),[selected,setSelected]=useState<string|null>(null),[checkOffset,setCheckOffset]=useState(0);
  const query=useApiQuery(()=>api.regulations(id,revision,offset),[id,revision,offset]);
  if(query.status==='loading')return <LoadingState/>;if(query.status==='error')return <ErrorState description={query.error}/>;
  const row=query.data.items.find(x=>x.binding_id===selected),value=row?(values[row.binding_id]??{binding_id:row.binding_id,safety_notes:row.safety_notes,engineer_note:''}):null;
  return <section className="min-w-0 space-y-3" aria-label="Регламенты к публикации"><h5 className="font-semibold">Действующие регламенты</h5><p className="text-sm">Привязок: {query.data.total}. Уточнены меры безопасности: {Object.values(values).filter(x=>x.safety_notes.trim()).length}. Дополнения относятся к этому выпуску; исходные регламенты сохраняются.</p>
    <ul className="space-y-2">{query.data.items.map(x=><li key={x.binding_id}><Button variant={selected===x.binding_id?'primary':'secondary'} className="max-w-full whitespace-normal break-words text-left" onClick={()=>{setSelected(x.binding_id);setCheckOffset(0);}}>{x.code} · {x.title} · {x.equipment_name}</Button></li>)}</ul><PlanningPages offset={offset} total={query.data.total} onPage={n=>{setOffset(n);setSelected(null);}}/>
    {row&&value&&<div className="min-w-0 space-y-3 rounded-xl border border-line p-4" aria-label="Процедура действующего регламента"><p className="font-semibold">{row.code} · {row.title}</p><p className="whitespace-pre-wrap break-words text-sm">{row.instructions||'В источнике не указана инструкция'}</p><p className="break-words text-sm">Методика: {row.methodology_ref||'Требует уточнения источника'}</p>
      <ul className="space-y-2 text-sm">{row.checklist.slice(checkOffset,checkOffset+25).map((c,i)=><li key={checkOffset+i} className="[overflow-wrap:anywhere]">{checkOffset+i+1}. {c.text}{c.unit&&` (${c.unit})`}{c.required?' · Обязательный ответ':''}{photoNote(c)}</li>)}</ul><PlanningPages offset={checkOffset} total={row.checklist.length} onPage={setCheckOffset}/>
      {!row.source_complete&&<Callout tone="danger">Чек-лист источника неполный. Уточните утверждённый регламент и пересчитайте план.</Callout>}
      <label className="block"><FieldCaption>Меры безопасности для регламента</FieldCaption><Textarea aria-label="Меры безопасности для регламента" maxLength={5000} value={value.safety_notes} onChange={e=>onChange({...value,safety_notes:e.target.value})}/></label><label className="block"><FieldCaption>Примечание инженера для регламента</FieldCaption><Textarea aria-label="Примечание инженера для регламента" maxLength={2000} value={value.engineer_note} onChange={e=>onChange({...value,engineer_note:e.target.value})}/></label>
      <Button variant="secondary" disabled={!value.safety_notes.trim()||!row.source_complete} onClick={()=>onChange(value)}>Подтвердить дополнения к регламенту</Button><details><summary className="text-sm">Версия и происхождение</summary><p className="mt-2 break-words text-xs">Правило {row.rule_id} · редакция {row.regulation_id} · привязка {row.binding_id}</p></details>
    </div>}
  </section>;
}

function Profiles({id,revision,values,onChange}:{id:string;revision:number;values:Record<number,ExecutionProfile>;onChange:(profile:ExecutionProfile)=>void}) {
  const [offset,setOffset]=useState(0),[selected,setSelected]=useState<number|null>(null);
  const query=useApiQuery(()=>api.profiles(id,revision,offset),[id,revision,offset]);
  if(query.status==='loading')return <LoadingState/>;if(query.status==='error')return <ErrorState description={query.error}/>;
  const value=selected!==null?(values[selected]??empty(selected)):null;
  return <div className="min-w-0 space-y-3"><p className="text-sm">Корневых строк: {query.data.total}. Для каждой нужны инструкция, безопасность, методика и хотя бы один пункт чек-листа. Содержимое задаёт инженер.</p>
    <ul className="space-y-2">{query.data.items.map(row=><li key={row.row_number}><Button variant={selected===row.row_number?'primary':'secondary'} onClick={()=>setSelected(row.row_number)}>{row.code} · {row.title}</Button>{row.included_rows.length>0&&<p className="text-xs text-muted">В составе: строки {row.included_rows.join(', ')}. Учтите их в инструкции и чек-листе.</p>}</li>)}</ul><PlanningPages offset={offset} total={query.data.total} onPage={n=>{setOffset(n);setSelected(null);}}/>
    {value&&<section className="min-w-0 space-y-3 border-t border-line pt-3" aria-label="Инструкция для публикации"><h5 className="font-semibold">Строка {value.row_number}</h5>
      {([['instructions','Инструкция выполнения'],['safety_notes','Меры безопасности'],['methodology_ref','Основание инструкции'],['engineer_note','Примечание инженера']] as const).map(([key,label])=><label className="block" key={key}><FieldCaption>{label}</FieldCaption><Textarea aria-label={label} maxLength={key==='instructions'?10000:key==='safety_notes'?5000:2000} value={value[key]} onChange={e=>onChange({...value,[key]:e.target.value})}/></label>)}
      <label className="block"><FieldCaption>Чек-лист: один пункт на строку</FieldCaption><Textarea aria-label="Чек-лист: один пункт на строку" maxLength={50000} value={value.checklist.map(c=>c.text).join('\n')} onChange={e=>onChange({...value,checklist:e.target.value.split('\n').map((text,index)=>({...value.checklist[index]??{answer_kind:'boolean' as const,required:true,visual_verifiability:'not_verifiable' as const,photo_required:false},text}))})}/></label>
      <Checklist key={selected} value={value} onChange={onChange}/>
    </section>}
  </div>;
}

function Proposal({value:p,mayApprove,timezone,busy,run,uncertain,setUncertain}:{value:PublicationProposal;mayApprove:boolean;timezone:string;busy:boolean;run:(fn:()=>Promise<PublicationProposal>)=>Promise<void>;uncertain:boolean;setUncertain:(value:boolean)=>void}) {
  const [reason,setReason]=useState(''),[consent,setConsent]=useState(false),[publishConsent,setPublishConsent]=useState(false);
  const publishKey=useRef(crypto.randomUUID());
  const publish=()=>run(async()=>{
    try {
      return await api.publish(p.proposal_id,p.proposal_digest,p.approval_token!,publishKey.current);
    } catch(error) {
      setUncertain(true);setPublishConsent(false);
      invalidateApiQueries();
      throw error;
    }
  });
  const readback=()=>run(async()=>{
    const saved=await api.get(p.proposal_id);
    if(saved.proposal_id!==p.proposal_id||saved.draft_id!==p.draft_id||saved.base_revision!==p.base_revision||
        saved.proposal_digest!==p.proposal_digest||(saved.state==='published'&&!saved.publication_id))
      throw new Error('Результат не совпадает с точным предложением. Выпуск не подтверждён.');
    invalidateApiQueries();setUncertain(false);setPublishConsent(false);
    return saved;
  });
  return <section className="min-w-0 space-y-4 border-t border-line pt-4" aria-label="Предложение публикации">
    <p role="status" aria-label="Состояние предложения">{states[p.state]} · версия {p.base_revision}</p>
    <p className="text-sm">Добавить заданий: {p.summary.added_tasks}; изменить: {p.summary.changed_tasks}; отменить: {p.summary.cancelled_tasks}. Всего {p.summary.total_person_hours} чел.-ч, {p.summary.occurrences} работ, {p.summary.segments} сегментов.</p>
    <p className="text-sm">Строк Excel выбрано: {p.summary.selected_rows}; вне состава: {p.summary.unselected_rows}. Регламентных работ: {p.summary.regulation_occurrences??0}. Месяцы: {p.summary.months.join(', ')||'нет размещения'}.</p>
    <p className="whitespace-pre-wrap text-sm">{p.scope_note}</p><p className="text-xs text-muted">Предложение действительно до {formatDateTime(p.expires_at,timezone)}. При изменении исходных данных потребуется новое предложение.</p>
    <ul className="space-y-2 text-sm">{p.blockers.map((item,i)=><li key={i}>{item.message}</li>)}</ul>{p.blocker_count>p.blockers.length&&<p>Всего замечаний: {p.blocker_count}. Показаны первые {p.blockers.length}.</p>}
    {p.planning_policy&&<PolicySummary value={p.planning_policy} timezone={timezone}/>}
    <Changes proposal={p.proposal_id} timezone={timezone}/>
    {p.decision_reason&&<p className="whitespace-pre-wrap text-sm">Решение главного инженера: {p.decision_reason}</p>}
    {mayApprove&&['prepared','approved'].includes(p.state)&&<fieldset disabled={busy} className="min-w-0 space-y-3"><legend className="sr-only">Решение главного инженера</legend>
      <label className="block"><FieldCaption>Основание решения главного инженера</FieldCaption><Textarea aria-label="Основание решения главного инженера" value={reason} maxLength={2000} onChange={e=>setReason(e.target.value)}/></label>
      {p.state==='prepared'&&<><label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/><span>Проверены выбранный состав, ограничения, инструкции, чек-листы и назначения</span></label><Button disabled={!p.can_approve||!consent||!reason.trim()} onClick={()=>void run(()=>api.approve(p.proposal_id,p.proposal_digest,reason))}>Утвердить предложение</Button></>}
      <Button variant="secondary" disabled={uncertain||!reason.trim()} onClick={()=>void run(()=>api.reject(p.proposal_id,p.proposal_digest,reason))}>Отклонить предложение</Button>
      {p.state==='approved'&&p.approval_token&&<><label className="flex items-start gap-2 text-sm"><input type="checkbox" disabled={uncertain} checked={publishConsent} onChange={e=>setPublishConsent(e.target.checked)}/><span>Создать утверждённые задания и назначения в рабочем календаре и уведомить исполнителей</span></label><Button disabled={uncertain||!publishConsent} onClick={()=>void publish()}>Опубликовать утверждённый план</Button></>}
      {uncertain&&<><Callout>Ответ о выпуске не получен. Перед новой попыткой проверьте состояние того же предложения.</Callout><Button variant="secondary" onClick={()=>void readback()}>Проверить, состоялся ли выпуск</Button></>}
    </fieldset>}
    {!mayApprove&&p.state!=='published'&&<p className="text-sm">Предложение не выпущено. Для решения и публикации требуется отдельное полномочие согласующего.</p>}
    {p.state==='published'&&<div className="journey-next"><div><h3>План выпущен — задания переданы исполнителям</h3><p>Работы появились в календаре и заданиях.</p></div>{mayApprove&&<div className="flex flex-wrap gap-2"><Link className={buttonClassName('primary')} to={`/calendar${p.summary.months[0]?`?date=${p.summary.months[0]}-01`:''}`}>Открыть календарь</Link><Link className={buttonClassName('secondary')} to="/tasks">К заданиям</Link></div>}</div>}
  </section>;
}

function Checklist({value,onChange}:{value:ExecutionProfile;onChange:(profile:ExecutionProfile)=>void}) {
  const [offset,setOffset]=useState(0);
  return <details><summary className="cursor-pointer text-sm">Типы ответов и фотофиксация</summary><ul className="mt-3 space-y-4">{value.checklist.slice(offset,offset+25).map((item,index)=>{
    const position=offset+index,change=(fields:Partial<typeof item>)=>onChange({...value,checklist:value.checklist.map((c,i)=>i===position?{...c,...fields}:c)});
    return <li className="space-y-2 rounded-xl border border-line p-3" key={position}><p className="text-sm">{position+1}. {item.text||'Новый пункт'}</p>
      <label className="block"><FieldCaption>Тип ответа, пункт {position+1}</FieldCaption><Select aria-label={`Тип ответа, пункт ${position+1}`} value={item.answer_kind} onChange={e=>change({answer_kind:e.target.value as typeof item.answer_kind})}><option value="boolean">Отметка выполнения</option><option value="number">Числовое значение</option><option value="text">Текст</option></Select></label>
      {item.answer_kind==='number'&&<label className="block"><FieldCaption>Единица измерения, пункт {position+1}</FieldCaption><Input aria-label={`Единица измерения, пункт ${position+1}`} value={item.unit??''} maxLength={64} onChange={e=>change({unit:e.target.value})}/></label>}
      <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={item.required} onChange={e=>change({required:e.target.checked})}/><span>Обязательный ответ, пункт {position+1}</span></label>
      <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={item.photo_required} onChange={e=>change({photo_required:e.target.checked})}/><span>Фото до и после, пункт {position+1}</span></label>
      <label className="block"><FieldCaption>Что видно на фото, пункт {position+1}</FieldCaption><Select aria-label={`Что видно на фото, пункт ${position+1}`} value={item.visual_verifiability} onChange={e=>change({visual_verifiability:e.target.value as typeof item.visual_verifiability})}><option value="not_verifiable">Не подтверждается фотографией</option><option value="partial">Подтверждается частично</option><option value="visible">Подтверждается визуально</option></Select></label>
    </li>;
  })}</ul><PlanningPages offset={offset} total={value.checklist.length} onPage={setOffset}/></details>;
}

function Changes({proposal,timezone}:{proposal:string;timezone:string}) {
  const [offset,setOffset]=useState(0),[selected,setSelected]=useState<string|null>(null),[checkOffset,setCheckOffset]=useState(0);
  const query=useApiQuery(()=>api.changes(proposal,offset),[proposal,offset]);
  if(query.status==='loading')return <LoadingState/>;if(query.status==='error')return <ErrorState description={query.error}/>;
  const item:PublicationChange|undefined=query.data.items.find(i=>i.item_id===selected);
  return <div className="min-w-0 space-y-3"><h5 className="font-semibold">Изменения рабочего графика</h5><ul className="space-y-3" aria-label="Изменения публикации">{query.data.items.map(item=><li className="break-words rounded-xl border border-line p-3" key={item.item_id}><p className="font-semibold">Добавить: {item.operation_code} · {item.title}</p><p className="text-sm">{item.person_hours} чел.-ч · {item.start_at?formatDateTime(item.start_at,timezone):'Не размещено'} — {formatDateTime(item.end_at,timezone)}</p><p className="text-sm">{item.equipment_ids.map(id=>query.data.equipment_labels[id]??'Оборудование').join(', ')}</p><p className="text-sm">{item.worker_ids.map(id=>query.data.worker_labels[id]??'Сотрудник').join(', ')}</p><Button variant="ghost" onClick={()=>{setSelected(item.item_id===selected?null:item.item_id);setCheckOffset(0);}}>Проверить инструкцию и чек-лист</Button></li>)}</ul><PlanningPages offset={offset} total={query.data.total} onPage={n=>{setOffset(n);setSelected(null);}}/>
    {item&&<section className="min-w-0 space-y-2 text-sm" aria-label="Утверждаемая инструкция"><p className="whitespace-pre-wrap">{item.execution.instructions}</p><p className="whitespace-pre-wrap">Безопасность: {item.execution.safety_notes}</p><p className="whitespace-pre-wrap">Методика: {item.execution.methodology_ref}</p><p className="whitespace-pre-wrap">Примечание: {item.execution.engineer_note||'Нет'}</p><ul>{item.execution.checklist.slice(checkOffset,checkOffset+25).map((c,i)=><li key={checkOffset+i} className="[overflow-wrap:anywhere]">{checkOffset+i+1}. {c.text}{c.unit&&` (${c.unit})`}{photoNote(c)}</li>)}</ul><PlanningPages offset={checkOffset} total={item.execution.checklist.length} onPage={setCheckOffset}/></section>}
  </div>;
}
