import { lazy, Suspense, useDeferredValue, useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { ApiError } from '@/shared/api/request';
import { workbooks, type ScheduleCheck, type ScheduleFile, type ScheduleIssue, type ScheduleOptions, type SchedulePurpose, type SheetChoice, type ScheduleState, type WorkbookCellsSaved, type WorkbookType, type WorkbookVersion } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button, buttonClassName } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { FileInput } from '@/shared/ui/FileInput';
import { Icon } from '@/shared/ui/Icon';
import { Modal } from '@/shared/ui/Modal';
import { EmptyState, ErrorState, LoadingState } from '@/shared/ui/States';
import { formatDate, pluralize } from '@/shared/lib/format';
import { WorkbookOrderChanges } from './WorkbookOrderChanges';
import { WorkbookComparison, WorkbookReplacement } from './WorkbookVersionReview';
import { ProcurementMonths } from './ProcurementMonths';
import { WorkbookOrderTemplate } from './WorkbookOrderTemplate';
import { WorkbookPlanningReview } from './WorkbookPlanningReview';
import './workbook-workspace.css';

const labels:Record<WorkbookType,string> = {
  maintenance_schedule:'График ТО и ППР', procurement_plan:'План закупок', registry:'Реестр оборудования', parts:'Перечень деталей', other:'Таблица Excel',
};
const purposeHelp:Record<WorkbookType,string> = {
  maintenance_schedule:'Проверьте работы и сроки. Сохранение проверенного графика обновляет календарь ППР.',
  procurement_plan:'Проверьте позиции и даты для помесячной сводки закупок.',
  registry:'Сверьте коды и данные листа «Оборудование» с реестром объекта.',
  parts:'Проверьте позиции на листе «Детали» и их привязки к оборудованию.',
  other:'Откройте книгу для просмотра и правки в Excel-редакторе.',
};
const states:Record<ScheduleState,string> = {
  unchecked:'Ожидает проверки', source_only:'Файл сохранён', needs_data:'Требуется исправление данных',
  requires_review:'Требуется сверка', ready:'Готов к сохранению', updated:'Расписание обновлено', current:'График актуален',
  update_failed:'Ошибка обновления расписания',
};
const WorkbookDataGrid=lazy(()=>import('./WorkbookDataGrid').then(module=>({default:module.WorkbookDataGrid})));
const sourceOnly:ScheduleCheck={state:'source_only',recognized:0,added:0,changed:0,starts_on:null,ends_on:null,issue_count:0,issues:[]};
const failure=(error:unknown)=>error instanceof Error?error.message:'Не удалось выполнить действие.';
const changedAt=(value:string,timezone:string)=>new Date(value).toLocaleString('ru-RU',{timeZone:timezone,dateStyle:'short',timeStyle:'short'});
const period=(start:string|null,end:string|null)=>start&&end?formatDate(start)+(start===end?'':' — '+formatDate(end)):'Не указан';
type Select=(id:string,version:number,edit?:boolean,sheet?:string,uploadType?:WorkbookType)=>void;
type Props={bookId:string;version:number;initialSheet?:string;uploadPage?:boolean;uploadType?:string|null;mayEdit:boolean; timezone:string;siteName?:string;
  uploadDialog?:boolean; listPath?:string; onSelect:Select; onOpenCatalog:(id:string)=>Promise<void>};

export function WorkbookWorkspace({bookId,version,initialSheet='',uploadPage,uploadType,uploadDialog=false,listPath='/planning',
  mayEdit,timezone,siteName,onSelect,onOpenCatalog}:Props) {
  const [receipt,setReceipt]=useState<WorkbookCellsSaved|null>(null);
  const reviewType=mayEdit&&uploadType&&Object.hasOwn(labels,uploadType)?uploadType as WorkbookType:undefined;
  const select:Select=(...args)=>{setReceipt(null);onSelect(...args);};
  function saved(result:WorkbookCellsSaved,sheet:string) {
    setReceipt(result);
    onSelect(result.workbook.book_id,result.workbook.version,true,sheet);
  }
  const reviewing=!!(bookId&&reviewType);
  return <>
    {(!bookId&&(!uploadPage||uploadDialog))&&<div inert={uploadDialog} aria-hidden={uploadDialog||undefined}>
      <ScheduleList mayEdit={mayEdit} timezone={timezone} listPath={listPath} onSelect={select} onOpenCatalog={onOpenCatalog}/>
    </div>}
    {uploadPage&&<ScheduleUpload visible={!reviewing} dialog={uploadDialog} listPath={listPath} onSelect={select}/>}
    {((!uploadPage&&bookId)||reviewing)&&<SelectedWorkbook key={bookId+':'+version} id={bookId} version={version} initialSheet={initialSheet} timezone={timezone}
      siteName={siteName} mayEdit={mayEdit} reviewType={reviewType} listPath={listPath} onSelect={select} onSaved={saved} receipt={receipt}/>}
  </>;
}

