import {useEffect,useRef,useState} from 'react';
import {Link} from 'react-router-dom';
import {workbooks} from '@/shared/api/workbooks';
import {portfolioPlansApi,type WorkbookEvidenceClaim,type WorkbookEvidenceFact} from '@/shared/api/portfolioPlans';
import type {Requirement} from '@/shared/api/requirements';
import {formatDate} from '@/shared/lib/format';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {FormField,Input,Select} from '@/shared/ui/Form';
import {LoadingState,ErrorState} from '@/shared/ui/States';
import {PlanningPages} from './PlanningChoices';

type Selection={claim:WorkbookEvidenceClaim;bookName:string;operation:string;sourceDate:string;slot?:number|null};
export type EvidenceSelection=Selection[];
const slotLabel=(slot?:number|null)=>slot?` · выполнение № ${slot}`:'';

export function EvidenceEditor({item,selected,onChange,onPending}:{item:Requirement|null;selected:EvidenceSelection;
  onChange:(value:EvidenceSelection)=>void;onPending:(value:boolean)=>void}) {
  const [book,setBook]=useState<{key:string;name:string}|null>(null);
  const [version,setVersion]=useState<number>();
  const [sheet,setSheet]=useState('');
  const [address,setAddress]=useState('');
  const [reason,setReason]=useState('');
  const [busy,setBusy]=useState(false);
  const [offset,setOffset]=useState(0);
  const [historyOffset,setHistoryOffset]=useState(0);
  const [error,setError]=useState('');
  const [open,setOpen]=useState(false);
  const active=useRef(false);
  const disclosure=useRef<HTMLElement>(null);
  useEffect(()=>{
    if(item){setOpen(true);disclosure.current?.focus();}
  },[item]);
  const books=useApiQuery(()=>open?workbooks.list(offset):Promise.resolve(null),[open,offset]);
  const versions=useApiQuery(()=>book?workbooks.versions(book.key,historyOffset):Promise.resolve(null),[book,historyOffset]);
  const sheets=useApiQuery(()=>book&&version?workbooks.preparation(book.key,version):Promise.resolve(null),[book,version]);
  const coordinate=address.trim().toUpperCase();
  const match=/^([A-Z]{1,3})([1-9][0-9]{0,6})$/.exec(coordinate);
  const row=Number(match?.[2]);
  const ready=!!(item&&book&&version&&sheet&&match&&row>=2&&row<=1048576&&reason.trim())&&!busy;
  const remove=(index:number)=>onChange(selected.filter((_,key)=>index!==key));

  async function add() {
    if(!ready||!item||!book||!version||active.current)return;
    active.current=true;setBusy(true);onPending(true);setError('');
    try {
      if(selected.some(({claim})=>claim.book_id===book.key&&claim.version===version&&claim.sheet===sheet&&claim.address===coordinate)){
        setError('Эту ячейку уже выбрали. Удалите прежний выбор перед заменой.');return;
      }
      const link=(await workbooks.rowLinkCurrent(book.key,version,sheet,[row])).items[0];
      if(!link||link.target.binding_id!==item.binding_id||link.target.maintenance_rule_id!==item.rule_id){
        setError('Для строки нет подтверждённой связи с точной редакцией этого обязательства. Сначала сверьте связь в книге.');return;
      }
      onChange([...selected,{bookName:book.name,operation:item.title,sourceDate:item.source_date,slot:item.execution_slot,claim:{
        book_id:book.key,version,source_sha256:link.source_sha256,sheet,address:coordinate,link_revision:link.revision,
        requirement_id:item.requirement_id,reason:reason.trim(),
      }}]);
      setReason('');setAddress('');
    } catch(error) {
      setError(error instanceof Error?error.message:'Не удалось сверить связь строки.');
    } finally {active.current=false;setBusy(false);onPending(false);}
  }

  return <details open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary ref={disclosure}>Отметки из сохранённых книг для сравнения{selected.length>0&&` · ${selected.length}`}</summary>
    <div className="mt-3 space-y-3">
      <p className="text-sm text-muted">Отметки сохраняются как сведения об исходном расписании. Они не меняют сроки, трудоёмкость и расчёт бригад.</p>
      {selected.length>0&&<ul className="space-y-2" aria-label="Выбранные отметки">{selected.map(({claim,bookName,operation,sourceDate,slot},index)=>
        <li key={`${claim.book_id}:${claim.version}:${claim.sheet}:${claim.address}`} className="break-words text-sm">
          {bookName} · версия {claim.version} · {claim.sheet}!{claim.address} → {operation} за {formatDate(sourceDate)}{slotLabel(slot)}{' '}
          <Button size="sm" variant="ghost" disabled={busy} onClick={()=>remove(index)}>Убрать {claim.address}</Button>
        </li>)}</ul>}
      {!item?<Callout>Сначала выберите «Сопоставить отметку Excel» у новой работы в составе обязательств.</Callout>:
        <fieldset disabled={busy} className="min-w-0 space-y-3">
          <legend className="break-words font-semibold">{item.title} · {formatDate(item.source_date)}{slotLabel(item.execution_slot)}</legend>
          {books.status==='error'&&<ErrorState description={books.error}/>}
          {books.status==='loading'&&<LoadingState label="Чтение сохранённых книг"/>}
          <FormField label="Исходная книга"><Select value={book?.key??''} onChange={event=>{
            const found=books.data?.items.find(entry=>entry.book_id===event.target.value);
            setBook(found?{key:found.book_id,name:found.filename}:null);
            setHistoryOffset(0);setVersion(undefined);setSheet('');setError('');
          }}><option value="">Выберите книгу</option>
            {book&&!books.data?.items.some(entry=>entry.book_id===book.key)&&<option value={book.key}>{book.name}</option>}
            {books.data?.items.filter(entry=>entry.document_type==='maintenance_schedule').map(entry=>
              <option key={entry.book_id} value={entry.book_id}>{entry.filename}</option>)}
          </Select></FormField>
          <PlanningPages offset={offset} total={books.data?.total??0} onPage={setOffset}/>
          {book&&<><FormField label="Версия исходной книги"><Select value={version??''} onChange={event=>{
            setVersion(Number(event.target.value)||undefined);setSheet('');setError('');
          }}>
            <option value="">Выберите версию</option>
            {version&&!versions.data?.items.some(entry=>entry.version===version)&&<option value={version}>Версия {version}</option>}
            {versions.data?.items.map(entry=><option key={entry.version} value={entry.version}>Версия {entry.version}</option>)}
          </Select></FormField>
          {versions.status==='error'&&<ErrorState description={versions.error}/>}
          <PlanningPages offset={historyOffset} total={versions.data?.total??0} onPage={setHistoryOffset}/></>}
          {version&&<FormField label="Лист отметки"><Select value={sheet} onChange={event=>setSheet(event.target.value)}>
            <option value="">Выберите лист</option>
            {sheets.data?.source_sheets.map(name=><option key={name}>{name}</option>)}
          </Select></FormField>}
          {sheets.status==='error'&&<ErrorState description={sheets.error}/>}
          <div className="grid gap-3 sm:grid-cols-2"><FormField label="Адрес отметки"><Input maxLength={10} value={address} onChange={event=>setAddress(event.target.value)}/></FormField>
          <FormField label="Основание связи с обязательством"><Input maxLength={1000} value={reason} onChange={event=>setReason(event.target.value)}/></FormField></div>
          {error&&<p role="alert">{error}</p>}
          <Button variant="secondary" disabled={!ready||selected.length>=100} onClick={()=>void add()}>Добавить для сравнения</Button>
        </fieldset>}
    </div>
  </details>;
}

