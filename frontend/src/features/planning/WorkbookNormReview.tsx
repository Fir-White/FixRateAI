import {useEffect,useRef,useState} from 'react';
import {ApiError} from '@/shared/api/request';
import {workbooks,type RowLinkChoice,type SavedRowLink,type WorkbookNormCandidate,
  type WorkbookNormCommand,type WorkbookNormReviewData} from '@/shared/api/workbooks';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {FormField,Input,Select} from '@/shared/ui/Form';

const decisions={accept:'Принято',correct:'Исправлено',reject:'Отклонено'};
const norm=(item:WorkbookNormCandidate)=>`${item.value.replace('.',',')} ${item.unit==='person_hour'?'чел.-ч':'ч'}`;
const evidence=(item:WorkbookNormCandidate)=>`${norm(item)} · редакция ${item.evidence.edition_code}, правило v${item.evidence.rule_version} · ${item.evidence.methodology_ref}`;
const message=(error:unknown)=>error instanceof Error?error.message:'Не удалось сверить основание нормы.';

export function WorkbookNormReview({id,version,link,sourceLabel,onBack,onLocked,unavailable,sessionExpired,onSessionExpired}:{
  id:string;version:number;link:SavedRowLink;sourceLabel:string;onBack:()=>void;onLocked:(value:boolean)=>void;
  unavailable:boolean;sessionExpired?:boolean;onSessionExpired?:()=>void;
}) {
  const [record,setRecord]=useState<WorkbookNormReviewData>();
  const [reason,setReason]=useState('');
  const [correcting,setCorrecting]=useState(false);
  const [search,setSearch]=useState('');
  const [choices,setChoices]=useState<RowLinkChoice[]>([]);
  const [choicesNext,setChoicesNext]=useState<number|null>(null);
  const [selected,setSelected]=useState('');
  const [alternative,setAlternative]=useState<WorkbookNormCandidate|null>(null);
  const [attempt,setAttempt]=useState<WorkbookNormCommand>();
  const [busy,setBusy]=useState(false);
  const [conflict,setConflict]=useState(false);
  const [error,setError]=useState('');
  const heading=useRef<HTMLHeadingElement>(null);
  const mounted=useRef(false);
  const pending=useRef(false);
  const reading=useRef<AbortController|null>(null);
  const notify401=useRef(onSessionExpired);
  notify401.current=onSessionExpired;
  const candidate=unavailable?null:record?.candidate;
  const blocked=busy||!!attempt||!!sessionExpired;
  const canDecide=!!candidate&&!!reason.trim()&&!blocked&&!conflict;

  function failure(error:unknown) {
    setError(message(error));
    if(error instanceof ApiError&&error.status===401)notify401.current?.();
    if(error instanceof ApiError&&error.status===409)setConflict(true);
  }
  useEffect(()=>{
    mounted.current=true;
    const controller=new AbortController();
    heading.current?.focus();
    void workbooks.normReview(id,version,link,{history:'true'},controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      setRecord(result);setSearch(result.candidate?.evidence.asset_code??'');
    },error=>{
      if(controller.signal.aborted)return;
      setError(message(error));
      if(error instanceof ApiError&&error.status===401)notify401.current?.();
    });
    return ()=>{mounted.current=false;controller.abort();reading.current?.abort();};
  },[id,version,link]);

  async function perform(task:(signal:AbortSignal)=>Promise<void>) {
    if(pending.current||sessionExpired)return;
    pending.current=true;
    const controller=new AbortController();
    reading.current=controller;
    heading.current?.focus({preventScroll:true});
    setBusy(true);setError('');
    try {await task(controller.signal);}
    catch(error) {if(!controller.signal.aborted)failure(error);}
    finally {pending.current=false;if(mounted.current)setBusy(false);}
  }
  function refresh(offset=0) {
    void perform(async signal=>{
      const review=await workbooks.normReview(id,version,link,{history:'true',offset:String(offset)},signal);
      if(signal.aborted)return;
      if(!offset||review.decision_revision!==record?.decision_revision) {
        setRecord(review);
        setAlternative(null);setSelected('');setConflict(false);
      } else {
        const byRevision=new Map([...(record?.history??[]),...(review.history??[])].map(item=>[item.revision,item]));
        setRecord({...review,history:[...byRevision.values()].sort((a,b)=>a.revision-b.revision)});
      }
    });
  }
  function find(offset=0) {
    void perform(async signal=>{
      const found=await workbooks.rowLinkChoices(id,version,link.checked_on,search,offset,signal);
      if(signal.aborted)return;
      const matches=found.items.filter(item=>item.equipment_id===link.target.equipment_id
        &&item.operation_template_id===link.target.operation_template_id&&item.binding_id!==candidate?.evidence.binding_id);
      setChoices(old=>offset?[...old,...matches]:matches);setChoicesNext(found.next_offset);
      if(!offset){setSelected('');setAlternative(null);}
      if(!matches.length&&!found.next_offset)setError('Другая проверяемая редакция по этому запросу не найдена.');
    });
  }
  function choose(binding:string) {
    setSelected(binding);setAlternative(null);
    if(!binding)return;
    void perform(async signal=>{
      const review=await workbooks.normReview(id,version,link,{replacement_binding_id:binding},signal);
      if(signal.aborted)return;
      if(review.decision_revision!==record?.decision_revision){
        setConflict(true);setError('Решение изменилось. Перечитайте строку.');return;
      }
      setAlternative(review.candidate);
      if(!review.candidate)setError('В выбранной редакции нет проверяемого основания.');
    });
  }
  async function save(command:WorkbookNormCommand) {
    if(pending.current||sessionExpired)return;
    pending.current=true;setBusy(true);setError('');setAttempt(command);onLocked(true);
    heading.current?.focus({preventScroll:true});
    try {
      const result=await workbooks.normDecide(id,version,link,command);
      if(!mounted.current)return;
      setRecord(old=>({candidate:result.reviewed_candidate,decision_revision:result.revision,last_decision:result,
        status:result.reviewed_candidate?'CANDIDATE':'UNKNOWN',affects_normative:false,
        history:[...(old?.history??[]),result],next_offset:old?.next_offset}));
      setAttempt(undefined);setReason('');setCorrecting(false);setSelected('');setAlternative(null);onLocked(false);
    } catch (error) {
      if(!mounted.current)return;
      if(error instanceof ApiError&&error.status===401)notify401.current?.();
      const unknown=!(error instanceof ApiError)||error.status===401||error.status===408||error.status>=500||
        (!!attempt&&error.status!==409);
      if(unknown)setError('Ответ не получен. Повторите то же решение, чтобы проверить результат.');
      else {failure(error);setAttempt(undefined);onLocked(false);}
    } finally {pending.current=false;if(mounted.current)setBusy(false);}
  }
  function decide(action:WorkbookNormCommand['action']) {
    if(!canDecide||!record||!candidate||(action==='correct'&&!alternative))return;
    void save({request_id:crypto.randomUUID(),expected_revision:record.decision_revision,candidate_id:candidate.id,
      reason:reason.trim(),action,...(action==='correct'&&alternative?{
        replacement_binding_id:alternative.evidence.binding_id,replacement_candidate_id:alternative.id,
      }:{})});
  }

  return <section aria-label="Сверка нормы" aria-busy={busy} className="workbook-preparation__body">
    <h3 ref={heading} tabIndex={-1}>Сверка нормы · {link.sheet}!{link.address}</h3>
    <p>{sourceLabel}</p>
    <p className="text-sm text-muted">Решение относится только к пробелу в этой версии книги. Норма регламента и календарь не изменятся.</p>
    {error&&<p role="alert">{error}</p>}
    {sessionExpired&&<Button variant="secondary" onClick={onSessionExpired}>Войти снова</Button>}
    {!record&&!error&&<p role="status">Проверяем основание…</p>}
    {unavailable&&<Callout>Подготовка ППР больше недоступна для этой книги. Можно получить квитанцию ранее отправленного решения.</Callout>}
    {record&&!candidate&&!unavailable&&<Callout>{record.status==='HISTORICAL'?'Доступна только история этой версии.':
      record.status==='NOT_APPLICABLE'?'Ячейка не рассматривается как отдельный пробел нормы. Исходное значение не меняется.':
      'Проверяемого предложения нет. Значение остаётся неизвестным.'}</Callout>}
    {candidate&&<fieldset className="workbook-preparation__block" disabled={blocked||conflict}>
      <legend>Кандидат из регламента</legend>
      <p className="font-semibold">{norm(candidate)}</p>
      <p className="break-words">{candidate.evidence.asset_code} · {candidate.evidence.operation_name} · редакция {candidate.evidence.edition_code}</p>
      <p className="break-words text-sm text-muted">Основание: {candidate.evidence.methodology_ref}</p>
      <FormField label="Основание решения"><Input value={reason} maxLength={1000} onChange={event=>setReason(event.target.value)}/></FormField>
      <div className="flex flex-wrap gap-2">
        <Button disabled={!canDecide} onClick={()=>decide('accept')}>Принять предложение</Button>
        <Button variant="secondary" onClick={()=>setCorrecting(value=>!value)} aria-expanded={correcting}>Выбрать другое основание</Button>
        <Button variant="secondary" disabled={!canDecide} onClick={()=>decide('reject')}>Отклонить предложение</Button>
      </div>
      {correcting&&<>
        <FormField label="Поиск основания"><Input value={search} maxLength={120} onChange={event=>{
          setSearch(event.target.value);setChoices([]);setChoicesNext(null);setSelected('');setAlternative(null);
        }}/></FormField>
        <Button variant="secondary" onClick={()=>find()}>Найти другое основание</Button>
        {choicesNext!==null&&<Button variant="secondary" onClick={()=>find(choicesNext)}>Ещё основания</Button>}
        <FormField label="Альтернативная редакция"><Select value={selected} onChange={event=>choose(event.target.value)}>
          <option value="">Выберите редакцию</option>
          {choices.map(item=><option key={item.binding_id} value={item.binding_id}>
            {item.operation_name} · {item.edition_code} · {item.binding_id.slice(0,8)}
          </option>)}
        </Select></FormField>
        {alternative&&<><p>{norm(alternative)} · {alternative.evidence.edition_code} · {alternative.evidence.methodology_ref}</p>
          <Button disabled={!canDecide} onClick={()=>decide('correct')}>Подтвердить исправление</Button></>}
      </>}
    </fieldset>}
    {!!record?.history?.length&&<ul className="grid gap-2" aria-label="История решений">{record.history.map(item=>
      <li key={item.revision} className="min-w-0 break-words">
        <strong>{decisions[item.action]} · решение {item.revision}</strong>
        <p>До решения: {evidence(item.previous_candidate)}</p>
        <p>После: {item.reviewed_candidate?evidence(item.reviewed_candidate):'неизвестно'}</p>
        <p className="text-sm text-muted">Автор · {item.author_id}</p>
        <p className="text-sm text-muted">{item.reason} · {new Date(item.decided_at).toLocaleString('ru-RU')}</p>
      </li>)}</ul>}
    {record?.next_offset!=null&&<Button variant="secondary" disabled={blocked} onClick={()=>refresh(record.next_offset!)}>Ещё решения</Button>}
    {!attempt&&(!record||conflict)&&<Button variant="secondary" disabled={blocked} onClick={()=>refresh()}>Перечитать строку</Button>}
    {attempt&&<div className="flex flex-wrap gap-2">
      <Button disabled={busy||sessionExpired} onClick={()=>void save(attempt)}>Повторить решение</Button>
      <Button variant="secondary" disabled={busy} onClick={()=>{
        if(window.confirm('Закрыть без получения квитанции? Решение могло сохраниться.')){
          setAttempt(undefined);setConflict(true);onLocked(false);
        }
      }}>Закрыть попытку без проверки</Button>
    </div>}
    <Button variant="secondary" disabled={blocked} onClick={onBack}>К связям строк</Button>
  </section>;
}
