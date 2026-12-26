import { lazy,Suspense,useEffect,useRef,useState } from 'react';
import { draftPlansApi,type DraftRecord } from '@/shared/api/draftPlans';
import { portfolioPlansApi as api,type PortfolioPreview,type WorkspaceScope } from '@/shared/api/portfolioPlans';
import type { Requirement, RequirementsRequest } from '@/shared/api/requirements';
import type { CatalogWorkspace } from '@/features/equipment/CatalogImports';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { formatPersonHours } from '@/shared/lib/format';
import { Button } from '@/shared/ui/Button';
import { Input,Textarea,FieldCaption } from '@/shared/ui/Form';
import { LoadingState,ErrorState } from '@/shared/ui/States';
import { Callout } from '@/shared/ui/Callout';
import { PlanningPages } from './PlanningChoices';
import { SavedPlan } from './CatalogPlans';
import { newPolicy,PolicyFields } from './PolicyFields';
import {policyForm,serializePolicyForm} from './policyForm';
import {usePlanningSave} from './usePlanningSave';
import {useRetainedPlanningRead} from './useRetainedPlanningRead';
import {EvidenceEditor,EvidenceFacts,SavedEvidence,type EvidenceSelection} from './PortfolioWorkbookEvidence';
const AnnualMonthlyCheck=lazy(()=>import('./AnnualMonthlyCheck'));
const AssemblyOrigin=lazy(()=>import('./AnnualMonthlyCheck').then(module=>({default:module.AssemblyOrigin})));
const WorkspacePlanSelection=lazy(()=>import('./WorkspacePlanSelection'));

export function PortfolioPlans({workspace,timezone,mayEdit,mayApprove=false,maySources=false}:{workspace:CatalogWorkspace;timezone:string;
  mayEdit:boolean;mayApprove?:boolean;maySources?:boolean}) {
  const [offset,setOffset]=useState(0);
  const query=useApiQuery(()=>api.list(offset),[offset],undefined,`portfolio-plans:${offset}`);
  if(workspace.draftId)return <section className="space-y-4" aria-label="Общий сохранённый план"><Button variant="ghost" onClick={()=>workspace.selectDraft(null)}>← Все общие планы</Button><LinkedPortfolio workspace={workspace} timezone={timezone} mayEdit={mayEdit} mayApprove={mayApprove} maySources={maySources}/></section>;
  return <section className="space-y-3" aria-label="Сохранённые общие планы"><h2 className="text-lg font-semibold">Сохранённые общие планы</h2>{query.status==='loading'&&<LoadingState/>}{query.status==='error'&&<ErrorState description={query.error}/>}{query.status==='success'&&<><ul className="space-y-2">{query.data.items.map(x=><li key={x.draft_id}><Button variant="secondary" className="max-w-full whitespace-normal break-words text-left" onClick={()=>workspace.selectDraft(x)}>{x.title} · версия {x.revision} · {formatPersonHours(x.total_person_hours)} чел.-ч</Button></li>)}</ul>{!query.data.total&&<p className="text-sm text-muted">Сохранённых общих планов пока нет. Рассчитайте состав ниже и сохраните новый черновик.</p>}<PlanningPages offset={offset} total={query.data.total} onPage={setOffset}/></>}</section>;
}

function LinkedPortfolio({workspace,timezone,mayEdit,mayApprove=false,maySources=false}:{workspace:CatalogWorkspace;timezone:string;
  mayEdit:boolean;mayApprove?:boolean;maySources?:boolean}) {
  const query=useApiQuery(async()=>{
    const versions=await draftPlansApi.versions(workspace.draftId,0),head=versions.items[0];
    if(!head||head.source_kind!=='portfolio')throw new Error('Общий план не найден. Вернитесь к списку.');
    const record=head.monthly_assembly||workspace.draftRevision&&workspace.draftRevision!==head.revision?(await draftPlansApi.overview(workspace.draftId,workspace.draftRevision??head.revision)).record:head;
    return {record,head:head.revision};
  },[workspace.draftId,workspace.draftRevision],undefined,`linked-portfolio:${workspace.draftId}:${workspace.draftRevision}`);
  const retained=useRetainedPlanningRead(query,JSON.stringify([workspace.draftId,workspace.draftRevision]));
  if(!retained)return query.status==='error'?<ErrorState description={query.error}/>:<LoadingState label="Открытие общего плана"/>;
  const record=retained.record;
  const year=record.starts_on.slice(0,4);
  const fullYear=record.starts_on===`${year}-01-01`&&record.ends_on===`${year}-12-31`;
  return <div key={`${record.draft_id}:${record.revision}`} className="space-y-4">
    {query.status==='error'&&<ErrorState description={query.error}/>}
    {workspace.preparationId&&<Suspense fallback={<LoadingState label="Чтение выбранного результата"/>}>
      <WorkspacePlanSelection key={`${workspace.preparationId}:${record.draft_id}:${record.revision}`}
        workspaceId={workspace.preparationId} record={record} newerVersion={record.revision<retained.head}
        available={query.status==='success'&&workspace.draftRevision===record.revision}/>
    </Suspense>}
    {maySources&&<SavedEvidence id={record.draft_id} revision={record.revision}/>}
    <SavedPlan record={record} timezone={timezone} mayEditLatest={mayEdit} readAvailable={query.status==='success'} mayEdit={mayEdit&&record.revision===retained.head} mayApprove={mayApprove}
      onSaved={workspace.selectDraft} onPickVersion={workspace.selectDraft} workspace={workspace}
      annualCheck={fullYear&&<Suspense fallback={<LoadingState label="Открытие годовой сверки"/>}>
        {record.monthly_assembly?<AssemblyOrigin origin={record.monthly_assembly} releaseAvailable={record.synthetic_annual_release_available}/>:
          <AnnualMonthlyCheck record={record} timezone={timezone} mayAssemble={mayEdit&&query.status==='success'}/>}
      </Suspense>}/>
  </div>;
}

