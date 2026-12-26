import type {ComponentInput,CalendarResourcePolicy} from '@/shared/types/registry';

export interface ComponentForm {
  position:string;name:string;partNumber:string;serialNumber:string;installedOn:string;usageUnit:string;
  initialUsage:string;limit:string;basis:string;mode:string;count:string;calendarUnit:string;anchor:string;edge:string;
  reason:string;baseRevision:number;
}
export function newComponentForm(initial:ComponentInput,baseRevision=0):ComponentForm {
  return {position:initial.position_code,name:initial.name,partNumber:initial.part_number??'',serialNumber:initial.serial_number??'',
    installedOn:initial.installed_on,usageUnit:initial.usage_unit,initialUsage:initial.initial_usage,limit:initial.resource_limit??'',
    basis:initial.resource_basis??'',mode:initial.calendar_resource?'calendar':'meter',
    count:initial.calendar_resource?String(initial.calendar_resource.count):'',calendarUnit:initial.calendar_resource?.unit??'',
    anchor:initial.calendar_resource?.anchor_on??'',edge:initial.calendar_resource?.month_end_rule??'',reason:'',baseRevision};
}
const dateValid=(raw:string)=>/^\d{4}-\d{2}-\d{2}$/.test(raw)&&!raw.startsWith('0000')
  &&Number.isFinite(Date.parse(`${raw}T12:00:00Z`))&&new Date(`${raw}T12:00:00Z`).toISOString().slice(0,10)===raw;
function decimal(raw:string,positive:boolean):string|null {
  const value=raw.trim().replace(',','.');
  if(value.length>128)return null;
  const match=/^\+?(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:e([+-]?\d+))?$/i.exec(value);
  if(!match)return null;
  const fraction=match[2]??match[3]??'',digits=((match[1]??'0')+fraction).replace(/^0+/,'');
  if(!digits)return positive?null:'0.000';
  const exponent=Number(match[4]??'0'),scale=3+exponent-fraction.length;
  if(!Number.isSafeInteger(scale)||scale>15||scale< -digits.length)return null;
  const mantissa=BigInt(digits);
  let thousandths:bigint;
  if(scale>=0)thousandths=mantissa*10n**BigInt(scale);
  else {
    const divisor=10n**BigInt(-scale);
    if(mantissa%divisor!==0n)return null;
    thousandths=mantissa/divisor;
  }
  if(thousandths>999999999999999n||positive&&thousandths===0n)return null;
  return `${thousandths/1000n}.${String(thousandths%1000n).padStart(3,'0')}`;
}
export function serializeComponentForm(form:ComponentForm,kind:'install'|'replace'):{definition:ComponentInput|null;errors:Record<string,string>} {
  const errors:Record<string,string>={};
  for(const [key,max] of [['position',128],['name',256]] as const)
    if(!form[key].trim()||form[key].trim().length>max)errors[key]=`Заполните поле (до ${max} знаков).`;
  if(form.partNumber.trim().length>128||form.serialNumber.trim().length>128)errors.identifiers='Артикул и серийный номер — до 128 знаков.';
  if(!dateValid(form.installedOn))errors.installedOn='Укажите действительную дату установки или замены.';
  if(!['hour','cycle','km'].includes(form.usageUnit))errors.usageUnit='Выберите единицу наработки.';
  const initial=decimal(form.initialUsage,false),limit=form.mode==='meter'&&form.limit.trim()?decimal(form.limit,true):null;
  if(initial===null)errors.initialUsage='Укажите неотрицательную наработку: до 12 целых и 3 дробных знаков.';
  if(form.mode==='meter'&&form.limit.trim()&&limit===null)errors.limit='Положительный норматив: до 12 целых и 3 дробных знаков.';
  if(!['meter','calendar'].includes(form.mode))errors.mode='Выберите учёт ресурса.';
  const basis=form.basis.trim();
  if(basis.length>2000||(form.mode==='calendar'||limit!==null)&&!basis)errors.basis='Укажите источник норматива (до 2000 знаков).';
  let calendar:CalendarResourcePolicy|undefined;
  if(form.mode==='calendar') {
    if(!/^[0-9]+$/.test(form.count)||!Number.isSafeInteger(Number(form.count))||Number(form.count)<1)errors.count='Целый положительный срок.';
    if(!['month','year'].includes(form.calendarUnit))errors.calendarUnit='Укажите календарные месяцы или годы.';
    if(!['clip','same_day'].includes(form.edge))errors.edge='Укажите правило конца месяца.';
    if(form.anchor&&!dateValid(form.anchor))errors.anchor='Укажите действительную опору или оставьте её неизвестной.';
    calendar={format_version:1,unit:form.calendarUnit as CalendarResourcePolicy['unit'],count:Number(form.count),
      anchor_on:form.anchor||null,month_end_rule:form.edge as CalendarResourcePolicy['month_end_rule']};
  }
  if(kind==='replace') {
    if(!form.reason.trim()||form.reason.trim().length>2000)errors.reason='Укажите причину замены (до 2000 знаков).';
    if(!Number.isSafeInteger(form.baseRevision)||form.baseRevision<1)errors.baseRevision='Нужна исходная ревизия заменяемой детали.';
  }
  if(Object.keys(errors).length)return {definition:null,errors};
  return {definition:{position_code:form.position.trim(),name:form.name.trim(),part_number:form.partNumber.trim()||null,
    serial_number:form.serialNumber.trim()||null,installed_on:form.installedOn,usage_unit:form.usageUnit as ComponentInput['usage_unit'],
    initial_usage:initial!,resource_limit:limit,resource_basis:basis||null,...(calendar?{calendar_resource:calendar}:{})},errors};
}
