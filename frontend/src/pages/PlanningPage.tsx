import { lazy,Suspense,useEffect,useRef,useState } from 'react';
import { Link, Navigate, useMatch, useNavigate, useSearchParams } from 'react-router-dom';
import { CatalogImports, type CatalogWorkspace } from '@/features/equipment/CatalogImports';
import { useSession } from '@/shared/session/SessionContext';
import { DEMO_MODE } from '@/shared/api/request';
import { PageHeader } from '@/shared/ui/PageHeader';
import { Callout } from '@/shared/ui/Callout';
import { canOpenSection,hasPermission } from '@/shared/lib/roles';
import { PlanningNavigation } from '@/features/planning/PlanningNavigation';
import {SavedTrainingPlans} from '@/features/planning/SavedTrainingPlans';
import { LoadingState } from '@/shared/ui/States';
import { workbooks } from '@/shared/api/workbooks';
import { useMediaQuery } from '@/shared/lib/useMediaQuery';
import { Button, buttonClassName } from '@/shared/ui/Button';
const PlanningWorkspaceEntry=lazy(()=>import('@/features/planning/PlanningWorkspaceEntry'));
const DocumentAnalysis=lazy(()=>import('@/features/planning/DocumentAnalysis'));
const WorkspaceSourceAttachment=lazy(()=>import('@/features/planning/WorkspaceSourceAttachment'));
const RequirementsPanel=lazy(()=>import('@/features/planning/RequirementsPanel'));
const OrderTable=lazy(()=>import('@/features/planning/OrderTable').then(module=>({default:module.OrderTable})));
const WorkbookWorkspace=lazy(()=>import('@/features/planning/WorkbookWorkspace').then(module=>({default:module.WorkbookWorkspace})));
const WorkbookOrderWorkspace=lazy(()=>import('@/features/planning/WorkbookWorkspace').then(module=>({default:module.WorkbookOrderWorkspace})));
const LegacyWorkbookPlanning=lazy(()=>import('@/features/planning/WorkbookWorkspace').then(module=>({default:module.LegacyWorkbookPlanning})));
function currentMonth(timeZone:string){
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone,year:'numeric',month:'2-digit'}).formatToParts();
  return `${parts.find(part=>part.type==='year')?.value}-${parts.find(part=>part.type==='month')?.value}`;
}

