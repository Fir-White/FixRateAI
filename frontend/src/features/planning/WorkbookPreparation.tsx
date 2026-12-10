import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError } from '@/shared/api/request';
import {
  workbooks, type PreparationCandidateField, type PreparationChoice, type PreparationCommand, type PreparationPreview,
  type PreparationManualMapping, type PreparationMarkOverride, type PreparationQuantityRule, type PreparationSettings,
  type PreparationSheet, type PreparationSourceRow, type PreparationSourceContext,
} from '@/shared/api/workbooks';
import { formatDate, formatMonth, formatPersonHours } from '@/shared/lib/format';
import { hasPermission } from '@/shared/lib/roles';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import { Button, buttonClassName } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { FormField, Input, Select } from '@/shared/ui/Form';
import { Modal } from '@/shared/ui/Modal';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import { WorkbookPreparationEquipment } from './WorkbookPreparationEquipment';
import { WorkbookRowLinks } from './WorkbookRowLinks';
import { preparationFields, WorkbookPreparationMapping } from './WorkbookPreparationMapping';
import { PreparationNightAfterMidnight, PreparationQuantities, PreparationTimes } from './WorkbookPreparationRules';
import './workbook-preparation.css';

type Props = {
  id:string; version:number; sheet:string; year?:number; open:boolean; portalTarget:HTMLElement|null;
  onClose:()=>void; onApplied:()=>void; onIssue:(issue:PreparationPreview['issues'][number])=>void;
  onWriteLock?:(locked:boolean)=>void;sessionExpired?:boolean;onSessionExpired?:()=>void;
};
type Source = Awaited<ReturnType<typeof workbooks.preparation>>;
type Stage = 'settings'|'mapping'|'equipment'|'row-links'|'preview'|'confirm'|'applied';
type RowChoice = {included:boolean; asset:string; operation:string; hours:string; columns?:string[]; overrides?:Record<string,PreparationMarkOverride>};
type Starts = 'regularTimes'|'dayTimes'|'nightTimes'|'nightAfterMidnightTimes';
type Draft = {
  year:string; month:string; monthDay:string;
  regularTimes:string[]; dayTimes:string[]; nightTimes:string[]; nightAfterMidnightTimes:string[];
  combinedShift:''|'day'|'night'|'both'; confirmMarks:boolean; confirmDeadline:boolean; deadlineDays:string;
  manual?:PreparationManualMapping|null;
  bindings:Record<number,RowChoice>;
  quantityRules:Record<number,PreparationQuantityRule>;
};
type Preview = {result:PreparationPreview; settings:PreparationSettings};
type RowGroup = {key:string; name:string; rows:PreparationSourceRow[]};
const pageSize=10;
const emptyChoice:RowChoice={included:false,asset:'',operation:'',hours:''};
const months=['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];
const candidateLabels:Record<PreparationCandidateField,string>={
  ...preparationFields,operation:'Операция',group:'Группа',usage_unclassified:'Наработка или ресурс',
  plan_year:'Год графика',plan_month:'Месяц графика',period:'Период',
};
const errorText=(error:unknown)=>error instanceof Error?error.message:'Не удалось выполнить действие.';
const nonEmpty=(value:string)=>value||undefined;
const bySheet=<T,>(record:Record<string,T>,name:string)=>Object.hasOwn(record,name)?record[name]:undefined;
const equipmentContextKey=(context:PreparationSourceContext|undefined)=>context?
  JSON.stringify([context.sheet,context.header_row,context.row.row,context.row.candidates]):'manual';
const startTimes=(list?:string[],legacy?:string|null)=>list?.length?list:[legacy?.slice(0,5)??''];

function initialDraft(settings:PreparationSettings|null,year?:number):Draft {
  return {
    year:String(settings?.year??year??''),month:String(settings?.month??''),monthDay:String(settings?.month_day??''),
    regularTimes:startTimes(settings?.regular_times,settings?.default_start),
    dayTimes:startTimes(settings?.day_times,settings?.day_start),
    nightTimes:startTimes(settings?.night_times,settings?.night_start),combinedShift:settings?.combined_shift??'',
    nightAfterMidnightTimes:startTimes(settings?.night_after_midnight_times),
    confirmMarks:settings?.confirmed_marks??false,confirmDeadline:settings?.deadline_same_day??false,
    deadlineDays:String(settings?.deadline_days??''),manual:settings?.manual??undefined,
    bindings:Object.fromEntries((settings?.bindings??[]).map(item=>[item.row,{
      included:true,asset:item.asset_code,operation:item.operation_code,hours:item.planned_hours??'',columns:item.columns??undefined,
      overrides:item.mark_overrides,
    }])),
    quantityRules:Object.fromEntries((settings?.quantity_rules??[]).map(rule=>[rule.header_row,rule])),
  };
}

function settingsStamp(settings:Source['settings_by_sheet']) {
  return JSON.stringify(Object.fromEntries(Object.entries(settings).map(([sheet,settings])=>[sheet,initialDraft(settings)])),
    (_key,value:unknown)=>value&&typeof value==='object'&&!Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a],[b])=>a.localeCompare(b))) : value);
}

function sourceGroups(sheet:PreparationSheet|undefined):RowGroup[] {
  const groups=new Map<string,RowGroup>();
  for(const section of sheet?.sections??[]) {
    for(const row of section.rows) {
      const name=row.group||section.title||'Без группы';
      const key=section.header_row+':'+name;
      const group=groups.get(key)??{key,name,rows:[]};
      group.rows.push(row);
      groups.set(key,group);
    }
  }
  return [...groups.values()];
}

function validateDraft(draft:Draft,stage:'save'|'preview',annual:Set<number>):string {
  if((draft.year&&(Number(draft.year)<2000||Number(draft.year)>2099||!Number.isInteger(Number(draft.year))))||
    (stage==='preview'&&!draft.year))return 'Укажите год графика от 2000 до 2099.';
  if(draft.monthDay&&(Number(draft.monthDay)<1||Number(draft.monthDay)>31||!Number.isInteger(Number(draft.monthDay)))) {
    return 'Укажите число месяца от 1 до 31.';
  }
  if(draft.deadlineDays&&(Number(draft.deadlineDays)<1||Number(draft.deadlineDays)>31||!Number.isInteger(Number(draft.deadlineDays)))) {
    return 'Допустимый срок — от 1 до 31 календарного дня после начала.';
  }
  for(const times of [draft.regularTimes,draft.dayTimes,draft.nightTimes,draft.nightAfterMidnightTimes]) {
    if(times.length>1&&(times.some(time=>!time)||new Set(times).size!==times.length)) {
      return 'Заполните каждое добавленное время начала. Времена в одном списке должны различаться.';
    }
  }
  if(draft.combinedShift==='both'&&draft.dayTimes.some(time=>time&&draft.nightTimes.includes(time))) {
    return 'Времена для дневных и ночных выполнений должны различаться.';
  }
  for(const rule of Object.values(draft.quantityRules)) {
    if(rule.scope==='year'&&!/^[A-Z]{1,3}$/.test(rule.annual_column??'')) {
      return 'Укажите столбец годового количества для блока '+rule.header_row+'.';
    }
  }
  for(const [row,item] of Object.entries(draft.bindings)) {
    if(!item.included)continue;
    if(!item.asset||!item.operation)return `Выберите оборудование и операцию для строки ${row}.`;
    if(!annual.has(Number(row))&&item.columns?.length===0)return `Выберите отметку или снимите выбор строки ${row}.`;
    const hours=item.hours.trim().replace(',','.');
    if(hours&&(!/^\d+(?:\.\d{1,2})?$/.test(hours)||Number(hours)<=0||Number(hours)>9999)) {
      return `Введите для строки ${row} число человеко-часов больше нуля и до 9999 с точностью до сотых.`;
    }
  }
  return '';
}