export function SavePortfolio({requirements,timezone,onSaved,maySources=false,evidenceTarget=null,onPendingChange,workspaceScope}:{requirements:RequirementsRequest;
  timezone:string;onSaved:(r:DraftRecord)=>void;maySources?:boolean;evidenceTarget?:Requirement|null;onPendingChange?:(pending:boolean)=>void;workspaceScope?:WorkspaceScope}) {
  const [policy,setPolicy]=useState(()=>policyForm({...newPolicy(),day_start_minute:requirements.catalog?.policy.day_start_minute??null,night_start_minute:requirements.catalog?.policy.night_start_minute??null}));
  const [title,setTitle]=useState(workspaceScope?'Месячный план ТО':'Общий план ТО'),[reason,setReason]=useState(''),[preview,setPreview]=useState<PortfolioPreview|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [evidence,setEvidence]=useState<EvidenceSelection>([]),[checkingEvidence,setCheckingEvidence]=useState(false);
  const writer=usePlanningSave(api.create,onSaved),parsed=serializePolicyForm(policy),locked=busy||writer.busy||writer.pending;
  useEffect(()=>{onPendingChange?.(writer.busy||writer.pending);},[onPendingChange,writer.busy,writer.pending]);
  useEffect(()=>()=>onPendingChange?.(false),[onPendingChange]);
  const key=useRef(crypto.randomUUID());
  const input=parsed.policy?{kind:'portfolio' as const,requirements,policy:parsed.policy,
    ...(workspaceScope?{workspace_scope:workspaceScope}:{}),...(maySources&&evidence.length?{workbook_evidence:evidence.map(row=>row.claim)}:{})}:null;
  return <section className="space-y-3 rounded-xl border border-line p-4" aria-label="Сохранение общего состава"><h3 className="font-semibold">{workspaceScope?'Сохранить месячный черновик':'Сохранить общий состав в план'}</h3><p className="text-sm text-muted">В новую версию войдут только новые работы всего выбранного состава. Поиск и страница списка не ограничивают план. Выданные и принятые задания сохраняются в сведениях об источнике.</p>
    <fieldset disabled={locked} className="min-w-0 space-y-4"><details><summary>Условия расчёта: полезное время и доступ</summary><div className="mt-3"><PolicyFields value={policy} timezone={timezone} onChange={p=>{setPolicy(p);setPreview(null);setError('');writer.clearError();key.current=crypto.randomUUID();}}/></div></details><p className="text-sm">Неизвестные условия можно уточнить в сохранённом плане. Размещение требует подтверждённых условий и реальных смен сотрудников.</p>
      {maySources&&<EvidenceEditor item={evidenceTarget} selected={evidence} onPending={setCheckingEvidence} onChange={value=>{
        setEvidence(value);setPreview(null);key.current=crypto.randomUUID();
      }}/>}
      <Button variant="secondary" disabled={checkingEvidence||!input} onClick={async()=>{if(locked||checkingEvidence||!input)return;setBusy(true);setError('');writer.clearError();setPreview(null);try{setPreview(await api.preview(input));key.current=crypto.randomUUID();}catch(e){setError(e instanceof Error?e.message:'Не удалось проверить общий план');}finally{setBusy(false);}}}>Проверить общий черновик</Button>
      {preview&&<div className="space-y-3"><p>{preview.total_occurrences} новых работ · {formatPersonHours(preview.total_person_hours)} чел.-ч. Уже выдано или принято: {preview.excluded_occurrences}.</p><ul className="space-y-2 text-sm">{preview.issues.map((x,i)=><li key={i}>{x.message}</li>)}</ul>{preview.total_issues>preview.issues.length&&<p>Показаны первые {preview.issues.length} из {preview.total_issues} замечаний. Полный состав замечаний доступен выше.</p>}
        {!!preview.workbook_evidence?.length&&<EvidenceFacts items={preview.workbook_evidence}/>}
        <label className="block"><FieldCaption>Название общего плана</FieldCaption><Input aria-label="Название общего плана" maxLength={256} value={title} onChange={e=>{setTitle(e.target.value);key.current=crypto.randomUUID();}}/></label><label className="block"><FieldCaption>Основание общего плана</FieldCaption><Textarea aria-label="Основание общего плана" maxLength={2000} value={reason} onChange={e=>{setReason(e.target.value);key.current=crypto.randomUUID();}}/></label>
        <Button disabled={checkingEvidence||!input||!preview.can_save||!title.trim()||!reason.trim()} onClick={async()=>{if(locked||checkingEvidence||!input||!preview.can_save||!title.trim()||!reason.trim())return;setError('');await writer.save(input,preview.input_sha256,key.current,title,reason);}}>{workspaceScope?'Сохранить месячный черновик':'Сохранить общий план'}</Button>
      </div>}
    </fieldset>{writer.pending&&<><Callout>Результат сохранения неизвестен. Поля сохранены и заблокированы; повторяется только исходная команда с прежним ключом.</Callout><Button variant="secondary" disabled={writer.busy} onClick={()=>void writer.retry()}>Повторить ту же попытку сохранения</Button></>}{(error||writer.error)&&<div role="alert"><Callout tone="danger">{error||writer.error}</Callout></div>}
  </section>;
}
