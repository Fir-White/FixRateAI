import {useEffect,useRef,useState} from 'react';
import {workbooks} from '@/shared/api/workbooks';
import type {WorkspaceSource} from '@/shared/api/planningWorkspaces';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {FieldCaption,Select} from '@/shared/ui/Form';
import {ErrorState,LoadingState} from '@/shared/ui/States';

export function WorkspaceSourceScope({source,disabled,budget=300,onSave,onDirtyChange}:{source:WorkspaceSource;disabled:boolean;budget?:number;onSave:(ref:WorkspaceSource)=>void;onDirtyChange?:(dirty:boolean)=>void}) {
  const [sheet,setSheet]=useState(source.sheet??''),[rows,setRows]=useState<number[]>(source.rows??[]),[offset,setOffset]=useState(0);
  const dirty=sheet!==(source.sheet??'')||JSON.stringify([...rows].sort((a,b)=>a-b))!==JSON.stringify(source.rows??[]);
  const reported=useRef<boolean|undefined>(undefined);
  useEffect(()=>{if(reported.current!==dirty){reported.current=dirty;onDirtyChange?.(dirty);}},[dirty,onDirtyChange]);
  const metadata=useApiQuery(()=>workbooks.preparation(source.book_id,source.version),[source.book_id,source.version]);
  const links=useApiQuery(()=>sheet?workbooks.rowLinkHistory(source.book_id,source.version,sheet,false,offset):
    Promise.resolve({revision:0,items:[],next_offset:null}),[source.book_id,source.version,sheet,offset]);
  if(metadata.status==='loading')return <LoadingState label="Читаем листы источника"/>;
  if(metadata.status==='error')return <ErrorState description={metadata.error}/>;
  const matches=metadata.data.source_sha256===source.source_sha256;
  const titles=new Map(metadata.data.sheets.find(item=>item.name===sheet)?.sections.flatMap(section=>section.rows.map(row=>[row.row,row.title] as const))??[]);
  return <fieldset disabled={disabled||!matches} className="space-y-3 rounded-xl border border-line p-3">
    <legend className="font-semibold">Точный состав исходного Excel · V{source.version}</legend>
    <p className="break-all text-xs text-muted">SHA-256: {source.source_sha256}</p>
    {!matches&&<p role="alert">SHA источника не совпадает. Перечитайте выбранную версию.</p>}
    <label className="block"><FieldCaption>Лист источника</FieldCaption><Select aria-label="Лист источника" value={sheet} disabled={disabled||rows.length>0} onChange={event=>{
      setSheet(event.target.value);setRows([]);setOffset(0);
    }}><option value="">Выберите точный лист</option>{metadata.data.source_sheets.map(name=><option key={name}>{name}</option>)}</Select></label>
    <p>Выбрано строк: {rows.length} / {budget}</p>
    {dirty&&<Button variant="secondary" onClick={()=>{setSheet(source.sheet??'');setRows(source.rows??[]);setOffset(0);}}>Отменить несохранённый выбор</Button>}
    {!!rows.length&&<Button variant="secondary" onClick={()=>setRows([])}>Сбросить выбор строк</Button>}
    <p className="text-sm text-muted">Показаны только подтверждённые связи операций с регламентами. Страницы не ограничивают сохранённый выбор. Смена листа требует сброса выбора; сохранение не подтверждает нормы и не меняет календарь.</p>
    {links.status==='loading'&&<LoadingState/>}
    {links.status==='error'&&<ErrorState description={links.error}/>}
    {sheet&&links.status==='success'&&<>
      <ul className="space-y-2">{links.data.items.map(link=><li key={link.row}><label className="flex items-start gap-2 text-sm">
        <input type="checkbox" checked={rows.includes(link.row)} disabled={disabled||(!rows.includes(link.row)&&rows.length>=budget)}
          onChange={event=>setRows(previous=>event.target.checked?[...previous,link.row]:previous.filter(row=>row!==link.row))}/>
        Строка {link.row} · {link.address}{titles.get(link.row)?` · ${titles.get(link.row)}`:''} · редакция {link.edition_code} · связь {link.revision}
      </label></li>)}</ul>
      {!links.data.items.length&&<p>Подтверждённых связей на этом листе нет. Откройте источник Excel и сопоставьте операции с действующими регламентами.</p>}
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={!offset} onClick={()=>setOffset(value=>Math.max(0,value-50))}>Предыдущие строки источника</Button>
        <Button variant="secondary" disabled={links.data.next_offset===null} onClick={()=>setOffset(links.data.next_offset??offset)}>Следующие строки источника</Button>
      </div>
    </>}
    <Button disabled={!sheet||!rows.length||rows.length>budget||disabled||!matches} onClick={()=>onSave({...source,sheet,rows:[...rows].sort((a,b)=>a-b)})}>Сохранить выбранные строки</Button>
  </fieldset>;
}
