import {useEffect,useMemo,useRef,useState} from 'react';
import {ApiError} from '@/shared/api/request';
import {workbooks,type PreparationManualMapping,type PreparationSheet,type RowLinkChoice,type RowLinkTarget,
  type RowLinksCommand,type RowLinksPreview,type RowLinksPreviewInput,type SavedRowLink} from '@/shared/api/workbooks';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {FormField,Input,Select} from '@/shared/ui/Form';
import {WorkbookNormReview} from './WorkbookNormReview';

const normLabels={unmapped:'столбец нормы не указан',missing:'ячейка отсутствует',blank:'пусто',
  literal:'исходное значение не утверждено',formula:'формула не пересчитывается',merged:'объединённая область',
  ambiguous:'неоднозначная область',error:'ошибка Excel'};
const errorText=(error:unknown)=>error instanceof Error?error.message:'Не удалось проверить связи строк.';
const rowLimit=300;
const pageSize=20;
const describeNorm=(source:SavedRowLink['norm_source'])=>
  `${source.address?`${source.address} · `:''}${normLabels[source.state]}${source.range?` ${source.range}, якорь ${source.anchor}`:''}`;
const targetOf=(choice:RowLinkChoice):RowLinkTarget=>({
  binding_id:choice.binding_id,binding_revision:choice.binding_revision,equipment_id:choice.equipment_id,
  operation_template_id:choice.operation_template_id,maintenance_rule_id:choice.maintenance_rule_id,
  regulation_edition_id:choice.regulation_edition_id,
});

