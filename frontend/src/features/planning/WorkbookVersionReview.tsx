import {useEffect,useRef,useState,type RefObject} from 'react';
import {ApiError} from '@/shared/api/request';
import {workbooks,type WorkbookDiff,type WorkbookDiffCell,type WorkbookDiffItem,type WorkbookVersion} from '@/shared/api/workbooks';
import {Button,buttonClassName} from '@/shared/ui/Button';
import {FileInput} from '@/shared/ui/FileInput';
import {Modal} from '@/shared/ui/Modal';
import {LoadingState} from '@/shared/ui/States';

const fields={type:'Тип',value:'Значение',formula:'Формула',cache:'Сохранённый результат',number_format:'Числовой формат'};
const marks={added:'Добавлено',removed:'Удалено',modified:'Изменено'};
const cellTypes:Record<string,string>={text:'текст',n:'число',b:'логический',d:'дата',e:'ошибка',str:'текст',blank:'пустая'};
const diffError=(reason:unknown)=>reason instanceof Error?reason.message:'Не удалось проверить версии. Повторите попытку.';

function CellValue({cell,showType}:{cell:WorkbookDiffCell|null;showType:boolean}) {
  if(!cell)return <>Ячейки нет</>;
  const literal=cell.text??cell.raw;
  const format=cell.number_format;
  return <div className="space-y-1">
    {showType&&<small>Тип: {cellTypes[cell.source_type]??cell.source_type}</small>}
    {cell.formula?<div>
      <p className="whitespace-pre-wrap break-all">={cell.formula.text.text}{cell.formula.text.truncated?'…':''}</p>
      {cell.formula.type!=='normal'&&<small>Составная формула{cell.formula.ref?` · ${cell.formula.ref}`:''}</small>}
      {Object.keys(cell.formula.attributes).length>0&&<p className="break-all text-sm">
        Параметры формулы: {Object.entries(cell.formula.attributes).map(([key,value])=>`${key}=${value}`).join(' · ')}
      </p>}
      <p className="whitespace-pre-wrap break-all">Сохранённый результат: {cell.cache
        ? (cell.cache.text??cell.cache.raw).text||'пусто' : 'отсутствует'}{cell.cache&&(cell.cache.text??cell.cache.raw).truncated?'…':''}</p>
    </div>:literal?.text
      ?<p className="whitespace-pre-wrap break-all">{literal.text}{literal.truncated?'…':''}</p>
      :<span>Пустая ячейка</span>}
    {format&&<small className="break-all text-muted">Формат: {format.value.text}{format.value.truncated?'…':''}</small>}
  </div>;
}

function Difference({item}:{item:WorkbookDiffItem}) {
  if(item.kind==='date_system')return <p>Система дат: {item.before} → {item.after}</p>;
  if(item.kind==='sheet'){
    const label=(sheet:NonNullable<typeof item.after>)=>`№ ${sheet.position}${sheet.state==='visible'?'':sheet.state==='veryHidden'?' · особо скрытый':' · скрытый'}`;
    return <p className="break-words">Лист «{item.sheet}»: {item.before&&item.after
      ? `${label(item.before)} → ${label(item.after)}` : item.after?`добавлен (${label(item.after)})`:'удалён'}</p>;
  }
  const hidden=[item.sheet_state_before,item.sheet_state_after].some(state=>state==='hidden'||state==='veryHidden');
  return <>
    <p className="break-words font-semibold">{item.sheet} · {item.column}{item.row}{hidden?' · скрытый лист':''}</p>
    <p className="text-sm text-muted">{marks[item.change]}{item.fields.length?` · ${item.fields.map(field=>fields[field]).join(', ')}`:''}</p>
    <dl className="mt-2 grid min-w-0 gap-2 sm:grid-cols-2">
      <div className="min-w-0 rounded-lg bg-raised/50 p-2"><dt className="text-sm text-muted">Было</dt><dd><CellValue cell={item.before} showType={item.fields.includes('type')}/></dd></div>
      <div className="min-w-0 rounded-lg bg-raised/50 p-2"><dt className="text-sm text-muted">Стало</dt><dd><CellValue cell={item.after} showType={item.fields.includes('type')}/></dd></div>
    </dl>
  </>;
}

