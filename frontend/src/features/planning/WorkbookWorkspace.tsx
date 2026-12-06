import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import type { CatalogPreview } from '@/shared/api/catalogImports';
import { type WorkbookCellsSaved, type WorkbookType, type WorkbookVersion, workbooks } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { Card } from '@/shared/ui/Card';
import { Drawer } from '@/shared/ui/Drawer';
import { FileInput } from '@/shared/ui/FileInput';
import { EmptyState, ErrorState, LoadingState } from '@/shared/ui/States';
import { WorkbookOrderChanges } from './WorkbookOrderChanges';
import { WorkbookOrderTemplate } from './WorkbookOrderTemplate';
import { WorkbookPlanningReview } from './WorkbookPlanningReview';
import './workbook-workspace.css';

const PAGE = 25;
const labels:Record<WorkbookType,string> = {
  other:'Исходная таблица Excel', registry:'Реестр оборудования', maintenance_schedule:'График ТО и ППР', parts:'Перечень деталей',
};
const WorkbookDataGrid = lazy(() => import('./WorkbookDataGrid').then(module => ({default:module.WorkbookDataGrid})));
const failure = (error:unknown) => error instanceof Error ? error.message : 'Не удалось выполнить действие.';
type Select = (id: string, version: number, edit?:boolean, sheet?:string) => void;
type Props = {bookId: string; version: number; fromCatalog?: string; autoOpen?:boolean; initialSheet?:string; mayEdit: boolean; timezone: string; onSelect: Select; onCatalog:(id:string)=>void};

export function WorkbookWorkspace({bookId,version,fromCatalog,autoOpen,initialSheet='',mayEdit,timezone,onSelect,onCatalog}: Props) {
  const [notice,setNotice] = useState('');
  const select:Select = (id,next,edit,sheet) => {setNotice('');onSelect(id,next,edit,sheet);};
  const saved = (result:WorkbookCellsSaved,sheet:string) => {
    const next=result.workbook;
    setNotice(result.registry_saved
      ? `Версия ${next.version} сохранена. Обновлено записей в реестре: ${result.registry_saved}.`
      : `Версия ${next.version} сохранена.`);
    onSelect(next.book_id,next.version,true,sheet);
  };
  return <div className="space-y-4">
    <h2 className="text-lg font-semibold">Исходные книги Excel</h2>
    {notice&&<p role="status">{notice}</p>}
    {bookId
      ? <SelectedWorkbook key={`${bookId}:${version}`} id={bookId} version={version} timezone={timezone} mayEdit={mayEdit}
          grid={autoOpen?{sheet:initialSheet}:null}
          onOpen={()=>onSelect(bookId,version,true,initialSheet)} onClose={()=>onSelect(bookId,version,false)}
          onSelect={select} onCatalog={onCatalog} onSaved={saved}/>
      : <WorkbookList mayEdit={mayEdit} fromCatalog={fromCatalog} select={select}/>}
  </div>;
}

function Pager({offset,total,onChange}:{offset:number;total:number;onChange:(value:number)=>void}) {
  return total>PAGE&&<nav aria-label="Страницы списка" className="flex flex-wrap items-center gap-2">
    <Button variant="secondary" disabled={!offset} onClick={()=>onChange(offset-PAGE)}>Назад</Button>
    <span className="text-sm text-muted">{offset+1}–{Math.min(offset+PAGE,total)} из {total}</span>
    <Button variant="secondary" disabled={offset+PAGE>=total} onClick={()=>onChange(offset+PAGE)}>Далее</Button>
  </nav>;
}

