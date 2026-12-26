import type { CatalogPreview } from '@/shared/api/catalogImports';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';

const readinessLabels:Record<string,string>={
  NEEDS_SEMANTICS:'Уточнить смысл отметок',
  NEEDS_DURATION:'Подтвердить норму времени',
  NEEDS_ASSET_BINDING:'Указать оборудование',
  NEEDS_POLICY:'Подтвердить правила планирования',
};

export function WorkbookPlanningReview({result,version,mayPlan,busy,hasEdits,onPlan}:{
  result:CatalogPreview; version:number; mayPlan:boolean; busy:boolean; hasEdits:boolean; onPlan:()=>void;
}) {
  const summary=result.summary;
  const groups=new Map(result.groups.map(group=>[group.id,group.title]));
  return <section className="workbook-review" aria-labelledby="workbook-review-title">
    <header className="grid gap-1">
      <h3 id="workbook-review-title" className="font-semibold">Результаты проверки для ППР</h3>
      <p className="text-sm text-muted">Проверена сохранённая версия {version}. Понадобится подтвердить смысл отметок, оборудование и нормы времени.</p>
    </header>
    <dl className="workbook-review__facts">
      <div><dt>Распознано операций</dt><dd>{summary.operation_count}</dd></div>
      <div><dt>Отметок в файле</dt><dd>{summary.mark_count}</dd></div>
      <div><dt>Операций без указанных норм</dt><dd>{summary.empty_duration_count}</dd></div>
    </dl>
    {Object.keys(summary.readiness_counts).length>0&&<ul className="grid gap-1 text-sm text-ink-soft" aria-label="Сведения к уточнению">
      {Object.entries(summary.readiness_counts).map(([flag,count])=><li key={flag}>{readinessLabels[flag]??flag} · {count}</li>)}
    </ul>}
    {result.issues.length>0&&<details className="workbook-review__details">
      <summary>Замечания к исходным данным ({summary.issue_count})</summary>
      <ul className="mt-3 space-y-2 text-sm">
        {result.issues.map((issue,index)=><li key={index}><strong>{issue.sheet}!{issue.cell}</strong> · {issue.message}</li>)}
      </ul>
    </details>}
    {result.operations.length>0&&<details className="workbook-review__details">
      <summary>Распознанные операции</summary>
      {result.operations.length<result.total&&<p className="mt-2 text-xs text-muted">Показаны {result.operations.length} из {result.total}. Полный список доступен в подготовке ППР.</p>}
      <ul className="mt-3 grid gap-2 text-sm">
        {result.operations.map(operation=><li key={operation.row} className="workbook-review__operation">
          <strong>{operation.code} · {operation.title}</strong>
          <small className="block text-muted">
            {[operation.group_id&&groups.get(operation.group_id),operation.maintenance_type,operation.frequency_raw,'строка '+operation.row].filter(Boolean).join(' · ')}
          </small>
        </li>)}
      </ul>
    </details>}
    {hasEdits&&<Callout tone="warning">Сохраните изменения и проверьте новую версию перед подготовкой ППР.</Callout>}
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-sm text-muted">Следующий шаг — уточнить исходные данные и сформировать черновик графика.</p>
      {mayPlan&&<Button disabled={busy||hasEdits||!result.can_save_draft} onClick={onPlan}>{busy?'Открываем подготовку…':'Перейти к подготовке ППР'}</Button>}
    </div>
  </section>;
}