export function WorkbookRowLinks({id,version,sourceSha,sheet,manual,revision,onSaved,onRevisionSeen,onLocked,onBack,sessionExpired,onSessionExpired,
  reviewUnavailable,onReviewExit,visible}:{
  id:string;version:number;sourceSha:string;sheet:PreparationSheet;manual?:PreparationManualMapping|null;
  revision:number;onSaved:(revision:number,previous:number)=>void;onRevisionSeen:(revision:number)=>void;
  onLocked:(value:boolean,normReview?:boolean)=>void;onBack:()=>void;
  sessionExpired?:boolean;onSessionExpired?:()=>void;
  reviewUnavailable:boolean;onReviewExit:()=>void;
  visible:boolean;
}) {
  const [picked,setPicked]=useState<Set<string>>(()=>new Set());
  const [date,setDate]=useState('');
  const [query,setQuery]=useState('');
  const [choices,setChoices]=useState<RowLinkChoice[]>([]);
  const [searched,setSearched]=useState(false);
  const [choicesNext,setChoicesNext]=useState<number|null>(null);
  const [selected,setSelected]=useState('');
  const [reason,setReason]=useState('');
  const [group,setGroup]=useState('');
  const [page,setPage]=useState(0);
  const [history,setHistory]=useState(false);
  const [linkRevision,setLinkRevision]=useState(revision);
  const [links,setLinks]=useState<SavedRowLink[]>([]);
  const [linksNext,setLinksNext]=useState<number|null>(null);
  const [loaded,setLoaded]=useState(false);
  const [checked,setPreview]=useState<{result:RowLinksPreview;input:RowLinksPreviewInput;mapping:string}>();
  const [busy,setBusy]=useState(false);
  const [conflict,setConflict]=useState(false);
  const [attempt,setAttempt]=useState<RowLinksCommand>();
  const [notice,setNotice]=useState('');
  const [error,setError]=useState('');
  const [normLink,setNormLink]=useState<SavedRowLink>();
  const focused=useRef<HTMLHeadingElement>(null);
  const reading=useRef<AbortController|null>(null);
  const mounted=useRef(true);
  const pending=useRef(false);
  const observed=useRef(onRevisionSeen);
  observed.current=onRevisionSeen;
  const rows=useMemo(()=>sheet.sections.flatMap(section=>
    section.subject==='equipment'||section.subject==='parts'?[]:section.rows.flatMap(row=>row.column?[{
      row:row.row,header_row:section.header_row,address:row.column+row.row,title:row.title,
      group:row.group||section.title||'Без группы',key:`${section.header_row}:${row.column}${row.row}`,
    }]:[])),[sheet]);
  const groups=useMemo(()=>[...new Set(rows.map(row=>row.group))],[rows]);
  const groupRows=group?rows.filter(row=>row.group===group):rows;
  const current=new Map(history?[]:links.map(link=>[link.row,link.revision]));
  const choice=choices.find(item=>item.binding_id===selected);
  const locked=busy||!!attempt||!!sessionExpired;
  const mapping=JSON.stringify(manual??null);
  const preview=checked?.mapping===mapping?checked:undefined;
  const ready=!!choice&&!!date&&!!reason.trim()&&rows.some(row=>picked.has(row.key))&&loaded&&!history&&!conflict;

  useEffect(()=>{
    mounted.current=true;
    const controller=new AbortController();
    void workbooks.rowLinkHistory(id,version,sheet.name,false,0,controller.signal).then(result=>{
      if(!controller.signal.aborted){
        setLinks(result.items);setLinksNext(result.next_offset);setLoaded(true);setLinkRevision(result.revision);
        observed.current(result.revision);
      }
    },reason=>{if(!controller.signal.aborted)readFailed(reason);});
    return ()=>{mounted.current=false;controller.abort();reading.current?.abort();};
  },[id,version,sheet.name]);
  useEffect(()=>{if(visible)focused.current?.focus();},[visible]);

  function invalidate() {setPreview(undefined);setError('');setNotice('');}
  function changeSelection(next:Set<string>) {
    invalidate();
    if(next.size>rowLimit){setError(`В одном пакете можно подтвердить не более ${rowLimit} строк.`);return;}
    setPicked(next);
  }
  function begin() {
    if(pending.current||sessionExpired)return null;
    pending.current=true;
    focused.current?.focus({preventScroll:true});
    setBusy(true);setError('');
    const controller=new AbortController();
    reading.current=controller;
    return controller;
  }
  function finish() {pending.current=false;if(mounted.current)setBusy(false);}
  async function search(offset=0) {
    const controller=begin();if(!controller)return;
    setPreview(undefined);
    try {
      const result=await workbooks.rowLinkChoices(id,version,date,query.trim(),offset,controller.signal);
      if(controller.signal.aborted)return;
      setChoices(old=>offset?[...old,...result.items]:result.items);
      if(!offset)setSelected('');
      setChoicesNext(result.next_offset);setSearched(true);
    } catch (reason) {if(!controller.signal.aborted)readFailed(reason);}
    finally {finish();}
  }
  async function loadLinks(includeHistory:boolean,offset=0) {
    const controller=begin();if(!controller)return;
    invalidate();
    try {
      const result=await workbooks.rowLinkHistory(id,version,sheet.name,includeHistory,offset,controller.signal);
      if(controller.signal.aborted)return;
      if(offset&&result.revision!==linkRevision) {
        setConflict(true);setError('Список изменился. Откройте сохранённые связи сначала.');return;
      }
      setHistory(includeHistory);setLinks(old=>offset?[...old,...result.items]:result.items);
      setLinksNext(result.next_offset);setLoaded(true);setConflict(false);
      if(!offset){setLinkRevision(result.revision);onRevisionSeen(result.revision);}
    } catch (reason) {if(!controller.signal.aborted)readFailed(reason);}
    finally {finish();}
  }
  function readFailed(reason:unknown) {
    setError(errorText(reason));
    if(reason instanceof ApiError&&reason.status===401)onSessionExpired?.();
    if(reason instanceof ApiError&&reason.status===409)setConflict(true);
  }
  async function inspect() {
    if(!ready||!choice)return;
    const controller=begin();if(!controller)return;
    setPreview(undefined);setNotice('');
    try {
      const selectedRows=rows.filter(row=>picked.has(row.key));
      const latest=await workbooks.rowLinkCurrent(id,version,sheet.name,selectedRows.map(row=>row.row),controller.signal);
      if(controller.signal.aborted)return;
      if(latest.revision!==linkRevision) {
        setConflict(true);setError('Связи изменились. Обновите список перед сверкой.');return;
      }
      const inBatch=new Map(latest.items.map(link=>[link.row,link.revision]));
      const target=targetOf(choice);
      const input={sheet:sheet.name,checked_on:date,source_sha256:sourceSha,expected_revision:linkRevision,reason:reason.trim(),manual,
        rows:selectedRows.map(row=>({row:row.row,header_row:row.header_row,address:row.address,target,supersedes_revision:inBatch.get(row.row)}))};
      const result=await workbooks.rowLinkPreview(id,version,input,controller.signal);
      if(!controller.signal.aborted)setPreview({result,input,mapping});
    } catch(reason) {
      if(!controller.signal.aborted)readFailed(reason);
    } finally {finish();}
  }
  async function save(command:RowLinksCommand) {
    if(!begin())return;
    onLocked(true);setAttempt(command);
    try {
      const result=await workbooks.rowLinkSave(id,version,command);
      if(!mounted.current)return;
      setLinkRevision(result.revision);
      onSaved(result.revision,command.expected_revision);
      setLinks(old=>[...old.filter(link=>!result.links.some(value=>value.row===link.row)),...result.links].sort((a,b)=>a.row-b.row));
      setNotice(`Сохранено связей: ${result.confirmed_count}`);
      setPicked(new Set());setPreview(undefined);setAttempt(undefined);onLocked(false);
    } catch(reason) {
      if(!mounted.current)return;
      if(reason instanceof ApiError&&reason.status===401)onSessionExpired?.();
      const uncertain=!(reason instanceof ApiError)||reason.status===401||reason.status===408||reason.status>=500||
        (!!attempt&&reason.status!==409);
      setError(uncertain?'Ответ не получен. Повторите тот же запрос, чтобы узнать результат.':errorText(reason));
      if(!uncertain){setAttempt(undefined);onLocked(false);}
      if(reason instanceof ApiError&&reason.status===409){setPreview(undefined);setConflict(true);}
    } finally {finish();}
  }

  if(normLink)return <WorkbookNormReview key={`${normLink.row}:${normLink.revision}`} id={id} version={version}
    link={normLink} sourceLabel={describeNorm(normLink.norm_source)} unavailable={reviewUnavailable}
    onBack={()=>{setNormLink(undefined);onReviewExit();}}
    onLocked={value=>onLocked(value,true)} sessionExpired={sessionExpired} onSessionExpired={onSessionExpired}/>;

  return <section className="workbook-preparation__body" aria-busy={busy}>
    <h3 ref={focused} tabIndex={-1}>Связи строк · {sheet.name}</h3>
    <p className="text-sm text-muted">Выберите точную редакцию для строк. Связь не утверждает норму и не добавляет работы в календарь.</p>
    {error&&<p role="alert">{error}</p>}
    {sessionExpired&&<Button variant="secondary" onClick={onSessionExpired}>Войти снова</Button>}
    {notice&&<p role="status">{notice}</p>}
    <fieldset className="workbook-preparation__block" disabled={locked||conflict}>
      <legend>Редакция и исходные строки</legend>
      <div className="workbook-preparation__fields">
        <FormField label="Дата проверки редакции"><Input type="date" value={date} onChange={event=>{
          invalidate();setDate(event.target.value);setChoices([]);setSearched(false);setSelected('');setChoicesNext(null);
        }}/></FormField>
        <FormField label="Поиск редакции"><Input type="search" value={query} maxLength={120} onChange={event=>{
          setQuery(event.target.value);setChoices([]);setSearched(false);setSelected('');setChoicesNext(null);invalidate();
        }}/></FormField>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="secondary" disabled={!date} onClick={()=>void search()}>Найти редакции</Button>
        {choicesNext!==null&&<Button size="sm" variant="secondary" onClick={()=>void search(choicesNext)}>Ещё редакции</Button>}
      </div>
      {searched&&!choices.length&&<Callout>На указанную дату не найдено действующих редакций по этому запросу.</Callout>}
      <FormField label="Привязка для выбранных строк"><Select value={selected} onChange={event=>{invalidate();setSelected(event.target.value);}}>
        <option value="">Выберите точную редакцию</option>
        {choices.map(item=><option key={item.binding_id} value={item.binding_id}>
          {item.asset_code} · {item.operation_name} · редакция {item.edition_code} · правило {item.rule_version}
          {` · ${item.effective_from}–${item.effective_until??'без окончания'} · ${item.binding_id.slice(0,8)}`}
        </option>)}
      </Select></FormField>
      <FormField label="Группа строк"><Select value={group} onChange={event=>{setGroup(event.target.value);setPage(0);}}>
        <option value="">Все группы</option>{groups.map(name=><option key={name}>{name}</option>)}
      </Select></FormField>
      {!!groupRows.length&&<Button variant="secondary" size="sm" disabled={groupRows.length>rowLimit} onClick={()=>{
        const next=new Set(picked);
        for(const row of groupRows)next.add(row.key);
        changeSelection(next);
      }}>Выбрать строки группы</Button>}
      <p className="text-sm text-muted">Выбрано строк: {picked.size}</p>
      <ul className="grid gap-1">
        {groupRows.slice(page*pageSize,(page+1)*pageSize).map(row=><li key={row.key}>
          <label className="workbook-preparation__check"><input type="checkbox" checked={picked.has(row.key)}
            onChange={event=>{
              const next=new Set(picked);
              if(event.target.checked)next.add(row.key);else next.delete(row.key);
              changeSelection(next);
            }}/>{row.address} · {row.title}{current.has(row.row)?' · связь уже сохранена':''}</label>
        </li>)}
      </ul>
      {groupRows.length>pageSize&&<div className="flex flex-wrap gap-2">
        <Button variant="secondary" size="sm" disabled={page===0} onClick={()=>setPage(value=>value-1)}>Предыдущие строки</Button>
        <Button variant="secondary" size="sm" disabled={(page+1)*pageSize>=groupRows.length} onClick={()=>setPage(value=>value+1)}>Следующие строки</Button>
      </div>}
      <FormField label="Основание сопоставления"><Input value={reason} maxLength={1000} onChange={event=>{
        invalidate();setReason(event.target.value);
      }}/></FormField>
      <Button disabled={!ready} onClick={()=>void inspect()}>Проверить связи</Button>
    </fieldset>
    {preview&&<section aria-label="Результат сверки" className="workbook-preparation__block">
      {preview.result.issues.map(issue=><p role="alert" key={issue.row}>{issue.address} · {issue.message}</p>)}
      <ul className="grid gap-1">{preview.result.links.map(link=><li key={link.row}>
        <span>{link.address} · редакция {link.edition_code}</span><br/>
        <span className="text-sm text-muted">{describeNorm(link.norm_source)}</span>
      </li>)}</ul>
      {!attempt&&<Button disabled={busy||!preview.result.can_confirm} onClick={()=>
        void save({...preview.input,request_id:crypto.randomUUID()})}>Подтвердить связи без публикации</Button>}
    </section>}
    {attempt&&<div className="flex flex-wrap gap-2">
      <Button disabled={busy||sessionExpired} onClick={()=>void save(attempt)}>Повторить подтверждение</Button>
      <Button variant="secondary" disabled={busy} onClick={()=>{
        if(window.confirm('Закрыть без получения квитанции? Сопоставление могло сохраниться.')){
          setAttempt(undefined);onLocked(false);setPreview(undefined);setConflict(true);
        }
      }}>Закрыть попытку без проверки</Button>
    </div>}
    <section className="workbook-preparation__block">
      <h4>Сохранённые связи</h4>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" size="sm" disabled={locked} onClick={()=>void loadLinks(false)}>Обновить сохранённые связи</Button>
        <Button variant="secondary" size="sm" disabled={locked} aria-pressed={history} onClick={()=>void loadLinks(!history)}>
          {history?'Только действующие связи':'История связей'}
        </Button>
      </div>
      {!links.length?<p className="text-sm text-muted">{loaded?'Для этого листа связей ещё нет.':'Связи ещё не загружены.'}</p>:
        <ul aria-label="Сохранённые связи" className="grid gap-1">
          {links.map(link=><li key={`${link.row}:${link.revision}`} className="min-w-0 break-words">
            {link.address} · редакция {link.edition_code} · решение {link.revision}
            <p className="text-sm text-muted">{link.checked_on} · {link.reason}</p>
            <Button variant="secondary" size="sm" disabled={locked} onClick={()=>setNormLink(link)}>
              Сверить норму {link.address}
            </Button>
          </li>)}
        </ul>}
      {linksNext!==null&&<Button variant="secondary" size="sm" disabled={locked||conflict} onClick={()=>void loadLinks(history,linksNext)}>Показать ещё связи</Button>}
    </section>
    <Button variant="secondary" disabled={locked} onClick={onBack}>К настройкам ППР</Button>
  </section>;
}