function preparationSettings(sheet:string,draft:Draft,annual:Set<number>):PreparationSettings {
  return {
    sheet,year:draft.year?Number(draft.year):undefined,month:draft.month?Number(draft.month):undefined,
    month_day:draft.monthDay?Number(draft.monthDay):undefined,
    ...(draft.regularTimes.length>1?{regular_times:draft.regularTimes}:{default_start:nonEmpty(draft.regularTimes[0])}),
    ...(draft.dayTimes.length>1?{day_times:draft.dayTimes}:{day_start:nonEmpty(draft.dayTimes[0])}),
    ...(draft.nightTimes.length>1?{night_times:draft.nightTimes}:{night_start:nonEmpty(draft.nightTimes[0])}),
    night_after_midnight_times:draft.nightAfterMidnightTimes[0]?draft.nightAfterMidnightTimes:undefined,
    combined_shift:draft.combinedShift||undefined,confirmed_marks:draft.confirmMarks,deadline_same_day:draft.confirmDeadline,
    deadline_days:draft.deadlineDays?Number(draft.deadlineDays):undefined,manual:draft.manual,
    quantity_rules:Object.values(draft.quantityRules),
    bindings:Object.entries(draft.bindings).filter(([,item])=>item.included).map(([row,item])=>({
      row:Number(row),asset_code:item.asset,operation_code:item.operation,
      planned_hours:nonEmpty(item.hours.trim().replace(',','.')),
      ...(annual.has(Number(row))?{}:{columns:item.columns,mark_overrides:item.overrides}),
    })),
  };
}

export function WorkbookPreparation(props:Props) {
  const {id,version,open,onClose,portalTarget}=props;
  const [retry,setRetry]=useState(0);
  const [receiptPanel,setReceiptPanel]=useState('');
  const key=`${id}:${version}`;
  const previous=useRef<{key:string;source:Source}|null>(null);
  const query=useApiQuery(async()=>{
    try {return await workbooks.preparation(id,version);}
    catch(error) {
      if(error instanceof ApiError&&error.status===422)return {unavailable:error.message};
      throw error;
    }
  },[id,version,retry],undefined,
    `workbook-preparation:${id}:${version}`,{retainOnUnavailable:true});
  const source=query.status==='success'&&!('unavailable' in query.data)?query.data:null;
  const unavailable=query.status==='success'&&'unavailable' in query.data?query.data.unavailable:null;
  useLayoutEffect(()=>{if(source)previous.current={key,source};},[key,source]);
  // Keep the exact pending request and its receipt mounted even if this book is no longer a schedule.
  const retained=unavailable!==null&&receiptPanel===key&&previous.current?.key===key?previous.current.source:null;
  const formSource=source??retained;
  const onWriteLock=useRef(props.onWriteLock);
  onWriteLock.current=props.onWriteLock;
  useLayoutEffect(()=>{
    if(!formSource&&query.status==='error')onWriteLock.current?.(false);
  },[formSource,query.status]);
  const setLock=(value:boolean,normReview?:boolean)=>{if(value&&normReview)setReceiptPanel(key);onWriteLock.current?.(value);};
  const close=()=>{setReceiptPanel('');onClose();};
  if(formSource)return <PreparationForm {...props} key={key} source={formSource} onClose={close}
    onWriteLock={setLock} reviewUnavailable={!!retained} onReviewExit={()=>setReceiptPanel('')}/>;
  return <Modal open={open} title="Подготовить ППР" onClose={onClose} portalTarget={portalTarget} fitVisualViewport>
    {query.status==='loading'?<LoadingState label="Проверяем листы и привязки"/>
      :<ErrorState description={unavailable??query.error??'Подготовка ППР недоступна.'} action={<Button onClick={()=>setRetry(value=>value+1)}>Повторить</Button>}/>}
  </Modal>;
}

