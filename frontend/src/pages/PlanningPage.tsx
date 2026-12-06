import { lazy,Suspense,useRef,useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CatalogImports, type CatalogWorkspace } from '@/features/equipment/CatalogImports';
import { useSession } from '@/shared/session/SessionContext';
import { DEMO_MODE } from '@/shared/api/request';
import { PageHeader } from '@/shared/ui/PageHeader';
import { Callout } from '@/shared/ui/Callout';
import { canOpenSection,hasPermission } from '@/shared/lib/roles';
import { JourneySteps } from '@/shared/ui/JourneySteps';
import { LoadingState } from '@/shared/ui/States';
import { workbooks } from '@/shared/api/workbooks';
const RequirementsPanel=lazy(()=>import('@/features/planning/RequirementsPanel'));
const OrderTable=lazy(()=>import('@/features/planning/OrderTable').then(module=>({default:module.OrderTable})));
const WorkbookWorkspace=lazy(()=>import('@/features/planning/WorkbookWorkspace').then(module=>({default:module.WorkbookWorkspace})));
function currentMonth(timeZone:string){
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone,year:'numeric',month:'2-digit'}).formatToParts();
  return `${parts.find(part=>part.type==='year')?.value}-${parts.find(part=>part.type==='month')?.value}`;
}

export function PlanningPage() {
  const {profile}=useSession(),[params,setParams]=useSearchParams();
  const [opening,setOpening]=useState<string>();
  const [openError,setOpenError]=useState('');
  const openingScope=useRef('');
  const mayEditPlan=hasPermission(profile,'edit_plan');
  const mayImport=profile?.permissionProfile==='mvp'?hasPermission(profile,'prepare_catalog'):mayEditPlan;
  const mayEditOrders=hasPermission(profile,'order_table');
  const mayApprove=hasPermission(profile,'approve_exception');
  const mayReadWorkbooks=profile?.role==='chief_engineer'||profile?.role==='engineer';
  const mayEditWorkbooks=hasPermission(profile,'edit_source_workbook');
  const mode=params.get('mode'),requestedMonth=params.get('order_month')??'';
  const activeMode=mode==='requirements'||(mode==='orders'&&mayEditOrders)||(mode==='workbooks'&&mayReadWorkbooks)?mode:'catalog';
  const scope=`${profile?.userId}:${profile?.siteId}:${profile?.role}`;
  openingScope.current=scope;
  const openWorkbook=mayEditWorkbooks?async(catalog:string)=>{
    if(opening) return;
    setOpening(catalog);setOpenError('');
    try {
      const book=await workbooks.fromCatalog(catalog);
      if(openingScope.current===scope) update({mode:'workbooks',book:book.book_id,version:String(book.version),from_catalog:null,edit:'1',sheet:null});
    } catch(error) {
      if(openingScope.current===scope) setOpenError(error instanceof Error?error.message:'Не удалось открыть книгу.');
    } finally {setOpening(undefined);}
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
  const portfolioWorkspace:CatalogWorkspace={...workspace,catalogId:'',draftId:params.get('portfolio')??'',draftRevision:Number(params.get('portfolio_revision'))||null,planView:params.get('portfolio_view')??'work',
    selectDraft:record=>update({portfolio:record?.draft_id??null,portfolio_revision:record?String(record.revision):null}),
    selectPlanView:view=>update({portfolio_view:view}),
    loadMonth:params.get('portfolio_month')??'',selectLoadMonth:month=>update({portfolio_month:month||null}),
  };
  return <div className="space-y-6"><PageHeader title="Планирование ТО" description="Проверьте обязательные работы по регламентам или подготовьте план из сохранённого Excel."/>
    {DEMO_MODE?<Callout>Планы из Excel доступны при подключении к рабочему серверу.{canOpenSection(profile?.role,'calendar')&&<> В демонстрационном режиме можно посмотреть <Link className="text-accent underline" to="/calendar">пример календаря</Link>.</>}</Callout>:<JourneySteps key={scope} label="Представления планирования" numbered={false} value={activeMode} onChange={id=>update({mode:id==='catalog'?null:id})} steps={[
      {id:'catalog',title:'Планы из Excel',content:()=> <div id="catalog-plan-workspace" className="scroll-mt-20" tabIndex={-1}>{openError&&<Callout tone="danger">{openError}</Callout>}<CatalogImports mayImport={mayImport} mayConfirm={mayApprove} mayPlan={mayEditPlan} siteName={profile?.siteName} timezone={profile?.timezone} workspace={workspace} onOpenWorkbook={openWorkbook} openWorkbookId={opening}/></div>},
      {id:'requirements',title:'Общий состав обязательств',content:()=> <Suspense fallback={<LoadingState/>}><RequirementsPanel mayApprove={mayApprove} mayEdit={mayEditPlan} workspace={portfolioWorkspace} timezone={profile?.timezone??'UTC'} catalogId={params.get('requirements_catalog')??''} initialStart={params.get('requirements_start')??undefined} initialEnd={params.get('requirements_end')??undefined} mayConfigure={canOpenSection(profile?.role,'service_settings')} mayViewTasks={canOpenSection(profile?.role,'tasks')} onCatalog={id=>update({requirements_catalog:id})} onCalculate={(start,end)=>update({requirements_start:start,requirements_end:end})} onPrepare={()=>update({mode:null,catalog:params.get('requirements_catalog'),stage:'prepare',draft:null,revision:null,view:null})}/></Suspense>},
      ...(mayEditOrders?[{id:'orders',title:'Таблица нарядов ТО',content:()=> <Suspense fallback={<LoadingState/>}><OrderTable month={/^20[0-9]{2}-(0[1-9]|1[0-2])$/.test(requestedMonth)?requestedMonth:currentMonth(profile?.timezone??'UTC')} timezone={profile?.timezone??'UTC'} onMonth={month=>update({order_month:month})}/></Suspense>}]:[]),
      ...(mayReadWorkbooks?[{id:'workbooks',title:'Исходные книги Excel',content:()=> <Suspense fallback={<LoadingState/>}>
        <WorkbookWorkspace autoOpen={params.get('edit')==='1'} initialSheet={params.get('sheet')??''} bookId={params.get('book')??''} version={Number(params.get('version')??1)} fromCatalog={params.get('from_catalog')??undefined}
          timezone={profile?.timezone??'UTC'} mayEdit={mayEditWorkbooks}
          onSelect={(book,version,edit,sheet)=>update({mode:'workbooks',book:book||null,version:version?String(version):null,from_catalog:null,edit:edit?'1':null,sheet:sheet||null})}
          onCatalog={catalog=>{
            update({mode:null,catalog,stage:'prepare',draft:null,revision:null,view:null});
            requestAnimationFrame(()=>{
              const target=document.getElementById('catalog-plan-workspace');
              target?.focus({preventScroll:true});
              target?.scrollIntoView({block:'start'});
            });
          }}/>
      </Suspense>}]:[]),
    ]}/>}
    <div className="journey-context-links"><Link to="/equipment">Проверить оборудование →</Link>{canOpenSection(profile?.role,'workforce_settings')&&<Link to="/settings/workforce">Проверить сотрудников и смены →</Link>}</div>
  </div>;
}