function WorkbookList({mayEdit,fromCatalog,select}:{mayEdit:boolean;fromCatalog?:string;select:Select}) {
  const [offset,setOffset]=useState(0), [file,setFile]=useState<File|null>(null), [error,setError]=useState('');
  const [documentType,setDocumentType]=useState<WorkbookType|''>('');
  const [busy,setBusy]=useState(false), [refresh,reload]=useState(0);
  const list=useApiQuery(()=>workbooks.list(offset),[offset,refresh],undefined,`workbooks:${offset}`);
  async function add(action:()=>Promise<WorkbookVersion>) {
    setBusy(true);setError('');
    try {const saved=await action();select(saved.book_id,saved.version);}
    catch (reason) {setError(failure(reason));}
    finally {setBusy(false);}
  }
  return <>
    {mayEdit&&<Card className="space-y-3 p-4">
      {fromCatalog&&<Button variant="secondary" disabled={busy} onClick={()=>void add(()=>workbooks.fromCatalog(fromCatalog))}>Открыть исходный XLSX из каталога</Button>}
      <Button variant="secondary" disabled={busy} onClick={()=>void add(workbooks.fromRegistry)}>Сохранить реестр как книгу</Button>
      <label className="block"><span className="mb-2 block font-semibold">Новая исходная книга</span><FileInput aria-label="Исходный XLSX" accept=".xlsx" disabled={busy} onChange={event=>setFile(event.target.files?.[0]??null)}/></label>
      <label className="grid max-w-sm gap-1 text-sm">Тип документа
        <select value={documentType} disabled={busy} className="rounded border border-line bg-surface p-2"
          onChange={event=>setDocumentType(event.target.value as WorkbookType|'')}>
          <option value="">Определить по листам</option>
          {Object.entries(labels).map(([kind,label])=><option value={kind} key={kind}>{label}</option>)}
        </select>
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={busy||!file} onClick={()=>{if(file) void add(()=>workbooks.upload(file,documentType||undefined));}}>Загрузить книгу</Button>
        <a className="text-sm text-accent underline" href="/api/v1/maintenance/registry/excel?template=true">Скачать шаблон FixRate</a>
      </div>
    </Card>}
    {error&&<p role="alert"><Callout tone="danger">{error}</Callout></p>}
    {list.status==='loading'&&<LoadingState/>}
    {list.status==='error'&&<ErrorState description={list.error} action={<Button onClick={()=>reload(value=>value+1)}>Повторить</Button>}/>}
    {list.status==='success'&&(list.data.total===0
      ? <EmptyState title="Книг пока нет" description={mayEdit?'Загрузите .xlsx или откройте исходник из каталога.':'Книги появятся после загрузки главным инженером.'}/>
      : <><ul className="space-y-2">{list.data.items.map(item=><li key={item.book_id}><Button variant="secondary" disabled={busy} onClick={()=>select(item.book_id,item.version)}><span className="break-all">{item.filename} · версия {item.version}</span></Button></li>)}</ul>
          <Pager offset={offset} total={list.data.total} onChange={setOffset}/></>)}
  </>;
}