function PreparationForm({id,version,open,onClose,onApplied,onIssue,portalTarget,sheet,year,source,onWriteLock,
  sessionExpired,onSessionExpired,reviewUnavailable,onReviewExit}:Omit<Props,'onWriteLock'>&{
    source:Source;reviewUnavailable:boolean;onReviewExit:()=>void;onWriteLock:(value:boolean,normReview?:boolean)=>void;
  }) {
  const {profile}=useSession();
  const defaultSheet=source.settings?.sheet??(source.source_sheets.includes(sheet)?sheet:source.sheets[0]?.name??source.source_sheets[0]??'');
  const [updatedSource,setUpdatedSource]=useState<Source|null>(null);
  const data=updatedSource??source;
  const [sheetName,setSheetName]=useState(defaultSheet);
  const [drafts,setDrafts]=useState(()=>Object.fromEntries(Object.entries(source.settings_by_sheet).map(([name,settings])=>
    [name,initialDraft(settings,year)])));
  const [manualSheets,setManualSheets]=useState<Record<string,PreparationSheet>>({});
  const [additionalChoices,setAdditionalChoices]=useState<PreparationChoice[]>([]);
  const [revision,setRevision]=useState(source.revision);
  const serverSettings=useRef(source.settings_by_sheet);
  const [linksLocked,setLinksLocked]=useState(false);
  const [linksOpened,setLinksOpened]=useState(false);
  const [groupKey,setGroupKey]=useState('');
  const [assetFilter,setAssetFilter]=useState('');
  const [groupAsset,setGroupAsset]=useState('');
  const [groupOperation,setGroupOperation]=useState('');
  const [rowPage,setRowPage]=useState(0);
  const [resultPage,setResultPage]=useState(0);
  const [previewMonth,setPreviewMonth]=useState('');
  const [issuePage,setIssuePage]=useState(0);
  const [stage,setStage]=useState<Stage>('settings');
  const [equipmentOpened,setEquipmentOpened]=useState(false);
  const [equipmentSource,setEquipmentSource]=useState<PreparationSourceContext>();
  const [preview,setPreview]=useState<Preview|null>(null);
  const [busy,setBusy]=useState(false);
  const [uncertain,setUncertain]=useState<PreparationCommand|null>(null);
  const [stale,setStale]=useState(false);
  const [notice,setNotice]=useState('');
  const [error,setError]=useState('');
  const actionLock=useRef(false);
  const errorSummary=useRef<HTMLDivElement>(null);
  const stepHeading=useRef<HTMLHeadingElement>(null);
  const settingsForm=useRef<HTMLFormElement>(null);
  const previousStage=useRef<Stage>('settings');
  const formId=useId();
  const activeSheet=bySheet(manualSheets,sheetName)??data.sheets.find(item=>item.name===sheetName);
  const groups=useMemo(()=>sourceGroups(activeSheet),[activeSheet]);
  const allRows=useMemo(()=>groups.flatMap(group=>group.rows),[groups]);
  const visibleRows=groupKey?groups.find(group=>group.key===groupKey)?.rows??allRows:allRows;
  const emptyDraft=useMemo(()=>initialDraft(null,year),[year]);
  const draft=bySheet(drafts,sheetName)??emptyDraft;
  const {annual,monthly}=useMemo(()=>{
    const annual=new Set<number>();
    const monthly=new Set<number>();
    for(const section of activeSheet?.sections??[]) {
      const rule=draft.quantityRules[section.header_row];
      if(!rule)continue;
      const rows=rule.scope==='year'?annual:monthly;
      for(const row of section.rows)rows.add(row.row);
    }
    return {annual,monthly};
  },[activeSheet,draft.quantityRules]);
  const selectableRows=useMemo(()=>visibleRows.filter(row=>row.marks.length>0||annual.has(row.row)),[visibleRows,annual]);
  const selectedCount=Object.values(draft.bindings).filter(item=>item.included).length;
  const locked=busy||uncertain!==null;
  const hasMonths=activeSheet?.sections.some(section=>section.axis==='months'&&!draft.quantityRules[section.header_row]);
  const missingMonth=activeSheet?.sections.some(section=>section.axis==='days'&&section.month===null);
  const {hasCombined,markCount}=useMemo(()=>({
    hasCombined:allRows.some(row=>row.marks.some(mark=>mark.kind==='combined')),
    markCount:allRows.reduce((total,row)=>total+row.marks.length,0),
  }),[allRows]);
  const hasMultipleStarts=[draft.regularTimes,draft.dayTimes,draft.nightTimes].some(times=>times.length>1);
  const explicitRules=hasMultipleStarts||draft.combinedShift==='both'||draft.nightAfterMidnightTimes.some(Boolean)||
    Object.keys(draft.quantityRules).length>0;
  const operationCount=activeSheet?.sections.reduce((total,section)=>
    total+(section.subject==='equipment'||section.subject==='parts'?0:section.rows.length),0)??0;
  const suggested=bySheet(data.suggestions,sheetName);
  const choiceMaps=useMemo(()=>{
    const byAsset=new Map<string,PreparationChoice[]>();
    for(const choice of [...data.choices,...additionalChoices]) {
      const items=byAsset.get(choice.asset_code)??[];
      if(!items.some(item=>item.operation_code===choice.operation_code))items.push(choice);
      byAsset.set(choice.asset_code,items);
    }
    return byAsset;
  },[data.choices,additionalChoices]);
  const filter=assetFilter.trim().toLocaleLowerCase('ru');
  const assetOptions=useMemo(()=>[...choiceMaps.values()].map(items=>items[0]).filter(item=>
    `${item.asset_code} ${item.asset_name} ${item.system_name}`.toLocaleLowerCase('ru').includes(filter)).slice(0,40),[choiceMaps,filter]);
  const groupSelected=groupKey!==''&&selectableRows.length>0&&selectableRows.every(row=>draft.bindings[row.row]?.included);
  const response=preview?.result;
  const previewMonths=useMemo(()=>[...new Set(response?.rows.map(row=>row.start.slice(0,7)))].sort(),[response]);
  const previewRows=useMemo(()=>previewMonth?response?.rows.filter(row=>row.start.startsWith(previewMonth))??[]:
    response?.rows??[],[response,previewMonth]);

  useLayoutEffect(()=>{
    if(open&&stage!=='settings')stepHeading.current?.focus();
    if(open&&stage==='settings'&&previousStage.current!==stage)settingsForm.current?.querySelector('select')?.focus();
    previousStage.current=stage;
  },[open,stage]);

  useLayoutEffect(()=>{
    if(open&&error)errorSummary.current?.focus();
  },[open,error]);

  function invalidatePreview() {
    setPreview(null);
    setNotice('');
    setError('');
  }

  function openEquipment(row?:PreparationSourceRow) {
    const section=row?activeSheet?.sections.find(section=>section.rows.includes(row)):undefined;
    if(row&&section) {
      const next={book_id:id,version,source_sha256:data.source_sha256,sheet:sheetName,header_row:section.header_row,row};
      if(equipmentOpened&&equipmentContextKey(equipmentSource)!==equipmentContextKey(next)&&
        !window.confirm('Перейти к другой строке? Незавершённый ввод текущей формы будет сброшен. Уже сохранённое оборудование останется в реестре.'))return;
      setEquipmentSource(next);
    }
    setEquipmentOpened(true);setError('');setStage('equipment');
  }

  function changeDraft(update:(current:Draft)=>Draft) {
    setDrafts(current=>({...current,[sheetName]:update(bySheet(current,sheetName)??initialDraft(null,year))}));
    invalidatePreview();
  }

  function setField<K extends keyof Draft>(name:K,value:Draft[K]) {
    changeDraft(current=>({...current,[name]:value}));
  }

  function setStarts(name:Starts,times:string[]) {
    changeDraft(current=>({...current,[name]:times,
      confirmMarks:times.length===current[name].length&&
        (name!=='nightAfterMidnightTimes'||Boolean(times[0])===Boolean(current[name][0]))&&current.confirmMarks}));
  }

  function changeQuantityRule(headerRow:number,rule:PreparationQuantityRule|undefined) {
    changeDraft(current=>{
      const quantityRules={...current.quantityRules};
      if(rule)quantityRules[headerRow]=rule;
      else delete quantityRules[headerRow];
      let bindings=current.bindings;
      if(current.quantityRules[headerRow]?.scope==='year'&&rule?.scope!=='year') {
        bindings={...bindings};
        for(const row of activeSheet?.sections.find(section=>section.header_row===headerRow)?.rows??[]) {
          if(!row.marks.length&&bindings[row.row]?.included)bindings[row.row]={...bindings[row.row],included:false};
        }
      }
      return {...current,bindings,quantityRules,confirmMarks:false};
    });
  }

  function changeRow(row:number,next:Partial<RowChoice>) {
    changeDraft(current=>({...current,bindings:{...current.bindings,[row]:{...emptyChoice,...current.bindings[row],...next}}}));
  }

  function findOperation(asset:string,current:RowChoice,sourceCode:string) {
    const choices=choiceMaps.get(asset)??[];
    if(choices.some(choice=>choice.operation_code===current.operation))return current.operation;
    return choices.length===1?choices[0].operation_code:choices.find(choice=>choice.operation_code===sourceCode)?.operation_code??'';
  }

  function toggleGroup() {
    changeDraft(current=>{
      const bindings={...current.bindings};
      for(const row of selectableRows)bindings[row.row]={...emptyChoice,...bindings[row.row],included:!groupSelected};
      return {...current,bindings};
    });
  }

  function assignGroupAsset() {
    changeDraft(current=>{
      const bindings={...current.bindings};
      for(const row of visibleRows) {
        const binding=bindings[row.row];
        if(binding?.included)bindings[row.row]={...binding,asset:groupAsset,
          operation:groupOperation||findOperation(groupAsset,binding,row.code)};
      }
      return {...current,bindings};
    });
  }

  function resetRowView(name:string) {
    setSheetName(name);
    setGroupKey('');
    setGroupAsset('');
    setGroupOperation('');
    setRowPage(0);
  }

  async function selectSheet(name:string) {
    const manual=bySheet(drafts,name)?.manual;
    resetRowView(name);
    invalidatePreview();
    if(!manual||bySheet(manualSheets,name)||data.sheets.some(item=>item.name===name&&item.sections.some(section=>section.manual)))return;
    setBusy(true);
    try {
      const result=await workbooks.preparationSource(id,version,name,manual);
      const mapped=result.sheets.find(item=>item.name===name);
      if(mapped)setManualSheets(current=>({...current,[name]:mapped}));
    } catch(reason) {setError(errorText(reason));}
    finally {setBusy(false);}
  }

  async function findAssets(phrase:string) {
    if(!phrase.trim()||actionLock.current)return;
    setBusy(true);
    actionLock.current=true;
    try {
      const found=await workbooks.preparation(id,version,phrase.trim());
      setAdditionalChoices(items=>[...found.choices,...items.filter(item=>
        !found.choices.some(choice=>choice.asset_code===item.asset_code&&choice.operation_code===item.operation_code))]);
      setNotice(found.choices.length?'Список привязок обновлён.':'Действующие привязки по этому запросу пока не найдены.');
    } catch(reason) {setError(errorText(reason));}
    finally {setBusy(false);actionLock.current=false;}
  }

  function applySuggestion() {
    if(!suggested)return;
    changeDraft(current=>({...initialDraft(suggested,year),year:current.year,bindings:current.bindings,manual:current.manual,
      quantityRules:current.quantityRules,confirmMarks:false,confirmDeadline:false}));
    setNotice('Часы и параметры перенесены в черновик. Проверьте отметки и крайний срок.');
  }

  function getSettings(action:'save'|'preview') {
    const message=validateDraft(draft,action,annual);
    setError(message);
    return message?null:preparationSettings(sheetName,draft,annual);
  }

  async function inspect() {
    if(actionLock.current||locked||stale)return;
    const settings=getSettings('preview');
    if(!settings)return;
    setNotice('');
    actionLock.current=true;
    setBusy(true);
    try {
      const result=await workbooks.preparationPreview(id,version,settings);
      setPreview({result,settings});
      setResultPage(0);
      setPreviewMonth('');
      setIssuePage(0);
      setStage('preview');
    } catch(reason) {
      setError(errorText(reason));
      if(reason instanceof ApiError&&reason.status===409)setStale(true);
    } finally {
      actionLock.current=false;
      setBusy(false);
    }
  }

  async function commit(command:PreparationCommand) {
    if(actionLock.current)return;
    actionLock.current=true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result=await workbooks.preparationCommit(id,version,command);
      serverSettings.current={...serverSettings.current,[command.settings.sheet]:result.settings??command.settings};
      setRevision(result.revision);
      setUncertain(null);
      if(result.applied) {
        setPreview({settings:command.settings,result:result.preview});
        setStage('applied');
        onApplied();
      } else {
        setPreview(null);
        setStage('settings');
        setNotice('Настройки сохранены.');
      }
    } catch(reason) {
      const unknown=!(reason instanceof ApiError)||reason.status===408||reason.status>=500;
      setUncertain(unknown?command:null);
      setError(unknown?'Ответ не получен. Повторите тот же запрос, чтобы узнать результат.':errorText(reason));
      if(reason instanceof ApiError&&reason.status===409) {
        setStale(true);
        setStage('settings');
        setPreview(null);
      }
    } finally {
      setBusy(false);
      actionLock.current=false;
    }
  }

  function saveSettings() {
    if(locked||stale)return;
    const settings=getSettings('save');
    if(settings)void commit({settings,expected_revision:revision,request_id:crypto.randomUUID()});
  }

  function publish() {
    if(!preview?.result.confirmation_token||locked||stale)return;
    void commit({settings:preview.settings,expected_revision:revision,request_id:crypto.randomUUID(),
      confirmation_token:preview.result.confirmation_token});
  }

  async function reloadSettings() {
    if(actionLock.current)return;
    actionLock.current=true;
    setBusy(true);
    try {
      const latest=await workbooks.preparation(id,version);
      if(latest.revision!==revision) {
        const changed=settingsStamp(latest.settings_by_sheet)!==settingsStamp(serverSettings.current);
        if(changed) {
          if(!window.confirm('Настройки ППР изменились. Заменить введённый черновик сохранёнными настройками?')) {
            setNotice('Ваш черновик оставлен. Настройки на сервере не изменены.');
            return;
          }
          const next=latest.settings?.sheet??defaultSheet;
          setDrafts(Object.fromEntries(Object.entries(latest.settings_by_sheet).map(([name,settings])=>[name,initialDraft(settings,year)])));
          setManualSheets({});
          resetRowView(next);
        }
        setRevision(latest.revision);
      }
      serverSettings.current=latest.settings_by_sheet;
      setUpdatedSource(latest);
      setStale(false);
      invalidatePreview();
      setNotice('Настройки сверены. Выполните новый предпросмотр.');
    } catch(reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
      actionLock.current=false;
    }
  }

  const selectedOptions=(selected:string)=>{
    const current=choiceMaps.get(selected)?.[0];
    const items=current&&!assetOptions.some(item=>item.asset_code===selected)?[current,...assetOptions]:assetOptions;
    return <>
      {selected&&!current&&<option value={selected}>{selected} · сохранённая привязка</option>}
      {items.map(item=><option key={item.asset_code} value={item.asset_code}>{item.asset_code} · {item.asset_name}</option>)}
    </>;
  };
  function openCalendar() {
    const day=response?.rows.find(row=>row.status==='create'||row.status==='update')?.start.slice(0,10);
    return day?'/calendar?'+new URLSearchParams({date:day}):'/calendar';
  }
  const close=()=>{if(!busy&&!linksLocked)onClose();};
  const footer=uncertain?<Button disabled={busy} onClick={()=>void commit(uncertain)}>Повторить запрос</Button>:
     stage==='mapping'||stage==='equipment'||stage==='row-links'?undefined:
    stage==='applied'?<><Button variant="secondary" onClick={close}>К таблице</Button>
      <Link to={openCalendar()} className={buttonClassName()}>Открыть календарь ППР</Link></>:
    stage==='confirm'?<><Button variant="secondary" disabled={busy} onClick={()=>setStage('preview')}>К предпросмотру</Button>
      <Button disabled={busy} onClick={publish}>{busy?'Обновляем ППР…':'Подтвердить публикацию'}</Button></>:
    stage==='preview'?<><Button variant="secondary" onClick={()=>setStage('settings')}>К настройкам</Button>
      <Button disabled={!response?.confirmation_token} onClick={()=>setStage('confirm')}>Применить к ППР</Button></>:
    activeSheet?<><Button variant="secondary" disabled={busy||stale} onClick={saveSettings}>Сохранить настройки</Button>
      <Button type="submit" form={formId} disabled={busy||stale||!selectedCount}>{busy?'Проверяем…':'Предпросмотр'}</Button></>:
    <Button variant="secondary" onClick={close}>К таблице</Button>;

  return <Modal open={open} title="Подготовить ППР" onClose={close} portalTarget={portalTarget}
    fitVisualViewport keepMounted={equipmentOpened} size="wide" className="workbook-preparation" footer={footer}>
    <div className="workbook-preparation__body" aria-busy={busy}>
      {error&&<div role="alert" ref={errorSummary} tabIndex={-1}><Callout tone="warning">{error}</Callout></div>}
      {notice&&<p role="status" className="text-sm text-ink-soft">{notice}</p>}
      {stale&&stage!=='row-links'&&<div className="grid gap-2">
        <p className="text-sm">Для нового предпросмотра сверьте настройки. Если их уже сохранили в другом окне, откроется сохранённый вариант.</p>
        <Button variant="secondary" disabled={busy} onClick={()=>void reloadSettings()}>Сверить настройки</Button>
      </div>}
      {stage==='settings'&&<div className="workbook-preparation__group-actions">
        {activeSheet&&<Button variant="secondary" size="sm" disabled={locked||stale}
          onClick={()=>{setError('');setNotice('');setLinksOpened(true);setStage('row-links');}}>Связи строк</Button>}
        <Button variant="secondary" size="sm" disabled={locked||stale||!data.source_sheets.length}
          onClick={()=>{setError('');setStage('mapping');}}>Сопоставить столбцы вручную</Button>
        {hasPermission(profile,'edit_equipment')&&<Button variant="secondary" size="sm" disabled={locked||stale}
          onClick={()=>openEquipment()}>{equipmentOpened?'Продолжить подготовку оборудования':'Добавить оборудование'}</Button>}
      </div>}
      {linksOpened&&activeSheet&&<div hidden={stage!=='row-links'}><WorkbookRowLinks key={activeSheet.name}
        id={id} version={version} sourceSha={data.source_sha256} visible={open&&stage==='row-links'}
        sheet={activeSheet} manual={draft.manual} revision={revision}
        onRevisionSeen={value=>{if(value!==revision){setStale(true);setPreview(null);}}}
        onSaved={(value,previous)=>{if(previous===revision)setRevision(value);else setStale(true);setPreview(null);}}
         onLocked={(value,normReview)=>{setLinksLocked(value);onWriteLock(value,normReview);}} onBack={()=>setStage('settings')}
         reviewUnavailable={reviewUnavailable} onReviewExit={onReviewExit}
        sessionExpired={sessionExpired} onSessionExpired={onSessionExpired}/></div>}
      {stage==='mapping'&&<>
        <h3 ref={stepHeading} tabIndex={-1}>Сопоставление исходного листа</h3>
        <WorkbookPreparationMapping id={id} version={version} sheet={sheetName} knownSheets={data.source_sheets}
          initial={draft.manual} onCancel={()=>setStage('settings')} onBusy={setBusy} onReady={(mapped,manual)=>{
            setManualSheets(current=>({...current,[mapped.name]:mapped}));
            setDrafts(current=>{
              const previous=bySheet(current,mapped.name)??initialDraft(null,year);
              if(JSON.stringify(previous.manual)===JSON.stringify(manual))return current;
              const bindings=Object.fromEntries(Object.entries(previous.bindings).map(([row,binding])=>
                [row,{...binding,included:false,columns:undefined,overrides:undefined}]));
              return {...current,[mapped.name]:{...previous,manual,bindings,quantityRules:{},confirmMarks:false}};
            });
            resetRowView(mapped.name);
            invalidatePreview();
            setNotice('Сопоставление проверено. Выберите строки и подтвердите смысл календарных отметок.');
            setStage('settings');
          }}/>
      </>}
      {equipmentOpened&&<div hidden={stage!=='equipment'} inert={stage!=='equipment'}>
        <h3 ref={stage==='equipment'?stepHeading:undefined} tabIndex={-1}>Оборудование для графика</h3>
        <WorkbookPreparationEquipment key={equipmentContextKey(equipmentSource)}
          sourceContext={equipmentSource} onCancel={()=>setStage('settings')} onBusy={setBusy} onSaved={asset=>{
          setStage('settings');
          setAssetFilter(asset);
          void findAssets(asset);
        }}/>
      </div>}
      {!activeSheet&&stage==='settings'&&<>
        <FormField label="Лист"><Select value={sheetName} onChange={event=>void selectSheet(event.target.value)}>
          {data.source_sheets.map(name=><option key={name} value={name}>{name}</option>)}
        </Select></FormField>
        <Callout>На листе нет распознанных календарных отметок. Укажите столбцы и диапазон строк в ручном сопоставлении.</Callout>
      </>}
      {activeSheet&&stage==='settings'&&<form ref={settingsForm} id={formId} className="workbook-preparation__body" noValidate
        onSubmit={event=>{event.preventDefault();void inspect();}}>
        <dl className="workbook-preparation__summary">
          <div><dt>Распознано операций</dt><dd>{operationCount}</dd></div>
          <div><dt>Групп в источнике</dt><dd>{groups.length}</dd></div>
          <div><dt>Календарных отметок</dt><dd>{markCount}</dd></div>
        </dl>
        <p className="text-sm text-muted">Сначала сопоставьте исходные строки. Здесь переносится расписание из Excel в календарь ППР, а не рассчитывается новый месячный черновик.</p>
        <fieldset disabled={locked||stale} className="workbook-preparation__block">
          <legend>Работы и привязки</legend>
          {!choiceMaps.size&&<Callout tone="warning">Для сопоставления нужны реальные единицы оборудования с утверждёнными регламентами. У нужной исходной строки выберите «Добавить оборудование»: известные сведения будут предложены, недостающее нужно подтвердить.</Callout>}
          <div className="workbook-preparation__fields">
            <FormField label="Группа работ"><Select value={groupKey} onChange={event=>{
              setGroupKey(event.target.value);setGroupAsset('');setGroupOperation('');setRowPage(0);
            }}><option value="">Все группы</option>
              {groups.map(group=><option key={group.key} value={group.key}>{group.name} · {group.rows.length}</option>)}
            </Select></FormField>
            <div className="workbook-preparation__asset-search">
              <FormField label="Поиск оборудования"><Input type="search" value={assetFilter}
                placeholder="Номер, название или система" onChange={event=>setAssetFilter(event.target.value)}/></FormField>
              <Button variant="secondary" size="sm" disabled={!assetFilter.trim()} onClick={()=>void findAssets(assetFilter)}>Найти привязки</Button>
            </div>
          </div>
          {groupKey&&<div className="workbook-preparation__group-actions">
            <Button variant="secondary" size="sm" aria-pressed={groupSelected} disabled={!selectableRows.length} onClick={toggleGroup}>
              {groupSelected?'Снять выбор группы':'Выбрать группу'}
            </Button>
            {!!choiceMaps.size&&<FormField label="Оборудование для выбранных строк группы"><Select value={groupAsset}
              onChange={event=>{setGroupAsset(event.target.value);setGroupOperation('');}}>
              <option value="">Выберите оборудование</option>{selectedOptions(groupAsset)}</Select></FormField>}
            {groupAsset&&<FormField label="Общая операция для выбранных строк"><Select value={groupOperation}
              onChange={event=>setGroupOperation(event.target.value)}><option value="">Операция по каждой строке</option>
              {(choiceMaps.get(groupAsset)??[]).map(choice=><option key={choice.operation_code} value={choice.operation_code}>
                {choice.operation_code} · {choice.operation_name}
              </option>)}
            </Select></FormField>}
            {!!choiceMaps.size&&<Button variant="secondary" size="sm" disabled={!groupAsset||!visibleRows.some(row=>draft.bindings[row.row]?.included)}
              onClick={assignGroupAsset}>Назначить оборудование группе</Button>}
            <p className="text-xs text-muted">Изменятся выбранные строки этой группы ({visibleRows.filter(row=>draft.bindings[row.row]?.included).length}).</p>
          </div>}
          <p role="status" className="text-sm text-muted">Выбрано строк на листе {selectedCount} из {allRows.length}.</p>
          <ul className="workbook-preparation__rows" aria-label="Строки исходного листа">
            {visibleRows.slice(rowPage*pageSize,(rowPage+1)*pageSize).map(row=>{
              const binding=draft.bindings[row.row]??emptyChoice;
              const operations=choiceMaps.get(binding.asset)??[];
              const annualRule=annual.has(row.row);
              const sourceTime=row.candidates?.find(candidate=>candidate.field==='duration')??
                row.candidates?.find(candidate=>candidate.field==='norm');
              const sourceTimeLabel=sourceTime?candidateLabels[sourceTime.field].toLowerCase():'время';
              return <li key={row.row} className="workbook-preparation__row">
                <label className="workbook-preparation__check"><input type="checkbox" checked={binding.included} disabled={!row.marks.length&&!annualRule}
                  aria-label={`Выбрать строку ${row.row}: ${row.title}`} onChange={event=>changeRow(row.row,{included:event.target.checked})}/>
                  <span><strong>{row.code&&`${row.code} · `}{row.title}</strong>
                    <small>Строка {row.row} · {annualRule?'Годовое количество':row.marks.length?
                      monthly.has(row.row)?`значений по месяцам ${row.marks.length}`:`отметок ${row.marks.length}`:'без календарных отметок'}
                      {row.source_hours&&` · ${sourceTimeLabel} в исходнике ${row.source_hours}`}</small></span>
                </label>
                {binding.included&&<><div className="workbook-preparation__fields">
                  <FormField label={`Оборудование · строка ${row.row}`}><Select value={binding.asset}
                    onChange={event=>changeRow(row.row,{asset:event.target.value,operation:findOperation(event.target.value,binding,row.code)})}>
                    <option value="">Выберите оборудование</option>{selectedOptions(binding.asset)}
                  </Select></FormField>
                  <FormField label={`Операция · строка ${row.row}`}><Select disabled={!binding.asset} value={binding.operation}
                    onChange={event=>changeRow(row.row,{operation:event.target.value})}><option value="">Выберите операцию</option>
                    {binding.operation&&!operations.some(choice=>choice.operation_code===binding.operation)&&
                      <option value={binding.operation}>{binding.operation} · сохранённая привязка</option>}
                    {operations.map(choice=><option key={choice.operation_code} value={choice.operation_code}>{choice.operation_code} · {choice.operation_name}</option>)}
                  </Select></FormField>
                  <FormField label={`Плановые чел.-ч · строка ${row.row}`}><Input inputMode="decimal" placeholder="По регламенту"
                    value={binding.hours} onChange={event=>changeRow(row.row,{hours:event.target.value})}/></FormField>
                </div>
                {!annualRule&&!!row.marks.length&&<RowMarks row={row} selected={binding.columns} overrides={binding.overrides}
                  quantity={monthly.has(row.row)} onChange={part=>changeRow(row.row,part)}/>}</>}
                {!!row.candidates?.length&&<details><summary>Исходные сведения</summary>
                  <dl className="workbook-preparation__facts">{row.candidates.map(candidate=><div
                    key={candidate.field+':'+candidate.column}><dt>{candidateLabels[candidate.field]} · {candidate.range??candidate.column+candidate.row}</dt>
                    <dd>{candidate.value||candidate.raw}{candidate.formula&&' · значение формулы требует сверки'}</dd></div>)}</dl>
                </details>}
                {hasPermission(profile,'edit_equipment')&&<Button variant="secondary" size="sm"
                  disabled={locked||stale} onClick={()=>openEquipment(row)}>Добавить оборудование · строка {row.row}</Button>}
              </li>;
            })}
          </ul>
          <PreparationPager label="Страницы исходных строк" page={rowPage} total={visibleRows.length} onChange={setRowPage}/>
        </fieldset>
        <fieldset disabled={locked||stale} className="workbook-preparation__block">
          <legend>Лист и правила календаря</legend>
          <div className="workbook-preparation__fields">
            <FormField label="Лист"><Select value={sheetName} onChange={event=>void selectSheet(event.target.value)}>
              {data.source_sheets.map(name=><option key={name} value={name}>{name}</option>)}</Select></FormField>
            <FormField label="Год графика"><Input type="number" min={2000} max={2099} value={draft.year}
              onChange={event=>setField('year',event.target.value)}/></FormField>
            {missingMonth&&<FormField label="Месяц для дневных отметок"><Select value={draft.month}
              onChange={event=>setField('month',event.target.value)}><option value="">Выберите месяц</option>
              {months.map((month,index)=><option key={month} value={index+1}>{month}</option>)}
            </Select></FormField>}
            <PreparationTimes label="Начало обычной работы" role="Обычная работа" values={draft.regularTimes}
              onChange={times=>setStarts('regularTimes',times)}/>
            <PreparationTimes label="Начало дневной смены" role="Дневная смена" values={draft.dayTimes}
              onChange={times=>setStarts('dayTimes',times)}/>
            <PreparationTimes label="Начало ночной смены" role="Ночная смена" values={draft.nightTimes}
              onChange={times=>setStarts('nightTimes',times)}/>
            {hasMonths&&<FormField label="День месяца" hint="Для каждой выбранной отметки по месяцам">
              <Input type="number" min={1} max={31} value={draft.monthDay} onChange={event=>setField('monthDay',event.target.value)}/>
            </FormField>}
            {hasCombined&&<FormField label="Отметка «день/ночь»"><Select value={draft.combinedShift}
              onChange={event=>changeDraft(current=>({...current,combinedShift:event.target.value as Draft['combinedShift'],confirmMarks:false}))}>
              <option value="">Требует уточнения</option>
              <option value="day">Дневная смена</option>
              <option value="night">Ночная смена</option>
              <option value="both">Обе смены</option>
            </Select></FormField>}
            <FormField label="Крайний срок через, календарных дней"
              hint={draft.nightTimes.some(Boolean)?'Для работы через полночь укажите срок со следующего дня.':undefined}>
              <Input type="number" min={1} max={31}
              value={draft.deadlineDays} disabled={draft.confirmDeadline} onChange={event=>setField('deadlineDays',event.target.value)}/></FormField>
          </div>
          <p className="text-xs text-muted">Каждое выбранное время начала создаёт отдельное выполнение для подтверждённой отметки.</p>
          <PreparationNightAfterMidnight key={'night:'+sheetName} values={draft.nightAfterMidnightTimes}
            onChange={times=>setStarts('nightAfterMidnightTimes',times)}/>
          <PreparationQuantities key={'quantity:'+sheetName} sections={activeSheet.sections} rules={draft.quantityRules} onChange={changeQuantityRule}/>
          <label className="workbook-preparation__check"><input type="checkbox" checked={draft.confirmMarks}
            onChange={event=>setField('confirmMarks',event.target.checked)}/>
            {explicitRules?'Подтверждаю выбранные правила обработки отметок и количеств':'Одна поддерживаемая отметка означает одно выполнение'}</label>
          <label className="workbook-preparation__check"><input type="checkbox" checked={draft.confirmDeadline}
            onChange={event=>changeDraft(current=>({...current,confirmDeadline:event.target.checked,
              deadlineDays:event.target.checked?'':current.deadlineDays}))}/>Крайний срок совпадает с датой работы</label>
          {suggested&&<Button variant="secondary" size="sm" onClick={applySuggestion}>Заполнить по совместимой схеме</Button>}
          {data.source_sheets.length>1&&<div>
            <Button variant="secondary" size="sm" onClick={()=>{
              const {year:sharedYear,month,monthDay,regularTimes,dayTimes,nightTimes,nightAfterMidnightTimes,
                combinedShift,confirmMarks,confirmDeadline,deadlineDays}=draft;
              setDrafts(current=>Object.fromEntries(data.source_sheets.map(name=>[name,{
                ...bySheet(current,name)??initialDraft(null,year),year:sharedYear,month,monthDay,regularTimes,dayTimes,nightTimes,nightAfterMidnightTimes,
                combinedShift,confirmMarks:name===sheetName&&confirmMarks,confirmDeadline:name===sheetName&&confirmDeadline,deadlineDays,
              }])));
              invalidatePreview();
              setNotice(`Календарные правила скопированы в черновики ${data.source_sheets.length} листов. Сохраните нужные листы после проверки.`);
            }}>Скопировать календарные правила на все листы ({data.source_sheets.length})</Button>
          </div>}
        </fieldset>
      </form>}
      {stage==='preview'&&response&&<>
        <h3 tabIndex={-1} ref={stepHeading}>Предпросмотр ППР</h3>
        <PreviewSummary result={response}/>
        <PreviewReadiness result={response}/>
        {(previewMonths.length>1||previewRows.length>pageSize)&&<div className="workbook-preparation__preview-controls">
          {previewMonths.length>1&&<FormField label="Месяц начала работ" className="workbook-preparation__preview-month">
            <Select value={previewMonth} onChange={event=>{
              setPreviewMonth(event.target.value);
              setResultPage(0);
            }}>
              <option value="">Все месяцы</option>
              {previewMonths.map(month=><option key={month} value={month}>
                {formatMonth(Number(month.slice(0,4)),Number(month.slice(5,7)))}
              </option>)}
            </Select>
          </FormField>}
          <PreparationPager label="Страницы предпросмотра" page={resultPage} total={previewRows.length} onChange={setResultPage}/>
        </div>}
        {previewMonth&&<p className="text-sm text-muted" role="status">Работ в выбранном месяце {previewRows.length}.</p>}
        {!!previewRows.length&&<ul aria-label="Работы для календаря" className="workbook-preparation__rows">
          {previewRows.slice(resultPage*pageSize,(resultPage+1)*pageSize).map(row=><li key={row.key} className="workbook-preparation__row">
            <strong>{row.asset_name||row.asset_code} · {row.operation_name||row.operation_code}</strong>
            <small>{row.sheet} · {row.column}{row.row} · {statusLabel[row.status]}
              {row.source_day&&row.source_day!==row.start.slice(0,10)&&' · отметка за '+formatDate(row.source_day)}
              {!!row.execution_slot&&row.execution_slot>1&&' · выполнение '+row.execution_slot}</small>
            <span>Начало {formatDate(row.start.slice(0,10))} в {row.start.slice(11,16)}
              {row.end&&' · окончание '+(row.end.slice(0,10)!==row.start.slice(0,10)?formatDate(row.end.slice(0,10))+' в ':'')+row.end.slice(11,16)}
              {' · срок '+formatDate(row.deadline)}
              {row.planned_hours&&` · ${formatPersonHours(row.planned_hours)} чел.-ч`}</span>
            {row.normative_hours&&<small>Норма регламента {formatPersonHours(row.normative_hours)} {row.normative_unit==='person_hour'?'чел.-ч':row.normative_unit==='elapsed_hour'?'ч':'· единица требует уточнения'}</small>}
          </li>)}
        </ul>}
        {response.total>response.rows.length&&<p className="text-sm text-muted">
          Показано {response.rows.length} из {response.total} подготовленных работ.
        </p>}
        {!!response.issues.length&&<details className="workbook-preparation__block" open>
          <summary>Замечания ({response.issue_count})</summary>
          <PreparationPager label="Страницы замечаний" page={issuePage} total={response.issues.length} onChange={setIssuePage}/>
          <ul className="workbook-preparation__issues">{response.issues.slice(issuePage*pageSize,(issuePage+1)*pageSize).map((issue,index)=><li key={issuePage*pageSize+index}>
            {issue.row?<button type="button" className="text-accent underline" onClick={()=>{close();onIssue(issue);}}>
              {issue.sheet} · {issue.column??'строка '}{issue.row}
            </button>:<strong>{issue.sheet}</strong>} {issue.message}
          </li>)}</ul>
          {response.issue_count>response.issues.length&&<p className="text-sm text-muted">
            Показано {response.issues.length} замечаний. Уточните выбор строк для дальнейшей проверки.
          </p>}
        </details>}
      </>}
      {stage==='confirm'&&response&&<>
        <h3 tabIndex={-1} ref={stepHeading}>Применить изменения к ППР</h3>
        <PreviewSummary result={response}/>
        <p className="text-sm">Подтверждённые работы попадут в календарь и расчёт нагрузки объекта. Строки с замечаниями останутся в черновике.</p>
      </>}
      {stage==='applied'&&response&&<>
        <h3 tabIndex={-1} ref={stepHeading}>Календарь ППР обновлён</h3>
        <PreviewSummary result={response} applied/>
        <PreviewReadiness result={response} applied/>
      </>}
    </div>
  </Modal>;
}