function Results({result,previous,onPage,disabled=false}:{result:WorkbookDiff;previous?:number;onPage:(next:number)=>void;disabled?:boolean}) {
  return <section aria-label="Отличия версий" className="space-y-3">
    <p className="text-sm text-muted">Сравниваем листы, значения, формулы, сохранённые результаты и числовые форматы. Не пересчитываем формулы и не сравниваем всё оформление.</p>
    {result.total?<><p role="status" className="text-sm">Отличий: {result.total} · {result.offset+1}–{result.offset+result.items.length}</p>
      <ul className="space-y-2">{result.items.map((item,index)=><li className="min-w-0 rounded-xl border border-line p-3" key={result.offset+index}>
        <Difference item={item}/>
      </li>)}</ul>
      {(previous!==undefined||result.next_offset!==null)&&<nav aria-label="Страницы отличий" className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={disabled||previous===undefined} onClick={()=>previous!==undefined&&onPage(previous)}>Предыдущая страница</Button>
        <Button variant="secondary" disabled={disabled||result.next_offset===null} onClick={()=>onPage(result.next_offset!)}>Следующая страница</Button>
      </nav>}</>
      :<p role="status">{result.same_bytes?'Файлы совпадают побайтово.':'В проверяемых полях различий нет; файлы различаются.'}</p>}
  </section>;
}

function useDiffPages() {
  const previous = useRef(new Map<number, number>());
  return {
    previous:(offset:number)=>previous.current.get(offset),
    move:(current:number,next:number)=>{if(next>current)previous.current.set(next,current);},
    reset:()=>previous.current.clear(),
  };
}

type DialogProps={book:WorkbookVersion;onClose:()=>void;portalTarget:HTMLElement|null};

export function WorkbookComparison({book,base,onClose,portalTarget}:DialogProps&{base:number}) {
  const [offset,setOffset]=useState(0);
  const [rev,setRev]=useState(0);
  const [result,setResult]=useState<WorkbookDiff>();
  const [error,setError]=useState('');
  const closeButton=useRef<HTMLButtonElement>(null);
  const pages=useDiffPages();
  const {book_id:id,version}=book;
  useEffect(()=>{
    const controller=new AbortController();
    void workbooks.diff(id,version,base,offset,controller.signal).then(data=>{
      if(!controller.signal.aborted)setResult(data);
    },reason=>{if(!controller.signal.aborted)setError(diffError(reason));});
    return ()=>controller.abort();
  },[id,version,base,offset,rev]);
  function load(next:number) {
    closeButton.current?.focus({preventScroll:true});
    setResult(undefined);setError('');setOffset(next);setRev(value=>value+1);
  }
  return <Modal open size="wide" instant fitVisualViewport portalTarget={portalTarget} title="Сравнение версий Excel"
    description={`База: версия ${base}. Открытая версия: ${version}. Сравниваются только сохранённые версии; черновик остаётся в таблице.`}
    onClose={onClose} footer={<button ref={closeButton} type="button" className={buttonClassName('secondary')}
      data-dialog-autofocus onClick={onClose}>К таблице</button>}>
    {error?<div role="alert" className="space-y-2"><p>{error}</p><Button variant="secondary" onClick={()=>load(offset)}>Повторить</Button></div>
      :result?<Results result={result} previous={pages.previous(result.offset)} onPage={next=>{
        pages.move(result.offset,next);load(next);
      }}/>:<LoadingState label="Сравниваем версии"/>}
  </Modal>;
}

