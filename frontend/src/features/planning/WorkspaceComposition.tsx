import {lazy,Suspense,useCallback,useRef,useState} from 'react';
import {planningWorkspacesApi as api,type PlanningPreparation,type WorkspaceCompositionPreview} from '@/shared/api/planningWorkspaces';
import {formatPersonHours} from '@/shared/lib/format';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {LoadingState} from '@/shared/ui/States';
import {PlanningPages} from './PlanningChoices';
const RequirementCard=lazy(()=>import('./RequirementsPanel').then(module=>({default:module.RequirementCard})));
const SavePortfolio=lazy(()=>import('./PortfolioPlans').then(module=>({default:module.SavePortfolio})));

export function WorkspaceComposition({record,disabled,onSaved,onPendingChange}:{record:PlanningPreparation;disabled:boolean;onSaved:()=>void;onPendingChange:(pending:boolean)=>void}) {
  const [result,setResult]=useState<WorkspaceCompositionPreview|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [saving,setSaving]=useState(false);
  const reportPending=useCallback((pending:boolean)=>{setSaving(pending);onPendingChange(pending);},[onPendingChange]);
  const [offset,setOffset]=useState(0),[issueOffset,setIssueOffset]=useState(0);
  const generation=useRef(0);
  async function check(next=0,issues=0,reset=false) {
    if(busy||disabled||saving)return;
    const sequence=++generation.current;
    setBusy(true);setError('');
    try {
      const value=await api.composition(record.workspace_id,{expected_revision:record.revision,offset:next,issue_offset:issues,
        ...(!reset&&result?{expected_scope_sha256:result.scope_sha256}:{})});
      if(sequence===generation.current){setResult(value);setOffset(next);setIssueOffset(issues);}
    } catch(reason){if(sequence===generation.current){setError(reason instanceof Error?reason.message:'Не удалось проверить состав');setResult(null);}}
    finally {if(sequence===generation.current)setBusy(false);}
  }
  if(record.intent!=='calculate')return <Callout>Выбрано перенесение готового расписания. Проверка нормативного месячного состава не переносит исходные размещения.</Callout>;
  const summary=result?.requirements_preview.summary;
  return <section className="space-y-3" aria-label="Месячный состав подготовки">
    <h3 className="font-semibold">Обязательные работы за выбранный месяц</h3>
    <p className="text-sm text-muted">Сервер проверит все сохранённые строки, действующие привязки и редакции. Посторонние регламенты объекта не добавляются.</p>
    <Button disabled={busy||disabled||saving} onClick={()=>void check(0,0,true)}>{busy?'Проверяем состав…':'Проверить выбранный состав'}</Button>
    {disabled&&<p className="text-sm">Сначала сохраните сведения и выбор источников.</p>}
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
    {result&&summary&&<div className="space-y-3">
      <p>Выбрано строк: {result.selected_rows_count}. Уникальных привязок: {result.unique_binding_count}.</p>
      <p>Месяц: {result.requirements_input.starts_on} — {result.requirements_input.ends_on}. Рассчитано по подтверждённым регламентам, не перенесено из Excel.</p>
      <p>Обязательных работ: {summary.total}. Известно {formatPersonHours(summary.known_person_hours)} чел.-ч{summary.total_person_hours===null?' — сумма неполная.':'.'}</p>
      <p>Нужно запланировать: {summary.state_counts.new??0} · Задание уже создано: {summary.state_counts.existing??0} · Выполнено и принято: {summary.state_counts.fulfilled??0} · Нужна проверка: {summary.state_counts.review??0}</p>
      {!summary.total&&<Callout>В выбранном месяце обязательных работ нет. Это не результат размещения и не сохранение плана.</Callout>}
      {result.requirements_preview.total_issues>0&&<section aria-label="Замечания месячного состава" className="space-y-2">
        {result.requirements_preview.issues.map((issue,index)=><Callout key={index}>{issue.source_label&&`${issue.source_label}: `}{issue.message}</Callout>)}
        <PlanningPages offset={issueOffset} total={result.requirements_preview.total_issues} onPage={value=>void check(offset,value)}/>
      </section>}
      <Suspense fallback={<LoadingState/>}><ul className="space-y-3" aria-label="Работы выбранного месяца">
        {result.requirements_preview.items.map(item=><li key={item.requirement_id}><RequirementCard value={item} mayViewTasks={false}/></li>)}
      </ul></Suspense>
      <PlanningPages offset={offset} total={result.requirements_preview.total} onPage={value=>void check(value,issueOffset)}/>
      {result.can_continue&&(summary.state_counts.new??0)>0&&<fieldset disabled={disabled}>
        <Suspense fallback={<LoadingState/>}><SavePortfolio requirements={result.requirements_input} timezone={record.timezone}
          workspaceScope={{workspace_id:record.workspace_id,expected_revision:record.revision,scope_sha256:result.scope_sha256}}
          onSaved={onSaved} onPendingChange={reportPending}/></Suspense>
      </fieldset>}
      <Callout>Проверен состав обязательств. Распределение по сменам, сохранение месячного плана и выпуск — отдельные действия; календарь и наряды не изменены.</Callout>
    </div>}
  </section>;
}
