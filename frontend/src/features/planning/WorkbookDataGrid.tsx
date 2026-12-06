import { useCallback, useMemo, useRef, useState } from 'react';
import { Link, useBeforeUnload, useBlocker } from 'react-router-dom';
import { DataGrid, renderTextEditor, type Column, type RowsChangeData } from 'react-data-grid';
import 'react-data-grid/lib/styles.css';
import { workbooks, type SaveWorkbookCells, type WorkbookCellsSaved, type WorkbookSheet, type WorkbookVersion } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { ErrorState, LoadingState } from '@/shared/ui/States';

type Values = Record<string, string>;
type Row = Record<string, unknown> & {key:string; number:number|null; locked:string[]; revision:string|null; removable:boolean};
type Edits = Record<number, SaveWorkbookCells['edits'][number]>;
const rowKey = (row: Row) => row.key;

export function WorkbookDataGrid({book, initialSheet, mayEdit, onClose, onLatest, onSaved}: {
  book: WorkbookVersion; initialSheet: string; mayEdit: boolean; onClose: () => void; onLatest: (version: number) => void;
  onSaved: (result: WorkbookCellsSaved, sheet: string) => void;
}) {
  const [sheet,setSheet] = useState(initialSheet);
  const [offset,setOffset] = useState(0);
  const [edits,setEdits] = useState<Edits>({});
  const [removed,setRemoved] = useState<Record<number,string|null>>({});
  const [reason,setReason] = useState('');
  const [added,setAdded] = useState<{key: string; values: Values}[]>([]);
  const [selected,setSelected] = useState<string | null>(null);
  const [error,setError] = useState('');
  const [newSheet,setNewSheet] = useState<string|null>(null);
  const [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  const inFlight = useRef(false);
  const leaving = useRef(false);
  const replay = useRef<{fingerprint: string; id: string} | null>(null);
  const removalCount=Object.keys(removed).length;
  const dirty = Object.keys(edits).length > 0 || added.length > 0 || removalCount>0;
  const query = useApiQuery(() => workbooks.cells(book.book_id,book.version,sheet,offset),
    [book.book_id,book.version,sheet,offset,retry], undefined, `workbook-cells:${book.book_id}:${book.version}:${sheet}:${offset}`);
  const data = query.data;
  const editable = mayEdit && !busy && data?.latest_version === book.version;
  const guard = useBlocker(() => !leaving.current && (dirty || inFlight.current));
  useBeforeUnload(useCallback(event => {
    if (dirty || inFlight.current) {event.preventDefault();event.returnValue='';}
  },[dirty]));

  function change(row:Row,column:string,value:string) {
    if (!editable) return;
    if (row.number===null) {
      setAdded(current=>current.map(item=>item.key===row.key ? {...item,values:{...item.values,[column]:value}} : item));
      return;
    }
    const number=row.number;
    const original=data?.rows.find(item=>item.number===number);
    if (!original) return;
    setEdits(current=>{
      const values={...current[number]?.values,[column]:value};
      if (value===(original.values[column]??'')) delete values[column];
      const next={...current};
      if (Object.keys(values).length) next[number]={row:number,values,registry_revision:current[number]?.registry_revision??row.revision};
      else delete next[number];
      return next;
    });
  }

  function discard() {
    setEdits({});
    setAdded([]);
    setRemoved({});
    setReason('');
    setSelected(null);
    setError('');
    replay.current=null;
  }

  async function persist(draft:Omit<SaveWorkbookCells,'request_id'>) {
    if (!editable||inFlight.current) return;
    const fingerprint=JSON.stringify(draft);
    if (replay.current?.fingerprint!==fingerprint) replay.current={fingerprint,id:crypto.randomUUID()};
    inFlight.current=true;
    setBusy(true);
    setError('');
    try {
      const result=await workbooks.saveCells(book.book_id,book.version,{...draft,request_id:replay.current.id});
      leaving.current=true;
      discard();
      setNewSheet(null);
      onSaved(result,draft.sheet);
      if (result.workbook.version===book.version) leaving.current=false;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Не удалось сохранить правки.');
      setRetry(value=>value+1);
    } finally {
      inFlight.current=false;
      setBusy(false);
    }
  }

  function save() {
    if (!data||!dirty) return;
    void persist({sheet:data.sheet,edits:Object.values(edits),removed,reason:reason.trim()||undefined,
      added:added.map(row=>Object.fromEntries(Object.entries(row.values).filter(([,value])=>value.trim())))});
  }

  function movePage(next:number) {
    setOffset(next);
    setSelected(null);
  }

  const rows=useMemo<Row[]>(()=>[
    ...(data?.rows.filter(row=>!Object.hasOwn(removed,row.number)).map(row=>({...row.values,...edits[row.number]?.values,key:String(row.number),
      number:row.number,locked:row.locked,revision:row.registry_revision,removable:row.removable}))??[]),
    ...added.map(row=>({...row.values,key:row.key,number:null,locked:[],revision:null,removable:true})),
  ],[data,edits,added,removed]);
  const active=rows.find(row=>row.key===selected);
  const columns=useMemo<Column<Row>[]>(()=>[
    {key:'number',name:'Строка',width:86,frozen:true,renderCell:({row})=>
      <button type="button" onClick={()=>setSelected(row.key)} aria-label={`Открыть строку ${row.number??'новую'}`}>{row.number??'Новая'}</button>},
    ...(data?.columns.map(column=>({
      key:column.key,name:column.title,width:data.registry?156:126,resizable:true,
      editable:(row:Row)=>editable&&column.editable&&!row.locked.includes(column.key),
      renderEditCell:renderTextEditor<Row,unknown>,
    }))??[]),
  ],[data,editable]);

  function changeGrid(next:Row[],changes:RowsChangeData<Row>) {
    for (const index of changes.indexes) {
      const row=next[index], key=changes.column.key;
      change(row,key,String(row[key]??''));
    }
  }

  function paste(row:Row,column:string,clipboard:string) {
    if (!data||!clipboard) return;
    const startRow=rows.findIndex(item=>item.key===row.key);
    const startColumn=data.columns.findIndex(item=>item.key===column);
    const matrix=clipboard.replace(/\r\n?/g,'\n').replace(/\n$/,'').split('\n').map(line=>line.split('\t'));
    if (startColumn<0||startRow<0||matrix.length+added.length>100||
        matrix.reduce((total,line)=>total+line.length,0)>1000) {
      setError('За один раз можно вставить не более 100 строк и 1000 ячеек.');
      return;
    }
    const incoming: {key:string;values:Values}[]=[];
    const changed: {target:Row;values:Values}[]=[];
    for (const [index,line] of matrix.entries()) {
      const target=rows[startRow+index];
      const cells=data.columns.slice(startColumn,startColumn+line.length);
      if (cells.length!==line.length||cells.some(cell=>!cell.editable||target?.locked.includes(cell.key))||
          (!target&&(!data.can_add||offset+data.limit<data.total))) {
        setError('Выберите доступные колонки. Формулы и защищённые ячейки менять нельзя.');
        return;
      }
      const values=Object.fromEntries(cells.map((cell,i)=>[cell.key,line[i]]));
      if (target) changed.push({target,values});
      else if (line.some(value=>value.trim())) incoming.push({key:crypto.randomUUID(),values});
    }
    setError('');
    for (const item of changed) {
      for (const [key,value] of Object.entries(item.values)) change(item.target,key,value);
    }
    setAdded(current=>[...current,...incoming]);
  }

  return <section aria-label="Редактор Excel" className="min-w-0 space-y-3">
    <div className="flex flex-wrap items-center gap-2">
      <Button variant="ghost" disabled={busy} onClick={()=>{
        if (!dirty||window.confirm('Закрыть таблицу и отменить несохранённые правки?')) onClose();
      }}>Закрыть таблицу</Button>
      {data&&<label className="flex items-center gap-2 text-sm">Лист
        <select value={data.sheet} disabled={dirty||busy} className="max-w-52 rounded border border-border bg-surface p-2"
          onChange={event=>{setSheet(event.target.value);movePage(0);}}>
          {data.sheets.map(name=><option key={name}>{name}</option>)}
        </select>
      </label>}
      {mayEdit&&<Button variant="secondary" disabled={!editable||dirty} onClick={()=>{
        const suggested={registry:'Оборудование',maintenance_schedule:'Работы',parts:'Детали',other:''}[book.document_type]??'';
        setNewSheet(data?.sheets.includes(suggested)?'':suggested);
      }}>Добавить лист</Button>}
    </div>
    {newSheet!==null&&<form className="flex flex-wrap items-end gap-2" onSubmit={event=>{
      event.preventDefault();
      if (newSheet.trim()) void persist({sheet:newSheet.trim(),new_sheet:true,edits:[],added:[]});
    }}>
      <label className="grid gap-1 text-sm">Название нового листа
        <input className="rounded border border-line bg-surface p-2" maxLength={31} value={newSheet}
          disabled={busy} onChange={event=>setNewSheet(event.target.value)}/>
      </label>
      <Button type="submit" disabled={!newSheet.trim()||busy}>Создать лист</Button>
      <Button variant="ghost" disabled={busy} onClick={()=>setNewSheet(null)}>Отмена</Button>
    </form>}
    {guard.state==='blocked'&&<Callout tone="warning">
      <p>Правки ещё не сохранены.</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button onClick={()=>guard.reset()}>Остаться в таблице</Button>
        <Button variant="secondary" disabled={busy} onClick={()=>{leaving.current=true;guard.proceed();}}>Уйти без сохранения</Button>
      </div>
    </Callout>}
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    {query.status==='loading'&&<LoadingState/>}
    {query.status==='error'&&<ErrorState description={query.error} action={<Button onClick={()=>setRetry(value=>value+1)}>Повторить</Button>}/>}
    {data&&<>
      {data.latest_version!==book.version&&<Callout tone="warning">
        <Button onClick={()=>{if (!dirty||window.confirm('Открыть последнюю версию и отменить правки?')) {
          leaving.current=true;onLatest(data.latest_version);
        }}}>Открыть последнюю версию</Button>
      </Callout>}
      <p className="text-sm text-muted">{data.registry_kind==='equipment'
        ? 'Оборудование сохраняется в реестре. Укажите код существующей системы.'
        : data.registry_kind==='maintenance' ? 'Работы и пункты ТО сохраняются как черновики регламента. Утверждённые работы доступны для просмотра.'
        : data.registry_kind==='part' ? 'Детали сохраняются в реестре. Удалённая строка снимает деталь с оборудования, история остаётся доступной.'
        : 'Изменения этого листа сохраняются в книге. Для работы с реестром используйте шаблон FixRate.'}</p>
      {rows.length>0&&<DataGrid className="rdg-light rounded border border-line" columns={columns} rows={rows}
        getRowKey={rowKey} onRowsChange={changeGrid} aria-label="Строки Excel" style={{height:'min(52vh, 440px)'}}
        onCellPaste={({row,column},event)=>{
          event.preventDefault();
          paste(row,column.key,event.clipboardData.getData('text/plain'));
          return row;
        }}/>}
      {!rows.length&&<p className="text-sm text-muted">На листе пока нет строк.</p>}
      {data.total>data.limit&&<nav aria-label="Страницы Excel" className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" disabled={!offset||busy} onClick={()=>movePage(offset-data.limit)}>Назад</Button>
        <span className="text-sm">{offset+1}–{Math.min(offset+data.limit,data.total)} из {data.total}</span>
        <Button variant="secondary" disabled={offset+data.limit>=data.total||busy} onClick={()=>movePage(offset+data.limit)}>Далее</Button>
      </nav>}
      {active&&<RowFields row={active} data={data} canEdit={editable} onChange={change} onRemove={()=>{
        if (active.number===null) setAdded(current=>current.filter(row=>row.key!==active.key));
        else {
          const number=active.number;
          setRemoved(current=>({...current,[number]:active.revision}));
          setEdits(current=>{const next={...current};delete next[number];return next;});
        }
        setSelected(null);
      }}/>}
      {removalCount>0&&<label className="grid max-w-xl gap-1 text-sm">
        Причина удаления ({removalCount})
        <textarea className="rounded border border-line bg-surface p-2" value={reason} maxLength={2000}
          disabled={busy} onChange={event=>setReason(event.target.value)}/>
      </label>}
      {mayEdit&&<div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" disabled={!editable||!data.can_add||added.length>=100} onClick={()=>{
          const key=crypto.randomUUID();
          setAdded(current=>[...current,{key,values:{}}]);
          setSelected(key);
        }}>Добавить строку</Button>
        <Button disabled={!editable||!dirty||removalCount>0&&!reason.trim()} onClick={save}>{busy?'Сохраняем…':'Сохранить'}</Button>
        {dirty&&<Button variant="ghost" disabled={busy} onClick={discard}>Отменить правки</Button>}
        {data.registry&&<Link className="text-sm text-accent underline" to="/equipment">Реестр оборудования</Link>}
      </div>}
    </>}
  </section>;
}

