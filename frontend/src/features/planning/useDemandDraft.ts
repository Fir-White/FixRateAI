import {useState} from 'react';
import type {DemandDraft} from './DemandEditor';
import {newDemandForm,parseDemandForm} from './procurementForm';
import type {DemandCommand} from '@/shared/api/procurement';

const uuid=(value:unknown)=>typeof value==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
function sameWire(left:unknown,right:unknown):boolean {
  if(left===right)return true;
  if(!left||!right||typeof left!=='object'||typeof right!=='object')return false;
  const a=left as Record<string,unknown>,b=right as Record<string,unknown>;
  return Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(key=>key in b&&sameWire(a[key],b[key]));
}
const validSource=(source:unknown):boolean=>{
  if(source===null)return true;
  if(!source||typeof source!=='object')return false;
  const row=source as Record<string,unknown>;
  return row.kind==='component'&&uuid(row.component_id)&&(row.occurrence_id==null||uuid(row.occurrence_id))
      &&Object.keys(row).every(key=>['kind','component_id','occurrence_id'].includes(key))
    ||row.kind==='occurrence'&&uuid(row.occurrence_id)&&uuid(row.equipment_id)
      &&Object.keys(row).every(key=>['kind','occurrence_id','equipment_id'].includes(key));
};
function validCommand(body:DemandCommand) {
  if(!body.source||!validSource(body.source)||!uuid(body.idempotency_key)
    ||!Number.isSafeInteger(body.expected_sheet_revision)||body.expected_sheet_revision<0||typeof body.active!=='boolean')return false;
  const strings=['item_code','modification','unit','name','quantity','quantity_basis'] as const;
  if(!strings.every(key=>typeof body[key]==='string'))return false;
  if(!['needed_on','unit_price','price_basis','price_on'].every(key=>body[key as keyof DemandCommand]===null||typeof body[key as keyof DemandCommand]==='string'))return false;
  if(body.unit_price===null&&(body.price_basis!==null||body.price_on!==null))return false;
  if(body.lead_time_months!==null&&(!Number.isSafeInteger(body.lead_time_months)||body.lead_time_months<0||body.lead_time_months>1200))return false;
  if(body.purchase_day!==null&&(!body.purchase_day||!Number.isSafeInteger(body.purchase_day.day)
    ||!['clip','same_day'].includes(body.purchase_day.month_end_rule)||Object.keys(body.purchase_day).length!==2))return false;
  const form={...newDemandForm(),...Object.fromEntries(strings.map(key=>[key,body[key]])),source:body.source,active:body.active,
    needed_on:body.needed_on??'',price_known:body.unit_price!==null,unit_price:body.unit_price??'',price_basis:body.price_basis??'',
    price_on:body.price_on??'',lead_time_months:body.lead_time_months===null?'':String(body.lead_time_months),
    purchase_day:body.purchase_day?String(body.purchase_day.day):'',month_end_rule:body.purchase_day?.month_end_rule??'' as const,confirmed:true};
  const facts=parseDemandForm(form).facts;
  if(!facts)return false;
  const {expected_sheet_revision:_revision,idempotency_key:_key,...wireFacts}=body;
  // Checking a normalized UI form is insufficient: retry never rewrites body.
  // Empty dates or decimal commas in a corrupted snapshot must be rejected.
  return sameWire(facts,wireFacts);
}
function valid(value:unknown,draft:string,revision:number):value is DemandDraft {
  if(!value||typeof value!=='object')return false;
  const row=value as DemandDraft,blank=newDemandForm();
  if(!row.form||typeof row.form!=='object'||!validSource(row.form.source))return false;
  if(!Object.keys(blank).every(key=>key==='source'||key==='identity_key'||typeof row.form[key as keyof typeof blank]===typeof blank[key as keyof typeof blank]))return false;
  if(row.form.identity_key!==null&&typeof row.form.identity_key!=='string')return false;
  if(!['','clip','same_day'].includes(row.form.month_end_rule))return false;
  if(row.attempt===null)return true;
  const attempt=row.attempt,body=attempt?.body;
  return !!attempt&&attempt.draft_id===draft&&attempt.plan_revision===revision&&!!body
    &&typeof body==='object'&&validCommand(body);
}
export function useDemandDraft(scope:string,draftId:string,revision:number) {
  const key=`fixrate.demand-draft.v1:${scope}`;
  const [stored]=useState<{value:DemandDraft;warning:string}>(()=>{
    const fallback:DemandDraft={form:newDemandForm(),attempt:null};
    try {
      const raw=sessionStorage.getItem(key);
      if(raw&&raw.length<=64000) {
        const stored:unknown=JSON.parse(raw);
        // Adding a conservative identity lock must not discard an older pending
        // body/key. Such an attempt is still retried byte-for-byte after upgrade.
        if(stored&&typeof stored==='object'&&'form' in stored&&stored.form&&typeof stored.form==='object'&&!('identity_key' in stored.form))
          Object.assign(stored.form,{identity_key:'restored-identity'});
        if(valid(stored,draftId,revision))return {value:stored,warning:''};
      }
      return {value:fallback,warning:raw?'Локальный черновик повреждён. Проверьте актуальную ведомость перед новым подтверждением.':''};
    }catch{return {value:fallback,warning:'Локальный черновик недоступен. Не обновляйте страницу до сохранения на сервере.'};}
  });
  const [warning,setWarning]=useState(stored.warning),[value,setState]=useState(stored.value);
  const setValue=(next:DemandDraft)=>{
    // Session-only business draft, explicitly scoped by user/site/role/plan.
    // This is not the preferences/localStorage cache or proof of a server write.
    try {sessionStorage.setItem(key,JSON.stringify(next));setWarning('');}
    catch {setWarning('Локальный черновик не сохранён в браузере. Не обновляйте страницу до сохранения на сервере.');}
    setState(next);
  };
  return {value,setValue,warning};
}
