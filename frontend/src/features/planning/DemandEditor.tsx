import {useRef,useState} from 'react';
import {ApiError} from '@/shared/api/request';
import {procurementApi,type DemandCommand,type DemandReceipt} from '@/shared/api/procurement';
import {Button} from '@/shared/ui/Button';
import {FormField,Input,Select,Textarea} from '@/shared/ui/Form';
import {Callout} from '@/shared/ui/Callout';
import {editDemandForm,parseDemandForm,type DemandForm} from './procurementForm';

export interface DemandAttempt {draft_id:string;plan_revision:number;body:DemandCommand}
export interface DemandDraft {form:DemandForm;attempt:DemandAttempt|null}
export function DemandEditor({value,onChange,draftId,planRevision,sheetRevision,mayWrite,onSaved}:{
  value:DemandDraft;onChange:(value:DemandDraft)=>void;draftId:string;planRevision:number;
  sheetRevision:number|null;mayWrite:boolean;onSaved:(receipt:DemandReceipt)=>void;
}) {
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState(false);
  const active=useRef(false),parsed=parseDemandForm(value.form),pending=value.attempt!==null;
  const locked=busy||pending||sheetRevision===null;
  const change=<K extends keyof DemandForm>(key:K,next:DemandForm[K])=>{
    if(locked)return;
    setSaved(false);setError('');
    onChange({...value,form:{...value.form,[key]:next,confirmed:key==='confirmed'?next as boolean:false}});
  };
  const execute=async(attempt:DemandAttempt)=>{
    if(active.current||!mayWrite)return;
    active.current=true;setBusy(true);setError('');setSaved(false);
    // Persist the exact body/context before dispatch. A reload during await must
    // restore an uncertain attempt, not create a new key from the visible form.
    onChange({...value,attempt});
    try {
      const receipt=await procurementApi.save(attempt.draft_id,attempt.plan_revision,attempt.body);
      onChange({form:editDemandForm(receipt.line),attempt:null});setSaved(true);onSaved(receipt);
    }catch(failure) {
      const definite=failure instanceof ApiError&&failure.status>=400&&failure.status<500&&failure.status!==408;
      onChange({form:{...value.form,confirmed:false},attempt:pending||!definite?attempt:null});
      setError(failure instanceof Error?failure.message:'Не удалось сохранить потребность');
    }finally {active.current=false;setBusy(false);}
  };
  if(!mayWrite)return <p className="text-sm text-muted">Доступен просмотр ведомости. Подтверждение потребности — действие главного инженера.</p>;
  const field=(key:keyof DemandForm,label:string,options:{date?:boolean;max?:number;decimal?:boolean;hint?:string}={})=>
    <FormField label={label} htmlFor={`demand-${key}`} hint={options.hint}>
      <Input id={`demand-${key}`} aria-label={label} type={options.date?'date':'text'}
        disabled={value.form.identity_key!==null&&['item_code','modification','unit'].includes(key)}
        inputMode={options.decimal?'decimal':undefined} maxLength={options.max??2000}
        value={String(value.form[key])} onChange={event=>change(key,event.target.value as never)}/>
    </FormField>;
  return <form className="space-y-4" onSubmit={event=>{
    event.preventDefault();
    if(locked||!parsed.facts||sheetRevision===null)return;
    void execute({draft_id:draftId,plan_revision:planRevision,
      body:{...parsed.facts,expected_sheet_revision:sheetRevision,idempotency_key:crypto.randomUUID()}});
  }}>
    <h3 className="font-semibold">Подтвердить позицию</h3>
    <p className="text-sm">{value.form.source_label||'Сначала выберите источник ниже.'}</p>
    <p className="text-sm text-muted">Количество — полное для этого источника, не добавка к прошлому. Сохранение не меняет ППР и не оформляет заказ поставщику.</p>
    {value.form.identity_key!==null&&<Callout>Изменяется существующая позиция. Её источник, код, модификация и единица зафиксированы.
      Для другой позиции выберите «Новая потребность». Ошибочную прежнюю потребность можно снять с актуальности, сохранив историю.</Callout>}
    {sheetRevision===null&&<Callout>Актуальная редакция ведомости не прочитана. Ввод сохранён; новая запись недоступна до успешного чтения.</Callout>}
    <fieldset disabled={locked} className="min-w-0 grid gap-4 sm:grid-cols-2">
      <legend className="sr-only">Данные потребности</legend>
      {field('item_code','Код номенклатуры',{max:128})}
      {field('name','Наименование',{max:256})}
      {field('modification','Модификация',{max:128,hint:'Пусто — явно без модификации.'})}
      {field('unit','Единица количества',{max:32})}
      {field('quantity','Количество',{decimal:true})}
      {field('needed_on','Дата потребности',{date:true,hint:'Неизвестная дата остаётся пустой; она не берётся из названия работы.'})}
      <FormField label="Основание количества" htmlFor="demand-quantity_basis" className="sm:col-span-2">
        <Textarea id="demand-quantity_basis" aria-label="Основание количества" value={value.form.quantity_basis}
          maxLength={2000} onChange={event=>change('quantity_basis',event.target.value)}/>
      </FormField>
      <label className="sm:col-span-2 text-sm flex gap-2 items-center"><input type="checkbox" checked={value.form.price_known}
        onChange={event=>change('price_known',event.target.checked)}/>Цена известна, ввожу ручную оценку в рублях</label>
      {value.form.price_known?<>{field('unit_price','Цена за единицу, ₽',{decimal:true})}
        {field('price_on','Дата цены',{date:true})}{field('price_basis','Основание цены',{max:2000})}</>
        :<p className="text-sm text-muted sm:col-span-2">Цена неизвестна. Позиция сохранится, но полный бюджет не будет рассчитан.</p>}
      {field('lead_time_months','Срок поставки, календарных месяцев',{hint:'Явное целое число; пусто — неизвестно. 1 месяц можно ввести как ориентир, а не общую норму.'})}
      {field('purchase_day','День месяца закупки',{hint:'Для расчётной даты нужны дата потребности, срок поставки и правило конца месяца.'})}
      <FormField label="Правило конца месяца" htmlFor="demand-month_end_rule">
        <Select id="demand-month_end_rule" aria-label="Правило конца месяца" value={value.form.month_end_rule}
          onChange={event=>change('month_end_rule',event.target.value as DemandForm['month_end_rule'])}>
          <option value="">Не указано</option><option value="clip">Последний день, если числа нет</option>
          <option value="same_day">Только указанное число</option>
        </Select>
      </FormField>
      <label className="text-sm flex gap-2 items-center"><input type="checkbox" checked={value.form.active}
        onChange={event=>change('active',event.target.checked)}/>Потребность актуальна (снятие сохраняет историю)</label>
      <label className="sm:col-span-2 text-sm flex gap-2 items-start"><input id="demand-confirmed" type="checkbox"
        checked={value.form.confirmed} onChange={event=>change('confirmed',event.target.checked)}/>
        Подтверждаю источник, количество и сохранение ведомости без изменения ППР</label>
    </fieldset>
    {value.form.confirmed&&Object.keys(parsed.errors).length>0&&<Callout tone="danger"><p>Проверьте поля:</p>
      <ul>{Object.entries(parsed.errors).map(([key,message])=><li key={key}><a href={`#demand-${key}`}>{message}</a></li>)}</ul>
    </Callout>}
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout><p className="text-sm">Ввод не удалён. При конфликте перечитайте ведомость и подтвердите изменение заново.</p></div>}
    {pending&&<><Callout>Результат предыдущей записи требует проверки. Данные заблокированы; повторяется только исходная потребность с прежним ключом.</Callout>
      <Button type="button" variant="secondary" disabled={busy} onClick={()=>value.attempt&&void execute(value.attempt)}>Повторить ту же потребность</Button></>}
    {saved&&<p role="status" aria-label="Результат подтверждения потребности">Потребность сохранена. ППР и наряды не изменены.</p>}
    <Button type="submit" disabled={locked||!parsed.facts}>{busy?'Сохранение…':'Подтвердить потребность'}</Button>
  </form>;
}
