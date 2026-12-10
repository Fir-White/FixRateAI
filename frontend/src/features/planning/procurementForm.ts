import type {DemandFacts,DemandLine,DemandSource} from '@/shared/api/procurement';

export interface DemandForm {
  identity_key:string|null;
  source:DemandSource|null;source_label:string;
  item_code:string;modification:string;unit:string;name:string;quantity:string;quantity_basis:string;
  needed_on:string;price_known:boolean;unit_price:string;price_basis:string;price_on:string;
  lead_time_months:string;purchase_day:string;month_end_rule:''|'clip'|'same_day';active:boolean;confirmed:boolean;
}
export const newDemandForm=():DemandForm=>({identity_key:null,source:null,source_label:'',item_code:'',modification:'',unit:'',name:'',
  quantity:'',quantity_basis:'',needed_on:'',price_known:false,unit_price:'',price_basis:'',price_on:'',
  lead_time_months:'',purchase_day:'',month_end_rule:'',active:true,confirmed:false});

export function editDemandForm(line:DemandLine):DemandForm {
  const facts=line.source_snapshot;
  return {...newDemandForm(),identity_key:line.source_key,...Object.fromEntries(['item_code','modification','unit','name','quantity','quantity_basis']
    .map(key=>[key,line[key as keyof DemandLine]])),source:line.source,
    source_label:`${facts.equipment.asset_code} · ${facts.equipment.name} / ${facts.component?.name??facts.occurrence?.title??'Источник'}`,
    needed_on:line.needed_on??'',price_known:line.unit_price!==null,unit_price:line.unit_price??'',
    price_basis:line.price_basis??'',price_on:line.price_on??'',lead_time_months:line.lead_time_months===null?'':String(line.lead_time_months),
    purchase_day:line.purchase_day?String(line.purchase_day.day):'',month_end_rule:line.purchase_day?.month_end_rule??'',active:line.active};
}
const dateValid=(value:string)=>!value||/^\d{4}-\d{2}-\d{2}$/.test(value)&&!value.startsWith('0000')
  &&Number.isFinite(Date.parse(`${value}T12:00:00Z`))&&new Date(`${value}T12:00:00Z`).toISOString().slice(0,10)===value;
function decimal(raw:string,places:number,integers:number,positive:boolean) {
  const text=raw.trim().replace(',','.'),match=/^(\d+)(?:\.(\d+))?$/.exec(text);
  if(!match||match[1].replace(/^0+/,'').length>integers||(match[2]?.length??0)>places)return null;
  if(positive&&!/[1-9]/.test(text))return null;
  return text;
}
export function parseDemandForm(value:DemandForm):{facts:DemandFacts|null;errors:Record<string,string>} {
  const errors:Record<string,string>={};
  if(!value.source)errors.source='Выберите подтверждённую работу и оборудование либо установленную деталь.';
  for(const [key,max] of [['item_code',128],['name',256],['unit',32],['quantity_basis',2000]] as const) {
    if(!value[key].trim()||value[key].trim().length>max)errors[key]=`Заполните поле (не более ${max} знаков).`;
  }
  if(value.modification.trim().length>128)errors.modification='Не более 128 знаков.';
  const quantity=decimal(value.quantity,3,12,true);
  if(quantity===null)errors.quantity='Количество больше нуля, до 12 целых и 3 дробных знаков.';
  const price=value.price_known?decimal(value.unit_price,2,13,false):null;
  if(value.price_known) {
    if(price===null)errors.unit_price='Укажите неотрицательную цену, до 13 целых и 2 дробных знаков.';
    if(!value.price_basis.trim()||value.price_basis.length>2000)errors.price_basis='Укажите основание ручной цены (до 2000 знаков).';
    if(!value.price_on||!dateValid(value.price_on))errors.price_on='Укажите действительную дату цены.';
  }
  if(!dateValid(value.needed_on))errors.needed_on='Укажите действительную дату потребности.';
  const lead=value.lead_time_months.trim();
  if(lead&&(!/^\d+$/.test(lead)||Number(lead)>1200))errors.lead_time_months='Целое число месяцев от 0 до 1200.';
  const day=value.purchase_day.trim(),edge=value.month_end_rule;
  if((day||edge)&&(!/^\d+$/.test(day)||Number(day)<1||Number(day)>31||!edge))
    errors.purchase_day='Задайте день от 1 до 31 и правило конца месяца либо оставьте оба неизвестными.';
  if(!value.confirmed)errors.confirmed='Подтвердите источник, количество и последствия сохранения.';
  if(Object.keys(errors).length)return {facts:null,errors};
  return {facts:{source:value.source!,item_code:value.item_code.trim(),modification:value.modification.trim(),unit:value.unit.trim(),
    name:value.name.trim(),quantity:quantity!,quantity_basis:value.quantity_basis.trim(),needed_on:value.needed_on||null,
    unit_price:price,price_basis:value.price_known?value.price_basis.trim():null,price_on:value.price_known?value.price_on:null,
    lead_time_months:lead?Number(lead):null,purchase_day:day?{day:Number(day),month_end_rule:edge as 'clip'|'same_day'}:null,active:value.active},errors};
}