function Pager({offset,total,onChange}:{offset:number;total:number;onChange:(value:number)=>void}) {
  if(total<=25)return null;
  return <nav aria-label="Страницы списка" className="flex flex-wrap items-center gap-2">
    <Button variant="secondary" disabled={!offset} onClick={()=>onChange(offset-25)}>Назад</Button>
    <span className="text-sm text-muted">{offset+1}–{Math.min(offset+25,total)} из {total}</span>
    <Button variant="secondary" disabled={offset+25>=total} onClick={()=>onChange(offset+25)}>Далее</Button>
  </nav>;
}

function ScheduleList({mayEdit,timezone,listPath,onSelect,onOpenCatalog}:{mayEdit:boolean;timezone:string;listPath:string;
  onSelect:Select;onOpenCatalog:Props['onOpenCatalog']}) {
  const [params,setParams]=useSearchParams();
  const location=useLocation();
  const pendingFilters=useRef({location,params});
  const uploadLink=useRef<HTMLAnchorElement>(null);
  const search=(params.get('schedule_q')??'').slice(0,120);
  const requestedKind=params.get('schedule_kind')??'';
  const kind=Object.hasOwn(labels,requestedKind)?requestedKind as WorkbookType:'';
  const requestedOffset=Number(params.get('schedule_offset'));
  const offset=Number.isInteger(requestedOffset)&&requestedOffset>=0&&requestedOffset<=1_000_000?requestedOffset:0;
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const [deletion,setDeletion]=useState<ScheduleFile|null>(null);
  const [deleting,setDeleting]=useState(false),[deleteError,setDeleteError]=useState('');
  const [deletedName,setDeletedName]=useState('');
  const [listRevision,refreshList]=useState(0);
  const searchInput=useRef<HTMLInputElement>(null);
  const q=useDeferredValue(search.trim());
  const result=useApiQuery(()=>workbooks.schedules(offset,q,kind),[offset,q,kind,listRevision],undefined,'schedule-files:'+JSON.stringify([offset,q,kind]));
  useEffect(()=>{
    if(location.state?.focusScheduleUpload)uploadLink.current?.focus({preventScroll:true});
  },[location.state]);
  function filter(key:string,value:string) {
    const pending=pendingFilters.current;
    const next=new URLSearchParams(pending.location===location?pending.params:params);
    next.delete('schedule_offset');
    if(value)next.set(key,value);
    else next.delete(key);
    pendingFilters.current={location,params:next};
    setParams(next,{replace:true,preventScrollReset:true});
  }
  async function open(action:()=>Promise<void>) {
    if(busy)return;
    setBusy(true);setError('');
    try {await action();}
    catch(reason) {setError(failure(reason));}
    finally {setBusy(false);}
  }
  async function remove() {
    if(deleting||!deletion?.book_id||!deletion.version)return;
    setDeleting(true);setDeleteError('');
    try {
      await workbooks.remove(deletion.book_id,deletion.version);
      setDeletedName(deletion.filename);
      setDeletion(null);
      refreshList(value=>value+1);
      requestAnimationFrame(()=>searchInput.current?.focus({preventScroll:true}));
    } catch(reason) {
      if(reason instanceof ApiError&&reason.status===409) {
        setDeletion(null);setError(failure(reason));refreshList(value=>value+1);
      } else setDeleteError(failure(reason));
    }
    finally {setDeleting(false);}
  }
  useEffect(()=>{
    if(result.status==='success'&&offset>0&&offset>=result.data.total) {
      const next=new URLSearchParams(params);
      const last=Math.max(0,Math.floor((result.data.total-1)/25)*25);
      if(last)next.set('schedule_offset',String(last));
      else next.delete('schedule_offset');
      setParams(next,{replace:true,preventScrollReset:true});
    }
  },[result,offset,params,setParams]);
  return <section className="schedule-files" aria-label="Графики Excel">
    <div className="schedule-files__heading">
      <h2 className="sr-only">Графики</h2>
      <div className="flex flex-wrap items-center gap-3">
        <a className="text-sm text-accent underline" href={workbooks.scheduleTemplate}>Скачать шаблон ППР</a>
        {mayEdit&&<Link ref={uploadLink} to={listPath.replace('/planning','/planning/upload')} className={buttonClassName()}>Загрузить график</Link>}
      </div>
    </div>
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    {deletedName&&<p role="status">«{deletedName}» удалена.</p>}
    <div className="schedule-files__filters">
      <label>Поиск графика<input ref={searchInput} name="schedule_q" type="search" autoComplete="off" value={search} maxLength={120} onChange={event=>filter('schedule_q',event.target.value)}/></label>
      <label>Тип графика<select name="schedule_kind" value={kind} onChange={event=>filter('schedule_kind',event.target.value)}>
        <option value="">Все типы</option>{Object.entries(labels).map(([id,label])=><option value={id} key={id}>{label}</option>)}
      </select></label>
      {mayEdit&&<details className="schedule-more"><summary>Ещё</summary><div className="schedule-more__panel">
        <Button variant="ghost" disabled={busy} onClick={()=>void open(async()=>{
          const saved=await workbooks.fromRegistry();onSelect(saved.book_id,saved.version,true);
        })}>Сохранить реестр как Excel</Button>
      </div></details>}
    </div>
    {result.status==='loading'&&<LoadingState/>}
    {result.status==='error'&&<ErrorState description={result.error}/>}
    {result.status==='success'&&(result.data.items.length===0
      ? <EmptyState title={q||kind?'Графики не найдены':'Нет книг для редактирования'}
          description={!q&&!kind&&mayEdit?'«Загрузить график» открывает таблицу для проверки и правок. Для уже рассчитанного плана повторная загрузка не нужна.':'Попробуйте другое название или тип графика.'}/>
      : <><ul className="schedule-files__list">
        {result.data.items.map(item=><li key={item.book_id??item.catalog_id} className="schedule-files__entry">
          <button type="button" className="schedule-files__row" disabled={busy||(!item.book_id&&!mayEdit)}
            onClick={()=>{
              if(item.book_id&&item.version)onSelect(item.book_id,item.version,true);
              else if(item.catalog_id)void open(()=>onOpenCatalog(item.catalog_id!));
            }}>
            <span>
              <strong>{item.filename}</strong>
              <small>{labels[item.document_type]} · {result.data.site}{item.sheet_count&&item.sheet_count>1?` · Листов: ${item.sheet_count}`:''}</small>
              {!!item.systems?.length&&<small>{item.systems.join(', ')}</small>}
            </span>
            <span className="schedule-files__dates">
              {item.starts_on&&item.ends_on?period(item.starts_on,item.ends_on)
                :(item.document_type==='maintenance_schedule'||item.document_type==='procurement_plan')&&'Период не указан'}
              <time dateTime={item.created_at}>{changedAt(item.created_at,timezone)}</time>
            </span>
            <span className="schedule-files__state" data-state={item.state}>{states[item.state]}</span>
          </button>
          {!!item.book_id&&!!item.version&&<Menu label="Ещё" accessibleLabel={`Действия с файлом ${item.filename}`}>
            <a href={workbooks.download(item.book_id,item.version)}>Скачать XLSX</a>
            {mayEdit&&<button type="button" className="text-danger" onClick={()=>{
              setError('');setDeleteError('');setDeletedName('');setDeletion(item);
            }}>Удалить книгу</button>}
          </Menu>}
        </li>)}
        </ul><Pager offset={offset} total={result.data.total} onChange={next=>filter('schedule_offset',next?String(next):'')}/></>)}
    {deletion&&<Modal open title="Удалить книгу Excel?" tone="danger" onClose={()=>{if(!deleting)setDeletion(null);}}
      footer={<><Button variant="secondary" data-dialog-autofocus disabled={deleting} onClick={()=>setDeletion(null)}>Отмена</Button>
        <Button variant="danger" disabled={deleting||!mayEdit} onClick={()=>void remove()}>{deleting?'Удаляем…':'Удалить книгу'}</Button></>}>
      <p className="break-words">«{deletion.filename}» и все её версии будут удалены без возможности восстановления. Работы в календаре, наряды и данные, перенесённые в реестр или каталог, сохранятся.</p>
      {deleteError&&<p role="alert" className="mt-3 text-danger">{deleteError}</p>}
    </Modal>}
  </section>;
}

