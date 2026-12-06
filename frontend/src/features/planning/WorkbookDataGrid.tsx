import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Link, useBeforeUnload, useBlocker } from 'react-router-dom';
import { DataGrid, renderTextEditor, type Column, type ColumnWidths, type DataGridHandle, type RowsChangeData } from 'react-data-grid';
import 'react-data-grid/lib/styles.css';
import { workbooks, type SaveWorkbookCells, type WorkbookCellsSaved, type WorkbookSearchMatch, type WorkbookSheet, type WorkbookSheetRow, type WorkbookVersion } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import { cellAppearance, WorkbookControl, WorkbookIcon } from './WorkbookEditorControls';
import { useWorkbookWindow } from './useWorkbookWindow';
import { parseWorkbookClipboard, workbookClipboardText } from './workbookClipboard';
import './workbook-editor.css';

type Values = Record<string, string>;
type Row = Record<string, unknown> & {key:string; number:number|null; locked:string[]; revision:string|null; removable:boolean; source?:WorkbookSheetRow};
type Edits = Record<number, SaveWorkbookCells['edits'][number]>;
type Draft = {edits:Edits; removed:Record<number,string|null>; added:{key:string;values:Values}[]; reason:string};
type Position = {rowIdx:number; idx:number};
type Selection = {start:Position; end:Position};
const rowKey = (row: Row) => row.key;
const clamp = (value:number,min:number,max:number) => Math.max(min,Math.min(max,value));
const columnNumber = (key:string) => [...key].reduce((value,char)=>value*26+char.charCodeAt(0)-64,0);
const keyDirections:Record<string,Position> = {
  ArrowUp:{rowIdx:-1,idx:0},ArrowDown:{rowIdx:1,idx:0},ArrowLeft:{rowIdx:0,idx:-1},ArrowRight:{rowIdx:0,idx:1},
};