function SelectedWorkbook({id,version,timezone,mayEdit,grid,onOpen,onClose,onSelect,onCatalog,onSaved}:{
  id:string;version:number;timezone:string;mayEdit:boolean;grid:{sheet:string}|null;onOpen:()=>void;onClose:()=>void;
  onSelect:Select;onCatalog:(id:string)=>void;onSaved:(result:WorkbookCellsSaved,sheet:string)=>void;
}) {
  const [offset,setOffset]=useState(0), [refresh,reload]=useState(0), [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [review,setReview]=useState<CatalogPreview|null>(null);
  const [checking,setChecking]=useState(false);
  const [planningError,setPlanningError]=useState('');
  const [pendingChanges,setPendingChanges]=useState(false);
  const [panel,setPanel]=useState<'versions'|'order'|'details'|null>(null);
  const [orderTemplate,setOrderTemplate]=useState(false);
  const reviewAnchor=useRef<HTMLElement>(null);
  const reveal=useRef(false);
  const selected=useApiQuery(()=>workbooks.details(id,version),[id,version,refresh],undefined,`workbook:${id}:${version}`);
  const history=useApiQuery(()=>workbooks.versions(id,offset),[id,offset,refresh],undefined,`workbook-versions:${id}:${offset}`);
  const latest=history.status==='success'&&offset===0?history.data.items[0]?.version:undefined;
  async function run(action:()=>Promise<unknown>) {
    setBusy(true);setError('');
    try {await action();}
    catch (reason) {setError(failure(reason));}
    finally {setBusy(false);}
  }
  useEffect(()=>{
    if(!reveal.current||(!review&&!planningError))return;
    reveal.current=false;
    reviewAnchor.current?.focus({preventScroll:true});
    reviewAnchor.current?.scrollIntoView({block:'nearest'});
  },[review,planningError]);
  async function check(beforeOpen?:()=>void) {
    beforeOpen?.();
    reveal.current=true;
    if(review) {
      reveal.current=false;
      requestAnimationFrame(()=>{reviewAnchor.current?.focus({preventScroll:true});reviewAnchor.current?.scrollIntoView({block:'nearest'});});
      return;
    }
    setChecking(true);setPlanningError('');
    try {setReview(await workbooks.catalogPreview(id,version));}
    catch(reason) {setPlanningError(failure(reason));}
    finally {setChecking(false);}
  }
  async function prepare() {
    if(!review||pendingChanges||busy)return;
    setBusy(true);setPlanningError('');
    try {const result=await workbooks.catalog(id,version);onCatalog(result.import_id);}
    catch(reason) {setPlanningError(failure(reason));}
    finally {setBusy(false);}
  }
  const workspaceActions=(beforeOpen:()=>void)=><>
    <button type="button" className="workbook-workspace__aux" onClick={()=>{beforeOpen();setPanel('versions');}}>Версии</button>
    <button type="button" className="workbook-workspace__aux" onClick={()=>{beforeOpen();setPanel('details');}}>О файле</button>
    {mayEdit&&<button type="button" className="workbook-workspace__aux" disabled={pendingChanges} onClick={()=>{beforeOpen();setPanel('order');}}>Изменить наряд</button>}
  </>;
  return <>
    <Button variant="ghost" disabled={busy} onClick={()=>onSelect('',0)}>← Все книги</Button>
    {selected.status==='loading'&&<LoadingState/>}
    {selected.status==='error'&&<ErrorState description={selected.error} action={<Button onClick={()=>reload(value=>value+1)}>Повторить</Button>}/>}
    {selected.status==='success'&&<div className="min-w-0 space-y-4">
      {!grid&&<Card className="space-y-4 p-4">
      <div><h3 className="break-all font-semibold">{selected.data.filename}</h3>
        {mayEdit?<label className="grid max-w-sm gap-1 text-sm">Тип документа
          <select value={selected.data.document_type} className="rounded border border-line bg-surface p-2" disabled={busy}
            onChange={event=>{
              const selectedType=event.target.value as WorkbookType;
              const current=selected.data.document_type;
              void run(async()=>{await workbooks.setType(id,current,selectedType);reload(value=>value+1);});
            }}>
            {Object.entries(labels).map(([kind,label])=><option value={kind} key={kind}>{label}</option>)}
          </select>
        </label>:<p className="text-sm text-muted">{labels[selected.data.document_type]}</p>}
        <p className="text-sm text-muted">Версия {version}{version===1?' · оригинал':''}</p></div>
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={busy} onClick={onOpen}>{mayEdit&&latest===version?'Редактировать книгу':'Открыть таблицу'}</Button>
        <a className="text-accent underline" href={workbooks.download(id,version)}>Скачать XLSX</a>
        {workspaceActions(()=>{})}
      </div>
      {latest!==undefined&&latest!==version&&mayEdit&&<p className="text-sm text-muted">Для редактирования <button type="button" className="text-accent underline" onClick={()=>onSelect(id,latest)}>откройте последнюю версию</button>.</p>}
      </Card>}
      {grid&&<Suspense fallback={<LoadingState/>}><WorkbookDataGrid book={selected.data} mayEdit={mayEdit} initialSheet={grid.sheet}
        title={labels[selected.data.document_type]} workspaceActions={workspaceActions}
        catalogAction={(available,beforeOpen)=><button type="button" className="workbook-editor__control workbook-editor__control--accent"
          disabled={!available||checking||busy} onClick={()=>void check(beforeOpen)}>
          {checking?'Проверяем файл…':review?'Результаты проверки':'Проверить данные для ППР'}
        </button>}
        onPendingChange={setPendingChanges} onClose={()=>{setPendingChanges(false);onClose();}}
        onLatest={next=>onSelect(id,next,true)} onSaved={onSaved}/></Suspense>}
      {checking&&<LoadingState label="Проверка сохранённой версии Excel"/>}
      {(review||planningError)&&<section ref={reviewAnchor} tabIndex={-1} aria-label="Проверка Excel" className="space-y-3 scroll-mt-20">
        {planningError&&<div role="alert"><Callout tone="warning">{planningError}
          {!review&&<p className="mt-2 text-sm">Сверьте структуру книги с форматом Excel для ППР. Правки файла сохраняются отдельно.</p>}
        </Callout></div>}
        {review&&<WorkbookPlanningReview result={review} version={version} mayPlan={mayEdit} busy={busy}
          hasEdits={pendingChanges} onPlan={()=>void prepare()}/>}
      </section>}
      {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    </div>}
    <Drawer open={panel==='versions'} title="Версии Excel" onClose={()=>setPanel(null)}>
      <section aria-label="История версий книги" className="space-y-3">
      <p className="text-sm text-muted">Откройте нужную копию книги. Правки доступны в последней версии.</p>
      {history.status==='loading'&&<LoadingState/>}
      {history.status==='error'&&<ErrorState description={history.error} action={<Button onClick={()=>reload(value=>value+1)}>Повторить</Button>}/>}
      {history.status==='success'&&<>
        <ul className="space-y-2">{history.data.items.map(item=><li key={item.version} className="flex flex-wrap items-center gap-3">
          <Button variant="secondary" disabled={busy||item.version===version} onClick={()=>{setPanel(null);onSelect(id,item.version,true);}}>Версия {item.version}{item.version===1?' · оригинал':''}</Button>
          <time className="text-sm text-muted" dateTime={item.created_at}>{new Date(item.created_at).toLocaleString('ru-RU',{timeZone:timezone,dateStyle:'short',timeStyle:'short'})}</time>
        </li>)}</ul><Pager offset={offset} total={history.data.total} onChange={setOffset}/>
      </>}
      </section>
    </Drawer>
    <Drawer open={panel==='details'} title="О файле и связанных данных" onClose={()=>setPanel(null)}>
      {selected.status==='success'&&<div className="grid gap-4 text-sm">
        <p className="break-words font-semibold">{selected.data.filename} · версия {version}</p>
        {mayEdit&&<label className="grid gap-1">Тип документа
          <select value={selected.data.document_type} disabled={busy||pendingChanges} className="rounded border border-line bg-surface p-2"
            onChange={event=>{const next=event.target.value as WorkbookType;const current=selected.data.document_type;
              void run(async()=>{await workbooks.setType(id,current,next);reload(value=>value+1);});}}>
            {Object.entries(labels).map(([kind,label])=><option value={kind} key={kind}>{label}</option>)}
          </select>
        </label>}
        <dl className="workbook-workspace__processes">
          <div><dt>Версии Excel и реестр</dt><dd>Сохранение записывает версию и обновляет поддерживаемые строки реестра или черновика регламента.</dd></div>
          <div><dt>График ППР</dt><dd>Проверка книги показывает распознанные данные. Даты и бригады рассчитываются в черновике графика.</dd></div>
          <div><dt>Поиск по инструкциям</dt><dd>После утверждения техинструкции её текст обновляется в поиске отдельно.</dd></div>
          <div><dt>Выданные наряды</dt><dd>Изменение времени, часов и примечаний требует проверки и подтверждения конкретного наряда.</dd></div>
        </dl>
        {error&&<Callout tone="danger">{error}</Callout>}
      </div>}
    </Drawer>
    <Drawer open={panel==='order'} title="Изменить выпущенный наряд" onClose={()=>setPanel(null)}>
      {selected.status==='success'&&mayEdit&&<div className="space-y-4">
        <p className="text-sm text-muted">Сверьте, какие наряды затронуты в сохранённой версии, и подтвердите только нужную правку.</p>
        <WorkbookOrderChanges book={selected.data} timezone={timezone} initiallyOpen/>
        {grid&&<details className="workbook-review__details" onToggle={event=>setOrderTemplate(event.currentTarget.open)}>
          <summary>Подготовить строку с изменениями</summary>
          {orderTemplate&&<WorkbookOrderTemplate timezone={timezone}/>}
        </details>}
      </div>}
    </Drawer>
  </>;
}