const statusLabel:Record<PreparationPreview['rows'][number]['status'],string>={
  create:'Будет добавлено',update:'Будет изменено',blocked:'Требует уточнения',existing:'Уже в календаре',
};

function RowMarks({row,selected,overrides,quantity,onChange}:{row:PreparationSourceRow;selected?:string[];
  overrides?:Record<string,PreparationMarkOverride>;quantity:boolean;onChange:(part:Partial<RowChoice>)=>void;
}) {
  const [open,setOpen]=useState(false);
  const columns=selected??row.marks.map(mark=>mark.column);
  return <details onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>{quantity?'Значения по месяцам':'Отметки строки'} ({columns.length} из {row.marks.length})</summary>
    {open&&<div className="workbook-preparation__mark-options">
      {row.marks.map(mark=><div key={mark.column} className="workbook-preparation__mark-row">
        <label className="workbook-preparation__check">
          <input type="checkbox" checked={columns.includes(mark.column)} onChange={event=>{
            const next=event.target.checked?[...columns,mark.column]:columns.filter(column=>column!==mark.column);
            const nextOverrides={...overrides};
            if(!event.target.checked)delete nextOverrides[mark.column];
            onChange({columns:next,overrides:nextOverrides});
          }}/>
          {mark.column}{row.row} · {mark.value||'—'}{mark.formula&&' · формула'}
        </label>
        {columns.includes(mark.column)&&<Select aria-label={`Смысл отметки ${mark.column}${row.row}`}
          value={overrides?.[mark.column]??''} onChange={event=>{
            const next={...overrides};
            if(event.target.value)next[mark.column]=event.target.value as PreparationMarkOverride;
            else delete next[mark.column];
            onChange({overrides:next});
          }}>
          <option value="">По общему правилу</option>
          <option value="regular">{quantity?'Одно выполнение':'Обычная работа'}</option>
          <option value="day">{quantity?'Одна дневная работа':'Дневная смена'}</option>
          <option value="night">{quantity?'Одна ночная работа':'Ночная смена'}</option>
          <option value="skip">Пропустить отметку</option>
        </Select>}
      </div>)}
    </div>}
  </details>;
}