function RowFields({row,data,canEdit,onChange,onRemove}:{
  row:Row; data:WorkbookSheet; canEdit:boolean; onChange:(row:Row,key:string,value:string)=>void; onRemove:()=>void;
}) {
  const fields=data.columns.filter(column=>column.editable&&!row.locked.includes(column.key));
  const [chosen,setChosen]=useState('');
  const displayed=fields.length>16?[fields.find(column=>column.key===chosen)??fields[0]]:fields;
  return <fieldset className="space-y-2 rounded border border-border p-3" disabled={!canEdit}>
    <legend className="px-2 text-sm font-semibold">{row.number===null?'Новая строка':`Строка ${row.number}`}</legend>
    {fields.length>16&&<label className="block text-sm">Колонка
      <select className="ml-2 max-w-60 rounded border border-border p-1" value={displayed[0].key} onChange={event=>setChosen(event.target.value)}>
        {fields.map(field=><option key={field.key} value={field.key}>{field.title}</option>)}
      </select>
    </label>}
    <div className="grid gap-2 sm:grid-cols-2">
      {displayed.map(field=><label className="grid gap-1 text-sm" key={field.key}>
        {field.title}
        {field.title==='Пункты регламента'||field.title==='Инструкция'
          ? <textarea className="min-w-0 rounded border border-line bg-surface p-2" value={String(row[field.key]??'')}
              maxLength={32767} onChange={event=>onChange(row,field.key,event.target.value)}/>
          : <input className="min-w-0 rounded border border-line bg-surface p-2" value={String(row[field.key]??'')}
              maxLength={32767} onChange={event=>onChange(row,field.key,event.target.value)}/>}
      </label>)}
    </div>
    {row.removable&&<Button variant="ghost" onClick={onRemove}>{row.number===null?'Убрать новую строку':'Удалить строку'}</Button>}
  </fieldset>;
}
