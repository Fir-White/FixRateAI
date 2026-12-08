import type {CalendarOccurrence} from "@/shared/types/domain";
import {useRef} from "react";
import {dateLabel,isDateKey,weekFor} from "@/shared/lib/operations";
import {Icon} from "@/shared/ui/Icon";
export type CalendarView="month"|"week"|"agenda";
export const OCCURRENCE_LABELS={draft:"Черновик",planned:"По плану",fulfilled:"Выполнено",cancelled:"Отменено"};
function eventCode(item:CalendarOccurrence) {
 const clock=item.scheduledStartAt?.slice(11,16);
 return clock?`${item.operationCode} · ${clock}`:item.operationCode;
}
function Event({item,onSelect,compact=false,monthCell=false}:{item:CalendarOccurrence;onSelect:(item:CalendarOccurrence)=>void;compact?:boolean;monthCell?:boolean}) {
 const clock=item.scheduledStartAt?.slice(11,16);
 const code=eventCode(item);
 const indicators=<>{item.isOverdue&&<b aria-label="Просрочено">!</b>}{item.requiresInput&&<b aria-label="Требует уточнения">?</b>}</>;
 return <button type="button" className={`fr-calendar-event ${monthCell?"fr-calendar-event--month":""} state-${item.status} ${item.isOverdue?"is-overdue":""}`} onClick={()=>onSelect(item)} title={`${item.operationTitle} · ${item.equipmentName}`} aria-label={`${isDateKey(item.occurrenceDate)?dateLabel(item.occurrenceDate,{day:"numeric",month:"long"}):"Дата не определена"} · ${item.operationTitle} · ${OCCURRENCE_LABELS[item.status]}${clock?` · ${clock}`:""}${item.isOverdue?" · Просрочено":""}${item.requiresInput?" · Требует уточнения":""}`}>
  {monthCell?<><span className="fr-event-meta"><span className="fr-event-code">{code}</span><span className="fr-event-indicators">{indicators}</span></span><span className="fr-event-title">{item.operationTitle}</span></>:<><span className="fr-event-code">{code}</span><span className="fr-event-title">{compact?OCCURRENCE_LABELS[item.status]:item.operationTitle}</span>{indicators}</>}
 </button>;
}
export function CalendarBoard({items,year,month,anchor,today,view,onSelect}:{items:CalendarOccurrence[];year:number;month:number;anchor:string;today:string;view:CalendarView;onSelect:(item:CalendarOccurrence)=>void}) {
 const monthScroll=useRef<HTMLDivElement>(null);
 const grouped=new Map<string,CalendarOccurrence[]>();
 items.forEach(item=>{if(!isDateKey(item.occurrenceDate))return;grouped.set(item.occurrenceDate,[...(grouped.get(item.occurrenceDate)??[]),item]);});
 const transferredOutside=items.filter(item=>isDateKey(item.occurrenceDate)&&item.occurrenceDate.slice(0,7)!==`${year}-${String(month).padStart(2,"0")}`);
 const unknown=items.filter(item=>!isDateKey(item.occurrenceDate));
 const days=weekFor(anchor), rows=new Map<string,CalendarOccurrence[]>();
 items.filter(item=>days.includes(item.occurrenceDate)).forEach(item=>{const key=`${item.equipmentId??item.equipmentName}:${item.operationCode}:${item.operationTitle}`;rows.set(key,[...(rows.get(key)??[]),item]);});
 const first=new Date(Date.UTC(year,month-1,1)),leading=(first.getUTCDay()+6)%7,total=new Date(Date.UTC(year,month,0)).getUTCDate(),cells=Math.ceil((leading+total)/7)*7;
 return <>
  {view==="month"&&<><div className="fr-month-scroll-tools"><p>Календарь продолжается справа. Прокрутите дни или выберите «Список».</p><div><button type="button" aria-label="Дни левее" onClick={()=>monthScroll.current?.scrollBy({left:-360,behavior:"auto"})}><Icon name="back" size={16}/></button><button type="button" aria-label="Дни правее" onClick={()=>monthScroll.current?.scrollBy({left:360,behavior:"auto"})}><Icon name="back" size={16} className="rotate-180"/></button></div></div><div ref={monthScroll} className="fr-month-board" role="region" aria-label="Сетка календаря" tabIndex={0}><div className="fr-month-grid"><div className="fr-month-weekdays">{["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map(day=><span key={day}>{day}</span>)}</div><div className="fr-month-days">{Array.from({length:cells},(_,index)=>{const day=index-leading+1,valid=day>0&&day<=total,date=valid?`${year}-${String(month).padStart(2,"0")}-${String(day).padStart(2,"0")}`:"",events=grouped.get(date)??[];return <div key={index} className={`fr-month-cell ${valid?"":"is-outside"} ${date===today?"is-today":""}`}>
    {valid&&<><div className="fr-month-date"><span>{day}</span>{events.length>0&&<small>{events.length}</small>}</div><div className="fr-month-events">{events.slice(0,2).map(item=><Event key={item.id} item={item} onSelect={onSelect} monthCell/>)}{events.length>2&&<details><summary>Ещё {events.length-2}</summary>{events.slice(2).map(item=><Event key={item.id} item={item} onSelect={onSelect} monthCell/>)}</details>}</div></>}
   </div>})}</div></div></div></>}
  {view==="week"&&<div className="fr-week-board" role="region" aria-label="Недельный график по операциям" tabIndex={0}><table><thead><tr><th scope="col">Операция / оборудование</th>{days.map(day=><th key={day} scope="col" className={day===today?"is-today":""}><span>{dateLabel(day,{weekday:"short"})}</span><strong>{day.slice(8)}</strong></th>)}</tr></thead><tbody>{[...rows].map(([key,group])=><tr key={key}><th scope="row"><span className="fr-mono">{group[0].operationCode}</span><strong>{group[0].operationTitle}</strong><small>{group[0].equipmentName}</small></th>{days.map(day=><td key={day} className={day===today?"is-today":""}>{group.filter(item=>item.occurrenceDate===day).map(item=><Event key={item.id} item={item} onSelect={onSelect} compact/>)}{!group.some(item=>item.occurrenceDate===day)&&<span className="fr-calendar-dash">—</span>}</td>)}</tr>)}</tbody></table>{!rows.size&&<p className="ops-empty">На выбранной неделе нет сохранённых работ.</p>}</div>}
  {view==="agenda"&&<div className="fr-calendar-agenda">{[...grouped].sort(([a],[b])=>a.localeCompare(b)).map(([date,events])=><section key={date}><h3 className={date===today?"is-today":""}><strong>{dateLabel(date,{day:"numeric",month:"long"})}</strong><span>{dateLabel(date,{weekday:"long"})} · {events.length}</span></h3><ul>{events.map(item=><li key={item.id}><button type="button" onClick={()=>onSelect(item)}><span className="fr-agenda-code">{eventCode(item)}</span><span><strong>{item.operationTitle}</strong><small>{item.equipmentName}</small><em className={item.isOverdue?"fr-danger":""}>{item.isOverdue?"Просрочено · ":""}{OCCURRENCE_LABELS[item.status]}{item.requiresInput?" · Нужны данные":""}</em></span><span aria-hidden="true">↗</span></button></li>)}</ul></section>)}{!grouped.size&&<p className="ops-empty">В выбранном периоде нет сохранённых работ.</p>}</div>}
  {view==="month"&&transferredOutside.length>0&&<section className="fr-unscheduled"><h3>Перенесено в другой месяц · {transferredOutside.length}</h3>{transferredOutside.map(item=><div key={item.id}><p>Обязательство за {item.sourceDate??"не указано"} → {item.occurrenceDate}</p><Event item={item} onSelect={onSelect}/></div>)}</section>}
  {unknown.length>0&&<section className="fr-unscheduled"><h3>Дата требует уточнения · {unknown.length}</h3><p>Не размещаем работу в календаре, пока дата не определена.</p>{unknown.map(item=><Event key={item.id} item={item} onSelect={onSelect}/>)}</section>}
 </>;
}