export function WorkbookDataGrid({book, initialSheet, mayEdit, title, catalogAction, workspaceActions, onPendingChange, onClose, onLatest, onSaved}: {
  book: WorkbookVersion; initialSheet: string; mayEdit: boolean; onClose: () => void; onLatest: (version: number) => void;
  onSaved: (result: WorkbookCellsSaved, sheet: string) => void; title:string;
  catalogAction?: (canPrepare:boolean,beforeOpen:()=>void)=>ReactNode; workspaceActions?: (beforeOpen:()=>void)=>ReactNode;
  onPendingChange?: (pending:boolean)=>void;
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
  const [renameSheet,setRenameSheet] = useState(false);
  const [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  const [zoom,setZoom] = useState(100);
  const [expanded,setExpanded] = useState(false);
  const [narrow,setNarrow] = useState(false);
  const [position,setPosition] = useState<Position|null>(null);
  const [range,setRange] = useState<Selection|null>(null);
  const dragSelection=useRef<Position|null>(null);
  const [widths,setWidths] = useState<ColumnWidths>(new Map());
  const [heights,setHeights] = useState<Record<string,number>>({});
  const [pinned,setPinned] = useState(0);
  const [pinnedRows,setPinnedRows] = useState<Record<string,Row>>({});
  const [heightOpen,setHeightOpen] = useState(false);
  const [searchOpen,setSearchOpen] = useState(false);
  const [searchText,setSearchText] = useState('');
  const [find,setFind] = useState('');
  const [matchIndex,setMatchIndex] = useState(-1);
  const [context,setContext] = useState<{x:number;y:number}|null>(null);
  const [past,setPast] = useState<Draft[]>([]);
  const [future,setFuture] = useState<Draft[]>([]);
  const [formulaInput,setFormulaInput] = useState<{cell:string;value:string}|null>(null);
  const cancelFormula=useRef(false);
  const [clipboardNotice,setClipboardNotice] = useState('');
  const pendingMatch=useRef<WorkbookSearchMatch|null>(null);
  const grid=useRef<DataGridHandle>(null);
  const surface=useRef<HTMLElement>(null);
  const windowSize=useWorkbookWindow(surface,expanded);
  const fullscreenButton=useRef<HTMLButtonElement>(null);
  const sheetsBar=useRef<HTMLDivElement>(null);
  const inFlight = useRef(false);
  const leaving = useRef(false);
  const replay = useRef<{fingerprint: string; id: string} | null>(null);
  const removalCount=Object.keys(removed).length;
  const dirty = Object.keys(edits).length > 0 || added.length > 0 || removalCount>0 || formulaInput!==null;
  useEffect(()=>onPendingChange?.(dirty||busy),[busy,dirty,onPendingChange]);
  const query = useApiQuery(() => workbooks.cells(book.book_id,book.version,sheet,offset),
    [book.book_id,book.version,sheet,offset,retry], undefined, `workbook-cells:${book.book_id}:${book.version}:${sheet}:${offset}`);
  const search=useApiQuery(()=>find?workbooks.search(book.book_id,book.version,find):Promise.resolve({matches:[],truncated:false}),
    [book.book_id,book.version,find],undefined,find?`workbook-search:${book.book_id}:${book.version}:${find}`:undefined);
  const data = query.data;
  const editable = mayEdit && !busy && data?.latest_version === book.version;
  const conflict=data!=null && data.latest_version!==book.version;
  const guard = useBlocker(() => !leaving.current && (dirty || inFlight.current));
  useBeforeUnload(useCallback(event => {
    if (dirty || inFlight.current) {event.preventDefault();event.returnValue='';}
  },[dirty]));

  useEffect(()=>{
    const element=surface.current;
    if (!element) return;
    const observer=new ResizeObserver(([entry])=>setNarrow(entry.contentRect.width<440));
    observer.observe(element);
    return ()=>observer.disconnect();
  },[]);

  useEffect(()=>{
    const release=()=>{dragSelection.current=null;};
    window.addEventListener('pointerup',release);
    window.addEventListener('pointercancel',release);
    return ()=>{
      window.removeEventListener('pointerup',release);
      window.removeEventListener('pointercancel',release);
    };
  },[]);

  useEffect(()=>{
    if (!expanded) return;
    const overflow=document.body.style.overflow;
    document.body.style.overflow='hidden';
    const handleKey=(event:KeyboardEvent)=>{
      if(event.key==='Escape' && !event.defaultPrevented) {
        event.preventDefault();
        setExpanded(false);
        fullscreenButton.current?.focus();
      }
      if(event.key==='Tab' && !event.defaultPrevented) {
        const controls=surface.current?.querySelectorAll<HTMLElement>(
          'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
        );
        if (!controls?.length) return;
        const visible=Array.from(controls).filter(control=>control.tabIndex>=0&&control.getClientRects().length);
        const first=visible.at(0), last=visible.at(-1);
        if(!surface.current?.contains(document.activeElement) || document.activeElement===(event.shiftKey?first:last)) {
          event.preventDefault();
          (event.shiftKey?last:first)?.focus();
        }
      }
    };
    document.addEventListener('keydown',handleKey);
    return ()=>{
      document.body.style.overflow=overflow;
      document.removeEventListener('keydown',handleKey);
    };
  },[expanded]);

  useEffect(()=>{
    if (!context) return;
    const close=()=>setContext(null);
    document.addEventListener('pointerdown',close);
    document.addEventListener('scroll',close,true);
    return ()=>{
      document.removeEventListener('pointerdown',close);
      document.removeEventListener('scroll',close,true);
    };
  },[context]);

  const draft:Draft={edits,added,removed,reason};
  function remember() {
    setPast(previous=>[...previous.slice(-39),draft]);
    setFuture([]);
  }

  function applyDraft(snapshot:Draft) {
    setEdits(snapshot.edits);
    setAdded(snapshot.added);
    setRemoved(snapshot.removed);
    setReason(snapshot.reason);
    setSelected(null);
    setFormulaInput(null);
    setError('');
  }

  function history(direction:'undo'|'redo') {
    if (!editable) return;
    const from=direction==='undo'?past:future;
    const next=from.at(-1);
    if (!next) return;
    if (direction==='undo') {
      setPast(from.slice(0,-1));
      setFuture(current=>[...current,draft]);
    } else {
      setFuture(from.slice(0,-1));
      setPast(current=>[...current,draft]);
    }
    applyDraft(next);
  }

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
    setFormulaInput(null);
    setPast([]);
    setFuture([]);
    setError('');
    replay.current=null;
  }

  async function persist(draft:Omit<SaveWorkbookCells,'request_id'>, nextSheet=draft.sheet) {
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
      setRenameSheet(false);
      onSaved(result,nextSheet);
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
    setPosition(null);
    setRange(null);
    setFormulaInput(null);
    setHeightOpen(false);
  }

  const rows=useMemo<Row[]>(()=>[
    ...(data?.rows.filter(row=>!Object.hasOwn(removed,row.number)).map(row=>({...row.values,...edits[row.number]?.values,key:String(row.number),
      number:row.number,locked:row.locked,revision:row.registry_revision,removable:row.removable,source:row}))??[]),
    ...added.map(row=>({...row.values,key:row.key,number:null,locked:[],revision:null,removable:true})),
  ],[data,edits,added,removed]);
  const active=rows.find(row=>row.key===selected);
  const cell=position&&rows[position.rowIdx];
  const activeColumn=position&&data?.columns[position.idx-1];
  const cellLabel=cell&&activeColumn?`${activeColumn.key}${cell.number??'+'}`:'';
  const activeFormula=cell&&activeColumn?cell.source?.formulas?.[activeColumn.key]:undefined;
  const cellValue=activeFormula??(cell&&activeColumn?String(cell[activeColumn.key]??''):'');
  const canChangeFormula=!!(editable&&activeColumn?.editable&&cell&&!cell.locked.includes(activeColumn.key));
  const match=search.data?.matches[matchIndex];
  const density=zoom/100;
  const sheetKey=data?.sheet??sheet;
  const selectedRange=range ? {
    top:Math.min(range.start.rowIdx,range.end.rowIdx),bottom:Math.max(range.start.rowIdx,range.end.rowIdx),
    left:Math.min(range.start.idx,range.end.idx),right:Math.max(range.start.idx,range.end.idx),
  }:null;
  const indices=useMemo(()=>new Map(rows.map((row,index)=>[row.key,index])),[rows]);
  const sourceHeights=data?.appearance?.heights;
  const rowHeight=useCallback((row:Row)=>Math.round(clamp((heights[`${sheetKey}:${row.key}`]??
    (row.number&&sourceHeights?.[row.number]||39))*density,25,250)),[density,heights,sheetKey,sourceHeights]);
  const headerHeight=Math.round(35*density);
  const originalColumns=data?.columns;
  const merges=data?.appearance?.merges;
  const mergeRows=useMemo(()=>{
    const result=new Map<number,NonNullable<typeof merges>>();
    if (!merges) return result;
    for(const row of rows) {
      if (row.number===null) continue;
      const number=row.number;
      const spans=merges.filter(([,top,,bottom])=>top<=number&&number<=bottom);
      if (spans.length) result.set(number,spans);
    }
    return result;
  },[merges,rows]);
  const frozenEnd=Math.min(pinned,narrow?2:4,data?.columns.length??0);
  const frozenWidth=narrow?128:frozenEnd>2?132:225;
  const pinnedRow=pinnedRows[sheetKey];
  const pinnedPreview=pinnedRow&&!Object.hasOwn(removed,pinnedRow.number??0)?[rows[indices.get(pinnedRow.key)??-1]??pinnedRow]:[];
  const gridWidths=useMemo<ColumnWidths>(()=>new Map([...widths].flatMap(([key,value])=>{
    const prefix=sheetKey+':';
    return key.startsWith(prefix)?[[key.slice(prefix.length),{...value,width:Math.round(value.width*density)}]]:[];
  })),[density,sheetKey,widths]);
  const columns=useMemo<Column<Row,Row>[]>(()=>[
    {key:'number',name:'#',width:Math.round(39*density),minWidth:28,frozen:true,cellClass:'workbook-editor__number',
      summaryCellClass:'workbook-editor__pinned-row',renderSummaryCell:({row})=><span title="Закреплённая строка">{row.number}</span>,
      headerCellClass:'workbook-editor__number',renderCell:({row})=>
        <button type="button" onClick={()=>setSelected(current=>current===row.key?null:row.key)}
          aria-label={`Открыть строку ${row.number??'новую'}`} title="Поля строки">{row.number??'+'}</button>},
    ...(originalColumns?.map((column,index):Column<Row,Row>=>{
      const number=columnNumber(column.key);
      const excelWidth=data?.appearance?.widths.find(([first,last])=>first<=number&&number<=last)?.[2];
      const identity=index===1||/название|наименование|работа|операция/i.test(column.title);
      const baseWidth=excelWidth??(index===0&&!data?.registry?65:identity?250:data?.registry?156:index<6?122:95);
      return {
      key:column.key,name:column.title,width:Math.round(clamp(baseWidth,46,index<frozenEnd?frozenWidth:narrow?245:520)*density),
      headerCellClass:column.title===column.key?'workbook-editor__letter':undefined,
      renderHeaderCell:()=> <span title={column.title+' · двойной щелчок по границе подбирает ширину'}>{column.title}</span>,
      minWidth:42,maxWidth:index<frozenEnd?frozenWidth:900,resizable:true,frozen:index<frozenEnd,
      summaryCellClass:'workbook-editor__pinned-row',
      renderSummaryCell:({row})=><span title={String(row[column.key]??'')}>{String(row[column.key]??'')}</span>,
      editable:(row:Row)=>editable&&column.editable&&!row.locked.includes(column.key),
      renderEditCell:renderTextEditor<Row,Row>,
      colSpan:args=>{
        if (args.type!=='ROW' || args.row.number===null) return;
        const merge=mergeRows.get(args.row.number)?.find(([left])=>left===number);
        if (!merge) return;
        const end=merge[2];
        let span=1;
        while(index+span<originalColumns.length && columnNumber(originalColumns[index+span].key)<=end &&
          (index<frozenEnd)===(index+span<frozenEnd)) span++;
        return span;
      },
      cellClass:row=>{
        const rowIndex=indices.get(row.key)??-1;
        const inRange=selectedRange&&rowIndex>=selectedRange.top&&rowIndex<=selectedRange.bottom&&
          index+1>=selectedRange.left&&index+1<=selectedRange.right;
        const merge=row.number===null?undefined:mergeRows.get(row.number)?.find(([left,,right,bottom])=>
          left<=number&&number<=right&&row.number!<bottom);
        return [
          inRange?'workbook-editor__range':match&&match.sheet===sheetKey&&match.number===row.number&&match.key===column.key?'workbook-editor__match':'',
          merge?'workbook-editor__merge-continues':'',
        ].filter(Boolean).join(' ');
      },
      renderCell:({row})=>{
        const span=row.number!==null?mergeRows.get(row.number)?.find(([left,,right])=>left<=number&&number<=right):undefined;
        const anchor=span&&data?.rows.find(source=>source.number===span[1]);
        const anchorKey=span&&originalColumns.find(item=>columnNumber(item.key)===span[0])?.key;
        const styleId=row.source?.styles?.[column.key]??(anchorKey?anchor?.styles?.[anchorKey]:undefined);
        const style=styleId!==undefined?data?.appearance?.styles[styleId]:undefined;
        const value=String(row[column.key]??'');
        const formula=row.source?.formulas?.[column.key];
        const appearance=cellAppearance(style);
        const mergedValue=anchorKey?anchor?.values[anchorKey]:undefined;
        return <div className="workbook-editor__cell" data-align={style?.align} style={appearance} title={formula??(value||mergedValue||undefined)}
          onMouseEnter={event=>{
            const start=dragSelection.current;
            const rowIdx=indices.get(row.key);
            if(event.buttons===1&&start&&rowIdx!==undefined&&(start.rowIdx!==rowIdx||start.idx!==index+1)) {
              setRange({start,end:{rowIdx,idx:index+1}});
            }
          }}>
          <span>{value}</span>
        </div>;
      },
    };})??[]),
  ],[data,density,editable,frozenEnd,frozenWidth,indices,match,mergeRows,narrow,originalColumns,selectedRange,sheetKey]);

  function changeGrid(next:Row[],changes:RowsChangeData<Row,Row>) {
    remember();
    for (const index of changes.indexes) {
      const row=next[index], key=changes.column.key;
      change(row,key,String(row[key]??''));
    }
  }

  function paste(row:Row,column:string,clipboard:string) {
    if (!data||!clipboard) return;
    const startRow=rows.findIndex(item=>item.key===row.key);
    const startColumn=data.columns.findIndex(item=>item.key===column);
    const matrix=parseWorkbookClipboard(clipboard);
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
    remember();
    for (const item of changed) {
      for (const [key,value] of Object.entries(item.values)) change(item.target,key,value);
    }
    setAdded(current=>[...current,...incoming]);
  }

  function chooseMatch(index:number) {
    const target=search.data?.matches[index];
    if (!target||!data) return;
    if ((target.sheet!==data.sheet||target.offset!==offset)&&dirty) {
      setClipboardNotice('Сохраните правки, чтобы перейти к совпадению на другом листе или странице.');
      return;
    }
    setClipboardNotice('');
    pendingMatch.current=target;
    setMatchIndex(index);
    if (target.sheet!==data.sheet||target.offset!==offset) {
      movePage(target.offset);
      if(target.sheet!==data.sheet) setSheet(target.sheet);
    }
  }

  useEffect(()=>{
    const target=pendingMatch.current;
    if (!target||!data||target.sheet!==data.sheet||target.offset!==offset) return;
    const rowIdx=indices.get(String(target.number));
    const idx=data.columns.findIndex(column=>column.key===target.key)+1;
    if (rowIdx===undefined||idx===0) return;
    pendingMatch.current=null;
    grid.current?.setActivePosition({rowIdx,idx},{shouldFocus:true});
    setPosition({rowIdx,idx});
  },[data,indices,offset,matchIndex]);

  function selectCell(next:Position,extend=false) {
    setPosition(next);
    setRange(extend?{start:range?.start??position??next,end:next}:null);
    setFormulaInput(null);
  }

  function changeSheet(name:string) {
    if (name===data?.sheet||dirty||busy) return;
    movePage(0);
    setSheet(name);
    setMatchIndex(-1);
    pendingMatch.current=null;
  }

  function addRow() {
    if (!editable||!data?.can_add||added.length>=100) return;
    remember();
    const key=crypto.randomUUID();
    setAdded(current=>[...current,{key,values:{}}]);
    setSelected(key);
  }

  function removeRow(row:Row) {
    remember();
    if (row.number===null) setAdded(current=>current.filter(item=>item.key!==row.key));
    else {
      const number=row.number;
      setRemoved(current=>({...current,[number]:row.revision}));
      setEdits(current=>{const next={...current};delete next[number];return next;});
    }
    setSelected(null);
    setPosition(null);
    setRange(null);
  }

  function clipboardText(fallback:Position) {
    const {top,bottom,left,right}=selectedRange??{top:fallback.rowIdx,bottom:fallback.rowIdx,left:fallback.idx,right:fallback.idx};
    return workbookClipboardText(rows.slice(top,bottom+1).map(row=>
      columns.slice(left,right+1).map(column=>String(row[column.key]??''))));
  }

  async function copy() {
    if (!position) return;
    try {await navigator.clipboard.writeText(clipboardText(position));setClipboardNotice('Скопировано');}
    catch {setClipboardNotice('Для копирования нажмите Ctrl+C в таблице.');}
    setContext(null);
  }

  async function pasteFromClipboard() {
    if (!cell||!activeColumn||!editable) return;
    setContext(null);
    try {paste(cell,activeColumn.key,await navigator.clipboard.readText());}
    catch {setClipboardNotice('Для вставки нажмите Ctrl+V в таблице.');}
  }

  function commitFormula() {
    if (!cancelFormula.current&&canChangeFormula&&cell&&activeColumn&&formulaInput?.cell===cellLabel&&formulaInput.value!==cellValue) {
      remember();
      change(cell,activeColumn.key,formulaInput.value);
    }
    cancelFormula.current=false;
    setFormulaInput(null);
  }

  function autofit(index:number) {
    const column=columns[index];
    if(!column||index<1||!grid.current?.element)return;
    const measure=document.createElement('canvas').getContext('2d');
    if(!measure)return;
    const gridStyle=getComputedStyle(grid.current.element);
    measure.font=`${gridStyle.fontSize} ${gridStyle.fontFamily}`;
    const width=(text:string)=>Math.max(0,...text.split(/\r?\n/,24).map(line=>measure.measureText(line.slice(0,256)).width));
    const values=rows.filter(row=>row.number===null||!mergeRows.get(row.number)?.some(
      ([left,,right])=>left===columnNumber(column.key)&&right>left));
    const fitted=Math.max(width(String(column.name)),...values.map(row=>width(String(row[column.key]??''))))+27;
    setWidths(current=>new Map(current).set(sheetKey+':'+column.key,{type:'resized',width:clamp(fitted,52,520)/density}));
  }

  const matches=search.data?.matches??[];
  const state=busy?'pending':conflict||error?'error':dirty?'pending':'saved';
  const status=busy?'Сохраняем изменения…':conflict?'Доступна более новая версия':error?'Проверьте сообщение':dirty?'Есть несохранённые изменения':
    query.status==='success'?'Все изменения сохранены':query.status==='error'?'Лист не загрузился':'Загружаем лист…';
  const close=()=>{
    if (!dirty||window.confirm('Закрыть таблицу и отменить несохранённые правки?')) {
      leaving.current=true;
      onClose();
    }
  };
  const startSheet=()=>{
    const suggested={registry:'Оборудование',maintenance_schedule:'Работы',parts:'Детали',other:''}[book.document_type]??'';
    setRenameSheet(false);
    setNewSheet(data?.sheets.includes(suggested)?'':suggested);
  };

  return <section ref={surface} aria-label="Редактор Excel" className="workbook-editor" data-expanded={expanded}
    onDoubleClickCapture={event=>{
      if(!(event.target instanceof Element))return;
      const column=event.target.closest('[role="columnheader"]');
      if(!column||column.getBoundingClientRect().right-event.clientX>9)return;
      event.stopPropagation();
      autofit(Number(column.getAttribute('aria-colindex'))-1);
    }}
    onKeyDown={event=>{
      if (event.key==='Escape'&&context) {event.stopPropagation();setContext(null);grid.current?.element?.focus();}
    }}>
    <header className="grid gap-3">
      <div className="workbook-editor__identity">
        <WorkbookIcon name="table"/>
        <div className="workbook-editor__title" onDoubleClick={()=>setExpanded(current=>!current)}>
          <h3>{book.filename.replace(/\.xlsx$/i,'')}</h3>
          <p>{title}{data?.sheet?' / '+data.sheet:''} · Версия {book.version}</p>
        </div>
        <WorkbookControl ref={fullscreenButton} label={expanded?'Выйти из полноэкранного режима':'На весь экран'}
          icon={expanded?'collapse':'expand'} onClick={()=>setExpanded(current=>!current)}/>
        <WorkbookControl label="Закрыть таблицу" icon="close" disabled={busy} onClick={close}/>
      </div>
      <div className="workbook-editor__commands">
        <span className="workbook-editor__state" data-state={state} role="status">
          <WorkbookIcon name={state==='saved'?'check':state==='pending'?'clock':'alert'}/>{status}
        </span>
        <div className="workbook-editor__actions">
          <a className="workbook-editor__control workbook-editor__control--outline" aria-label="Скачать XLSX" title="Скачать XLSX"
            href={workbooks.download(book.book_id,book.version)}><WorkbookIcon name="download"/>XLSX</a>
          {workspaceActions?.(()=>setExpanded(false))}
          {catalogAction?.(!dirty&&!busy,()=>setExpanded(false))}
          {mayEdit&&dirty&&<WorkbookControl className="workbook-editor__control--accent" label={busy?'Сохраняем…':'Сохранить'}
            disabled={!editable||removalCount>0&&!reason.trim()} onClick={save}>{busy?'Сохраняем…':'Сохранить'}</WorkbookControl>}
        </div>
      </div>
    </header>
    {guard.state==='blocked'&&<Callout tone="warning">
      <p>Правки ещё не сохранены.</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button onClick={()=>guard.reset()}>Остаться в таблице</Button>
        <Button variant="secondary" disabled={busy} onClick={()=>{leaving.current=true;guard.proceed();}}>Уйти без сохранения</Button>
      </div>
    </Callout>}
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    {conflict&&<Callout tone="warning">
      <p>Книгу уже обновили. Откройте последнюю версию, чтобы продолжить редактирование.</p>
      <Button variant="secondary" onClick={()=>{if (!dirty||window.confirm('Открыть последнюю версию и отменить правки?')) {
        leaving.current=true;onLatest(data.latest_version);
      }}}>Открыть последнюю версию</Button>
    </Callout>}
    <div className="workbook-editor__frame">
      <div className="workbook-editor__tools" role="group" aria-label="Инструменты Excel">
        {mayEdit&&<div className="workbook-editor__group">
          <WorkbookControl label="Отменить действие" icon="undo" disabled={!editable||!past.length} onClick={()=>history('undo')}/>
          <WorkbookControl label="Повторить действие" icon="redo" disabled={!editable||!future.length} onClick={()=>history('redo')}/>
        </div>}
        <div className="workbook-editor__group">
          <WorkbookControl label="Копировать" icon="copy" disabled={!cell} onClick={()=>void copy()}/>
          {mayEdit&&<WorkbookControl label="Вставить" icon="paste" disabled={!canChangeFormula} onClick={()=>void pasteFromClipboard()}/>}
        </div>
        <div className="workbook-editor__group">
          <WorkbookControl label="Закрепить первые два столбца" icon="pin" aria-pressed={!!pinned} disabled={!data?.columns.length}
            onClick={()=>setPinned(current=>current?0:2)}/>
          <WorkbookControl label={pinnedRow?'Открепить строку':'Закрепить строку'} icon="sidebar" aria-pressed={!!pinnedRow}
            disabled={!pinnedRow&&!(cell?.number??rows[0]?.number)} onClick={()=>{
              const row=cell?.number?cell:rows[0];
              setPinnedRows(current=>{
                const next={...current};
                if(next[sheetKey]) delete next[sheetKey];
                else if(row) next[sheetKey]=row;
                return next;
              });
            }}/>
          <WorkbookControl label="Высота строки" icon="height" aria-expanded={heightOpen} disabled={!cell}
            onClick={()=>setHeightOpen(current=>!current)}/>
          {mayEdit&&<WorkbookControl label="Добавить строку" icon="plus" disabled={!editable||!data?.can_add||added.length>=100}
            onClick={addRow}/>}
        </div>
        <div className="workbook-editor__group workbook-editor__search">
          <WorkbookControl label="Найти в книге" icon="search" aria-expanded={searchOpen} disabled={!data} onClick={()=>{
            if (searchOpen) {setFind('');setMatchIndex(-1);pendingMatch.current=null;}
            setSearchOpen(current=>!current);
          }}/>
        </div>
      </div>
      {searchOpen&&<form className="workbook-editor__find" role="search" onSubmit={event=>{
        event.preventDefault();
        const value=searchText.trim();
        if (value===find) {chooseMatch((matchIndex+1)%matches.length);return;}
        setFind(value);
        setMatchIndex(-1);
        pendingMatch.current=null;
      }}>
        <input autoFocus type="search" aria-label="Поиск по книге" maxLength={160} value={searchText} placeholder="Значение или формула"
          onChange={event=>setSearchText(event.target.value)}/>
        <WorkbookControl label="Найти" icon="search" type="submit" disabled={!searchText.trim()}/>
        {find&&<><span role="status">{search.status==='loading'?'Ищем по сохранённым листам…':search.status==='error'?search.error:matches.length
          ? (matchIndex<0?'':(matchIndex+1)+' / ')+matches.length+(search.data?.truncated?'+':'')+(match?' · '+match.sheet+'!'+match.key+match.number:'')
          :'Совпадений нет'}</span>
          <WorkbookControl label="Предыдущее совпадение" icon="back" disabled={!matches.length}
            onClick={()=>chooseMatch((matchIndex<0?matches.length-1:(matchIndex+matches.length-1)%matches.length))}/>
          <WorkbookControl label="Следующее совпадение" icon="chevron" disabled={!matches.length}
            onClick={()=>chooseMatch((matchIndex+1)%matches.length)}/></>}
        {clipboardNotice&&<span className="text-muted">{clipboardNotice}</span>}
      </form>}
      {heightOpen&&cell&&<label className="workbook-editor__find">
        Высота строки
        <input type="range" min={27} max={160} step={1} value={heights[sheetKey+':'+cell.key]??clamp(Math.round(rowHeight(cell)/density),27,160)}
          onChange={event=>{const height=Number(event.target.value);setHeights(current=>({...current,[sheetKey+':'+cell.key]:height}));}}/>
        <output>{Math.round(rowHeight(cell)/density)} px</output>
      </label>}
      <div className="workbook-editor__formula">
        <output aria-label="Адрес ячейки">{cellLabel||'—'}</output><i aria-hidden="true">ƒx</i>
        <input aria-label="Содержимое ячейки" disabled={!cellLabel} readOnly={!canChangeFormula}
          maxLength={32767} value={formulaInput?.cell===cellLabel?formulaInput.value:cellValue}
          onChange={event=>setFormulaInput({cell:cellLabel,value:event.target.value})}
          onBlur={commitFormula} onKeyDown={event=>{
            if (event.key==='Enter') {event.preventDefault();event.currentTarget.blur();}
            if (event.key==='Escape') {
              event.stopPropagation();
              cancelFormula.current=true;
              event.currentTarget.blur();
              if(position) grid.current?.setActivePosition(position,{shouldFocus:true});
            }
          }}/>
      </div>
      {query.status==='loading'&&<LoadingState/>}
      {query.status==='error'&&<ErrorState description={query.error} action={<Button onClick={()=>setRetry(value=>value+1)}>Повторить</Button>}/>}
      {data&&<DataGrid<Row,Row> ref={grid} className="workbook-editor__grid" columns={columns} rows={rows} columnWidths={gridWidths}
        topSummaryRows={pinnedPreview} summaryRowHeight={headerHeight} rowClass={row=>row.key===pinnedRow?.key?'workbook-editor__pinned-source':undefined}
        onColumnWidthsChange={next=>setWidths(previous=>{
          const resized=new Map(previous);
          for(const [key,value] of next) {
            if(value.type==='resized') resized.set(sheetKey+':'+key,{...value,width:value.width/density});
          }
          return resized;
        })} headerRowHeight={headerHeight} rowHeight={rowHeight}
        getRowKey={rowKey} onRowsChange={changeGrid} aria-label="Строки Excel"
        style={{'--sheet-height':(rows.reduce((height,row)=>height+rowHeight(row),headerHeight)+14)+'px',
          fontSize:Math.max(10,14*density)} as CSSProperties}
        onActivePositionChange={({rowIdx,column,row})=>{
          if (row&&column&&column.idx>0) setPosition({rowIdx,idx:column.idx});
        }}
        onCellMouseDown={({rowIdx,column,setActivePosition},event)=>{
          if (column.idx<1||event.button!==0) return;
          dragSelection.current=event.shiftKey?null:{rowIdx,idx:column.idx};
          selectCell({rowIdx,idx:column.idx},event.shiftKey);
          if (event.shiftKey) {event.preventGridDefault();setActivePosition({shouldFocus:true});}
        }}
        onCellKeyDown={(args,event)=>{
          if (event.key==='Escape'&&args.mode==='EDIT') {event.stopPropagation();return;}
          if (args.mode!=='ACTIVE'||!args.column||args.column.idx===0) return;
          const step=keyDirections[event.key];
          if (step&&event.shiftKey) {
            event.preventDefault();event.preventGridDefault();
            const start={rowIdx:args.rowIdx,idx:args.column.idx};
            const end={rowIdx:clamp(start.rowIdx+step.rowIdx,0,rows.length-1),idx:clamp(start.idx+step.idx,1,columns.length-1)};
            selectCell(end,true);
            args.setActivePosition(end,{shouldFocus:true});
          } else if (step||event.key==='Tab') setRange(null);
          if ((event.ctrlKey||event.metaKey)&&['z','y'].includes(event.key.toLowerCase())) {
            event.preventDefault();event.preventGridDefault();
            history(event.key.toLowerCase()==='y'||event.shiftKey?'redo':'undo');
          }
        }}
        onCellContextMenu={({rowIdx,column,setActivePosition},event)=>{
          if (!column.idx) return;
          event.preventDefault();
          setActivePosition({shouldFocus:true});
          selectCell({rowIdx,idx:column.idx});
          setContext({x:Math.max(4,Math.min(event.clientX,innerWidth-260)),y:Math.max(4,Math.min(event.clientY,innerHeight-190))});
        }}
        onCellCopy={({row,column},event)=>{
          event.preventDefault();
          event.clipboardData.setData('text/plain',clipboardText({rowIdx:indices.get(row.key)??0,idx:column.idx}));
        }}
        onCellPaste={({row,column},event)=>{
          event.preventDefault();
          if (editable) paste(row,column.key,event.clipboardData.getData('text/plain'));
          return row;
        }}/>}
      {data&&!rows.length&&<p className="p-3 text-sm text-muted">На листе пока нет строк.</p>}
      {data&&<div className="workbook-editor__sheets">
        {data.sheets.length>1&&<>
          <WorkbookControl label="Прокрутить вкладки влево" icon="back" onClick={()=>sheetsBar.current?.scrollBy(-150,0)}/>
          <WorkbookControl label="Прокрутить вкладки вправо" icon="chevron" onClick={()=>sheetsBar.current?.scrollBy(150,0)}/>
        </>}
        <div className="workbook-editor__tabs" role="tablist" aria-label="Листы Excel" ref={sheetsBar}>
          {data.sheets.map((name,index)=><button key={name} type="button" role="tab" aria-selected={name===data.sheet}
            tabIndex={name===data.sheet?0:-1} className="workbook-editor__tab" disabled={(dirty||busy)&&name!==data.sheet}
            onClick={()=>changeSheet(name)} onKeyDown={event=>{
              if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)||dirty||busy) return;
              event.preventDefault();
              const last=data.sheets.length-1;
              const next=event.key==='Home'?0:event.key==='End'?last:clamp(index+(event.key==='ArrowLeft'?-1:1),0,last);
              changeSheet(data.sheets[next]);
              sheetsBar.current?.querySelectorAll('button')[next]?.focus();
            }} title={name}>{name}</button>)}
        </div>
        {mayEdit&&<WorkbookControl label="Добавить лист" icon="plus" disabled={!editable||dirty} onClick={startSheet}/>}
        {mayEdit&&data.appearance?.can_rename&&<WorkbookControl label="Переименовать лист" icon="edit" disabled={!editable||dirty}
          onClick={()=>{setRenameSheet(true);setNewSheet(data.sheet);}}/>}
        {mayEdit&&data.appearance?.can_delete&&<WorkbookControl label="Удалить лист" icon="trash" disabled={!editable||dirty}
          onClick={()=>{
            if (window.confirm('Удалить лист «'+data.sheet+'» из новой версии книги?')) {
              void persist({sheet:data.sheet,delete_sheet:true,edits:[],added:[]},'');
            }
          }}/>}
        <span className="workbook-editor__count">{data.total} строк · {data.columns.length} столбцов</span>
      </div>}
    </div>
    <div className="workbook-editor__footer">
      <span title={selectedRange?'Выделенный диапазон':undefined}>{cellLabel?'Ячейка '+cellLabel:'Ячейка не выбрана'}
        {selectedRange?' · '+(selectedRange.bottom-selectedRange.top+1)+' × '+(selectedRange.right-selectedRange.left+1):''}</span>
      {data&&data.total>data.limit&&<nav className="workbook-editor__group" aria-label="Страницы Excel">
        <WorkbookControl label="Назад" icon="back" disabled={!offset||busy} onClick={()=>movePage(offset-data.limit)}/>
        <span>{offset+1}–{Math.min(offset+data.limit,data.total)} из {data.total}</span>
        <WorkbookControl label="Далее" icon="chevron" disabled={offset+data.limit>=data.total||busy} onClick={()=>movePage(offset+data.limit)}/>
      </nav>}
      <div className="workbook-editor__zoom">
        {!expanded&&(windowSize.preferred.width||windowSize.preferred.height)&&<WorkbookControl label="Сбросить размеры окна" icon="redo" onClick={windowSize.reset}/>}
        <WorkbookControl label="Уменьшить масштаб" icon="minus" disabled={zoom<=75} onClick={()=>setZoom(clamp(zoom-10,75,150))}/>
        <input type="range" min={75} max={150} step={5} value={zoom} aria-label="Масштаб листа"
          onChange={event=>setZoom(Number(event.target.value))}/>
        <WorkbookControl label="Увеличить масштаб" icon="plus" disabled={zoom>=150} onClick={()=>setZoom(clamp(zoom+10,75,150))}/>
        <output>{zoom}%</output>
      </div>
    </div>
    <span className="sr-only" role="status">{clipboardNotice}</span>
    {context&&<div className="workbook-editor__context" role="group" aria-label="Действия с ячейкой" style={{left:context.x,top:context.y}}
      onPointerDown={event=>event.stopPropagation()}>
      <WorkbookControl label="Копировать ячейку" icon="copy" autoFocus onClick={()=>void copy()}>Копировать</WorkbookControl>
      {mayEdit&&<WorkbookControl label="Вставить в ячейку" icon="paste" disabled={!canChangeFormula} onClick={()=>void pasteFromClipboard()}>Вставить</WorkbookControl>}
      <WorkbookControl label="Открыть поля строки" icon="edit" onClick={()=>{if(cell)setSelected(cell.key);setContext(null);}}>Поля строки</WorkbookControl>
      <WorkbookControl label="Подобрать ширину столбца" icon="table" onClick={()=>{if(position)autofit(position.idx);setContext(null);}}>Подобрать ширину</WorkbookControl>
      {position&&position.idx<=(narrow?2:4)&&<WorkbookControl label="Закрепить столбцы до выбранного" icon="pin"
        onClick={()=>{setPinned(position.idx);setContext(null);}}>Закрепить столбцы до выбранного</WorkbookControl>}
    </div>}
    {newSheet!==null&&<form className="flex flex-wrap items-end gap-2" onSubmit={event=>{
      event.preventDefault();
      const name=newSheet.trim();
      if (!name) return;
      if (renameSheet&&data) void persist({sheet:data.sheet,rename_sheet:name,edits:[],added:[]},name);
      else void persist({sheet:name,new_sheet:true,edits:[],added:[]});
    }}>
      <label className="grid gap-1 text-sm">{renameSheet?'Новое название листа':'Название нового листа'}
        <input autoFocus className="rounded border border-line bg-surface p-2" maxLength={31} value={newSheet}
          disabled={busy} onChange={event=>setNewSheet(event.target.value)}/>
      </label>
      <Button type="submit" disabled={!newSheet.trim()||busy}>{renameSheet?'Переименовать':'Создать лист'}</Button>
      <Button variant="ghost" disabled={busy} onClick={()=>setNewSheet(null)}>Отмена</Button>
    </form>}
    {active&&data&&<RowFields key={active.key} row={active} data={data} canEdit={editable} onChange={(row,key,value)=>{
      remember();change(row,key,value);
    }} onRemove={()=>removeRow(active)}/>}
    {removalCount>0&&<label className="grid max-w-xl gap-1 text-sm">
      Причина удаления ({removalCount})
      <textarea className="rounded border border-line bg-surface p-2" value={reason} maxLength={2000}
        disabled={busy} onChange={event=>setReason(event.target.value)}/>
    </label>}
    {dirty&&<div><Button variant="ghost" disabled={busy} onClick={discard}>Отменить правки</Button></div>}
    {data?.registry&&<div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
      <p>{data.registry_kind==='maintenance'?'Изменения работ сохраняются в черновике регламента.':
        data.registry_kind==='part'?'Изменения деталей обновляют реестр. Удаление строки снимает привязку к оборудованию.':
        'Изменения оборудования обновляют реестр. Для новой строки укажите код существующей системы.'}</p>
      <Link className="text-accent underline" to="/equipment">Реестр оборудования</Link>
    </div>}
    {!expanded&&<>
      <button type="button" aria-label="Изменить ширину окна слева" title="Изменить ширину · ← →"
        className="workbook-editor__resize workbook-editor__resize--left" {...windowSize.handles('left')}/>
      <button type="button" aria-label="Изменить ширину окна справа" title="Изменить ширину · ← →"
        className="workbook-editor__resize workbook-editor__resize--right" {...windowSize.handles('right')}/>
      <button type="button" aria-label="Изменить высоту окна" title="Изменить высоту · ↑ ↓"
        className="workbook-editor__resize workbook-editor__resize--bottom" {...windowSize.handles('bottom')}/>
      <button type="button" aria-label="Изменить ширину и высоту окна" title="Изменить размер · клавиши со стрелками"
        className="workbook-editor__resize workbook-editor__resize--corner" {...windowSize.handles('corner')}/>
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