function ScheduleUpload({onSelect,visible,dialog,listPath}:{onSelect:Select;visible:boolean;dialog:boolean;listPath:string}) {
  const [file,setFile]=useState<File|null>(null);
  const [uploadType,setUploadType]=useState<WorkbookType>('maintenance_schedule');
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const [rejectedFile,setRejectedFile]=useState(false);
  const [duplicate,setDuplicate]=useState<WorkbookVersion|null>(null);
  const heading=useRef<HTMLHeadingElement>(null);
  const duplicateNotice=useRef<HTMLDivElement>(null);
  const active=useRef(false);
  useEffect(()=>{
    active.current=visible;
    if(visible)heading.current?.focus({preventScroll:true});
    return ()=>{active.current=false;};
  },[visible]);
  useEffect(()=>{if(duplicate)duplicateNotice.current?.focus();},[duplicate]);

  async function uploadWorkbook(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if(busy||!file||rejectedFile||duplicate)return;
    setBusy(true);setError('');
    try {
      const saved=await workbooks.upload(file,uploadType);
      if(!active.current)return;
      if(saved.duplicate)setDuplicate(saved);
      else onSelect(saved.book_id,saved.version,true,undefined,uploadType);
    } catch(reason) {
      if(active.current) {
        setRejectedFile(reason instanceof ApiError&&(reason.status===413||reason.status===422));
        setError(reason instanceof TypeError?'Не удалось связаться с сервером. Повторите загрузку.':failure(reason));
      }
    }
    finally {if(active.current)setBusy(false);}
  }

  if(!visible)return null;
  const close=()=>{if(!busy)onSelect('',0);};
  const form=<>
    <form aria-label="Загрузить график" className="schedule-upload__form" aria-busy={busy} onSubmit={uploadWorkbook}>
      <div className="schedule-upload__field">
        <label htmlFor="schedule-upload-file" className="sr-only">Файл графика</label>
        <FileInput id="schedule-upload-file" aria-label="Исходный XLSX" accept=".xlsx" compactFormat="XLSX" aria-required="true" selectedFile={file} disabled={busy}
          onChange={event=>{setFile(event.target.files?.[0]??null);setRejectedFile(false);setError('');setDuplicate(null);}}/>
      </div>
      <div className="schedule-upload__field">
        <label htmlFor="schedule-upload-type">Использовать документ как</label>
        <select id="schedule-upload-type" name="document_type" value={uploadType} disabled={busy||!!duplicate}
          aria-describedby={duplicate?'schedule-upload-duplicate':'schedule-upload-purpose'}
          onChange={event=>{setUploadType(event.target.value as WorkbookType);if(!rejectedFile)setError('');}}>
          {Object.entries(labels).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
        {!duplicate&&<p id="schedule-upload-purpose" className="text-sm text-muted">{purposeHelp[uploadType]}</p>}
      </div>
      {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
      {duplicate&&<Callout tone="warning">
        <div ref={duplicateNotice} id="schedule-upload-duplicate" role="status" tabIndex={-1} className="schedule-upload__duplicate">
          <p>Этот файл уже загружен{duplicate.filename!==file?.name&&` как «${duplicate.filename}»`}. Последняя версия {duplicate.version}.</p>
          <p>Сохранённое назначение — <strong>{labels[duplicate.document_type]}</strong>.</p>
          {duplicate.document_type!==uploadType&&<p>Чтобы изменить назначение, откройте книгу, выберите нужный тип и сохраните её.</p>}
        </div>
      </Callout>}
      <div className="schedule-upload__actions">
        {dialog&&<Button type="button" variant="secondary" disabled={busy} onClick={close}>Отмена</Button>}
        {duplicate?<Button type="button" onClick={()=>onSelect(duplicate.book_id,duplicate.version,true)}>Открыть сохранённую книгу</Button>
          :<Button type="submit" disabled={busy||!file||rejectedFile}>
          {busy?'Загружаем…':'Перейти к проверке'}<Icon name={busy?'clock':'chevron'} size={16}/>
        </Button>}
      </div>
    </form>
    <p role="status" className="sr-only">{busy?'Загружаем файл':''}</p>
  </>;
  if(dialog)return <Modal open title="Загрузить график" onClose={close} instant className="schedule-upload-dialog">{form}</Modal>;
  return <section className="schedule-upload" aria-labelledby="schedule-upload-heading">
    <Link className="schedule-upload__back" to={listPath} state={{restoreWorkspaceView:true}}><Icon name="back" size={16}/>К графикам</Link>
    <h1 className="fr-page-title schedule-upload__title" id="schedule-upload-heading" tabIndex={-1} ref={heading}>Загрузить график</h1>
    <ol className="schedule-upload__steps" aria-label="Этапы загрузки">
      <li aria-current="step"><span aria-hidden="true">1</span>Загрузка</li>
      <li><span aria-hidden="true">2</span>Проверка и сохранение</li>
    </ol>
    {form}
  </section>;
}

function Menu({label,name,children,accessibleLabel}:{label:string;name?:string;children:ReactNode;accessibleLabel?:string}) {
  return <details className="schedule-more" name={name} onKeyDown={event=>{
    if(event.key==='Escape'&&event.currentTarget.open) {
      event.stopPropagation();
      event.currentTarget.open=false;
      event.currentTarget.querySelector('summary')?.focus();
    }
  }}><summary aria-label={accessibleLabel}>{label}</summary><div className="schedule-more__panel">{children}</div></details>;
}

function SelectedWorkbook({id,version,initialSheet,timezone,siteName,mayEdit,reviewType,listPath,onSelect,onSaved,receipt}:{
  id:string; version:number; initialSheet:string; timezone:string; siteName?:string; mayEdit:boolean; onSelect:Select;
  reviewType?:WorkbookType; listPath:string; onSaved:(result:WorkbookCellsSaved,sheet:string)=>void; receipt:WorkbookCellsSaved|null;
}) {
  const selected=useApiQuery(()=>workbooks.details(id,version),[id,version],undefined,'workbook:'+id+':'+version,
    {retainOnUnavailable:true});
  if(selected.status==='loading')return <LoadingState label="Открываем график"/>;
  if(selected.status==='error')return <ErrorState description={selected.error}
    action={<Button onClick={()=>onSelect('',0)}>К графикам</Button>}/>;
  const book=receipt?.workbook.book_id===id&&receipt.workbook.version===version?receipt.workbook:selected.data;
  return <OpenSchedule book={book} initialSheet={initialSheet} timezone={timezone} siteName={siteName} mayEdit={mayEdit}
    reviewType={reviewType} listPath={listPath} onSelect={onSelect} onSaved={onSaved} receipt={receipt}/>;
}

function OpenSchedule({book,initialSheet,timezone,siteName,mayEdit,reviewType,listPath,onSelect,onSaved,receipt}:{
  book:WorkbookCellsSaved['workbook']; initialSheet:string; timezone:string; siteName?:string; mayEdit:boolean;
  reviewType?:WorkbookType; listPath:string; onSelect:Select; onSaved:(result:WorkbookCellsSaved,sheet:string)=>void; receipt:WorkbookCellsSaved|null;
}) {
  const {book_id:id,version}=book;
  const [params,setParams]=useSearchParams();
  const location=useLocation();
  const navigate=useNavigate();
  const compareParam=params.get('compare')??'';
  const candidate=/^[1-9]\d{0,9}$/.test(compareParam)?Number(compareParam):0;
  const compare=candidate!==version&&candidate<=2_147_483_647?candidate:0;
  const [replacing,setReplacing]=useState(false);
  const replacementLocked=useRef(false);
  useEffect(()=>{
    if(compare&&replacing&&!replacementLocked.current)setReplacing(false);
  },[compare,replacing]);
  const [kind,setKind]=useState(reviewType??book.document_type);
  const [offset,setOffset]=useState(0);
  const [draft,setDraft]=useState<ScheduleOptions>();
  const [preparationRevision,setPreparationRevision]=useState(0);
  const reviewHeading=useRef<HTMLHeadingElement>(null);
  const actionMenus=useId();
  useEffect(()=>{if(reviewType)reviewHeading.current?.focus({preventScroll:true});},[reviewType]);
  const check=useApiQuery(()=>kind==='maintenance_schedule'||kind==='procurement_plan'?workbooks.scheduleCheck(id,version,kind):Promise.resolve(sourceOnly),
    [id,version,kind,preparationRevision],undefined,'schedule-check:'+id+':'+version+':'+kind,{retainOnUnavailable:true});
  const versions=useApiQuery(()=>workbooks.versions(id,offset),[id,offset],undefined,'workbook-versions:'+id+':'+offset);
  const saved=!preparationRevision&&receipt?.workbook.book_id===id&&receipt.workbook.version===version&&receipt.workbook.document_type===kind?receipt:null;
  const value=saved?.schedule??check.data;
  const settings=draft??value?.options??{};
  const maySetYear=kind==='maintenance_schedule'&&(!!settings.year||value?.issues.some(issue=>issue.code==='missing_year'));
  function chooseSheet(sheet:string, choice:SheetChoice) {
    const sheets={...settings.sheets,[sheet]:{...settings.sheets?.[sheet],...choice}};
    setDraft({...settings,sheets});
  }
  const metadata=(busy:boolean)=><div className="schedule-editor__metadata">
    <label>{reviewType?'Назначение':'Тип графика'}<select value={kind} disabled={!mayEdit||busy} onChange={event=>setKind(event.target.value as WorkbookType)}>
      {Object.entries(labels).map(([id,label])=><option key={id} value={id}>{label}</option>)}
    </select></label>
    {siteName&&<span>Объект · {siteName}</span>}
    {maySetYear&&mayEdit?<label>Год графика <select value={settings.year??''} disabled={busy} onChange={event=>{
      setDraft({...settings,year:Number(event.target.value)||undefined});
    }}>
      <option value="">Не указан</option>
      {Array.from({length:100},(_,index)=>index+2000).map(year=><option key={year}>{year}</option>)}
    </select></label>:value?.starts_on&&value.ends_on?<span>Период · {period(value.starts_on,value.ends_on)}</span>:null}
  </div>;
  function showComparison(base:number) {
    const query=new URLSearchParams(params);
    query.set('compare',String(base));
    setParams(query,{preventScrollReset:true,state:{...location.state,workbookComparison:true}});
  }
  function closeComparison() {
    if(location.state?.workbookComparison){navigate(-1);return;}
    const query=new URLSearchParams(params);
    query.delete('compare');
    setParams(query,{replace:true,preventScrollReset:true,state:location.state});
  }
  function closeMenu(trigger:HTMLElement) {
    const menu=trigger.closest('details');
    menu?.querySelector('summary')?.focus({preventScroll:true});
    menu?.removeAttribute('open');
  }
  const actions=(hasOrderChanges:boolean,prepare:undefined|(()=>void),replaceAllowed:boolean)=><>
    <Menu label={'Версия '+version} name={actionMenus} accessibleLabel={'Версия '+version+' · История версий'}>
      <strong className="schedule-more__heading">История версий</strong>
      {versions.status==='loading'&&<LoadingState/>}
      {versions.status==='error'&&<ErrorState description={versions.error}/>}
      {versions.status==='success'&&<><ul className="grid gap-2" aria-label="История версий">
        {versions.data.items.map(item=><li key={item.version}>
          <button type="button" disabled={item.version===version} aria-current={item.version===version?'true':undefined} onClick={()=>onSelect(id,item.version,true)}>
            {item.version===1?'Версия 1 · оригинал':'Версия '+item.version}{item.version===version?' · открыта':''}
           </button>
           {item.version!==version&&<button type="button" onClick={event=>{
             closeMenu(event.currentTarget);showComparison(item.version);
           }}>Сравнить с версией {item.version}</button>}
          <small><time dateTime={item.created_at}>{changedAt(item.created_at,timezone)}</time>{item.author_name?' · '+item.author_name:''}</small>
        </li>)}
      </ul><Pager offset={offset} total={versions.data.total} onChange={setOffset}/></>}
    </Menu>
     <Menu label="Ещё" name={actionMenus}>
       {prepare&&<button type="button" onClick={event=>{event.currentTarget.closest('details')?.removeAttribute('open');prepare();}}>Подготовить ППР</button>}
       {mayEdit&&!reviewType&&<button type="button" disabled={!replaceAllowed} onClick={event=>{
         if(!replaceAllowed)return;
         closeMenu(event.currentTarget);setReplacing(true);
       }}>Загрузить новую версию</button>}
      <a href={workbooks.download(id,version)}>Скачать XLSX</a>
      <a href={workbooks.scheduleTemplate}>Скачать шаблон ППР</a>
      {mayEdit&&value?.state==='needs_data'&&!value.recognized&&
        <Link to={'/planning?'+new URLSearchParams({mode:'catalog',book:id,version:String(version)})}>Проверить прежний формат графика</Link>}
      {hasOrderChanges&&mayEdit&&
        <Link to={'/planning?'+new URLSearchParams({mode:'orders',book:id,version:String(version)})}>Сверить выпущенные наряды</Link>}
    </Menu>
  </>;
  return <>{reviewType&&<header className="schedule-review-heading">
    <Link className="schedule-upload__back" to={listPath} state={{restoreWorkspaceView:true}}><Icon name="back" size={16}/>К графикам</Link>
    <h2 className="text-lg font-semibold" ref={reviewHeading} tabIndex={-1} aria-label="Шаг 2 из 2 · Проверка данных">
      <span className="schedule-review-heading__step">Шаг 2 из 2 · </span>Проверка данных
    </h2>
    {kind==='maintenance_schedule'&&<p className="text-sm text-muted">Сверьте работы и исправьте замечания в таблице.</p>}
  </header>}
  <Suspense fallback={<LoadingState/>}><WorkbookDataGrid book={book} initialSheet={initialSheet} mayEdit={mayEdit}
    canPrepare={kind==='maintenance_schedule'&&book.document_type===kind}
    preparationYear={settings.year} onPreparationApplied={()=>setPreparationRevision(value=>value+1)}
     metadata={metadata} workspaceActions={actions} replacementLocked={replacementLocked} replacementOpen={replacing&&!compare}
     workspaceDialogs={(surface,sessionExpired,onSessionExpired)=>replacing&&!compare&&mayEdit&&!reviewType
       ?<WorkbookReplacement book={book} portalTarget={surface} locked={replacementLocked} sessionExpired={sessionExpired}
         onSessionExpired={onSessionExpired}
         onClose={()=>setReplacing(false)} onSaved={next=>{
           setReplacing(false);
           if(next.version!==version)onSelect(id,next.version,true,undefined);
         }}/>
       :compare?<WorkbookComparison key={compare} book={book} base={compare} portalTarget={surface}
         onClose={closeComparison}/>:null}
     kind={kind} scheduleIssues={value?.issues??[]} issueCount={value?.issue_count}
    scheduleOptions={draft} reviewSettings={mayEdit&&value?.sheets?.length?(disabled,open)=><SheetReview check={value}
      settings={settings} kind={kind} disabled={disabled} initiallyOpen={open} choose={chooseSheet}/>:undefined}
    checkingSchedule={check.status==='loading'&&!value} scheduleUpdateFailed={value?.state==='update_failed'}
    keepCalendarCurrent={kind==='procurement_plan'?!!reviewType:
      kind==='maintenance_schedule'&&value?.state!=='updated'&&value?.state!=='current'}
    hasReport={!!(check.error||saved||value&&(value.state!=='source_only'||value.issue_count||value.procurement?.length))}
    report={(open, hasOrderChanges, pending, prepare)=><ScheduleReport check={value} error={check.error} saved={pending?null:saved} open={open} pending={pending} prepare={prepare}
      orderReview={hasOrderChanges&&mayEdit?'/planning?'+new URLSearchParams({mode:'orders',book:id,version:String(version)}):undefined}/>}
    finishReview={reviewType?sheet=>onSelect(id,version,true,sheet):undefined}
    onDiscardSettings={()=>{setKind(reviewType??book.document_type);setDraft(undefined);}} onClose={()=>onSelect('',0)}
    onLatest={next=>onSelect(id,next,true,undefined,reviewType)}
    onSaved={(result,sheet)=>{setKind(result.workbook.document_type);setDraft(undefined);onSaved(result,sheet);}}/></Suspense></>;
}

const sheetPurposes:SchedulePurpose[]=['maintenance_schedule','procurement_plan','other'];
const layouts={days:'Календарь по дням',months:'Годовая таблица по месяцам',operations:'Таблица операций'};

function SheetReview({check,settings,kind,disabled,initiallyOpen,choose}:{
  check:ScheduleCheck; settings:ScheduleOptions;kind:WorkbookType;disabled:boolean;
  initiallyOpen?:boolean;
  choose:(sheet:string,choice:SheetChoice)=>void;
}) {
  const sheets=check.sheets??[];
  const included=sheets.filter(sheet=>!sheet.hidden&&(settings.sheets?.[sheet.sheet]?.included??sheet.included)).length;
  return <details className="schedule-sheets" open={initiallyOpen}>
    <summary>Листы для обработки <span>{included} из {sheets.length}</span></summary>
    <div className="schedule-sheets__list">
      {sheets.map(sheet=>{
        const selected=settings.sheets?.[sheet.sheet];
        const process=!sheet.hidden&&(selected?.included??sheet.included);
        const purpose=selected?.purpose??kind;
        const system=selected?.system_id??'';
        return <fieldset key={sheet.sheet} disabled={disabled||sheet.hidden}>
          <label className="schedule-sheets__include"><input type="checkbox" checked={process}
            onChange={event=>choose(sheet.sheet,{included:event.target.checked})}/>Обрабатывать {sheet.sheet}</label>
          {sheet.hidden?<p>Скрытый лист</p>:<>
            <div className="schedule-sheets__fields">
              <label>Инженерная система<select value={system} disabled={!process}
                onChange={event=>choose(sheet.sheet,{system_id:event.target.value||undefined})}>
                <option value="">По привязкам оборудования</option>
                {check.systems?.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}
              </select></label>
              <label>Назначение листа<select value={purpose} disabled={!process}
                onChange={event=>choose(sheet.sheet,{purpose:event.target.value as SchedulePurpose})}>
                {!sheetPurposes.includes(kind as SchedulePurpose)&&<option value={kind}>{labels[kind]}</option>}
                {sheetPurposes.map(value=><option value={value} key={value}>{labels[value]}</option>)}
              </select></label>
            </div>
            <p>{sheet.axis?layouts[sheet.axis]:sheet.explicit?'Работы с явными сроками':sheet.proposed==='procurement_plan'?'Таблица закупок':'Структура требует сверки'}</p>
          </>}
        </fieldset>;
      })}
    </div>
  </details>;
}

export function LegacyWorkbookPlanning({id,version,onPrepared}:{id:string;version:number;onPrepared:(id:string)=>void}) {
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const query=useApiQuery(()=>workbooks.catalogPreview(id,version),[id,version],undefined,'legacy-workbook-check:'+id+':'+version);
  if(query.status==='loading')return <LoadingState label="Проверяем прежний формат"/>;
  if(query.status==='error')return <ErrorState description={query.error}/>;
  return <><WorkbookPlanningReview result={query.data} version={version} busy={busy} hasEdits={false} mayPlan
    onPlan={()=>void (async()=>{
      setBusy(true);setError('');
      try {onPrepared((await workbooks.catalog(id,version)).import_id);}
      catch(reason){setError(failure(reason));}
      finally{setBusy(false);}
    })()}/>
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}</>;
}

function ScheduleReport({check,error,saved,open,orderReview,pending,prepare}:{check:ScheduleCheck|null;error:string|null;saved:WorkbookCellsSaved|null;
  open:(issue:ScheduleIssue)=>void; orderReview?:string; pending:boolean; prepare?:()=>void}) {
  if(!check&&!error&&!orderReview)return null;
  if(check?.state==='source_only'&&!check.issue_count&&!check.procurement?.length&&!saved&&!orderReview)return null;
  const actual=check?.state==='updated'||check?.state==='current';
  const issueLabel=check?.state==='needs_data'&&prepare?'Замечания автоматической проверки':check?.state==='needs_data'?'Блокируют обновление ППР':
    check?.state==='requires_review'?'Требуют сверки перед обновлением':'Требуют уточнения';
  const sources=check?.sources??[];
  const sourceRows=sources.reduce((count,sheet)=>count+sheet.operations,0);
  const headline=saved?.schedule?.state==='updated'?'График сохранён. Расписание ТО и ППР обновлено':
    saved?.schedule?.state==='current'?'График сохранён. Расписание актуально':
    saved&&(!saved.schedule||saved.schedule.state==='source_only')?'Файл сохранён':
    saved?.schedule?.state==='unchecked'?'График сохранён без публикации':
    check?.state==='update_failed'&&!pending?'Excel сохранён. Ошибка обновления расписания':
    saved?'Excel сохранён. Обновление расписания требует внимания':
    pending?'Проверка сохранённой версии':check?.procurement?.length?'Помесячный план закупок':check?states[check.state]:'Не удалось проверить график';
  return <section className="schedule-report" aria-label="Результат проверки графика" data-state={check?.state}>
    <div role="status"><strong>{headline}</strong>
      {!!check?.recognized&&<span>{check.recognized} {pluralize(check.recognized,'работа','работы','работ')} в графике</span>}
      {sourceRows>0&&<span>Найдено строк работ {sourceRows}</span>}
      {actual&&!!(check?.added||check?.changed)&&<span>Добавлено {check.added} · Изменено {check.changed}</span>}
      {check?.state==='updated'&&<span>Работы учтены в расчёте нагрузки</span>}
      {!!check?.issue_count&&check.state!=='update_failed'&&<span>{issueLabel} {check.issue_count}</span>}
      {saved?.schedule?.state==='unchecked'&&<span>Изменения записаны только в Excel</span>}
      {!!saved?.registry_saved&&<span>Обновлено записей реестра {saved.registry_saved}</span>}
    </div>
    {prepare&&<div className="space-y-2">
      <p>Сопоставьте строки с оборудованием и регламентами и подтвердите отметки перед публикацией в календаре.</p>
      <Button onClick={prepare}>Подготовить ППР</Button>
    </div>}
    {error&&<p role="alert" className="text-warning">{error}</p>}
    {!!check?.procurement?.length&&<ProcurementMonths rows={check.procurement} incomplete={check.issue_count>0}/>}
    {sourceRows>0&&<details>
      <summary>Что распознано по листам</summary>
      <ul>{sources.map(sheet=><li key={sheet.sheet}>
        <strong>{sheet.sheet}</strong> · строк работ {sheet.operations}
        {sheet.groups>0&&' · разделов '+sheet.groups}{sheet.nested>0&&' · вложенных строк '+sheet.nested}
        {sheet.frequencies>0&&' · с понятной периодичностью '+sheet.frequencies}
        {!!sheet.year&&' · год '+sheet.year}
        {sheet.sections&&sheet.sections.length>1?' · таблиц '+sheet.sections.length:
          sheet.axis!=='operations'&&' · '+(sheet.axis==='months'?'месяцев ':'дней ')+sheet.calendar_columns}
        {sheet.marks>0&&' · отметок '+sheet.marks}{sheet.day_night>0&&' · день/ночь '+sheet.day_night}
        {sheet.details>0&&' · строк с деталями '+sheet.details}{sheet.resource>0&&' · с наработкой '+sheet.resource}
        {sheet.formulas>0&&' · формул '+sheet.formulas}
        {!!sheet.formula_checks&&' · формул для сверки '+sheet.formula_checks}
        {!!sheet.sections&&sheet.sections.length>1&&<ul>{sheet.sections.map(section=><li key={section.header_row}>
          Строка {section.header_row} · {layouts[section.axis]} · {section.operations} работ{section.year&&' · '+section.year}
        </li>)}</ul>}
      </li>)}</ul>
    </details>}
    {!!check?.issues.length&&<><ul>{check.issues.slice(0,3).map((issue,index)=><Issue key={index} issue={issue} open={open}/>)}</ul>
      {check.issues.length>3&&<details><summary>Ещё замечания ({check.issues.length-3})</summary>
        <ul>{check.issues.slice(3).map((issue,index)=><Issue key={index} issue={issue} open={open}/>)}</ul>
      </details>}</>}
    {actual&&<Link className={buttonClassName('secondary')}
      to={'/calendar'+(check.starts_on?'?date='+check.starts_on:'')}>Открыть календарь ППР</Link>}
    {orderReview&&<Link to={orderReview} className="text-accent underline">Проверить предложения по выпущенным нарядам</Link>}
  </section>;
}

function Issue({issue,open}:{issue:ScheduleIssue;open:(issue:ScheduleIssue)=>void}) {
  return <li>{issue.row?<button type="button" onClick={()=>open(issue)}>
    <span className="schedule-report__address">{issue.sheet} · {issue.column??''}{issue.row}</span> {issue.message}
  </button>:issue.message}{issue.task_id&&<Link className="ml-2 text-accent underline" to={'/tasks/'+issue.task_id}>
    {issue.task_title??'Открыть наряд'}</Link>}</li>;
}

export function WorkbookOrderWorkspace({id,version,timezone}:{id:string;version:number;timezone:string}) {
  const [template,setTemplate]=useState(false);
  const query=useApiQuery(()=>workbooks.details(id,version),[id,version],undefined,'workbook:'+id+':'+version);
  if(query.status==='loading')return <LoadingState/>;
  if(query.status==='error')return <ErrorState description={query.error}/>;
  return <section className="space-y-3">
    <h2 className="font-semibold">Предложения по нарядам из Excel</h2>
    <WorkbookOrderChanges book={query.data} timezone={timezone} initiallyOpen/>
    <details onToggle={event=>setTemplate(event.currentTarget.open)}>
      <summary>Подготовить строку с изменениями</summary>
      {template&&<WorkbookOrderTemplate timezone={timezone}/>}
    </details>
  </section>;
}
