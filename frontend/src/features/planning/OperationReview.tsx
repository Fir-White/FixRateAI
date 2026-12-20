import {useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {workbooks,type SaveWorkbookCells} from '@/shared/api/workbooks';
import {requirementsApi} from '@/shared/api/requirements';
import {Button} from '@/shared/ui/Button';
import {RowClarification} from './ClarificationsPanel';
import type {Calendar,Work} from './SourceCalendar';

type Source={book_id:string;version:number};
const labels:Record<string,string>={
  duration:'Требуется указать длительность',frequency:'Требуется уточнить периодичность',
  calendar:'Требуется уточнить календарную привязку',conflict:'Обнаружено противоречие',
  unrecognized:'Не удалось распознать',unmarked:'Не отмечены на выбранный месяц',
};
const ranges=(op:Work)=>op.windows?.map(([a,b])=>a===b?String(a):`${a}–${b}`).join(', ');
const errorMessage=(e:unknown)=>e instanceof Error?e.message:'Не удалось получить ответ сервера';

const markLabel=(value:string)=>{
  const low=value.replace(/\s+/g,' ').trim().toLowerCase();
  if(low==='день ночь')return 'д/н';
  if(low==='день')return 'д';
  if(low==='ночь')return 'н';
  if(low==='одно окно')return 'окно';
  return value.replace(/\s+/g,' ').trim();
};

export function PendingWindows({plan}:{plan:Calendar}){
  const works=plan.excluded.filter(o=>o.readiness?.calendar==='explicit'&&o.windows?.length&&!o.minutes);
  const days=plan.fields?.days??[];
  if(!works.length)return null;
  return <section className="min-w-0 space-y-2 rounded-xl border border-line p-4 text-sm">
    <h3 className="font-semibold">Исходный календарь отметок · {works.length} работ без длительности</h3>
    <p className="text-muted">В нагрузку и назначения эти работы пока не включены. Отметки книги сохранены как есть; длительность можно указать на вкладке «Работы».</p>
    {days.length>0?<details open={works.length<=60} className="min-w-0">
      <summary className="cursor-pointer font-medium">Календарь отметок по дням · {days.length} дн.</summary>
      <div className="mt-2 max-h-[36rem] overflow-auto rounded-lg border border-line">
        <table className="min-w-max border-collapse text-xs">
          <thead><tr>
            <th className="sticky left-0 z-10 bg-canvas-soft px-2 py-1 text-left font-semibold">Работа</th>
            {days.map((_,i)=><th key={i} className="min-w-9 border-l border-line/60 px-1 py-1 text-center font-medium">{i+1}</th>)}
          </tr></thead>
          <tbody>
            {works.map(o=>{
              const byColumn=new Map((o.marks??[]).map(m=>[m.column,markLabel(m.value)]));
              return <tr key={`${o.sheet??plan.source}:${o.row}`} className="border-t border-line/60">
                <th scope="row" className="sticky left-0 z-10 max-w-64 bg-canvas-soft px-2 py-1 text-left font-normal">
                  <span className="block truncate" title={o.title}>{o.row}. {o.title}</span>
                  <span className="block text-[10px] text-muted">{[o.kind,o.frequency].filter(Boolean).join(' · ')}</span>
                </th>
                {days.map((col,i)=><td key={i} className="border-l border-line/60 px-1 py-1 text-center">
                  {byColumn.get(col)??''}
                </td>)}
              </tr>;
            })}
          </tbody>
        </table>
      </div>
    </details>:works.map(o=><p key={o.row}><strong className="text-accent">{ranges(o)} · {plan.month}</strong> · {o.title}</p>)}
  </section>;
}

function NormativeCheck({work,plan}:{work:Work;plan:Calendar}){
  const [result,setResult]=useState('');
  async function check(){
    if(!work.binding_ids?.length){
      setResult('Для работы нет привязанного опубликованного регламента на этот месяц. Нужна календарная опора или подтверждённая история выполнения.');
      return;
    }
    setResult('Проверяем…');
    try{
      const data=await requirementsApi.preview({starts_on:plan.days[0].date,ends_on:plan.days[plan.days.length-1].date,
        binding_ids:work.binding_ids,include_regulations:true,catalog:null});
      setResult(`Обязательств за месяц: ${data.total}. ${data.items.map(i=>`${i.earliest_date} — ${i.due_date}`).join('; ')} ${data.issues.map(i=>i.message).join(' ')}${data.total>25||data.total_issues>25?' Показаны первые 25.':''}`);
    }catch(e){setResult(errorMessage(e));}
  }
  return <div><button className="py-1 text-accent underline" type="button" onClick={()=>void check()}>Проверить по регламенту</button>
    {result&&<p role="status">{result}</p>}</div>;
}

function Clarify({plan,source,rows,issue}:{plan:Calendar;source:Source;rows:Work[];issue:string}){
  const [,navigate]=useSearchParams();
  const [selected,select]=useState<number[]>([]);
  const [duration,setDuration]=useState('');
  const [frequency,setFrequency]=useState('');
  const [day,setDay]=useState('');
  const [windowConfirmed,confirmWindow]=useState(false);
  const [preview,setPreview]=useState<{command:SaveWorkbookCells;analysis:string}>();
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState('');
  const fields=plan.fields;
  const eligible=rows.filter(o=>o.end===o.row&&(!o.sheet||o.sheet===plan.source));
  if(!fields||!eligible.length||!['duration','frequency','calendar','unmarked'].includes(issue))return null;
  const chosen=eligible.filter(o=>selected.includes(o.row));
  const canDate=chosen.every(o=>!o.marks?.length);
  const needsFrequency=chosen.every(o=>!o.frequency||o.reason==='Уточните смысл диапазона');
  const canTime=chosen.every(o=>!o.minutes);
  const canConfirm=chosen.length>0&&chosen.every(o=>o.reason==='Уточните смысл диапазона'&&o.windows?.length===1);
  function prepare(){
    fail('');
    const minutes=Number(duration.replace(',','.'));
    if(duration&&canTime&&(!Number.isFinite(minutes)||minutes<=0||minutes>9999)){
      fail('Введите длительность от 0 до 9999 минут, больше нуля.');return;
    }
    if(day&&canDate&&(!Number.isInteger(+day)||+day<1||+day>fields!.days.length)){
      fail('Укажите существующее число месяца.');return;
    }
    const edits=chosen.map(o=>{
      const values:Record<string,string>={};
      if(canTime&&duration)values[fields!.duration]=String(fields!.unit==='minutes'?minutes:Number((minutes/60).toFixed(12)));
      if(canConfirm&&windowConfirmed){
        for(const mark of o.marks??[])values[mark.column]='одно окно';
      }else if(needsFrequency&&frequency&&fields!.frequency)values[fields!.frequency]=frequency;
      if(canDate&&day&&o.kind)values[fields!.days[+day-1]]=o.kind;
      return {row:o.row,values,registry_revision:null};
    });
    if(!edits.length||edits.some(e=>!Object.keys(e.values).length)){fail('Выберите строки и укажите уточнение.');return;}
    setPreview({command:{sheet:plan.source,request_id:crypto.randomUUID(),reason:'Уточнение исходного графика ТО',edits,added:[]},analysis:crypto.randomUUID()});
  }
  async function save(){
    if(!preview||busy)return;
    setBusy(true);fail('');
    try{
      const {workbook}=await workbooks.saveCells(source.book_id,source.version,preview.command,true);
      const next=await request<{analysis_id:string}>('/api/v1/maintenance/document-analyses/existing',{method:'POST',body:JSON.stringify({
        book_id:workbook.book_id,version:workbook.version,source_sha256:workbook.sha256,request_id:preview.analysis,
        include_analysis:true,external_consent:false})});
      navigate({analysis:next.analysis_id,mode:'documents'});
    }catch(e){fail(errorMessage(e));}finally{setBusy(false);}
  }
  const input='block w-full rounded-lg border border-line bg-canvas-soft p-2';
  return <div className="space-y-3 rounded-xl border border-line p-3 text-sm">
    <fieldset disabled={!!preview||busy} className="space-y-2">
      <legend className="font-semibold">Уточнить одну или несколько работ</legend>
      <label className="block"><input type="checkbox" checked={selected.length===eligible.length}
        onChange={e=>select(e.target.checked?eligible.map(o=>o.row):[])}/> Выбрать все · {eligible.length}</label>
      {(() => {
        const groups = new Map<string, number[]>();
        for (const o of eligible) {
          const key = [o.frequency || 'Без периодичности', o.kind || 'Без вида ТО'].join(' · ');
          groups.set(key, [...(groups.get(key) || []), o.row]);
        }
        if (groups.size < 2) return null;
        return <div className="flex flex-wrap gap-1.5" aria-label="Быстрый выбор однотипных работ">
          {[...groups.entries()].map(([label, rows]) => <button key={label} type="button"
            className="rounded-lg border border-line px-2 py-1 text-xs hover:border-accent"
            onClick={() => select(rows)}>{label} · {rows.length}</button>)}
        </div>;
      })()}
      <div className="max-h-52 space-y-2 overflow-auto">{eligible.map(o=><label key={o.row} className="block">
        <input type="checkbox" checked={selected.includes(o.row)} onChange={e=>select(e.target.checked?[...selected,o.row]:selected.filter(n=>n!==o.row))}/>
        {' '}{o.row} · {o.title} {ranges(o)&&`· дни ${ranges(o)}`}
      </label>)}</div>
      {!!chosen.length&&<div className="grid gap-3 md:grid-cols-3">
        {canTime&&<label>Длительность, мин<input className={input} inputMode="decimal" value={duration} onChange={e=>setDuration(e.target.value)}/></label>}
        {needsFrequency&&fields.frequency&&!(canConfirm&&windowConfirmed)&&<label>Периодичность<select className={input} value={frequency} onChange={e=>setFrequency(e.target.value)}>
          <option value="">Без изменения</option>{['1/сутки','1/нед','1/мес','1/кв','1/год','2/год'].map(f=><option key={f}>{f}</option>)}
        </select></label>}
        {canDate&&<label>Число месяца<input className={input} inputMode="numeric" value={day} onChange={e=>setDay(e.target.value)}/></label>}
      </div>}
      {canConfirm&&<label className="block"><input type="checkbox" checked={windowConfirmed} onChange={e=>confirmWindow(e.target.checked)}/> Подтверждаю одно выполнение в диапазоне. В новой версии отметки заменятся на «одно окно», периодичность сохранится.</label>}
    </fieldset>
    {!preview?<Button disabled={!chosen.length} onClick={prepare}>Предпросмотр изменений</Button>:<>
      <p>Новая версия листа «{plan.source}» · строк: {chosen.length}. Локальный пересчёт без выпуска нарядов.</p>
      {preview.command.edits.map((edit,i)=><p key={edit.row}>{chosen[i].title} · {Object.entries(edit.values).map(([col,v])=>`${col}${edit.row} → ${v}${col===fields.duration?(fields.unit==='hours'?' ч':' мин'):''}`).join(', ')}</p>)}
      <div className="flex flex-wrap gap-2"><Button disabled={busy} onClick={()=>void save()}>Сохранить и пересчитать</Button>
        <Button variant="secondary" disabled={busy} onClick={()=>setPreview(undefined)}>Изменить</Button></div>
    </>}
    {error&&<p role="alert">{error}</p>}
  </div>;
}

export function OperationReview({plan,source,open,path,onClarified}:{plan:Calendar;source?:Source;open:(row:number,sheet?:string,column?:string)=>void;path?:string;onClarified?:()=>void}){
  const all=[...plan.tasks,...plan.excluded];
  return <section className="space-y-3">
    <p className="text-sm">Всего операций: {all.length} · Без длительности: {all.filter(o=>!o.minutes).length}. Одна работа может требовать нескольких уточнений.</p>
    {Object.entries(labels).map(([issue,label])=>{
      const rows=all.filter(o=>(!o.sheet||o.sheet===plan.source)&&o.issues?.includes(issue));
      if(!rows.length)return null;
      return <details key={issue} className="space-y-3 rounded-xl border border-line p-4" open={issue==='duration'}>
        <summary className="cursor-pointer font-semibold">{label} · {rows.length}</summary>
        {issue==='unmarked'&&<p className="text-sm text-muted">В исходном расписании за {plan.month} нет отметок. Срок по регламенту проверяется отдельно.</p>}
        {source&&<Clarify plan={plan} source={source} rows={rows} issue={issue}/>}
        {rows.map(o=><article key={o.row} className="space-y-1 border-t border-line pt-3 text-sm [overflow-wrap:anywhere]">
          <strong>{o.title||'Без названия'}</strong>
          {o.section&&<p className="text-muted">{o.section_cell} · {o.section}</p>}
          <p>{o.kind} {o.normalized_kind&&o.kind!==o.normalized_kind&&`(${o.normalized_kind})`} · {o.frequency||'Нет периодичности'} · {o.minutes?`${o.minutes} мин`:'Нет длительности'}{o.crew?` · исполнителей: ${o.crew}`:''}</p>
          {o.windows?.length?<p>Дни: {ranges(o)} · {o.marks?.[0]?.column}{o.row}–{o.marks?.at(-1)?.column}{o.row}</p>:null}
          {o.overload&&<p className="text-amber-200">Возможная перегрузка: {o.overload.minutes} мин в день при фонде {o.overload.capacity} мин ({o.overload.percent}%, дефицит {o.overload.deficit} мин).</p>}
          {o.frequency_check&&!o.frequency_check.matches&&o.frequency_check.expected&&<p className="text-amber-200">Ожидалось {o.frequency_check.expected[0]}–{o.frequency_check.expected[1]} выполнений, в книге — {o.frequency_check.actual}.</p>}
          {o.aggregated_norm&&<p className="text-sky-200">Норматив родителя совпал с суммой дочерних и учтён один раз.</p>}
          {issue!=='unmarked'&&<p>{o.reason}</p>}
          {issue==='unmarked'&&<NormativeCheck work={o} plan={plan}/>}
          <button type="button" className="py-1 text-accent underline" onClick={()=>open(o.row,o.sheet??plan.source,o.title_cell?.match(/^[A-Za-z]+/)?.[0])}>Открыть строку {o.row} в таблице</button>
          {path&&onClarified&&<RowClarification calendar={plan} path={path} row={o.row} sheet={o.sheet??plan.source} onResolved={onClarified}/>}
        </article>)}
      </details>;
    })}
  </section>;
}
