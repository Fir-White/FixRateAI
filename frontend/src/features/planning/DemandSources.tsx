import {useState} from 'react';
import {draftPlansApi,type WorkOccurrence} from '@/shared/api/draftPlans';
import {procurementApi,type DemandSource} from '@/shared/api/procurement';
import {registryApi} from '@/shared/api/registry';
import type {EquipmentRecord} from '@/shared/types/management';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {FormField,Input,Select} from '@/shared/ui/Form';
import {LoadingState,ErrorState} from '@/shared/ui/States';

export function DemandPager({offset,total,onPage,label}:{offset:number;total:number;onPage:(offset:number)=>void;label:string}) {
  return total>25?<nav className="flex flex-wrap gap-2 items-center text-sm" aria-label={label}>
    <span>{offset+1}–{Math.min(offset+25,total)} из {total}</span>
    <Button type="button" variant="secondary" disabled={!offset} onClick={()=>onPage(offset-25)}>Назад</Button>
    <Button type="button" variant="secondary" disabled={offset+25>=total} onClick={()=>onPage(offset+25)}>Далее</Button>
  </nav>:null;
}
export function DemandSources({draftId,planRevision,disabled,onChoose}:{draftId:string;planRevision:number;disabled:boolean;
  onChoose:(source:DemandSource|null,label:string)=>void}) {
  const [mode,setMode]=useState<'occurrence'|'component'>('occurrence'),[root,setRoot]=useState<WorkOccurrence|null>(null);
  const [equipment,setEquipment]=useState<EquipmentRecord|null>(null);
  const [rawRoot,setRawRoot]=useState(''),[qRoot,setQRoot]=useState(''),[rootOffset,setRootOffset]=useState(0);
  const [rawEquipment,setRawEquipment]=useState(''),[qEquipment,setQEquipment]=useState(''),[equipmentOffset,setEquipmentOffset]=useState(0);
  const [attempt,setAttempt]=useState(0);
  const roots=useApiQuery(()=>draftPlansApi.occurrences(draftId,planRevision,rootOffset,qRoot,''),
    [draftId,planRevision,rootOffset,qRoot,attempt],undefined,`demand-roots:${draftId}:${planRevision}:${rootOffset}:${qRoot}`);
  const assets=useApiQuery(()=>procurementApi.equipment(qEquipment,equipmentOffset),[qEquipment,equipmentOffset,attempt],undefined,`demand-assets:${qEquipment}:${equipmentOffset}`);
  const parts=useApiQuery(()=>mode==='component'&&equipment?registryApi.components(equipment.equipment_id):Promise.resolve([]),
    [mode,equipment?.equipment_id,attempt],undefined,mode==='component'&&equipment?`components:${equipment.equipment_id}`:undefined);
  const retry=<Button type="button" variant="secondary" onClick={()=>setAttempt(n=>n+1)}>Повторить выбор источников</Button>;
  const equipmentLabel=(item:EquipmentRecord)=>`${item.asset_code} · ${item.name}`;
  return <section className="space-y-3" aria-label="Источник потребности" id="demand-source">
    <h3 className="font-semibold">Источник потребности</h3>
    <fieldset disabled={disabled} className="space-y-3 min-w-0">
      <FormField label="Вид источника"><Select aria-label="Вид источника" value={mode}
        onChange={event=>{setMode(event.target.value as typeof mode);onChoose(null,'');}}>
        <option value="occurrence">Работа выбранной версии плана</option><option value="component">Установленная деталь объекта</option>
      </Select></FormField>
      {mode==='occurrence'&&<>
        <form className="flex gap-2 items-end" onSubmit={event=>{event.preventDefault();setQRoot(rawRoot);setRootOffset(0);}}>
          <FormField label="Поиск работы" className="grow"><Input value={rawRoot} onChange={e=>setRawRoot(e.target.value)} maxLength={256}/></FormField>
          <Button type="submit" variant="secondary">Найти работу</Button>
        </form>
        {roots.status==='loading'&&<LoadingState label="Читаем работы точной версии…"/>}
        {roots.status==='error'&&<ErrorState description={roots.error} action={retry}/>}
        {roots.data&&<><ul className="space-y-2">{roots.data.items.map(item=><li key={item.occurrence_id}>
          <Button type="button" variant="secondary" aria-pressed={root?.occurrence_id===item.occurrence_id}
            onClick={()=>{setRoot(item);setEquipment(null);onChoose(null,'');}}>{item.operation_code} · {item.title} · {item.source_date}</Button>
        </li>)}</ul>{!roots.data.items.length&&<p className="text-sm text-muted">Работ по этому поиску нет. Измените поиск или выбранную версию.</p>}
          <DemandPager label="Страницы работ" offset={rootOffset} total={roots.data.total} onPage={setRootOffset}/></>}
        {root&&<p className="text-sm">Выбрана работа: {root.title}. Выберите относящееся к ней оборудование.</p>}
      </>}
      {(mode==='component'||root)&&<>
        <form className="flex gap-2 items-end" onSubmit={event=>{event.preventDefault();setQEquipment(rawEquipment);setEquipmentOffset(0);}}>
          <FormField label="Поиск оборудования" className="grow"><Input value={rawEquipment} onChange={e=>setRawEquipment(e.target.value)} maxLength={256}/></FormField>
          <Button type="submit" variant="secondary">Найти оборудование</Button>
        </form>
        {assets.status==='loading'&&<LoadingState label="Читаем оборудование…"/>}
        {assets.status==='error'&&<ErrorState description={assets.error} action={retry}/>}
        {assets.data&&<><ul className="space-y-2">{assets.data.items.map(item=>{
          const applicable=mode==='component'||root?.equipment_ids.includes(item.equipment_id);
          return <li key={item.equipment_id}><Button type="button" variant="secondary" disabled={!applicable}
            aria-pressed={equipment?.equipment_id===item.equipment_id} onClick={()=>{
              setEquipment(item);
              onChoose(mode==='occurrence'&&root?{kind:'occurrence',occurrence_id:root.occurrence_id,equipment_id:item.equipment_id}:null,
                mode==='occurrence'&&root?`${equipmentLabel(item)} / ${root.title}`:'');
            }}>{equipmentLabel(item)}{!applicable?' — не относится к выбранной работе':''}</Button></li>;
        })}</ul>{!assets.data.items.length&&<p className="text-sm text-muted">Оборудование не найдено. Измените поиск.</p>}
          <DemandPager label="Страницы оборудования" offset={equipmentOffset} total={assets.data.total} onPage={setEquipmentOffset}/></>}
      </>}
      {mode==='component'&&equipment&&<>
        {parts.status==='loading'&&<LoadingState label="Читаем установленные детали…"/>}
        {parts.status==='error'&&<ErrorState description={parts.error} action={retry}/>}
        {parts.data&&<><ul className="space-y-2">{parts.data.filter(part=>!part.removed_on).map(part=><li key={part.component_id}>
          <Button type="button" variant="secondary" onClick={()=>onChoose({kind:'component',component_id:part.component_id,occurrence_id:null},
            `${equipmentLabel(equipment)} / ${part.position_code} · ${part.name}`)}>Выбрать {part.name} · {part.position_code}</Button>
        </li>)}</ul>{!parts.data.some(part=>!part.removed_on)&&<p className="text-sm text-muted">На этом оборудовании нет установленных деталей. Установку ведут в карточке оборудования.</p>}</>}
      </>}
    </fieldset>
  </section>;
}