export function PlanningPage() {
  const {profile}=useSession(),[params,setParams]=useSearchParams();
  const uploadPage=!!useMatch('/planning/upload');
  const documentsPage=!!useMatch('/documents');
  const navigate=useNavigate();
  const [opening,setOpening]=useState<string>();
  const [openError,setOpenError]=useState('');
  const openingScope=useRef('');
  const mayEditPlan=hasPermission(profile,'edit_plan');
  const mayImport=profile?.permissionProfile==='mvp'?hasPermission(profile,'prepare_catalog'):mayEditPlan;
  const mayEditOrders=hasPermission(profile,'order_table');
  const mayApprove=hasPermission(profile,'approve_exception');
  const mayReadWorkbooks=profile?.role==='chief_engineer'||profile?.role==='engineer';
  const mayEditWorkbooks=hasPermission(profile,'edit_source_workbook');
  const mode=documentsPage?'documents':params.get('mode'),requestedMonth=params.get('order_month')??'';
  const bookId=params.get('book')??'',version=Number(params.get('version')??1);
  const uploadDialog=useMediaQuery('(min-width: 640px)')&&uploadPage&&!bookId;
  const standaloneUpload=uploadPage&&!uploadDialog;
  const listParams=new URLSearchParams();
  for(const [key,value] of params) {
    if(['schedule_q','schedule_kind','schedule_offset','workspace'].includes(key))listParams.set(key,value);
  }
  const listSearch=listParams.toString();
  const listPath='/planning'+(listSearch?'?'+listSearch:'');
  const calendar=canOpenSection(profile?.role,'calendar');
  const mayReadProcurement=canOpenSection(profile?.role,'procurement');
  const workspaceId=params.get('workspace')??'';
  const activeMode=uploadPage?'workbooks':mode==='documents'&&mayEditWorkbooks?'documents':!bookId&&(mode==='workspace'||(!mode&&workspaceId))?'workspace':mode==='requirements'?'requirements':mode==='orders'&&mayEditOrders?'orders':
    mode==='catalog'||(!mode&&(params.has('catalog')||params.has('draft')))||profile?.role==='admin'?'catalog':mayReadWorkbooks?'workbooks':'home';
  const [visited,setVisited]=useState(()=>new Set([activeMode]));
  useEffect(()=>setVisited(previous=>previous.has(activeMode)?previous:new Set([...previous,activeMode])),[activeMode]);
  const scope=`${profile?.userId}:${profile?.siteId}:${profile?.role}`;
  openingScope.current=scope;
  const loadWorkbook=async(catalog:string)=>{
    const book=await workbooks.fromCatalog(catalog);
    if(openingScope.current===scope) update({mode:'workbooks',book:book.book_id,version:String(book.version),
      catalog:null,draft:null,revision:null,stage:null,view:null,from_catalog:null,edit:null,sheet:null,upload_type:null,compare:null});
  };
  const openWorkbook=mayEditWorkbooks?async(catalog:string)=>{
    if(opening)return;
    setOpening(catalog);setOpenError('');
    try {await loadWorkbook(catalog);}
    catch(error) {if(openingScope.current===scope)setOpenError(error instanceof Error?error.message:'Не удалось открыть график.');}
    finally {setOpening(undefined);}
  }:undefined;
  const update=(values:Record<string,string|null>)=>setParams(previous=>{const next=new URLSearchParams(previous);for(const [key,value] of Object.entries(values)){if(value)next.set(key,value);else next.delete(key);}return next;});
  const workspace:CatalogWorkspace={
    catalogId:params.get('catalog')??'',stage:params.get('stage')==='plan'?'plan':'prepare',
    draftId:params.get('draft')??'',draftRevision:Number(params.get('revision'))||null,
    planView:params.get('view')??'work',
    selectCatalog:id=>update({catalog:id,stage:null,draft:null,revision:null,view:null}),
    selectStage:stage=>update({stage}),
    selectDraft:record=>update({draft:record?.draft_id??null,revision:record?String(record.revision):null}),
    selectPlanView:view=>update({view}),
    loadMonth:params.get('load_month')??'',selectLoadMonth:month=>update({load_month:month||null}),
  };
  const revisions=params.getAll('portfolio_revision');
  const invalidRevision=revisions.length>1||revisions.length===1&&
    (!/^[1-9]\d{0,9}$/.test(revisions[0])||Number(revisions[0])>2147483647);
  const portfolioWorkspace:CatalogWorkspace={...workspace,preparationId:workspaceId||undefined,catalogId:'',draftId:params.get('portfolio')??'',draftRevision:revisions.length?Number(revisions[0]):null,planView:params.get('portfolio_view')??'work',
    selectDraft:record=>update({portfolio:record?.draft_id??null,portfolio_revision:record?String(record.revision):null}),
    selectPlanView:view=>update({portfolio_view:view}),
    loadMonth:params.get('portfolio_month')??'',selectLoadMonth:month=>update({portfolio_month:month||null}),
  };
  const editorOpen=activeMode==='workbooks'&&!!bookId;
  function advancedPath(next:'catalog'|'requirements'|'orders') {
    const query=new URLSearchParams(params);
     for(const key of ['book','version','edit','sheet','upload_type','compare'])query.delete(key);
    query.set('mode',next);
    return '/planning?'+query;
  }
  if(uploadPage&&!mayEditWorkbooks)return <Navigate to="/planning" replace/>;
  const unifiedChief=!DEMO_MODE&&profile?.role==='chief_engineer'&&hasPermission(profile,'edit_plan');
  const unifiedDocuments=mode==='documents'&&!bookId&&!workspaceId;
  const unifiedPlans=!mode&&!bookId&&!workspaceId&&!params.has('catalog')&&!params.has('draft')&&!uploadPage&&!params.has('upload_type');
  if(unifiedChief&&(unifiedDocuments||unifiedPlans)){
    return <div className="space-y-5" key={scope}>
      <Suspense fallback={<LoadingState/>}>
        {unifiedDocuments?<>{params.has('trainingVersion')&&<Link className="text-sm text-accent underline" to="/planning?plans=all">Все планы объекта</Link>}
          <DocumentAnalysis timezone={profile?.timezone}/></>:<div className="space-y-5">
          <PageHeader title="Планирование" description={profile?.siteName}/>
          <div className="flex flex-wrap gap-2">
            <Link to="/documents" className={buttonClassName('primary')}>Документы и загрузка</Link>
            <Link to="/planning?mode=requirements" className={buttonClassName('secondary')}>Рассчитать по регламентам</Link>
            <Link to="/equipment?section=works" className={buttonClassName('secondary')}>Работы объекта</Link>
          </div>
          <SavedTrainingPlans hub/>
        </div>}
      </Suspense>
    </div>;
  }
  if(activeMode==='requirements'&&invalidRevision)return <div role="alert">
    <Callout tone="danger">Некорректная версия плана. Откройте сохранённую версию из списка.</Callout>
    <Link to="/planning?mode=workspace">К подготовке обслуживания</Link>
  </div>;
  if(activeMode==='home'&&mayReadProcurement)return <Navigate to={{pathname:'/procurement',search:params.toString()}} replace/>;
  return <div className="space-y-5" key={scope}>
    {standaloneUpload?(DEMO_MODE&&<PageHeader title="Загрузить график" actions={<Link className="text-sm text-accent underline" to={listPath}>К графикам</Link>}/>)
      :editorOpen?<h1 className="sr-only">Редактирование графика</h1>:<PageHeader title={documentsPage?'Документы':'Планирование ТО'}/>}
    {!standaloneUpload&&<PlanningNavigation active={activeMode==='workbooks'?'graphs':'extra'}
      graphs={mayReadWorkbooks} procurement={mayReadProcurement} calendar={calendar}
       extra={<>
         {mayEditWorkbooks&&<Link to="/planning?mode=documents">Документы</Link>}
         {mayEditPlan&&<Link to="/planning?mode=workspace">Подготовить обслуживание</Link>}
        <Link to={advancedPath('catalog')}>Подготовка из регламентов Excel</Link>
        <Link to={advancedPath('requirements')}>Состав работ по регламентам</Link>
        {mayEditOrders&&<Link to={advancedPath('orders')}>Таблица нарядов ТО</Link>}
      </>}/>}
    {DEMO_MODE?<Callout>Графики из Excel доступны на рабочем сервере.</Callout>:<Suspense fallback={<LoadingState/>}>
      {activeMode==='documents'&&<DocumentAnalysis timezone={mayEditPlan?profile?.timezone:undefined}/>}
      {activeMode==='workbooks'&&!bookId&&!uploadPage&&mayEditWorkbooks&&
        <Link className="text-accent underline" to="/planning?mode=documents">Добавить документы Excel</Link>}
      {activeMode==='workspace'&&<PlanningWorkspaceEntry workspaceId={workspaceId} siteName={profile?.siteName??'Текущий объект'} mayEdit={mayEditPlan}
        onSelect={id=>update({mode:'workspace',workspace:id||null,book:null,version:null,sheet:null})}/>}
      {activeMode==='workbooks'&&!bookId&&!uploadPage&&mayEditPlan&&<>
        {mayEditWorkbooks&&<SavedTrainingPlans/>}
        <details className="rounded-xl border border-line p-4">
          <summary className="cursor-pointer font-semibold">Подготовить обслуживание из нескольких источников</summary>
          <p className="my-3 text-sm text-muted">Соберите строки из разных книг для нового месячного черновика. Для просмотра готового плана этот шаг не нужен.</p>
          <Button variant="secondary" onClick={()=>update({mode:'workspace'})}>Подготовить обслуживание</Button>
        </details>
        <h2 className="font-semibold">Графики для работы в Excel</h2>
      </>}
      {editorOpen&&workspaceId&&mayReadWorkbooks&&<WorkspaceSourceAttachment key={`${scope}:${workspaceId}:${bookId}:${version}`}
        workspaceId={workspaceId} bookId={bookId} version={version}/>}
      {workspaceId&&activeMode!=='workspace'&&activeMode!=='workbooks'&&<Link className="text-sm text-accent underline"
        to={`/planning?${new URLSearchParams({mode:'workspace',workspace:workspaceId})}`}>Вернуться к подготовке обслуживания</Link>}
      {activeMode==='home'&&!mayReadProcurement&&<Callout>Действующий график и нагрузки объекта доступны в календаре и ресурсах.</Callout>}
      {activeMode==='workbooks'&&<WorkbookWorkspace bookId={bookId} version={version} initialSheet={params.get('sheet')??''}
        timezone={profile?.timezone??'UTC'} siteName={profile?.siteName} mayEdit={mayEditWorkbooks} uploadPage={uploadPage}
        uploadDialog={uploadDialog} listPath={listPath}
        uploadType={params.get('upload_type')}
        onSelect={(book,next,_edit,sheet,uploadType)=>{
          if(!book) {
            navigate(listPath,{replace:uploadPage,state:{restoreWorkspaceView:true,focusScheduleUpload:uploadDialog}});
            return;
          }
          if(uploadPage&&!uploadType) {
            const query=new URLSearchParams(listParams);
            if(book) {query.set('book',book);query.set('version',String(next));}
            if(sheet)query.set('sheet',sheet);
            navigate({pathname:'/planning',search:query.toString()},{replace:true});
            return;
          }
          update({mode:null,book,version:next?String(next):null,
             from_catalog:null,edit:null,sheet:sheet||null,upload_type:uploadType??null,compare:null});
        }} onOpenCatalog={loadWorkbook}/>}
      {activeMode==='catalog'&&bookId&&mayEditWorkbooks&&<LegacyWorkbookPlanning id={bookId} version={version}
        onPrepared={catalog=>update({book:null,version:null,catalog,stage:'prepare',draft:null,revision:null,view:null})}/>}
      {activeMode==='catalog'&&(!bookId||!mayEditWorkbooks)&&<>{openError&&<Callout tone="danger">{openError}</Callout>}
        <CatalogImports mayImport={mayImport} mayConfirm={mayApprove} mayPlan={mayEditPlan} siteName={profile?.siteName}
          timezone={profile?.timezone} workspace={workspace} onOpenWorkbook={openWorkbook} openWorkbookId={opening}/>
      </>}
      {(activeMode==='requirements'||visited.has('requirements'))&&<div hidden={activeMode!=='requirements'} inert={activeMode!=='requirements'}><RequirementsPanel mayApprove={mayApprove} mayEdit={mayEditPlan} maySources={mayEditWorkbooks} workspace={portfolioWorkspace}
        timezone={profile?.timezone??'UTC'} catalogId={params.get('requirements_catalog')??''}
        initialStart={params.get('requirements_start')??undefined} initialEnd={params.get('requirements_end')??undefined}
        mayConfigure={canOpenSection(profile?.role,'service_settings')} mayViewTasks={canOpenSection(profile?.role,'tasks')}
        onCatalog={id=>update({requirements_catalog:id})} onCalculate={(start,end)=>update({requirements_start:start,requirements_end:end})}
        onPrepare={()=>update({mode:'catalog',catalog:params.get('requirements_catalog'),stage:'prepare',draft:null,revision:null,view:null})}/></div>}
      {activeMode==='orders'&&bookId&&mayEditWorkbooks&&
        <WorkbookOrderWorkspace id={bookId} version={version} timezone={profile?.timezone??'UTC'}/>}
      {mayEditOrders&&(activeMode==='orders'||visited.has('orders'))&&<div hidden={activeMode!=='orders'} inert={activeMode!=='orders'}>
        <OrderTable month={/^20[0-9]{2}-(0[1-9]|1[0-2])$/.test(requestedMonth)?requestedMonth:currentMonth(profile?.timezone??'UTC')}
          timezone={profile?.timezone??'UTC'} onMonth={month=>update({order_month:month})}/>
      </div>}
    </Suspense>}
  </div>;
}
