import type {PreparationCandidate, PreparationSourceContext} from '@/shared/api/workbooks';
import {Callout} from '@/shared/ui/Callout';

export function sourceProposal(context:PreparationSourceContext|undefined,field:'operation'|'room'|'kind') {
  const candidates=context?.row.candidates??[];
  const safe=(candidate:PreparationCandidate)=>!candidate.formula&&!candidate.raw_truncated&&!!candidate.value.trim();
  if(field==='operation'&&candidates.some(candidate=>candidate.field==='room'&&candidate.rule==='source_hierarchy_room')) {
    return candidates.find(candidate=>candidate.field==='group'&&candidate.rule==='source_operation_hierarchy'&&safe(candidate))?.value??'';
  }
  return candidates.find(candidate=>candidate.field===field&&safe(candidate))?.value??'';
}

const labels:Partial<Record<PreparationCandidate['field'],string>>={
  operation:'Название строки',group:'Группа / родительская операция',room:'Помещение',
  kind:'Вид ТО',frequency:'Периодичность',duration:'Напечатанное время',norm:'Напечатанная норма',norm_unit:'Единица',
};
export function WorkbookPreparationSource({source}:{source:PreparationSourceContext}) {
  return <section aria-label="Сведения выбранной строки Excel" className="space-y-2">
    <h4 className="font-semibold">Источник · V{source.version} · {source.sheet} · строка {source.row.row}</h4>
    <p className="text-sm text-muted">Предложенные сведения не утверждены. Укажите физическую единицу оборудования; норму труда подтвердите отдельно.</p>
    <details><summary>Проверить исходные сведения</summary><dl className="workbook-preparation__facts">{source.row.candidates?.filter(candidate=>labels[candidate.field]).map((candidate,index)=>
      <div key={index}><dt>{labels[candidate.field]} · {candidate.sheet}!{candidate.range??candidate.address??candidate.column+candidate.row}</dt>
        <dd>{candidate.value||candidate.raw}{candidate.formula?' · формула, требуется сверка':''}
          {candidate.raw_truncated?' · значение усечено, требуется сверка':''}</dd></div>)}</dl>
    <Callout>Сведения Excel предложены для сверки, не утверждены. Название строки или помещения не определяет физическую единицу оборудования.
      Напечатанное время не подтверждает норму труда, длительность или число выполнений.</Callout>
    <p className="break-all text-xs">Книга {source.book_id} · SHA-256 {source.source_sha256}</p></details>
  </section>;
}