export function EvidenceFacts({items}:{items:WorkbookEvidenceFact[]}) {
  return items.length===0?<p className="text-sm text-muted">Для этой версии не выбраны исходные отметки.</p>:
    <ul className="grid gap-2" aria-label="Проверенные отметки">
      {items.map(item=><li key={`${item.book_id}:${item.version}:${item.sheet}:${item.address}`} className="min-w-0 break-words rounded-lg border border-line p-3 text-sm">
        <Link className="text-accent underline" to={'/planning?'+new URLSearchParams({
          book:item.book_id,version:String(item.version),sheet:item.sheet,
        })}>{item.book_name} · версия {item.version} · {item.sheet}!{item.address}</Link>
        <p>Отметка «{item.raw}» · {item.observed_on?`исходная дата ${formatDate(item.observed_on)}`:'исходная дата не определена'}</p>
        <p>Обязательство: {item.normative_title} за {formatDate(item.normative_source_date)}{slotLabel(item.normative_execution_slot)} · срок {formatDate(item.normative_due_date)}</p>
        <p className="text-muted">Срок не выводится из отметки. {item.reason}</p>
      </li>)}
    </ul>;
}

export function SavedEvidence({id,revision}:{id:string;revision:number}) {
  const [open,setOpen]=useState(false);
  const query=useApiQuery(()=>open?portfolioPlansApi.workbookEvidence(id,revision):Promise.resolve(null),
    [id,revision,open]);
  return <details className="rounded-xl border border-line p-4" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary className="font-semibold">Исходные отметки Excel · версия {revision}</summary>
    {open&&<div className="mt-3">{query.status==='loading'?<LoadingState label="Чтение отметок версии"/>:
      query.status==='error'?<ErrorState description={query.error}/>:query.data&&<EvidenceFacts items={query.data.items}/>}</div>}
  </details>;
}
