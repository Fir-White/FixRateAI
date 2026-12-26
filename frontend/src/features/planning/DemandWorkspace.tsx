import {useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {draftPlansApi} from '@/shared/api/draftPlans';
import {procurementApi,type DemandLine} from '@/shared/api/procurement';
import type {Role} from '@/shared/types/domain';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {formatDate,formatDateTime,formatPersonHours as formatDecimal} from '@/shared/lib/format';
import {Button} from '@/shared/ui/Button';
import {Card} from '@/shared/ui/Card';
import {FormField,Input,Select} from '@/shared/ui/Form';
import {Callout} from '@/shared/ui/Callout';
import {EmptyState,ErrorState,LoadingState} from '@/shared/ui/States';
import {DemandEditor} from './DemandEditor';
import {DemandPager,DemandSources} from './DemandSources';
import {editDemandForm,newDemandForm} from './procurementForm';
import {useDemandDraft} from './useDemandDraft';
import {ReminderPanel} from './ReminderPanel';
import './demand-workspace.css';

const money=(value:string)=>`${value.replace('.',',')} ₽`;
export function DemandWorkspace({role,scope,mayWrite=role==='chief_engineer'}:{role:Role;scope:string;mayWrite?:boolean}) {
  const [params,setParams]=useSearchParams(),[offset,setOffset]=useState(0),[versionsOffset,setVersionsOffset]=useState(0);
  const [attempt,setAttempt]=useState(0);
  const draft=params.get('draft'),revision=Number(params.get('plan_revision'));
  const selected=draft&&Number.isSafeInteger(revision)&&revision>0;
  const plans=useApiQuery(()=>procurementApi.plans(offset),[offset,attempt],undefined,`demand-plans:${offset}`);
  const versions=useApiQuery(()=>draft?draftPlansApi.versions(draft,versionsOffset):Promise.resolve(null),
    [draft,versionsOffset,attempt],undefined,draft?`demand-versions:${draft}:${versionsOffset}`:undefined);
  const choose=(identity:string,version:number)=>{
    setParams(old=>{const next=new URLSearchParams(old);next.set('draft',identity);next.set('plan_revision',String(version));
      next.delete('source_key');next.delete('demand_offset');return next;});
    setVersionsOffset(0);
  };
  return <div className="demand-workspace space-y-4">
    <Card className="space-y-3" role="region" aria-label="Потребность по версии плана">
      <h2 className="font-semibold">Потребность по версии плана</h2>
      <p className="text-sm text-muted">Выберите конкретную сохранённую версию. Альтернативы не складываются. Это информационная ведомость, не заказ поставщику.</p>
      {plans.status==='loading'&&<LoadingState label="Читаем сохранённые планы…"/>}
      {plans.status==='error'&&<ErrorState description={plans.error} action={<Button variant="secondary" onClick={()=>setAttempt(n=>n+1)}>Повторить список планов</Button>}/>}
      {plans.data&&<><ul className="space-y-2">{plans.data.items.map(plan=><li key={plan.draft_id}>
        <Button variant="secondary" aria-pressed={draft===plan.draft_id&&revision===plan.revision}
          onClick={()=>choose(plan.draft_id,plan.revision)}>{plan.title} · версия {plan.revision} · {formatDate(plan.starts_on)} — {formatDate(plan.ends_on)}</Button>
      </li>)}</ul>{!plans.data.items.length&&<EmptyState title="Сохранённых планов ещё нет" description="Подготовьте месячный план в планировании ТО. Затем выберите его точную версию здесь."/>}
        <DemandPager label="Страницы сохранённых планов" offset={offset} total={plans.data.total} onPage={setOffset}/></>}
      {draft&&<details><summary>Другие версии выбранного плана</summary>
        {versions.status==='loading'&&<LoadingState/>}{versions.status==='error'&&<ErrorState description={versions.error}/>}
        {versions.data&&<><ul className="space-y-2">{versions.data.items.map(plan=><li key={plan.revision}>
          <Button variant="secondary" aria-pressed={plan.revision===revision} onClick={()=>choose(plan.draft_id,plan.revision)}>
            {plan.title} · версия {plan.revision} · {formatDate(plan.created_at)}
          </Button></li>)}</ul><DemandPager label="Страницы версий плана" offset={versionsOffset} total={versions.data.total} onPage={setVersionsOffset}/></>}
      </details>}
      {draft&&!selected&&<Callout tone="danger">В ссылке не указана допустимая версия. Выберите её в списке; последняя версия не подставляется автоматически.</Callout>}
    </Card>
    {selected?<SelectedSheet key={`${scope}:${draft}:${revision}`} scope={`${scope}:${draft}:${revision}`}
      draftId={draft} planRevision={revision} mayWrite={mayWrite}/>:null}
  </div>;
}

function SelectedSheet({scope,draftId,planRevision,mayWrite}:{scope:string;draftId:string;planRevision:number;mayWrite:boolean}) {
  const [params,setParams]=useSearchParams(),[attempt,setAttempt]=useState(0);
  const {value,setValue,warning}=useDemandDraft(scope,draftId,planRevision);
  const [replacement,setReplacement]=useState<DemandLine|'new'|null>(null);
  const groups=params.get('demand_view')==='groups',month=params.get('month')??'';
  const rawOffset=Number(params.get('demand_offset')??0),offset=Number.isSafeInteger(rawOffset)&&rawOffset>=0?rawOffset:0;
  const historyKey=params.get('source_key'),rawHistoryOffset=Number(params.get('history_offset')??0);
  const historyOffset=Number.isSafeInteger(rawHistoryOffset)&&rawHistoryOffset>=0?rawHistoryOffset:0;
  const metadata=useApiQuery(()=>draftPlansApi.overview(draftId,planRevision),[draftId,planRevision],undefined,`demand-plan:${draftId}:${planRevision}`);
  const sheet=useApiQuery(()=>procurementApi.optional(draftId,planRevision,month,offset,groups),
    [draftId,planRevision,month,offset,groups,attempt],undefined,`demand:${draftId}:${planRevision}:${month}:${offset}:${groups}`);
  const history=useApiQuery(()=>historyKey?procurementApi.history(draftId,planRevision,historyKey,historyOffset):Promise.resolve(null),
    [draftId,planRevision,historyKey,historyOffset,attempt],undefined,historyKey?`demand-history:${draftId}:${planRevision}:${historyKey}:${historyOffset}`:undefined);
  const updateParams=(updates:Record<string,string|null>)=>setParams(old=>{
    const next=new URLSearchParams(old);for(const [key,nextValue] of Object.entries(updates))nextValue===null||nextValue===''?next.delete(key):next.set(key,nextValue);return next;
  });
  const revision=metadata.status==='success'&&sheet.status==='success'?(sheet.data?.sheet.revision??0):null;
  const totals=sheet.data?.horizon_totals;
  const apply=(line:DemandLine|'new')=>{
    if(value.attempt)return;
    setValue({form:line==='new'?newDemandForm():editDemandForm(line),attempt:null});setReplacement(null);
  };
  const select=(line:DemandLine|'new')=>{
    if(value.attempt)return;
    if(value.form.source||value.form.item_code||value.form.quantity) setReplacement(line);
    else apply(line);
  };
  return <Card className="space-y-4" role="region" aria-label="Ведомость выбранной версии">
    {metadata.status==='loading'&&<LoadingState label="Проверяем выбранную версию…"/>}
    {metadata.status==='error'&&<ErrorState description={metadata.error}/>}
    {metadata.data&&<><h2 className="font-semibold">{metadata.data.record.title} · версия {planRevision}</h2>
      <p className="text-sm text-muted">{formatDate(metadata.data.record.starts_on)} — {formatDate(metadata.data.record.ends_on)} · ведомость не меняет исходный план</p></>}
    <div className="grid gap-3 sm:grid-cols-2">
      <FormField label="Месяц потребности"><Input type="month" value={month} onChange={e=>updateParams({month:e.target.value,demand_offset:null})}/></FormField>
      <FormField label="Представление ведомости"><Select value={groups?'groups':'lines'} onChange={e=>updateParams({demand_view:e.target.value,demand_offset:null})}>
        <option value="lines">Подтверждённые источники</option><option value="groups">Суммы и количества по номенклатуре</option>
      </Select></FormField>
    </div>
    <div className="flex flex-wrap gap-2"><Button variant="secondary" onClick={()=>setAttempt(n=>n+1)}>Обновить ведомость</Button>
      {month&&<Button variant="secondary" onClick={()=>updateParams({month:null,demand_offset:null})}>Весь горизонт версии</Button>}</div>
    {sheet.status==='loading'&&<LoadingState label="Читаем подтверждённую потребность…"/>}
    {sheet.status==='error'&&<ErrorState description={sheet.error}/>}
    {sheet.status==='success'&&sheet.data===null&&metadata.status==='success'&&<EmptyState title="Потребность этой версии ещё не подтверждена"
      description={mayWrite?'Выберите источник и подтвердите первую позицию. Отсутствующая ведомость — не нулевая потребность.':'Главный инженер ещё не подтвердил ведомость этой версии.'}/>}
    {totals&&metadata.status==='success'&&<section className="space-y-2" aria-label="Итог всего горизонта">
      <h3 className="font-semibold">Весь горизонт версии</h3>
      <p>Известная часть суммы: <strong>{money(totals.known_subtotal)}</strong></p>
      <p>{totals.total_amount===null?`Полный бюджет неизвестен: позиций без цены — ${totals.missing_price_count}.`:`Полная ориентировочная сумма: ${money(totals.total_amount)}.`}</p>
      <p className="text-sm text-muted">Источников: {totals.line_count}. Без даты: {totals.undated_count}. Это ручная оценка в рублях, не финансовое согласование.</p>
      {month&&<p className="text-sm">Фильтр: {month}; источников в месяце и без даты: {sheet.data?.totals.line_count}. Неизвестные даты показаны отдельно и не исключены.</p>}
    </section>}
    {sheet.data&&metadata.status==='success'&&<><div className="demand-table-scroll" tabIndex={0} role="region" aria-label="Таблица потребности">
      <table className="demand-table"><thead><tr><th>Позиция / источник</th><th>Количество</th><th>{groups?'Оценка суммы':'Цена за единицу / основание'}</th><th>{groups?'Месяц потребности':'Потребность / закупка'}</th><th>Действия</th></tr></thead>
        <tbody>{sheet.data.view==='groups'?sheet.data.items.map((row,index)=><tr key={index}>
          <td>{row.item_code} · {row.names.join(', ')}<br/>{row.modification||'Без модификации'}</td><td>{formatDecimal(row.quantity)} {row.unit}</td>
          <td>Известная часть: {money(row.known_subtotal)}<br/>{row.total_amount===null?`Полная сумма неизвестна. Без цены: ${row.missing_price_count}.`:'Цены известны'}</td><td>{row.month??'Дата неизвестна'}</td>
          <td><Button variant="secondary" onClick={()=>updateParams({demand_view:'lines',demand_offset:null})}>Показать источники</Button></td>
        </tr>):sheet.data.items.map(row=><tr key={row.source_key}>
          <td>{row.item_code} · {row.name}<br/>{row.modification||'Без модификации'}<details><summary>Источник и ресурс</summary>
            <p>{row.source_snapshot.equipment.asset_code} · {row.source_snapshot.equipment.name}</p>
            <p>{row.source_snapshot.component?.name??row.source_snapshot.occurrence?.title}</p><p>{row.quantity_basis}</p>
            {row.source_snapshot.component&&<p>Ресурс: {row.source_snapshot.component.resource_basis??'основание неизвестно'}.
              Расчётная дата исчерпания: {row.source_snapshot.component.normative_replacement.due_on?formatDate(row.source_snapshot.component.normative_replacement.due_on):'неизвестна'}.</p>}
          </details></td><td>{formatDecimal(row.quantity)} {row.unit}</td><td>{row.unit_price===null?'Цена неизвестна':money(row.unit_price)}
            {row.price_on&&<p>{formatDate(row.price_on)} · {row.price_basis}</p>}</td>
          <td>{row.needed_on?formatDate(row.needed_on):'Дата потребности неизвестна'}<br/>Закупка: {row.purchase_on?formatDate(row.purchase_on):'дата неизвестна'}</td>
          <td><Button variant="secondary" onClick={()=>updateParams({source_key:row.source_key,history_offset:null})}>История {row.item_code}</Button>
            {mayWrite&&<Button variant="secondary" disabled={!!value.attempt} onClick={()=>select(row)}>Изменить {row.item_code}</Button>}</td>
        </tr>)}</tbody></table></div>
      {!sheet.data.items.length&&<p className="text-sm text-muted">Нет актуальных позиций по выбранному фильтру. Полный итог выше относится ко всей версии.</p>}
      <DemandPager label="Страницы ведомости" offset={offset} total={sheet.data.total} onPage={page=>updateParams({demand_offset:String(page)})}/></>}
    {historyKey&&<section className="space-y-2" role="region" aria-label="История потребности"><h3 className="font-semibold">История потребности</h3>
      {history.status==='loading'&&<LoadingState/>}{history.status==='error'&&<ErrorState description={history.error}/>}
      {history.data&&<><ul className="space-y-3">{history.data.items.map((line,index)=><li key={line.line_version_id}>
        <strong>Редакция позиции {line.line_revision}</strong> · {formatDateTime(line.recorded_at)} · {line.active?'актуальна':'снята'}
        <p>{formatDecimal(line.quantity)} {line.unit} · {line.quantity_basis}</p><p>{line.unit_price===null?'Цена неизвестна':money(line.unit_price)} · {line.price_basis}</p>
        <p>Закупка: {line.purchase_on?formatDate(line.purchase_on):'дата неизвестна'}</p>
        {mayWrite&&historyOffset===0&&index===0&&<Button variant="secondary" disabled={!!value.attempt} onClick={()=>select(line)}>Изменить актуальную редакцию {line.item_code}</Button>}
      </li>)}</ul><DemandPager label="Страницы истории потребности" offset={historyOffset} total={history.data.total}
        onPage={page=>updateParams({history_offset:String(page)})}/></>}
    </section>}
    {sheet.data&&<ReminderPanel scope={scope} mayWrite={mayWrite} sheetId={sheet.data.sheet.sheet_id}
      sheetLabel={`${metadata.data?.record.title??'Выбранный план'} · версия ${planRevision}`}/>}
    {mayWrite&&<><hr className="border-line"/>{warning&&<Callout tone="danger">{warning}</Callout>}
      <Button variant="secondary" disabled={!!value.attempt} onClick={()=>select('new')}>Новая потребность</Button>
      {replacement&&<Callout>В форме есть ввод. Он будет заменён выбранной позицией.
        <div className="flex flex-wrap gap-2"><Button variant="secondary" onClick={()=>setReplacement(null)}>Продолжить черновик</Button>
          <Button disabled={!!value.attempt} onClick={()=>apply(replacement)}>Заменить ввод</Button></div></Callout>}
      <DemandSources draftId={draftId} planRevision={planRevision} disabled={!!value.attempt||revision===null||value.form.identity_key!==null}
        onChoose={(source,label)=>setValue({...value,form:{...value.form,source,source_label:label,confirmed:false}})}/>
    </>}
    <DemandEditor value={value} onChange={setValue} draftId={draftId} planRevision={planRevision} sheetRevision={revision}
      mayWrite={mayWrite} onSaved={()=>setAttempt(n=>n+1)}/>
  </Card>;
}
