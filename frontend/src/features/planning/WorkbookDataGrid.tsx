import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { Link, useBeforeUnload, useBlocker, useLocation, useSearchParams } from 'react-router-dom';
import { DataGrid, Row as GridRow, renderTextEditor, type Column, type ColumnWidths, type DataGridHandle, type Renderers, type RowsChangeData } from 'react-data-grid';
import 'react-data-grid/lib/styles.css';
import { ApiError } from '@/shared/api/request';
import { workbooks, type SaveWorkbookCells, type ScheduleIssue, type ScheduleOptions, type WorkbookType, type WorkbookCellsSaved, type WorkbookSearchMatch, type WorkbookVersion } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { Modal } from '@/shared/ui/Modal';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import { cellAppearance, WorkbookControl, WorkbookIcon, type WorkbookView } from './WorkbookEditorControls';
import { WorkbookContextMenu, WorkbookShortcutsHelp } from './WorkbookEditorMenus';
import { RowFields, WorkbookSearchBar, rowTitle, type WorkbookGridRow as Row } from './WorkbookGridParts';
import { useWorkbookFullscreen } from './useWorkbookFullscreen';
import { useWorkbookWindow } from './useWorkbookWindow';
import { parseWorkbookClipboard, workingClipboardText, writeWorkbookClipboard } from './workbookClipboard';
import { WorkbookSessionDialog } from './WorkbookSessionDialog';
import { arrangeDraftRows, clearDraftCells, insertDraftRow, insertRowShortcut, splitDraftRows,
  updateAddedCell, updateExistingCell, type DraftAddedRow, type WorkbookEdits } from './workbookRows';
import { summarizeSchedule } from './workbookScheduleSummary';
import { DATA_COLUMN_START, clampGridPosition, gridNavigation, shortcutLetter } from './workbookHotkeys';
import './workbook-editor.css';

type Values = Record<string, string>;
type Draft = {edits:WorkbookEdits; removed:Record<number,string|null>; added:DraftAddedRow[]; reason:string};
type SaveAttempt = {command:SaveWorkbookCells; nextSheet:string};
type Position = {rowIdx:number; idx:number};
type Selection = {start:Position; end:Position};
type SheetPosition = {position:Position|null; range:Selection|null; extra:Selection[]; left:number; top:number};
type JumpSource = 'search'|'issue';
type WorkbookJump =
  | {target:WorkbookSearchMatch;source:'search'}
  | {target:WorkbookSearchMatch;source:'issue';issue:ScheduleIssue};
type JumpProblem = {source:JumpSource;reason:'dirty'|'paused'|'loading'|'missing'};
const rowKey = (row: Row) => row.key;
const clamp = (value:number,min:number,max:number) => Math.max(min,Math.min(max,value));
const columnNumber = (key:string) => [...key].reduce((value,char)=>value*26+char.charCodeAt(0)-64,0);
function bounds({start,end}:Selection) {
  return {
    top:Math.min(start.rowIdx,end.rowIdx), bottom:Math.max(start.rowIdx,end.rowIdx),
    left:Math.min(start.idx,end.idx), right:Math.max(start.idx,end.idx),
  };
}
type RangeBounds = ReturnType<typeof bounds>;
const covers=(range:RangeBounds,row:number,column:number)=>
  row>=range.top&&row<=range.bottom&&column>=range.left&&column<=range.right;
const workbookViewKey='fixrate.workbook-view';
function readWorkbookView():WorkbookView {
  try {
    const value=localStorage.getItem(workbookViewKey);
    if(value==='light'||value==='original')return value;
  } catch { /* Local display settings are optional. */ }
  return 'dark';
}
const keyDirections:Record<string,Position> = {
  ArrowUp:{rowIdx:-1,idx:0},ArrowDown:{rowIdx:1,idx:0},ArrowLeft:{rowIdx:0,idx:-1},ArrowRight:{rowIdx:0,idx:1},
};
const WorkbookPreparation=lazy(()=>import('./WorkbookPreparation').then(module=>({default:module.WorkbookPreparation})));