type SaveAttempt={base:number;file:File;key:string};
export function WorkbookReplacement({book,onClose,onSaved,portalTarget,locked,sessionExpired,onSessionExpired}:DialogProps&{
  onSaved:(record:WorkbookVersion)=>void;locked:RefObject<boolean>;sessionExpired:boolean;onSessionExpired:()=>void;
}) {
  const [base,setBase]=useState(book.version);
  const [file,setFile]=useState<File|null>(null);
  const [preview,setPreview]=useState<WorkbookDiff>();
  const [busy,setBusy]=useState<'preview'|'save'|'latest'|null>(null);
  const [attempt,setAttempt]=useState<SaveAttempt>();
  const [stale,setStale]=useState(false);
  const [error,setError]=useState('');
  const pages=useDiffPages();
  const pending=useRef(false);
  const previewHeading=useRef<HTMLParagraphElement>(null);
  const mounted=useRef(false);
  const reading=useRef<AbortController|null>(null);
  useEffect(()=>{
    mounted.current=true;
    return ()=>{mounted.current=false;reading.current?.abort();locked.current=false;};
  },[locked]);

  function close() {
    if(locked.current)return;
    reading.current?.abort();
    onClose();
  }
  async function check(offset=0) {
    if(!file||pending.current||attempt||stale||sessionExpired)return;
    previewHeading.current?.focus({preventScroll:true});
    const controller=new AbortController();
    reading.current=controller;pending.current=true;
    setBusy('preview');setError('');setPreview(undefined);
    try {const data=await workbooks.previewReplacement(book.book_id,base,file,offset,controller.signal);
      if(!controller.signal.aborted)setPreview(data);}
    catch(reason) {
      if(!controller.signal.aborted){
        setError(diffError(reason));
        if(reason instanceof ApiError&&reason.status===409){pages.reset();setStale(true);}
        if(reason instanceof ApiError&&reason.status===401)onSessionExpired();
      }
    } finally {pending.current=false;if(!controller.signal.aborted)setBusy(null);}
  }
  async function save(command:SaveAttempt) {
    if(pending.current||sessionExpired)return;
    previewHeading.current?.focus({preventScroll:true});
    pending.current=true;locked.current=true;setAttempt(command);setBusy('save');setError('');
    try {
      const record=await workbooks.saveReplacement(book.book_id,command.base,command.file,command.key);
      if(!mounted.current)return;
      locked.current=false;
      onSaved(record);
    } catch(reason) {
      if(!mounted.current)return;
      if(reason instanceof ApiError&&reason.status===401)onSessionExpired();
      // Validation can fail before the server looks up an already committed receipt.
      // A retry error does not disprove the first write.
      const unknown=!(reason instanceof ApiError)||reason.status===401||reason.status===408||reason.status>=500
        ||!!attempt&&reason.status!==409;
      setError(unknown?'Ответ о сохранении не получен. Повторите тот же запрос, чтобы проверить результат.':diffError(reason));
      if(!unknown){
        setAttempt(undefined);locked.current=false;
        if(reason instanceof ApiError&&reason.status===409){pages.reset();setStale(true);setPreview(undefined);}
      }
    } finally {pending.current=false;if(mounted.current)setBusy(null);}
  }
  async function chooseLatest() {
    if(pending.current||sessionExpired)return;
    previewHeading.current?.focus({preventScroll:true});
    const controller=new AbortController();
    reading.current=controller;pending.current=true;
    setBusy('latest');setError('');
    try {
      const latest=(await workbooks.versions(book.book_id,0,controller.signal)).items[0];
      if(!latest)throw new Error('В книге нет доступных версий.');
      if(!controller.signal.aborted){setBase(latest.version);setStale(false);}
    } catch(reason) {
      if(!controller.signal.aborted){
        setError(diffError(reason));
        if(reason instanceof ApiError&&reason.status===401)onSessionExpired();
      }
    }
    finally {pending.current=false;if(!controller.signal.aborted)setBusy(null);}
  }
  const ready=!!preview&&preview.base.version===base&&!!file&&!stale;
  const paused=!!busy||sessionExpired;
  return <Modal open size="wide" instant fitVisualViewport portalTarget={portalTarget} title="Загрузить новую версию Excel"
    description={`${book.filename} · база: версия ${base}. Предпросмотр не сохраняет файл. Новая версия не обновляет календарь ППР.`} onClose={close}
    footer={<>
      {!attempt&&<Button variant="secondary" onClick={close}>Отмена</Button>}
      {!attempt&&!stale&&!ready&&<Button disabled={!file||paused} onClick={()=>void check()}>Проверить отличия</Button>}
      {ready&&!attempt&&!preview.same_bytes&&<Button disabled={paused} onClick={()=>{
        if(file)void save({base,file,key:crypto.randomUUID()});
      }}>Сохранить новой версией без публикации</Button>}
      {stale&&<Button disabled={paused} onClick={()=>void chooseLatest()}>Выбрать актуальную версию</Button>}
      {attempt&&<Button disabled={paused} onClick={()=>void save(attempt)}>{busy==='save'?'Сохраняем новую версию…':'Повторить сохранение'}</Button>}
    </>}>
    <div className="space-y-4">
      <FileInput aria-label="Файл новой версии" compactFormat="XLSX" accept=".xlsx" selectedFile={file}
        disabled={paused||!!attempt} onChange={event=>{
          pages.reset();setFile(event.target.files?.[0]??null);setPreview(undefined);setError('');
        }}/>
      {error&&<p role="alert">{error}</p>}
      {sessionExpired&&<Button variant="secondary" onClick={onSessionExpired}>Войти снова</Button>}
      <p tabIndex={-1} ref={previewHeading} className="sr-only">Предпросмотр отличий</p>
      {busy==='preview'&&<LoadingState label="Сравниваем файл с сохранённой версией"/>}
      {preview&&<Results result={preview} previous={pages.previous(preview.offset)} onPage={next=>{
        pages.move(preview.offset,next);void check(next);
      }} disabled={paused||!!attempt}/>}
      {attempt&&!busy&&<Button variant="ghost" onClick={()=>{
        if(window.confirm('Закрыть без проверки результата? Новая версия уже могла сохраниться.')){
          locked.current=false;onClose();
        }
      }}>Закрыть без проверки результата</Button>}
    </div>
  </Modal>;
}
