import { useLayoutEffect, useRef, useState } from 'react';
import type { PreparationQuantityRule, PreparationSection } from '@/shared/api/workbooks';
import { Button } from '@/shared/ui/Button';
import { FormField, Input, Select } from '@/shared/ui/Form';

const maxStarts=12;
const weekdays=[['Пн','Понедельник'],['Вт','Вторник'],['Ср','Среда'],['Чт','Четверг'],
  ['Пт','Пятница'],['Сб','Суббота'],['Вс','Воскресенье']];
const everyDay=[1,2,3,4,5,6,7];

export function PreparationTimes({label,role,values,onChange}:{
  label:string; role:string; values:string[]; onChange:(value:string[])=>void;
}) {
  const root=useRef<HTMLDivElement>(null);
  const focus=useRef<'last'|'add'|null>(null);
  useLayoutEffect(()=>{
    if(!focus.current)return;
    const selector=focus.current==='last'
      ?'[data-start-index="'+(values.length-1)+'"] button'
      :'[data-add-work-time]';
    root.current?.querySelector<HTMLButtonElement>(selector)?.focus();
    focus.current=null;
  },[values.length]);

  return <div className="workbook-preparation__times" ref={root}>
    {values.map((value,index)=><div key={index} data-start-index={index}>
      <FormField label={index===0?label:role+' · время '+(index+1)}>
        <Input type="time" value={value} onChange={event=>onChange(values.map((time,i)=>i===index?event.target.value:time))}/>
      </FormField>
    </div>)}
    <div className="workbook-preparation__time-actions">
      <Button data-add-work-time variant="ghost" size="sm" disabled={!values.at(-1)||values.length>=maxStarts}
        aria-label={'Добавить время · '+role} onClick={()=>{
          focus.current='last';
          onChange([...values,'']);
        }}>Добавить время</Button>
      {values.length>1&&<Button variant="ghost" size="sm" aria-label={'Убрать последнее время · '+role} onClick={()=>{
        focus.current=values.length===2?'add':'last';
        onChange(values.slice(0,-1));
      }}>Убрать последнее</Button>}
    </div>
  </div>;
}

export function PreparationNightAfterMidnight({values,onChange}:{
  values:string[]; onChange:(values:string[])=>void;
}) {
  const [open,setOpen]=useState(()=>values.some(Boolean));
  return <details className="workbook-preparation__block" open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>Старты ночной смены после полуночи{values.some(Boolean)&&' · '+values.filter(Boolean).length}</summary>
    {open&&<>
      <p className="text-sm text-muted">Эти работы начинаются на следующий день после даты отметки. Крайний срок отсчитывается от фактического начала.</p>
      <PreparationTimes label="Начало ночной работы на следующие сутки" role="Ночная работа после полуночи"
        values={values} onChange={onChange}/>
    </>}
  </details>;
}

function QuantityBlock({section,rule,onChange}:{
  section:PreparationSection; rule?:PreparationQuantityRule; onChange:(rule:PreparationQuantityRule|undefined)=>void;
}) {
  const days=rule?.weekdays?.length?rule.weekdays:everyDay;
  const setScope=(scope:string)=>{
    if(scope!=='month'&&scope!=='year') {
      onChange(undefined);
      return;
    }
    onChange({...rule,header_row:section.header_row,scope,
      annual_column:scope==='year'?rule?.annual_column:undefined});
  };
  function toggleWeekday(day:number) {
    if(!rule)return;
    const selected=days.includes(day)?days.filter(value=>value!==day):[...days,day].sort((a,b)=>a-b);
    onChange({...rule,weekdays:selected.length===everyDay.length?undefined:selected});
  }
  return <fieldset className="workbook-preparation__block">
    <legend>{section.title||'Блок работ'} · строка {section.header_row}</legend>
    <FormField label={'Смысл чисел · блок '+section.header_row}>
      <Select value={rule?.scope??''} onChange={event=>setScope(event.target.value)}>
        <option value="">Без правила количества</option>
        {section.axis==='months'&&<option value="month">Число выполнений за месяц</option>}
        <option value="year">Число выполнений за год</option>
      </Select>
    </FormField>
    {rule?.scope==='year'&&<FormField label={'Столбец годового количества · блок '+section.header_row}
      hint="Буквы отдельного столбца с итогом за год, например M.">
      <Input value={rule.annual_column??''} maxLength={3} placeholder="M" autoCapitalize="characters" spellCheck={false}
        onChange={event=>onChange({...rule,annual_column:event.target.value.trim().toUpperCase()})}/>
    </FormField>}
    {rule&&<>
      <fieldset className="workbook-preparation__weekdays">
        <legend className="text-xs text-muted">Допустимые дни недели</legend>
        <div className="workbook-preparation__weekdays-list">
          {weekdays.map(([short,day],index)=><label className="workbook-preparation__check" key={day}>
            <input type="checkbox" aria-label={day} checked={days.includes(index+1)}
              disabled={days.length===1&&days.includes(index+1)} onChange={()=>toggleWeekday(index+1)}/>
            {short}
          </label>)}
        </div>
      </fieldset>
      <label className="workbook-preparation__check">
        <input type="checkbox" checked={rule.use_cached_formula??false}
          onChange={event=>onChange({...rule,use_cached_formula:event.target.checked})}/>
        Подтверждаю сохранённые результаты формул в этом блоке как количество работ
      </label>
    </>}
  </fieldset>;
}

export function PreparationQuantities({sections,rules,onChange}:{
  sections:PreparationSection[]; rules:Record<number,PreparationQuantityRule>;
  onChange:(headerRow:number,rule:PreparationQuantityRule|undefined)=>void;
}) {
  const [open,setOpen]=useState(false);
  const available=sections.filter(section=>section.axis!=='days'&&section.subject!=='equipment'&&section.subject!=='parts');
  const confirmed=available.filter(section=>rules[section.header_row]).length;
  if(!available.length)return null;
  return <details className="workbook-preparation__block" open={open} onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary>Правила количеств{confirmed>0&&' · настроено блоков '+confirmed}</summary>
    {open&&<div className="workbook-preparation__body">
      <p className="text-sm text-muted">Задайте смысл чисел в нужном блоке. Работы распределяются по допустимым дням с учётом настроенных времён начала.</p>
      {available.map(section=><QuantityBlock key={section.header_row} section={section} rule={rules[section.header_row]}
        onChange={rule=>onChange(section.header_row,rule)}/>)}
    </div>}
  </details>;
}