export function WorkbookDataGrid({book, initialSheet, mayEdit, kind, metadata, workspaceActions, scheduleIssues, issueCount=scheduleIssues.length, checkingSchedule,
  keepCalendarCurrent, scheduleUpdateFailed, scheduleOptions, reviewSettings, report, hasReport=false, finishReview, onDiscardSettings, onClose, onLatest, onSaved,
  canPrepare, preparationYear, onPreparationApplied, workspaceDialogs, replacementLocked, replacementOpen=false, includeAnalysis=false, focusCell=null}: {
  book: WorkbookVersion; initialSheet: string; mayEdit: boolean; onClose: () => void; onLatest: (version: number, sheet?: string) => void;
  onSaved: (result: WorkbookCellsSaved, sheet: string) => void; kind:WorkbookType;
  metadata:(busy:boolean)=>ReactNode;
  workspaceActions:(hasOrderChanges:boolean,prepare:(()=>void)|undefined,replaceAllowed:boolean)=>ReactNode;
  workspaceDialogs?:(surface:HTMLElement,sessionExpired:boolean,requestLogin:()=>void)=>ReactNode;
  replacementLocked?:{current:boolean};replacementOpen?:boolean;
  scheduleIssues:ScheduleIssue[]; issueCount?:number; checkingSchedule:boolean;
  keepCalendarCurrent:boolean; scheduleUpdateFailed:boolean; scheduleOptions?:ScheduleOptions; reviewSettings?:(disabled:boolean,open?:boolean)=>ReactNode;
  report:(open:(issue:ScheduleIssue)=>void,hasOrderChanges:boolean,pending:boolean,prepare?:()=>void)=>ReactNode; onDiscardSettings:()=>void;
  hasReport?:boolean;
  finishReview?:(sheet:string)=>void;
  canPrepare?:boolean; preparationYear?:number; onPreparationApplied?:()=>void;
  includeAnalysis?:boolean;
  focusCell?:{row:number;column?:string;sheet?:string;nonce?:string|number}|null;
}) {
  const {profile,registerSessionRecovery,recoverSession}=useSession();
  const location=useLocation();
  const [routeParams,setRouteParams]=useSearchParams();
  const lastRouteSheet=useRef(initialSheet);
  const [sheet,setSheet] = useState(initialSheet);
  const [edits,setEdits] = useState<WorkbookEdits>({});
  const [removed,setRemoved] = useState<Record<number,string|null>>({});
  const [reason,setReason] = useState('');
  const [added,setAdded] = useState<DraftAddedRow[]>([]);
  const [selected,setSelected] = useState<string | null>(null);
  const [error,setError] = useState('');
  const [newSheet,setNewSheet] = useState<string|null>(null);
  const [quickMarkMode,setQuickMarkMode] = useState(false);
  const [renameSheet,setRenameSheet] = useState(false);
  const [busy,setBusy] = useState(false);
  const [unconfirmedSave,setUnconfirmedSave] = useState<SaveAttempt|null>(null);
  const [online,setOnline] = useState(()=>navigator.onLine);
  const [sessionExpired,setSessionExpired] = useState(false);
  const [sessionDialog,setSessionDialog] = useState(false);
  const [confirmCalendar,setConfirmCalendar] = useState(false);
  const [retry,setRetry] = useState(0);
  const [zoom,setZoom] = useState(100);
  const [view,setView] = useState<WorkbookView>(readWorkbookView);
  const [compact,setCompact] = useState(false);
  const [panel,setPanel] = useState<'setup'|'review'|'value'|'help'|null>(null);
  const [preparation,setPreparation]=useState<'opened'|'closed'|null>(null);
  const [surfaceWidth,setSurfaceWidth] = useState(0);
  const narrow=surfaceWidth>0&&surfaceWidth<440;
  const [position,setPosition] = useState<Position|null>(null);
  const [range,setRange] = useState<Selection|null>(null);
  const [extraRanges,setExtraRanges] = useState<Selection[]>([]);
  const [extendOnTap,setExtendOnTap] = useState(false);
  const sheetPositions=useRef(new Map<string,SheetPosition>());
  const restoreSheet=useRef<string|null>(null);
  const dragSelection=useRef<Position|null>(null);
  const [widths,setWidths] = useState<ColumnWidths>(new Map());
  const [heights,setHeights] = useState<Record<string,number>>({});
  const rowDrag=useRef<{pointer:number;start:number;height:number;key:string}|null>(null);
  const rowGuide=useRef<HTMLDivElement>(null);
  const [pinned,setPinned] = useState(0);
  const [pinnedRows,setPinnedRows] = useState<Record<string,Row>>({});
  const [heightOpen,setHeightOpen] = useState(false);
  const searchInput=useRef<HTMLInputElement>(null);
  const searchButton=useRef<HTMLButtonElement>(null);
  const formulaBar=useRef<HTMLInputElement>(null);
  const [find,setFind] = useState('');
  const [matchIndex,setMatchIndex] = useState(-1);
  const [jumpProblem,setJumpProblem] = useState<JumpProblem|null>(null);
  const [openedIssue,setOpenedIssue] = useState<ScheduleIssue|null>(null);
  const [context,setContext] = useState<{x:number;y:number}|null>(null);
  const [past,setPast] = useState<Draft[]>([]);
  const [future,setFuture] = useState<Draft[]>([]);
  const [formulaInput,setFormulaInput] = useState<{cell:string;value:string}|null>(null);
  const cancelFormula=useRef(false);
  const [clipboardNotice,setClipboardNotice] = useState('');
  const pendingJump=useRef<WorkbookJump|null>(null);
  const appliedFocus=useRef('');
  const initialGridFocus=useRef(false);
  const grid=useRef<DataGridHandle>(null);
  const rowOpenedFromCell=useRef<Position|null>(null);
  const pendingInsertFocus=useRef<string|null>(null);
  const surface=useRef<HTMLElement>(null);
  const {expanded,toggle:toggleFullscreen,close:closeFullscreen}=useWorkbookFullscreen(surface);
  const windowSize=useWorkbookWindow(surface,expanded);
  const fullscreenButton=useRef<HTMLButtonElement>(null);
  const sheetsBar=useRef<HTMLDivElement>(null);
  const inFlight = useRef(false);
  const preparationWriteLocked=useRef(false);
  const saveSequence = useRef(0);
  const pageSequence = useRef(0);
  const sessionRevision = useRef(0);
  const leaving = useRef(false);
  const removalCount=Object.keys(removed).length;
  const dirty = Object.keys(edits).length > 0 || added.length > 0 || removalCount>0 || formulaInput!==null;
  const changed=dirty||kind!==book.document_type||scheduleOptions!==undefined;
  const hasUnsavedWork=changed||unconfirmedSave!==null;
  const editingPaused=busy||sessionExpired||unconfirmedSave!==null;
  const query = useApiQuery(() => workbooks.cells(book.book_id,book.version,sheet,0,'',includeAnalysis),
    [book.book_id,book.version,sheet,retry,includeAnalysis], undefined, `workbook-cells:${book.book_id}:${book.version}:${sheet}:${includeAnalysis}`,
    {retainOnUnavailable:true});
  const search=useApiQuery(()=>find?workbooks.search(book.book_id,book.version,find,includeAnalysis):Promise.resolve({matches:[],truncated:false}),
    [book.book_id,book.version,find,includeAnalysis],undefined,find?`workbook-search:${book.book_id}:${book.version}:${find}:${includeAnalysis}`:undefined);
  const data = query.data;
  const visibleSheet = data?.sheet;
  useEffect(()=>{
    try {localStorage.setItem(workbookViewKey,view);} catch { /* The current view still works. */ }
  },[view]);
  useEffect(()=>{
    const sync=()=>setOnline(navigator.onLine);
    window.addEventListener('online',sync);
    window.addEventListener('offline',sync);
    return ()=>{
      window.removeEventListener('online',sync);
      window.removeEventListener('offline',sync);
    };
  },[]);
  useLayoutEffect(() => {
    const tabs = sheetsBar.current;
    const active = tabs?.querySelector<HTMLButtonElement>('[aria-selected="true"]');
    if (!tabs || !active || tabs.scrollWidth <= tabs.clientWidth) return;
    const strip = tabs.getBoundingClientRect();
    const tab = active.getBoundingClientRect();
    if (tab.left < strip.left || tab.width > strip.width) tabs.scrollLeft += tab.left - strip.left;
    else if (tab.right > strip.right) tabs.scrollLeft += tab.right - strip.right;
  }, [visibleSheet]);
  const reviewReady=finishReview&&query.status==='success'&&!editingPaused&&!changed&&!keepCalendarCurrent&&!checkingSchedule;
  const editable = mayEdit && !editingPaused && data?.latest_version === book.version;
  const saveReady=editable&&(!finishReview||!checkingSchedule)&&(removalCount===0||!!reason.trim());
  const canSave=saveReady&&(changed||(keepCalendarCurrent&&(kind==='procurement_plan'||!!finishReview)));
  const canApplyCalendar=saveReady&&online&&!checkingSchedule&&!changed&&kind==='maintenance_schedule'&&keepCalendarCurrent;
  const wasCurrent=useRef(false);
  const [saveConflict,setSaveConflict]=useState(false);
  useEffect(()=>{
    if(data?.latest_version===book.version)wasCurrent.current=true;
  },[data?.latest_version,book.version]);
  const historical=data!=null&&data.latest_version!==book.version;
  const conflict=!unconfirmedSave&&historical&&(wasCurrent.current||saveConflict||hasUnsavedWork);
  const guard = useBlocker(({currentLocation,nextLocation,historyAction})=>{
    if(replacementLocked?.current||preparationWriteLocked.current)return true;
    if(leaving.current||(!hasUnsavedWork&&!inFlight.current))return false;
    if(currentLocation.pathname!==nextLocation.pathname||currentLocation.hash!==nextLocation.hash)return true;
    const before=new URLSearchParams(currentLocation.search),after=new URLSearchParams(nextLocation.search);
    if(before.get('book')!==book.book_id)return true;
    const key=before.get('compare')!==after.get('compare')?'compare':historyAction==='REPLACE'&&before.get('sheet')!==after.get('sheet')?'sheet':null;
    if(!key)return true;
    before.delete(key);
    after.delete(key);
    return before.toString()!==after.toString();
  });
  useEffect(()=>{
    if(guard.state==='blocked'&&(replacementLocked?.current||preparationWriteLocked.current))guard.reset();
  },[guard,replacementLocked]);
  useBeforeUnload(useCallback(event => {
    if (hasUnsavedWork || inFlight.current || replacementLocked?.current || preparationWriteLocked.current) {
      event.preventDefault();event.returnValue='';
    }
  },[hasUnsavedWork,replacementLocked]));

  useEffect(()=>registerSessionRecovery(()=>{
    const focused=document.activeElement;
    const workbookInput=focused instanceof HTMLInputElement&&surface.current?.contains(focused);
    const inlineEdit=workbookInput&&focused.closest('.workbook-editor__grid');
    if (!sessionExpired&&!hasUnsavedWork&&!inFlight.current&&!inlineEdit&&!replacementOpen&&!replacementLocked?.current
        &&preparation!=='opened'&&!preparationWriteLocked.current) return false;
    // Finish the active edit while the grid still accepts its change event.
    if (workbookInput) focused.blur();
    saveSequence.current+=1;
    setContext(null);
    setSessionExpired(true);
    setSessionDialog(true);
    return true;
  }),[registerSessionRecovery,sessionExpired,hasUnsavedWork,replacementOpen,replacementLocked,preparation]);

  useEffect(()=>{
    const element=surface.current;
    if (!element) return;
    const observer=new ResizeObserver(([entry])=>setSurfaceWidth(Math.floor(entry.contentRect.width)));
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
    const handleKey=(event:KeyboardEvent)=>{
      if(surface.current?.querySelector('[aria-modal="true"]')) return;
      if(event.key==='Escape' && !event.defaultPrevented) {
        event.preventDefault();
        closeFullscreen();
        fullscreenButton.current?.focus({preventScroll:true});
      }
      if(event.key==='Tab' && !event.defaultPrevented) {
        const controls=surface.current?.querySelectorAll<HTMLElement>(
          'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]',
        );
        if (!controls?.length) return;
        const visible=Array.from(controls).filter(control=>(control.tabIndex>=0||control.matches('summary'))&&control.getClientRects().length);
        const first=visible.at(0), last=visible.at(-1);
        if(!surface.current?.contains(document.activeElement) || document.activeElement===(event.shiftKey?first:last)) {
          event.preventDefault();
          (event.shiftKey?last:first)?.focus();
        }
      }
    };
    document.addEventListener('keydown',handleKey);
    return ()=>{
      document.removeEventListener('keydown',handleKey);
    };
  },[closeFullscreen,expanded]);

  useEffect(()=>{
    if(!expanded||!position)return;
    const viewport=window.visualViewport;
    let frame=0;
    const followFormula=()=>{
      if(document.activeElement!==formulaBar.current)return;
      cancelAnimationFrame(frame);
      frame=requestAnimationFrame(()=>grid.current?.scrollToCell(position));
    };
    viewport?.addEventListener('resize',followFormula);
    window.addEventListener('resize',followFormula);
    return ()=>{
      viewport?.removeEventListener('resize',followFormula);
      window.removeEventListener('resize',followFormula);
      cancelAnimationFrame(frame);
    };
  },[expanded,position]);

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
      setAdded(current=>updateAddedCell(current,row,column,value));
    } else {
      setEdits(current=>updateExistingCell(current,row,column,value));
    }
  }

  function discard() {
    pageSequence.current+=1;
    setEdits({});
    setAdded([]);
    setRemoved({});
    setReason('');
    setSelected(null);
    setFormulaInput(null);
    setPast([]);
    setFuture([]);
    setError('');
    setJumpProblem(null);
  }

  function persist(draft:Omit<SaveWorkbookCells,'request_id'>, nextSheet=draft.sheet) {
    if (!editable||inFlight.current) return;
    void sendSave({command:{...draft,request_id:crypto.randomUUID()},nextSheet});
  }

  async function sendSave(attempt:SaveAttempt) {
    if (!mayEdit||sessionExpired||inFlight.current) return;
    const sessionAtSave=sessionRevision.current;
    inFlight.current=true;
    saveSequence.current+=1;
    setBusy(true);
    setError('');
    let result:WorkbookCellsSaved;
    try {
      result=await workbooks.saveCells(book.book_id,book.version,attempt.command,includeAnalysis);
    } catch (reason) {
      if (!(reason instanceof ApiError)||reason.status===408||reason.status>=500) {
        setUnconfirmedSave(attempt);
      } else if (reason.status===401) {
        if (sessionAtSave===sessionRevision.current) {
          setContext(null);
          setSessionExpired(true);
          setSessionDialog(true);
        }
      } else if (unconfirmedSave&&reason.status===403) {
        setError(reason.message);
      } else {
        setUnconfirmedSave(null);
        setError(reason.message);
        if (reason.status===409) {setSaveConflict(true);setRetry(value=>value+1);}
      }
      return;
    } finally {
      inFlight.current=false;
      setBusy(false);
    }
    setUnconfirmedSave(null);
    leaving.current=true;
    discard();
    setNewSheet(null);
    setRenameSheet(false);
    onSaved(result,attempt.nextSheet);
    if (result.workbook.version===book.version) leaving.current=false;
  }

  function save(publish=false,cellEdit=pendingFormula) {
    if (!data||(publish?!canApplyCalendar:!canSave&&!(saveReady&&cellEdit))) return;
    let nextEdits=edits, nextAdded=added;
    if(cellEdit) {
      const {row,column,value}=cellEdit;
      if(row.number===null)nextAdded=updateAddedCell(added,row,column,value);
      else nextEdits=updateExistingCell(edits,row,column,value);
      remember();
      setAdded(nextAdded);
      setEdits(nextEdits);
      setFormulaInput(null);
    }
    const changingType=kind!==book.document_type;
    const type=changingType?{document_type:kind,expected_type:book.document_type}:{};
    const syncSchedule=changingType||kind==='maintenance_schedule'||kind==='procurement_plan'||scheduleOptions!==undefined;
    if(!syncSchedule&&!Object.keys(nextEdits).length&&!nextAdded.length&&!removalCount) {
      setFormulaInput(null);
      return;
    }
    const { inserts, appended } = splitDraftRows(nextAdded);
    void persist({sheet:data.sheet,edits:Object.values(nextEdits),removed,reason:reason.trim()||undefined,
      ...(inserts.length?{inserts}:{}),added:appended,
       sync_schedule:syncSchedule,schedule_options:scheduleOptions,...(syncSchedule&&{publish_schedule:publish}),...type});
  }

  function resetSheetView() {
    pageSequence.current+=1;
    pendingJump.current=null;
    restoreSheet.current=null;
    setJumpProblem(null);
    setSelected(null);
    setPosition(null);
    setRange(null);
    setExtraRanges([]);
    setExtendOnTap(false);
    setFormulaInput(null);
    setHeightOpen(false);
  }

  const rows=useMemo<Row[]>(()=>{
    const base=data?.rows.filter(row=>!Object.hasOwn(removed,row.number)).map(row=>({...row.values,...edits[row.number]?.values,key:String(row.number),
      number:row.number,locked:row.locked,revision:row.registry_revision,removable:row.removable,source:row}))??[];
    return arrangeDraftRows(base,added).map(placement=>placement.kind==='base'
      ?{...placement.row,displayNumber:placement.displayNumber}
      :{...placement.row.values,key:placement.row.key,number:null,displayNumber:placement.displayNumber,locked:[],revision:null,removable:true});
  },[data,edits,added,removed]);
  const active=rows.find(row=>row.key===selected);
  const cell=position&&rows[position.rowIdx];
  const activeColumn=position&&data?.columns[position.idx-1];
  const cellLabel=cell&&activeColumn?`${activeColumn.key}${cell.number===null?'+':cell.displayNumber??cell.number}`:'';
  const issueAtCell=openedIssue&&openedIssue.sheet===data?.sheet&&openedIssue.row===cell?.number&&
    (openedIssue.column??'A')===activeColumn?.key?scheduleIssues.find(issue=>
      issue.sheet===openedIssue.sheet&&issue.row===openedIssue.row&&issue.column===openedIssue.column&&
      issue.code===openedIssue.code&&issue.message===openedIssue.message&&issue.task_id===openedIssue.task_id):undefined;
  const activeFormula=cell&&activeColumn?cell.source?.formulas?.[activeColumn.key]:undefined;
  const cellValue=activeFormula??(cell&&activeColumn?String(cell[activeColumn.key]??''):'');
  const canChangeFormula=!!(editable&&activeColumn?.editable&&cell&&!cell.locked.includes(activeColumn.key));
  const pendingFormula=canChangeFormula&&cell&&activeColumn&&formulaInput?.cell===cellLabel&&formulaInput.value!==cellValue
    ?{row:cell,column:activeColumn.key,value:formulaInput.value}:null;
  const match=search.data?.matches[matchIndex];
  const marked=useMemo(()=>new Map(scheduleIssues.filter(issue=>issue.sheet===data?.sheet&&issue.row)
    .map(issue=>[`${issue.row}:${issue.column??'A'}`,issue.message])),[data?.sheet,scheduleIssues]);
  const density=zoom/100;
  const numberColumnWidth=Math.round(39*density);
  const sheetKey=data?.sheet??sheet;
  const selectedRange=useMemo(()=>range?bounds(range):null,[range]);
  const otherRanges=useMemo(()=>extraRanges.map(bounds),[extraRanges]);
  const indices=useMemo(()=>new Map(rows.map((row,index)=>[row.key,index])),[rows]);
  const sourceHeights=data?.appearance?.heights;
  const rowHeight=useCallback((row:Row)=>Math.round(clamp((heights[`${sheetKey}:${row.key}`]??
    (row.number&&sourceHeights?.[row.number]||(compact?24:narrow?37:30)))*density,20,250)),[compact,density,heights,narrow,sheetKey,sourceHeights]);
  const fontSize=Math.max(10,(narrow?13.5:14)*density);
  const gridRenderers=useMemo<Renderers<Row,Row>>(()=>({
    renderRow:(key,props)=><GridRow<Row,Row> key={key} {...props}
      style={{...props.style,'--sheet-cell-lines':Math.max(1,Math.floor((rowHeight(props.row)-3)/(fontSize*1.25)))} as CSSProperties}/>,
  }),[fontSize,rowHeight]);
  const headerHeight=Math.round(29*density);
  const originalColumns=data?.columns;
  const merges=data?.appearance?.merges;
  const styles=data?.appearance?.styles;
  const sourceWidths=data?.appearance?.widths;
  const excelWidths=useMemo(()=>new Map(originalColumns?.map(column=>{
    const number=columnNumber(column.key);
    return [column.key,sourceWidths?.find(([first,last])=>first<=number&&number<=last)?.[2]];
  })),[originalColumns,sourceWidths]);
  const renderedStyles=useMemo(()=>Object.fromEntries(Object.entries(styles??{})
    .map(([key,style])=>[key,cellAppearance(style,view)])),[styles,view]);
  const rowsByNumber=useMemo(()=>new Map(data?.rows.map(row=>[row.number,row])),[data?.rows]);
  const keysByNumber=useMemo(()=>new Map(originalColumns?.map(column=>[columnNumber(column.key),column.key])),[originalColumns]);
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
  const frozenWidth=narrow&&frozenEnd
    ?clamp(Math.floor((surfaceWidth-numberColumnWidth-98)/(frozenEnd*density)),46,128)
    :frozenEnd>2?132:225;
  const pinnedRow=pinnedRows[sheetKey];
  const pinnedPreview=useMemo(()=>pinnedRow&&!Object.hasOwn(removed,pinnedRow.number??0)
    ?[rows[indices.get(pinnedRow.key)??-1]??{...pinnedRow,...pinnedRow.source?.values,...edits[pinnedRow.number??0]?.values}]
    :[],[edits,indices,pinnedRow,removed,rows]);
  const selectedRowClass=useCallback((row:Row)=>row.key===pinnedRow?.key?'workbook-editor__pinned-source':undefined,[pinnedRow]);
  const gridStyle=useMemo(()=>({
    '--sheet-height':(rows.reduce((height,row)=>height+rowHeight(row),headerHeight)+14)+'px',
    fontSize,
  }) as CSSProperties,[fontSize,headerHeight,rowHeight,rows]);
  const gridWidths=useMemo<ColumnWidths>(()=>new Map([...widths].flatMap(([key,value])=>{
    const prefix=sheetKey+':';
    if(!key.startsWith(prefix)) return [];
    const column=key.slice(prefix.length);
    const frozen=originalColumns?.slice(0,frozenEnd).some(item=>item.key===column);
    const width=narrow&&frozen?Math.min(value.width,frozenWidth):value.width;
    return [[column,{...value,width:Math.round(width*density)}]];
  })),[density,frozenEnd,frozenWidth,narrow,originalColumns,sheetKey,widths]);
  const columns=useMemo<Column<Row,Row>[]>(()=>[
    {key:'number',name:'#',width:numberColumnWidth,minWidth:28,frozen:true,cellClass:'workbook-editor__number',
      summaryCellClass:'workbook-editor__pinned-row',renderSummaryCell:({row})=>
        <span title="Закреплённая строка">{row.number===null?row.displayNumber??'+':row.displayNumber??row.number}</span>,
      headerCellClass:'workbook-editor__number',renderCell:({row})=>{
        const shown=row.number===null?null:row.displayNumber??row.number;
        return <><button type="button" onClick={()=>{
          rowOpenedFromCell.current=null;
          setSelected(current=>current===row.key?null:row.key);
        }}
          aria-label={`Открыть строку ${shown??'новую'}`} title="Поля строки">{shown??'+'}</button>
        <span className="workbook-editor__row-resize" aria-hidden="true"
          onClick={event=>event.stopPropagation()} onMouseDown={event=>event.stopPropagation()}
          onPointerDown={event=>{
            if(event.button!==0)return;
            event.preventDefault();
            rowDrag.current={pointer:event.pointerId,start:event.clientY,height:rowHeight(row),key:`${sheetKey}:${row.key}`};
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={event=>{
            if(rowDrag.current?.pointer!==event.pointerId||!rowGuide.current)return;
            rowGuide.current.style.top=`${event.clientY}px`;
            rowGuide.current.hidden=false;
          }}
          onLostPointerCapture={()=>{rowDrag.current=null;if(rowGuide.current)rowGuide.current.hidden=true;}}
          onPointerUp={event=>{
            const drag=rowDrag.current;
            if(!drag||drag.pointer!==event.pointerId||Math.abs(event.clientY-drag.start)<2)return;
            const height=clamp(Math.round((drag.height+event.clientY-drag.start)/density),20,250);
            setHeights(current=>({...current,[drag.key]:height}));
          }}/></>;}},
    ...(originalColumns?.map((column,index):Column<Row,Row>=>{
      const number=columnNumber(column.key);
      const excelWidth=excelWidths.get(column.key);
      const identity=index===1||/название|наименование|работа|операция/i.test(column.title);
      const scheduleWidth=sheetKey==='График ППР'?[140,220,155,170,140,130,200][number-1]:undefined;
      const baseWidth=excelWidth??scheduleWidth??(index===0&&!data?.registry?65:identity?250:data?.registry?156:index<6?122:95);
      const firstWidth=excelWidths.get(originalColumns[0]?.key)??(data?.registry?156:65);
      const roomForSecond=(surfaceWidth-numberColumnWidth-10)/density-firstWidth;
      const narrowWidth=index===1&&roomForSecond>=145?Math.min(245,roomForSecond):245;
      return {
      key:column.key,name:column.title,width:Math.round(clamp(baseWidth,46,index<frozenEnd?frozenWidth:narrow?narrowWidth:520)*density),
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
        const inRange=(selectedRange&&covers(selectedRange,rowIndex,index+1))||
          otherRanges.some(range=>covers(range,rowIndex,index+1));
        const span=row.number===null?undefined:mergeRows.get(row.number)?.find(([left,,right])=>
          left<=number&&number<=right);
        const anchorKey=span&&keysByNumber.get(span[0]);
        const styleId=row.source?.styles?.[column.key]??
          (anchorKey&&span?rowsByNumber.get(span[1])?.styles?.[anchorKey]:undefined);
        const borders=styleId===undefined?undefined:styles?.[styleId]?.borders;
        return [
          inRange?'workbook-editor__range':match&&match.sheet===sheetKey&&match.number===row.number&&match.key===column.key?'workbook-editor__match':'',
          span&&row.number!<span[3]?'workbook-editor__merge-continues':'',
          marked.has(`${row.number}:${column.key}`)?'workbook-editor__invalid':'',
          borders?.right?'workbook-editor__cell-border-right':'',
          borders?.bottom?'workbook-editor__cell-border-bottom':'',
        ].filter(Boolean).join(' ');
      },
      renderCell:({row})=>{
        const span=row.number!==null?mergeRows.get(row.number)?.find(([left,,right])=>left<=number&&number<=right):undefined;
        const anchor=span&&rowsByNumber.get(span[1]);
        const anchorKey=span&&keysByNumber.get(span[0]);
        const styleId=row.source?.styles?.[column.key]??(anchorKey?anchor?.styles?.[anchorKey]:undefined);
        const style=styleId===undefined?undefined:styles?.[styleId];
        const value=String(row[column.key]??'');
        const formula=row.source?.formulas?.[column.key];
        const appearance=styleId===undefined?undefined:renderedStyles[styleId];
        const mergedValue=anchorKey?anchor?.values[anchorKey]:undefined;
        return <div className="workbook-editor__cell" data-align={style?.align} data-compact-frozen={narrow&&index<frozenEnd||undefined} style={appearance}
          title={marked.get(`${row.number}:${column.key}`)??formula??(value||mergedValue||undefined)}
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
  ],[data,density,editable,excelWidths,frozenEnd,frozenWidth,indices,keysByNumber,marked,match,mergeRows,narrow,numberColumnWidth,originalColumns,otherRanges,renderedStyles,rowHeight,rowsByNumber,selectedRange,sheetKey,styles,surfaceWidth]);

  useEffect(()=>{
    if(!data||query.status!=='success'||editingPaused||initialGridFocus.current||focusCell?.row)return;
    initialGridFocus.current=true;
    if(!rows.length||columns.length<=DATA_COLUMN_START)return;
    const first=clampGridPosition(0,DATA_COLUMN_START,rows.length,columns.length);
    setPosition(first);
    setSelected(null);
    setRange(null);
    setExtraRanges([]);
    requestAnimationFrame(()=>{
      const gridElement=grid.current?.element;
      if(!gridElement)return;
      grid.current?.setActivePosition(first,{shouldFocus:false});
      requestAnimationFrame(()=>grid.current?.element?.querySelector<HTMLElement>('[role="gridcell"][tabindex="0"]')?.focus({preventScroll:true}));
    });
  },[columns.length,data,editingPaused,focusCell?.row,query.status,rows.length]);

  useEffect(()=>{
    const key=pendingInsertFocus.current;
    if(!key||!data)return;
    const rowIdx=indices.get(key);
    if(rowIdx===undefined)return;
    pendingInsertFocus.current=null;
    const maxIdx=Math.max(1,columns.length-1);
    const idx=Math.max(1,Math.min(position?.idx??1,maxIdx));
    grid.current?.setActivePosition({rowIdx,idx},{shouldFocus:true});
    grid.current?.scrollToCell({rowIdx,idx});
    setPosition({rowIdx,idx});
    setRange(null);
    setExtraRanges([]);
  },[columns.length,data,indices,position?.idx]);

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
          (!target&&!data.can_add)) {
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
    if (target&&openLocation({target,source:'search'})) setMatchIndex(index);
  }

  function rememberSheet(name:string) {
    setSheet(name);
    if(routeParams.get('book')!==book.book_id||routeParams.get('sheet')===name)return;
    const next=new URLSearchParams(routeParams);
    next.set('sheet',name);
    setRouteParams(next,{replace:true,preventScrollReset:true,state:location.state});
  }

  function openLocation(jump:WorkbookJump) {
    const {target,source}=jump;
    if(editingPaused||!data) {
      setJumpProblem({source,reason:editingPaused?'paused':query.status==='loading'?'loading':'missing'});
      return false;
    }
    if (target.sheet!==data.sheet&&dirty) {
      setJumpProblem({source,reason:'dirty'});
      return false;
    }
    setJumpProblem(null);
    setClipboardNotice('');
    if(pendingFormula)commitFormula();
    if (target.sheet!==data.sheet) {
      resetSheetView();
      pendingJump.current=jump;
      rememberSheet(target.sheet);
    } else focusLocation(jump);
    return true;
  }

  const focusLocation=useCallback((jump:WorkbookJump)=>{
    const {target,source}=jump;
    if (!data||target.sheet!==data.sheet) return;
    const rowIdx=indices.get(String(target.number));
    const key=data.columns.some(column=>column.key===target.key)?target.key
      :data.columns.some(column=>column.key==='B')?'B':data.columns[0]?.key??'A';
    const idx=data.columns.findIndex(column=>column.key===key)+1;
    pendingJump.current=null;
    if (rowIdx===undefined||idx<1) {
      setJumpProblem({source,reason:'missing'});
      return;
    }
    grid.current?.setActivePosition({rowIdx,idx},{shouldFocus:true});
    setPosition({rowIdx,idx});
    setRange(null);
    setExtraRanges([]);
    setExtendOnTap(false);
    setOpenedIssue(jump.source==='issue'?jump.issue:null);
    if(source==='issue'&&narrow&&!expanded) requestAnimationFrame(()=>{
      const editor=surface.current;
      const active=document.activeElement;
      const formula=editor?.querySelector('.workbook-editor__formula');
      if(!formula||!active||!editor?.contains(active)||!active.matches('[role="gridcell"][aria-selected="true"]'))return;
      const padding=getComputedStyle(document.documentElement);
      const top=Number.parseFloat(padding.scrollPaddingTop)||0;
      const bottom=window.innerHeight-(Number.parseFloat(padding.scrollPaddingBottom)||0);
      const shift=top-formula.getBoundingClientRect().top;
      if(shift>0&&active.getBoundingClientRect().bottom+shift<=bottom) {
        formula.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
      }
    });
  },[data,indices,narrow,expanded]);

  useEffect(()=>{
    if(pendingJump.current)focusLocation(pendingJump.current);
  },[focusLocation,matchIndex]);

  useEffect(()=>{
    if(!focusCell?.row)return;
    const signature=`${focusCell.sheet??''}:${focusCell.row}:${focusCell.column??''}:${focusCell.nonce??''}`;
    if(appliedFocus.current===signature)return;
    if(!data||editingPaused)return;
    appliedFocus.current=signature;
    const targetSheet=focusCell.sheet||data.sheet;
    openLocation({target:{sheet:targetSheet,number:focusCell.row,key:focusCell.column??'',offset:0},source:'search'});
  },[focusCell,data,editingPaused,includeAnalysis,book.book_id,book.version]);

  function selectCell(next:Position,extend=false,add=false) {
    if(add&&position) {
      const previous=range??{start:position,end:position};
      setExtraRanges(current=>[...current.slice(-15),previous]);
    } else if(!extend) {
      setExtraRanges([]);
    }
    setPosition(next);
    setRange(extend?{start:range?.start??position??next,end:next}:null);
    setExtendOnTap(false);
    setClipboardNotice('');
    setFormulaInput(null);
  }

  function clearRangeSelection() {
    if(!range&&!extraRanges.length) return false;
    setRange(null);
    setExtraRanges([]);
    setExtendOnTap(false);
    return true;
  }

  function applyGridNavigation(target: Position, extend: boolean) {
    const next = mergedAnchor(target.rowIdx, target.idx);
    selectCell(next, extend);
    grid.current?.setActivePosition(next, { shouldFocus: true });
  }

  function selectAllCells() {
    if (!rows.length || columns.length <= DATA_COLUMN_START) return;
    const start = clampGridPosition(0, DATA_COLUMN_START, rows.length, columns.length);
    const end = clampGridPosition(rows.length - 1, columns.length - 1, rows.length, columns.length);
    setSelected(null);
    setPosition(start);
    setRange({ start, end });
    setExtraRanges([]);
    setExtendOnTap(false);
    setFormulaInput(null);
    setClipboardNotice('');
    grid.current?.setActivePosition(start, { shouldFocus: true });
  }

  function selectRowCells(rowIdx: number) {
    if (!rows[rowIdx] || columns.length <= DATA_COLUMN_START) return;
    const start = clampGridPosition(rowIdx, DATA_COLUMN_START, rows.length, columns.length);
    const end = clampGridPosition(rowIdx, columns.length - 1, rows.length, columns.length);
    setRange({ start, end });
    setExtraRanges([]);
    setExtendOnTap(false);
    setFormulaInput(null);
    setClipboardNotice('');
  }

  function selectColumnCells(idx: number) {
    if (!rows.length) return;
    const start = clampGridPosition(0, idx, rows.length, columns.length);
    const end = clampGridPosition(rows.length - 1, idx, rows.length, columns.length);
    setRange({ start, end });
    setExtraRanges([]);
    setExtendOnTap(false);
    setFormulaInput(null);
    setClipboardNotice('');
  }

  function openContextAt(element: Element | null | undefined) {
    const box = element?.getBoundingClientRect();
    setContext({
      x: Math.max(4, Math.min((box?.left ?? 8) + 24, innerWidth - 260)),
      y: Math.max(4, Math.min((box?.bottom ?? 80), innerHeight - 340)),
    });
  }

  function restorePosition(name:string) {
    const element=grid.current?.element;
    if(data&&element)sheetPositions.current.set(data.sheet,{position,range,extra:extraRanges,left:element.scrollLeft,top:element.scrollTop});
    resetSheetView();
    restoreSheet.current=name;
  }

  useLayoutEffect(()=>{
    if(!visibleSheet||restoreSheet.current!==visibleSheet||!grid.current?.element)return;
    restoreSheet.current=null;
    const saved=sheetPositions.current.get(visibleSheet);
    const element=grid.current.element;
    if(!saved) {
      element.scrollTo(0,0);
      return;
    }
    if(saved.position&&saved.position.rowIdx<rows.length&&saved.position.idx<columns.length) {
      grid.current.setActivePosition(saved.position,{shouldFocus:false});
      setPosition(saved.position);
      setRange(saved.range);
      setExtraRanges(saved.extra);
    }
    element.scrollTo(saved.left,saved.top);
  },[columns.length,rows.length,visibleSheet]);

  function changeSheet(name:string) {
    if (name===data?.sheet||dirty||editingPaused) return;
    restorePosition(name);
    rememberSheet(name);
    setMatchIndex(-1);
  }

  useLayoutEffect(()=>{
    if(lastRouteSheet.current===initialSheet)return;
    lastRouteSheet.current=initialSheet;
    if(sheet===initialSheet)return;
    restorePosition(initialSheet);
    setSheet(initialSheet);
    setMatchIndex(-1);
  },[initialSheet,sheet]);

  function addRow() {
    if (!editable||!data?.can_add||added.length>=100) return;
    remember();
    const key=crypto.randomUUID();
    setAdded(current=>[...current,{key,values:{}}]);
    setSelected(key);
  }

  const canInsertRow=(row:Row|null|undefined)=>!!(editable&&data?.can_add&&added.length<100&&row);

  function insertRowNear(row:Row|null|undefined,mode:'before'|'after') {
    if (!editable||!data||!row) return;
    const result=insertDraftRow(added,row,mode,!!data.can_add,merges);
    if ('error' in result) {setError(result.error);return;}
    remember();
    setAdded(result.added);
    pendingInsertFocus.current=result.key;
    setError('');
    setContext(null);
  }

  function removeRow(row:Row) {
    if (!editable||!row.removable) return;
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
    setExtraRanges([]);
    setContext(null);
  }

  function clipboardText(fallback:Position) {
    return workingClipboardText(rows,columns,fallback,selectedRange);
  }

  async function copy() {
    if (!position) return;
    if (extraRanges.length) {
      setClipboardNotice('Для копирования выберите одну ячейку или один непрерывный диапазон.');
      setContext(null);
      return;
    }
    try {await writeWorkbookClipboard(clipboardText(position));setClipboardNotice('Скопировано');}
    catch {setClipboardNotice('Браузер не разрешил доступ к буферу обмена.');}
    setContext(null);
  }

  async function pasteFromClipboard() {
    if (!cell||!activeColumn||!editable) {
      if (!editable) setClipboardNotice('Книга доступна только для просмотра.');
      return;
    }
    setContext(null);
    if(extraRanges.length) {
      setClipboardNotice('Для вставки выберите одну ячейку или один непрерывный диапазон.');
      return;
    }
    const beforeSave=saveSequence.current;
    const beforePage=pageSequence.current;
    try {
      const text=await navigator.clipboard.readText();
      if (beforeSave!==saveSequence.current) {
        setClipboardNotice('Вставка прервана. Повторите после сохранения.');
        return;
      }
      if (beforePage!==pageSequence.current) {
        setClipboardNotice('Рабочая область изменилась. Выберите ячейку и повторите вставку.');
        return;
      }
      paste(cell,activeColumn.key,text);
    }
    catch {setClipboardNotice('Браузер не разрешил чтение буфера. Нажмите Ctrl+V в таблице.');}
  }

  function clearSelection() {
    if (!editable||!data||!position) return;
    if (extraRanges.length) {
      setClipboardNotice('Для очистки выберите одну ячейку или один непрерывный диапазон.');
      return;
    }
    const box=selectedRange??{top:position.rowIdx,bottom:position.rowIdx,left:position.idx,right:position.idx};
    const result=clearDraftCells(rows,columns,box,edits,added);
    if (result.blocked) {
      setError('В выбранном диапазоне есть формула или защищённая ячейка.');
      return;
    }
    if (!result.changed) return;
    remember();
    setEdits(result.edits);
    setAdded(result.added);
    setFormulaInput(null);
    setError('');
    setContext(null);
  }

  async function cut() {
    if (!editable||!position) {
      if (!editable) setClipboardNotice('Книга доступна только для просмотра.');
      return;
    }
    if (extraRanges.length) {
      setClipboardNotice('Для вырезания выберите одну ячейку или один непрерывный диапазон.');
      setContext(null);
      return;
    }
    try {
      await writeWorkbookClipboard(clipboardText(position));
      clearSelection();
      setClipboardNotice('Вырезано');
    } catch {
      setClipboardNotice('Браузер не разрешил доступ к буферу обмена.');
    }
    setContext(null);
  }

  function commitFormula() {
    if (!cancelFormula.current&&pendingFormula) {
      remember();
      change(pendingFormula.row,pendingFormula.column,pendingFormula.value);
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

  function autofitRow() {
    if(!cell)return;
    const row=grid.current?.element?.querySelector('[role="gridcell"][tabindex="0"]')?.closest('[role="row"]');
    const content=Array.from(row?.querySelectorAll('.workbook-editor__cell > span')??[]);
    if(!content.length)return;
    const height=clamp(Math.ceil(Math.max(...content.map(item=>item.scrollHeight))/density)+12,27,160);
    setHeights(current=>({...current,[sheetKey+':'+cell.key]:height}));
  }

  const matches=search.data?.matches??[];
  const jumpNotice=jumpProblem?.reason==='dirty'?(dirty?'Сохраните или отмените правки, чтобы открыть другой лист.':''):
    jumpProblem?.reason==='paused'?'Завершите сохранение или повторный вход и снова откройте адрес.':
    jumpProblem?.reason==='loading'?'Дождитесь загрузки листа и снова откройте адрес.':
    jumpProblem?.reason==='missing'?'Ячейка недоступна в открытой версии или удалена из текущих правок.':'';
  const retryPublication=scheduleUpdateFailed&&!changed;
  const state=busy?'pending':sessionExpired||conflict||error||unconfirmedSave||retryPublication||!online?'error':changed||checkingSchedule?'pending':'saved';
  const status=busy?(retryPublication?'Обновляем расписание…':'Сохраняем файл…'):
    sessionExpired?'Сессия истекла':conflict?'Доступна более новая версия':unconfirmedSave?'Результат сохранения неизвестен':historical?`Архивная версия · актуальная v${data?.latest_version??'?'}`:
    error?'Требуется внимание':!online?'Нет соединения':changed?'Есть несохранённые изменения':
    retryPublication?'Расписание требует обновления':
    checkingSchedule?'Проверка данных…':query.status==='success'?'Файл сохранён':query.status==='error'?'Лист не загрузился':'Загружаем лист…';
  const applyCalendarLabel=busy&&!changed?'Обновляем расписание…':
    retryPublication?'Повторить обновление':'Применить к календарю ППР';
  const rowFields=active&&data?<RowFields key={active.key} row={active} data={data} canEdit={editable}
    compact={narrow} onChange={(row,key,value)=>{remember();change(row,key,value);}}
    onRemove={()=>removeRow(active)}/>:null;
  const closeRow=()=>{
    const previousCell=rowOpenedFromCell.current;
    rowOpenedFromCell.current=null;
    setSelected(null);
    if(previousCell)requestAnimationFrame(()=>grid.current?.setActivePosition(previousCell,{shouldFocus:true}));
  };
  const close=()=>{
    if (!hasUnsavedWork||window.confirm(unconfirmedSave?'Закрыть таблицу без проверки результата сохранения?':'Закрыть таблицу и отменить несохранённые правки?')) {
      leaving.current=true;
      onClose();
    }
  };
  const startSheet=()=>{
    const suggested={registry:'Оборудование',maintenance_schedule:'График ППР',parts:'Детали',other:'',procurement_plan:''}[kind];
    setRenameSheet(false);
    setNewSheet(data?.sheets.includes(suggested)?'':suggested);
  };

  function closeSearch() {
    setFind('');
    setMatchIndex(-1);
    pendingJump.current=null;
    if(jumpProblem?.source==='search')setJumpProblem(null);
  }

  function runSearch(value:string) {
    if(value===find) {
      if(matches.length)chooseMatch((matchIndex+1)%matches.length);
      return;
    }
    setFind(value);
    setMatchIndex(-1);
    pendingJump.current=null;
    setJumpProblem(null);
  }

  const orderChanges=data?.sheets.includes('Изменения нарядов')??false;
  const showReview=hasReport||orderChanges;
  const openPreparation=canPrepare&&editable&&!changed&&online ? ()=>{
    setPanel(null);
    setPreparation('opened');
  } : undefined;
  const reviewLabel=issueCount?`Замечания · ${issueCount}`:'Результат проверки';
  const reviewReport=()=>report(issue=>{
    if(issue.row===null)return;
    const jump:WorkbookJump={target:{sheet:issue.sheet,number:issue.row,key:issue.column??'A',offset:issue.offset},source:'issue',issue};
    if(panel==='review') {
      setPanel(null);
      requestAnimationFrame(()=>openLocation(jump));
    } else openLocation(jump);
  },orderChanges,hasUnsavedWork,openPreparation);
  const pinRow=<WorkbookControl label={pinnedRow?'Открепить строку':'Закрепить строку'} icon="sidebar" aria-pressed={!!pinnedRow}
      disabled={!pinnedRow&&!(cell?.number??rows[0]?.number)} onClick={()=>{
        const row=cell?.number?cell:rows[0];
        setPinnedRows(current=>{
          const next={...current};
          if(next[sheetKey]) delete next[sheetKey];
          else if(row) next[sheetKey]=row;
          return next;
        });
      }}/>;
  const scheduleSummary = useMemo(() => summarizeSchedule(rows), [rows]);

  const addRowReady=editable&&!!data?.can_add&&added.length<100;
  const quickAdd=narrow&&(!!data?.registry||sheetKey==='График ППР');
  const actionRow=cell??active??null;
  const addRowControl=mayEdit&&<WorkbookControl label="Добавить строку" icon="plus" disabled={!addRowReady}
    onClick={addRow}>{narrow&&'Добавить строку'}</WorkbookControl>;
  const insertAboveControl=mayEdit&&<WorkbookControl label="Вставить строку выше" icon="rowUp" shortcut="Ctrl+Shift++"
    disabled={!canInsertRow(actionRow)} onClick={()=>insertRowNear(actionRow,'before')}>{narrow&&'Вставить выше'}</WorkbookControl>;
  const insertBelowControl=mayEdit&&<WorkbookControl label="Вставить строку ниже" icon="rowDown" shortcut="Insert"
    disabled={!canInsertRow(actionRow)} onClick={()=>insertRowNear(actionRow,'after')}>{narrow&&'Вставить ниже'}</WorkbookControl>;
  const rowActions=<>
    <WorkbookControl label="Высота строки" icon="height" aria-expanded={heightOpen} disabled={!cell}
      onClick={event=>{setHeightOpen(current=>!current);const menu=event.currentTarget.closest('details');if(menu)menu.open=false;}}>
      {narrow&&'Высота строки'}
    </WorkbookControl>
    {insertAboveControl}
    {insertBelowControl}
    {!quickAdd&&addRowControl}
  </>;

  function mergedAnchor(rowIdx:number,idx:number):Position {
    const row=rows[rowIdx], column=columns[idx];
    if(row?.number==null||!column)return {rowIdx,idx};
    const number=columnNumber(column.key);
    const merged=mergeRows.get(row.number)?.find(([left,,right])=>left<=number&&number<=right);
    if(!merged||merged[0]===number&&merged[1]===row.number)return {rowIdx,idx};
    const anchorRow=indices.get(String(merged[1]));
    const anchorColumn=columns.findIndex(item=>item.key===keysByNumber.get(merged[0]));
    return anchorRow!==undefined&&anchorColumn>0?{rowIdx:anchorRow,idx:anchorColumn}:{rowIdx,idx};
  }

  function pageStepRows() {
    const height=rows[0]?rowHeight(rows[0]):30;
    return Math.max(1,Math.floor((grid.current?.element?.clientHeight??420)/Math.max(20,height))-1);
  }

  function cycleSheet(direction:number) {
    if(!data||data.sheets.length<2||dirty||editingPaused)return;
    const index=data.sheets.indexOf(data.sheet);
    const next=data.sheets[(index+direction+data.sheets.length)%data.sheets.length];
    if(next&&next!==data.sheet)changeSheet(next);
  }

  function cycleSearch(direction:number) {
    if(!matches.length)return;
    chooseMatch(matchIndex<0?(direction>0?0:matches.length-1):(matchIndex+direction+matches.length)%matches.length);
  }

  function handleSurfaceKeyDown(event:ReactKeyboardEvent<HTMLElement>) {
    if(event.defaultPrevented||surface.current?.querySelector('[aria-modal="true"]'))return;
    if(event.key==='Escape'&&context) {
      event.stopPropagation();
      setContext(null);
      grid.current?.element?.focus();
      return;
    }
    const modifier=event.ctrlKey||event.metaKey;
    const letter=shortcutLetter(event);
    if(modifier&&!event.altKey&&!event.shiftKey&&letter==='f'&&data) {
      event.preventDefault();
      if(searchInput.current)searchInput.current.focus({preventScroll:true});
      else searchButton.current?.click();
      return;
    }
    if(modifier&&!event.altKey&&letter==='s') {event.preventDefault();save();return;}
    const target=event.target;
    if(target instanceof HTMLElement&&(target.isContentEditable||['INPUT','TEXTAREA','SELECT'].includes(target.tagName)))return;
    if(modifier&&!event.altKey&&letter==='c') {event.preventDefault();void copy();return;}
    if(modifier&&!event.altKey&&letter==='x') {event.preventDefault();void cut();return;}
    const gridElement=grid.current?.element;
    if(!gridElement||!(target===gridElement||target instanceof Node&&gridElement.contains(target)))return;
    if(!modifier&&!event.altKey&&event.key==='?') {event.preventDefault();setPanel('help');return;}
    if(event.key==='F3'&&!event.altKey&&matches.length) {event.preventDefault();cycleSearch(event.shiftKey?-1:1);return;}
    if(modifier&&!event.altKey&&(event.key==='PageUp'||event.key==='PageDown')) {
      event.preventDefault();cycleSheet(event.key==='PageDown'?1:-1);return;
    }
    if(event.key==='Escape'&&clearRangeSelection()) {event.preventDefault();return;}
    if((event.key==='ContextMenu'||(event.shiftKey&&event.key==='F10'))&&!modifier&&!event.altKey) {
      event.preventDefault();openContextAt(gridElement.querySelector('[role="gridcell"][tabindex="0"]'));return;
    }
    const insert=insertRowShortcut(event);
    if(insert) {event.preventDefault();insertRowNear(actionRow,insert);return;}
    if(event.key==='Delete'||event.key==='Backspace') {event.preventDefault();clearSelection();return;}
    if(modifier&&!event.altKey&&['z','y'].includes(letter)) {
      event.preventDefault();
      history(letter==='y'||event.shiftKey?'redo':'undo');
    }
  }

  return <section ref={surface} aria-label="Редактор Excel" className="workbook-editor" data-expanded={expanded}
    data-control-portal={expanded?'':undefined}
    onCopy={event=>{
      if(event.defaultPrevented||editingPaused)return;
      const target=event.target;
      if(target instanceof HTMLElement&&(target.isContentEditable||target.matches('input,textarea')))return;
      if(!position||!activeColumn)return;
      event.preventDefault();
      if(extraRanges.length){setClipboardNotice('Для копирования выберите одну ячейку или один непрерывный диапазон.');return;}
      event.clipboardData.setData('text/plain',clipboardText(position));
    }}
    onCut={event=>{
      if(event.defaultPrevented||editingPaused)return;
      const target=event.target;
      if(target instanceof HTMLElement&&(target.isContentEditable||target.matches('input,textarea')))return;
      if(!position||!activeColumn)return;
      event.preventDefault();
      if(!editable){setClipboardNotice('Книга доступна только для просмотра.');return;}
      if(extraRanges.length){setClipboardNotice('Для вырезания выберите одну ячейку или один непрерывный диапазон.');return;}
      event.clipboardData.setData('text/plain',clipboardText(position));
      clearSelection();
    }}
    onPaste={event=>{
      if(event.defaultPrevented||editingPaused)return;
      const target=event.target;
      if(target instanceof HTMLElement&&(target.isContentEditable||target.matches('input,textarea')))return;
      if(!cell||!activeColumn)return;
      event.preventDefault();
      if(!editable){setClipboardNotice('Книга доступна только для просмотра.');return;}
      if(extraRanges.length){setClipboardNotice('Для вставки выберите одну ячейку или один непрерывный диапазон.');return;}
      paste(cell,activeColumn.key,event.clipboardData.getData('text/plain'));
    }}
    onDoubleClickCapture={event=>{
      if(!(event.target instanceof Element))return;
      const column=event.target.closest('[role="columnheader"]');
      if(!column||column.getBoundingClientRect().right-event.clientX>9)return;
      event.stopPropagation();
      autofit(Number(column.getAttribute('aria-colindex'))-1);
    }}
    onKeyDown={handleSurfaceKeyDown}>
    <header className="workbook-editor__header">
      <div className="workbook-editor__identity">
        <WorkbookIcon name="table"/>
        <div className="workbook-editor__title" onDoubleClick={toggleFullscreen}>
          <h3 title={book.filename}>{book.filename.replace(/\.xlsx$/i,'')}</h3>
        </div>
        <span className="workbook-editor__state" data-state={state} role="status">
          <WorkbookIcon name={state==='saved'?'check':state==='pending'?'clock':'alert'}/>{status}
        </span>
        <WorkbookControl ref={fullscreenButton} label={expanded?'Выйти из полноэкранного режима':'На весь экран'}
          icon={expanded?'collapse':'expand'} shortcut={expanded?'Esc':undefined} onClick={toggleFullscreen}/>
        <WorkbookControl label="Закрыть таблицу" icon="close" disabled={busy} onClick={close}/>
      </div>
      <div className="workbook-editor__commands">{!expanded&&metadata(editingPaused||historical)}
        <div className="workbook-editor__actions">
           {workspaceActions(orderChanges,openPreparation,editable&&!hasUnsavedWork&&online&&query.status==='success')}
          {canPrepare&&editable&&<WorkbookControl label="Подготовить ППР" className="workbook-editor__control--outline"
            disabled={changed||!online} aria-description={changed?'Сначала сохраните правки в книге.':undefined}
            onClick={openPreparation}>Подготовить ППР</WorkbookControl>}
          {expanded&&<WorkbookControl className="workbook-editor__control--outline" label="Настройки графика"
            icon="settings" onClick={()=>setPanel('setup')}>Настройки</WorkbookControl>}
          {expanded&&showReview&&<WorkbookControl className="workbook-editor__control--outline" label={reviewLabel}
            icon={issueCount?'alert':'check'} onClick={()=>setPanel('review')}>
            {reviewLabel}
          </WorkbookControl>}
          {historical&&!conflict&&<WorkbookControl label={`Открыть актуальную версию v${data.latest_version}`} disabled={editingPaused}
            onClick={()=>{leaving.current=true;onLatest(data.latest_version,data.sheet);}}>
            Актуальная версия v{data.latest_version}
          </WorkbookControl>}
          {quickAdd&&addRowControl}
          {reviewReady&&data&&<WorkbookControl className="workbook-editor__control--accent" label="Завершить проверку"
            onClick={()=>finishReview(data.sheet)}><span>Завершить<span className="workbook-editor__finish-suffix"> проверку</span></span></WorkbookControl>}
           {mayEdit&&(!historical||conflict)&&!reviewReady&&<WorkbookControl className="workbook-editor__control--accent" label="Сохранить график" shortcut="Ctrl+S"
             disabled={!canSave} aria-description={kind==='maintenance_schedule'?'Сохраняет версию Excel без изменения календаря ППР.':undefined}
             onClick={()=>save()}>Сохранить график</WorkbookControl>}
           {mayEdit&&!historical&&kind==='maintenance_schedule'&&keepCalendarCurrent&&<WorkbookControl
             className="workbook-editor__control--outline" label={applyCalendarLabel} disabled={!canApplyCalendar}
             aria-description={changed?'Сначала сохраните правки в книге.':undefined}
             onClick={()=>setConfirmCalendar(true)}>{applyCalendarLabel}</WorkbookControl>}
        </div>
      </div>
    </header>
     {surface.current&&workspaceDialogs?.(surface.current,sessionExpired,()=>{
       setSessionExpired(true);setSessionDialog(true);
     })}
     {guard.state==='blocked'&&!replacementLocked?.current&&!preparationWriteLocked.current&&<Callout tone="warning">
      <p>{unconfirmedSave?'Результат сохранения ещё не подтверждён.':'Правки ещё не сохранены.'}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button onClick={()=>guard.reset()}>Остаться в таблице</Button>
        <Button variant="secondary" disabled={busy} onClick={()=>{
          discard();setUnconfirmedSave(null);onDiscardSettings();guard.proceed();
        }}>Уйти без сохранения</Button>
      </div>
    </Callout>}
    {sessionExpired&&<div role="alert"><Callout tone="warning">
      <p>Войдите снова, чтобы продолжить работу с графиком.</p>
      <Button variant="secondary" onClick={()=>setSessionDialog(true)}>Войти снова</Button>
    </Callout></div>}
    {unconfirmedSave&&!sessionExpired&&<div role="alert"><Callout tone="warning">
      <p>Ответ о сохранении не получен. Повторите сохранение, чтобы узнать результат.</p>
      {error&&<p>{error}</p>}
      <Button variant="secondary" disabled={busy||!mayEdit} onClick={()=>void sendSave(unconfirmedSave)}>Повторить сохранение</Button>
    </Callout></div>}
    {!online&&!unconfirmedSave&&!sessionExpired&&<div role="alert"><Callout tone="warning">
      Подключитесь к сети, чтобы сохранить график. Введённые правки остаются в открытом редакторе.
    </Callout></div>}
    {error&&!conflict&&!unconfirmedSave&&!sessionExpired&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    {conflict&&!sessionExpired&&<div role="alert"><Callout tone="warning">
      <p>Книгу уже обновили. Откройте последнюю версию, чтобы продолжить редактирование.</p>
      <Button variant="secondary" disabled={editingPaused} onClick={()=>{if (!changed||window.confirm('Открыть последнюю версию и отменить правки?')) {
        leaving.current=true;onLatest(data.latest_version);
      }}}>Открыть последнюю версию</Button>
    </Callout></div>}
    {!expanded&&reviewSettings?.(!editable||checkingSchedule)}
    <div className="workbook-editor__frame" data-view={view} data-density={compact?'compact':undefined}>
      <div className="workbook-editor__tools" role="group" aria-label="Инструменты Excel">
        {mayEdit&&<div className="workbook-editor__group">
          <WorkbookControl label="Отменить действие" icon="undo" shortcut="Ctrl+Z" disabled={!editable||!past.length} onClick={()=>history('undo')}/>
          <WorkbookControl label="Повторить действие" icon="redo" shortcut="Ctrl+Y" disabled={!editable||!future.length} onClick={()=>history('redo')}/>
        </div>}
        <div className="workbook-editor__group">
          <WorkbookControl label="Копировать" icon="copy" shortcut="Ctrl+C" disabled={!cell} onClick={()=>void copy()}/>
          {mayEdit&&<WorkbookControl label="Вставить" icon="paste" shortcut="Ctrl+V" disabled={!canChangeFormula} onClick={()=>void pasteFromClipboard()}/>}
        </div>
        <div className="workbook-editor__group">
          <WorkbookControl label="Закрепить первые два столбца" icon="pin" aria-pressed={!!pinned} disabled={!data?.columns.length}
            onClick={()=>setPinned(current=>current?0:2)}/>
          {pinRow}
          {!narrow&&rowActions}
        </div>
        <div className="workbook-editor__group workbook-editor__search">
          <details className="workbook-editor__view" name="workbook-toolbar" onKeyDown={event=>{
            if(event.key==='Escape'&&event.currentTarget.open) {
              event.preventDefault();
              event.stopPropagation();
              event.currentTarget.open=false;
              event.currentTarget.querySelector('summary')?.focus();
            }
          }}>
            <summary className="workbook-editor__control" aria-label="Вид листа" title="Вид листа"><WorkbookIcon name="view"/></summary>
            <div className="workbook-editor__view-menu">
              <span>Вид листа</span>
              {([['dark','Тёмный'],['light','Светлый'],['original','Как в XLSX']] as const).map(([mode,label])=>
                <WorkbookControl key={mode} label={label} aria-pressed={view===mode} onClick={()=>setView(mode)}>{label}</WorkbookControl>)}
              <WorkbookControl label="Компактные строки" aria-pressed={compact} onClick={()=>setCompact(current=>!current)}>Компактные строки</WorkbookControl>
              {narrow&&<>
                <span>Действия со строками</span>
                <WorkbookControl label="Расширить выделение" aria-pressed={extendOnTap} disabled={!cell} onClick={event=>{
                  setExtendOnTap(current=>!current);
                  const options=event.currentTarget.closest('details');
                  if(options)options.open=false;
                }}>Расширить выделение</WorkbookControl>
                {rowActions}
              </>}
            </div>
          </details>
        </div>
        <WorkbookSearchBar trigger={searchButton} input={searchInput} enabled={!!data} onClose={closeSearch} onSearch={runSearch}>
          {find&&<><span role="status">{search.status==='loading'?'Ищем по сохранённым листам…':search.status==='error'?search.error:matches.length
            ? (matchIndex<0?'':(matchIndex+1)+' / ')+matches.length+(search.data?.truncated?'+':'')+(match?' · '+match.sheet+'!'+match.key+match.number:'')
            :'Совпадений нет'}</span>
            <WorkbookControl label="Предыдущее совпадение" icon="back" disabled={!matches.length}
              onClick={()=>chooseMatch((matchIndex<0?matches.length-1:(matchIndex+matches.length-1)%matches.length))}/>
            <WorkbookControl label="Следующее совпадение" icon="chevron" disabled={!matches.length}
              onClick={()=>chooseMatch((matchIndex+1)%matches.length)}/></>}
          {jumpProblem?.source==='search'&&jumpNotice&&<span role="status" className="text-warning">{jumpNotice}</span>}
        </WorkbookSearchBar>
        <WorkbookControl label="Горячие клавиши" icon="keyboard" shortcut="?" onClick={()=>setPanel('help')}/>
      </div>
      {heightOpen&&cell&&<div className="workbook-editor__find">
        <label>Высота строки <input type="range" min={20} max={250} step={1} value={heights[sheetKey+':'+cell.key]??clamp(Math.round(rowHeight(cell)/density),20,250)}
          onChange={event=>{const height=Number(event.target.value);setHeights(current=>({...current,[sheetKey+':'+cell.key]:height}));}}/></label>
        <output>{Math.round(rowHeight(cell)/density)} px</output>
        <WorkbookControl label="Подобрать высоту строки" onClick={autofitRow}>Автовысота</WorkbookControl>
        <WorkbookControl label="Закрыть настройки высоты" icon="close" onClick={()=>setHeightOpen(false)}/>
      </div>}
      <div className="workbook-editor__formula" data-issue={issueAtCell?true:undefined}>
        <output aria-label="Адрес ячейки">{cellLabel||'—'}</output><i aria-hidden="true">ƒx</i>
        <input ref={formulaBar} aria-label="Содержимое ячейки" disabled={!cellLabel} readOnly={!canChangeFormula}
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
        <WorkbookControl label="Раскрыть значение ячейки" icon="expand" disabled={!cellLabel} onClick={()=>setPanel('value')}/>
        {issueAtCell&&<p className="workbook-editor__cell-issue" role="status">{issueAtCell.message}</p>}
      </div>
      {scheduleSummary&&<div className="flex flex-wrap items-center gap-2 border-b border-line/70 bg-canvas-soft/60 px-3 py-2 text-xs">
        <span className="font-medium text-muted">Итоги по дням:</span>
        {editable&&<button
          type="button"
          onClick={()=>setQuickMarkMode(v=>!v)}
          title="При включённом режиме один клик по ячейке дня ставит или убирает отметку ТО"
          className={`rounded-md border px-2.5 py-1 text-[11px] font-medium transition ${
            quickMarkMode
              ? 'border-accent/50 bg-[#113834] text-[#9bf0e4]'
              : 'border-line bg-surface text-muted hover:text-ink'
          }`}
        >
          {quickMarkMode?'Быстрые отметки ТО: Вкл':'Быстрые отметки ТО: Выкл'}
        </button>}
        <div className="flex flex-1 items-center gap-1 overflow-x-auto py-0.5">
          {Object.keys(scheduleSummary.dayCols).map(Number).sort((a,b)=>a-b).map(d=>{
            const hrsVal=scheduleSummary.dayTotals[d]??0;
            const cnt=scheduleSummary.dayCounts[d]??0;
            const isOver=hrsVal>44;
            const isPeak=!isOver&&hrsVal>35;
            const colKey=scheduleSummary.dayCols[d];
            const colIdx=columns.findIndex(c=>c.key===colKey);
            return <button
              key={d}
              type="button"
              onClick={()=>{ if(colIdx>0) grid.current?.scrollToCell({idx:colIdx}); }}
              title={`День ${d}: ${hrsVal.toFixed(1)} ч (${cnt} работ)`}
              className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[11px] tabular-nums transition ${
                isOver
                  ? 'border border-rose-400/50 bg-rose-500/15 text-rose-200 font-semibold'
                  : isPeak
                    ? 'border border-amber-400/40 bg-amber-400/15 text-amber-200 font-medium'
                    : cnt>0
                      ? 'border border-line/70 bg-surface text-ink-soft hover:border-accent/40'
                      : 'border border-transparent text-muted/60 hover:text-muted'
              }`}
            >
              {String(d).padStart(2,'0')}:{hrsVal>0?`${Number(hrsVal.toFixed(1))}ч`:'—'}
            </button>;
          })}
        </div>
      </div>}
      {query.status==='loading'&&<LoadingState/>}
      {query.status==='error'&&<ErrorState description={query.error} action={<Button onClick={()=>setRetry(value=>value+1)}>Повторить</Button>}/>}
      {data&&<DataGrid<Row,Row> ref={grid} className="workbook-editor__grid" columns={columns} rows={rows} columnWidths={gridWidths} renderers={gridRenderers}
        topSummaryRows={pinnedPreview} summaryRowHeight={headerHeight} rowClass={selectedRowClass}
        onColumnWidthsChange={next=>setWidths(previous=>{
          const resized=new Map(previous);
          for(const [key,value] of next) {
            if(value.type==='resized') resized.set(sheetKey+':'+key,{...value,width:value.width/density});
          }
          return resized;
        })} headerRowHeight={headerHeight} rowHeight={rowHeight}
        getRowKey={rowKey} onRowsChange={changeGrid} aria-label="Строки Excel"
        style={gridStyle}
        onActivePositionChange={({rowIdx,column,row})=>{
          if (row&&column&&column.idx>0) setPosition({rowIdx,idx:column.idx});
        }}
        onCellMouseDown={({rowIdx,column,setActivePosition},event)=>{
          if (column.idx<1||event.button!==0) return;
          if (quickMarkMode&&editable&&scheduleSummary&&rowIdx>scheduleSummary.headerRowIdx&&scheduleSummary.colToDay[column.key]) {
            const targetRow=rows[rowIdx];
            if (targetRow) {
              const cur=String(targetRow[column.key]??'').trim();
              const rawKind=scheduleSummary.kindCol?String(targetRow[scheduleSummary.kindCol]??'').trim():'';
              const mark=rawKind||'ТО1';
              remember();
              change(targetRow,column.key,cur?'':mark);
              event.preventGridDefault();
              return;
            }
          }
          const extend=event.shiftKey||extendOnTap;
          const add=event.ctrlKey||event.metaKey;
          const next=mergedAnchor(rowIdx,column.idx);
          dragSelection.current=extend?null:next;
          selectCell(next,extend,add);
          if(next.rowIdx!==rowIdx||next.idx!==column.idx) {
            event.preventGridDefault();
            grid.current?.setActivePosition(next,{shouldFocus:true});
          } else if (extend) {event.preventGridDefault();setActivePosition({shouldFocus:true});}
        }}
        onCellKeyDown={(args,event)=>{
          const primary=event.ctrlKey||event.metaKey;
          const letter=shortcutLetter(event);
          const stop=()=>{event.preventDefault();event.preventGridDefault();event.stopPropagation();};
          if (args.mode==='EDIT') {
            if (primary&&!event.altKey&&letter==='s') {
              stop();
              const row=rows[args.rowIdx];
              const column=args.column.key;
              if(!saveReady||!row)return;
              const value=String(args.row[column]??'');
              const cellEdit=value===String(row[column]??'')?null:{row,column,value};
              if(cellEdit||canSave) {
                args.onClose();
                save(false,cellEdit);
              }
              return;
            }
            if(event.key==='Escape')event.stopPropagation();
            return;
          }
          if (args.mode!=='ACTIVE'||!args.column) return;
          if (primary&&!event.altKey&&letter==='s') {stop();save();return;}
          if (primary&&!event.altKey&&letter==='a') {stop();selectAllCells();return;}
          if (primary&&!event.altKey&&letter==='c') {stop();void copy();return;}
          if (primary&&!event.altKey&&letter==='x') {stop();void cut();return;}
          if (primary&&!event.altKey&&(event.key==='PageUp'||event.key==='PageDown')) {
            stop();cycleSheet(event.key==='PageDown'?1:-1);return;
          }
          if (args.column.idx<DATA_COLUMN_START) return;
          if (event.key==='F2'&&!primary&&!event.altKey) {
            stop();
            const canEditCell=typeof args.column.editable==='function'?args.column.editable(args.row):!!args.column.editable;
            if(canEditCell)args.setActivePosition({rowIdx:args.rowIdx,idx:args.column.idx},{enableEditor:true});
            return;
          }
          if (event.key==='F3'&&!event.altKey&&matches.length) {stop();cycleSearch(event.shiftKey?-1:1);return;}
          if (event.key==='?'&&!primary&&!event.altKey) {stop();setPanel('help');return;}
          if (primary&&!event.altKey&&event.key===' ') {stop();selectColumnCells(args.column.idx);return;}
          if (!primary&&event.shiftKey&&!event.altKey&&event.key===' ') {stop();selectRowCells(args.rowIdx);return;}
          if ((event.key==='ContextMenu'||(event.shiftKey&&event.key==='F10'))&&!primary&&!event.altKey) {
            stop();openContextAt(event.currentTarget);return;
          }
          if (event.key==='Escape'&&!context&&clearRangeSelection()) {stop();return;}
          const navigation=gridNavigation(event,{rowIdx:args.rowIdx,idx:args.column.idx},rows.length,columns.length,pageStepRows());
          if (navigation) {stop();applyGridNavigation(navigation.position,navigation.extend);return;}
          const insert=insertRowShortcut(event);
          if (insert) {stop();insertRowNear(rows[args.rowIdx],insert);return;}
          if (event.key==='Delete'||event.key==='Backspace') {stop();clearSelection();return;}
          if (primary&&!event.altKey&&['z','y'].includes(letter)) {
            stop();history(letter==='y'||event.shiftKey?'redo':'undo');return;
          }
          const step=keyDirections[event.key];
          if (step||event.key==='Tab'||event.key==='PageUp'||event.key==='PageDown') {
            setRange(null);setExtraRanges([]);
          }
        }}
        onCellContextMenu={({rowIdx,column,setActivePosition},event)=>{
          if (!column.idx) return;
          event.preventDefault();
          setActivePosition({shouldFocus:true});
          if(!selectedRange||!covers(selectedRange,rowIdx,column.idx))selectCell({rowIdx,idx:column.idx});
          setContext({x:Math.max(4,Math.min(event.clientX,innerWidth-260)),y:Math.max(4,Math.min(event.clientY,innerHeight-340))});
        }}
        onCellCopy={({row,column},event)=>{
          event.preventDefault();
          if(extraRanges.length) {
            setClipboardNotice('Для копирования выберите одну ячейку или один непрерывный диапазон.');
            return;
          }
          event.clipboardData.setData('text/plain',clipboardText({rowIdx:indices.get(row.key)??0,idx:column.idx}));
        }}
        onCellPaste={({row,column},event)=>{
          event.preventDefault();
          if(extraRanges.length)setClipboardNotice('Для вставки выберите одну ячейку или один непрерывный диапазон.');
          else if (editable) paste(row,column.key,event.clipboardData.getData('text/plain'));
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
            tabIndex={name===data.sheet?0:-1} className="workbook-editor__tab" disabled={(dirty||editingPaused)&&name!==data.sheet}
            onClick={()=>changeSheet(name)} onKeyDown={event=>{
              if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)||dirty||editingPaused) return;
              event.preventDefault();
              const last=data.sheets.length-1;
              const next=event.key==='Home'?0:event.key==='End'?last:clamp(index+(event.key==='ArrowLeft'?-1:1),0,last);
              changeSheet(data.sheets[next]);
              sheetsBar.current?.querySelectorAll('button')[next]?.focus();
            }} title={name}>{name}</button>)}
        </div>
        {mayEdit&&<WorkbookControl label="Добавить лист" icon="plus" disabled={!editable||dirty||!!scheduleOptions} onClick={startSheet}/>}
        {mayEdit&&data.appearance?.can_rename&&<WorkbookControl label="Переименовать лист" icon="edit" disabled={!editable||dirty||!!scheduleOptions}
          onClick={()=>{setRenameSheet(true);setNewSheet(data.sheet);}}/>}
        {mayEdit&&data.appearance?.can_delete&&<WorkbookControl label="Удалить лист" icon="trash" disabled={!editable||dirty||!!scheduleOptions}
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
        {selectedRange?' · '+(selectedRange.bottom-selectedRange.top+1)+' × '+(selectedRange.right-selectedRange.left+1):''}
        {extraRanges.length>0&&` · Областей ${extraRanges.length+1}`}</span>
      <div className="workbook-editor__zoom">
        {!expanded&&(windowSize.preferred.width||windowSize.preferred.height)&&<WorkbookControl label="Сбросить размеры окна" icon="redo" onClick={windowSize.reset}/>}
        <WorkbookControl label="Уменьшить масштаб" icon="minus" disabled={zoom<=75} onClick={()=>setZoom(clamp(zoom-10,75,150))}/>
        <input type="range" min={75} max={150} step={5} value={zoom} aria-label="Масштаб листа"
          onChange={event=>setZoom(Number(event.target.value))}/>
        <WorkbookControl label="Увеличить масштаб" icon="plus" disabled={zoom>=150} onClick={()=>setZoom(clamp(zoom+10,75,150))}/>
        <output>{zoom}%</output>
      </div>
    </div>
    {jumpProblem?.source==='issue'&&jumpNotice&&<div role="status"><Callout tone="warning">{jumpNotice}</Callout></div>}
    {!expanded&&reviewReport()}
    <span className="workbook-editor__interaction-status" role="status">
      {extendOnTap?'Коснитесь последней ячейки диапазона.':clipboardNotice}
    </span>
    <div ref={rowGuide} className="workbook-editor__row-guide" hidden/>
    {context&&<WorkbookContextMenu x={context.x} y={context.y} mayEdit={editable} canPaste={canChangeFormula}
      row={cell??null} canInsert={canInsertRow(cell)} canPin={!!position&&position.idx<=(narrow?2:4)}
      onClose={()=>setContext(null)} onCopy={()=>void copy()} onPaste={()=>void pasteFromClipboard()}
      onOpenRow={()=>{if(cell){rowOpenedFromCell.current=position;setSelected(cell.key);}}}
      onInsertBefore={()=>insertRowNear(cell,'before')} onInsertAfter={()=>insertRowNear(cell,'after')}
      onClear={clearSelection} onRemove={()=>{if(cell)removeRow(cell);}}
      onAutofitWidth={()=>{if(position)autofit(position.idx);}} onAutofitHeight={autofitRow}
      onPin={()=>{if(position)setPinned(position.idx);}}/>}
    {newSheet!==null&&<form className="flex flex-wrap items-end gap-2" onSubmit={event=>{
      event.preventDefault();
      const name=newSheet.trim();
      if (!name) return;
      if (renameSheet&&data) void persist({sheet:data.sheet,rename_sheet:name,edits:[],added:[]},name);
      else void persist({sheet:name,new_sheet:true,edits:[],added:[]});
    }}>
      <label className="grid gap-1 text-sm">{renameSheet?'Новое название листа':'Название нового листа'}
        <input autoFocus className="rounded border border-line bg-surface p-2" maxLength={31} value={newSheet}
          disabled={editingPaused} onChange={event=>setNewSheet(event.target.value)}/>
      </label>
      <Button type="submit" disabled={!newSheet.trim()||editingPaused}>{renameSheet?'Переименовать':'Создать лист'}</Button>
      <Button variant="ghost" disabled={editingPaused} onClick={()=>setNewSheet(null)}>Отмена</Button>
    </form>}
     {confirmCalendar&&<Modal open fitVisualViewport portalTarget={surface.current} title="Применить к календарю ППР"
       description={`Версия ${book.version}. Система проверит данные и применит допустимые изменения к календарю и нарядам. Версия Excel не изменится.`}
       onClose={()=>setConfirmCalendar(false)} footer={<>
         <Button variant="secondary" onClick={()=>setConfirmCalendar(false)}>Отмена</Button>
         <Button disabled={!canApplyCalendar} onClick={()=>{setConfirmCalendar(false);save(true);}}>Подтвердить применение</Button>
       </>}>{null}</Modal>}
     {rowFields&&active&&(narrow||expanded)?<Modal open fitVisualViewport portalTarget={surface.current} title={rowTitle(active)}
      onClose={closeRow} footer={<Button onClick={closeRow}>К таблице</Button>}>
      {rowFields}
    </Modal>:rowFields}
    {panel&&<Modal open instant fitVisualViewport portalTarget={surface.current}
      title={panel==='setup'?'Настройки графика':panel==='review'?'Результат проверки':panel==='help'?'Горячие клавиши':`Значение ${cellLabel}`}
      size={panel==='value'||panel==='help'?'default':'wide'} onClose={()=>setPanel(null)}>
      {panel==='setup'&&<div className="grid gap-3">
        {metadata(editingPaused||historical)}
        {reviewSettings?.(!editable||checkingSchedule,true)}
      </div>}
      {panel==='review'&&reviewReport()}
      {panel==='help'&&<WorkbookShortcutsHelp/>}
      {panel==='value'&&<textarea className="workbook-editor__full-value" aria-label="Полное значение ячейки" rows={8} readOnly value={cellValue}/>}
    </Modal>}
    {preparation!==null&&<Suspense fallback={<Modal open={preparation==='opened'} title="Подготовить ППР"
      onClose={()=>setPreparation('closed')} portalTarget={surface.current} fitVisualViewport><LoadingState/></Modal>}>
       <WorkbookPreparation id={book.book_id} version={book.version} sheet={data?.sheet??sheet} year={preparationYear}
         open={preparation==='opened'} portalTarget={surface.current} onClose={()=>setPreparation('closed')}
         onWriteLock={locked=>{preparationWriteLocked.current=locked;}} sessionExpired={sessionExpired}
         onSessionExpired={()=>{setSessionExpired(true);setSessionDialog(true);}}
        onApplied={()=>onPreparationApplied?.()} onIssue={issue=>{
          if(issue.row===null)return;
          const jump:WorkbookJump={target:{sheet:issue.sheet,number:issue.row,key:issue.column??'A',offset:issue.offset},source:'issue',issue};
          requestAnimationFrame(()=>openLocation(jump));
        }}/>
     </Suspense>}
     {sessionDialog&&<WorkbookSessionDialog email={profile?.email} portalTarget={surface.current} onClose={()=>setSessionDialog(false)} onRecover={async password=>{
       await recoverSession(password);
       sessionRevision.current+=1;
       setSessionDialog(false);
       setSessionExpired(false);
       setRetry(value=>value+1);
     }}/>}
    {removalCount>0&&<label className="grid max-w-xl gap-1 text-sm">
      Причина удаления ({removalCount})
      <textarea className="rounded border border-line bg-surface p-2" value={reason} maxLength={2000}
        disabled={editingPaused} onChange={event=>setReason(event.target.value)}/>
    </label>}
    {changed&&<div><Button variant="ghost" disabled={editingPaused} onClick={()=>{discard();onDiscardSettings();}}>Отменить правки</Button></div>}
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