function PreviewSummary({result,applied=false}:{result:PreparationPreview;applied?:boolean}) {
  return <dl className="workbook-preparation__summary">
    <div><dt>Подготовлено работ</dt><dd>{result.total}</dd></div>
    <div><dt>{applied?'Добавлено / изменено':'Будет добавлено / изменено'}</dt><dd>{result.added} / {result.changed}</dd></div>
    {result.unselected>0&&<div><dt>Строки с отметками вне выбора</dt><dd>{result.unselected}</dd></div>}
    {result.issue_count>0&&<div><dt>Замечания</dt><dd>{result.issue_count}</dd></div>}
  </dl>;
}

function PreviewReadiness({result,applied=false}:{result:PreparationPreview;applied?:boolean}) {
  const readiness=result.readiness;
  if(!readiness)return null;
  const labor=readiness.confirmed_labor>0?
    `Нормы подтверждены для ${readiness.confirmed_labor} из ${readiness.total_occurrences} работ.`:
    readiness.total_occurrences>0?'Требуются подтверждённые нормы.':'Сначала сопоставьте операции с регламентами.';
  return <details className="workbook-preparation__block">
    <summary>Готовность расчётов</summary>
    <dl className="workbook-preparation__facts">
      <div><dt>Календарь ППР</dt><dd>{applied?`Применено работ ${result.pending}.`:
        result.pending>0?`Готово к применению ${result.pending} работ.`:'По этому выбору изменений к применению нет.'}</dd></div>
      <div><dt>Трудозатраты</dt><dd>{labor}</dd></div>
      <div><dt>Потребность в персонале</dt><dd>{applied?<Link className="text-accent underline" to="/calendar?section=resources">Ресурсы</Link>:'Раздел «Ресурсы»'}
        {' рассчитывает потребность после публикации по подтверждённым нормам и доступным сменам.'}</dd></div>
      <div><dt>Ресурс деталей</dt><dd>Нужны подтверждённый норматив ресурса и фактическая наработка или дата замены.</dd></div>
      <div><dt>Закупки</dt><dd>Нужны подтверждённый расход, остатки и сроки поставки.</dd></div>
    </dl>
  </details>;
}

function PreparationPager({label,page,total,onChange}:{label:string;page:number;total:number;onChange:(value:number)=>void}) {
  const pages=Math.ceil(total/pageSize);
  if(pages<=1)return null;
  return <nav aria-label={label} className="workbook-preparation__pager">
    <Button variant="secondary" size="sm" disabled={!page} onClick={()=>onChange(page-1)}>Назад</Button>
    <span className="text-sm text-muted" aria-live="polite">Страница {page+1} из {pages}</span>
    <Button variant="secondary" size="sm" disabled={page+1>=pages} onClick={()=>onChange(page+1)}>Дальше</Button>
  </nav>;
}
