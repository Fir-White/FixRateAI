import { useRef, useState } from 'react';
import {
  workbooks, type PreparationField, type PreparationManualMapping, type PreparationSheet,
} from '@/shared/api/workbooks';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { FormField, Input, Select } from '@/shared/ui/Form';

export const preparationFields:Record<PreparationField,string> = {
  code:'Код операции',kind:'Вид ТО',frequency:'Периодичность',site:'Объект',system:'Система',system_code:'Код системы',
  equipment:'Оборудование',equipment_code:'Инвентарный номер',equipment_group:'Группа оборудования',
  room:'Помещение',duration:'Длительность',norm:'Норма',norm_unit:'Единица нормы',crew:'Состав бригады',
  part:'Деталь',part_quantity:'Число деталей',resource:'Норматив ресурса',actual_runtime:'Фактическая наработка',
};
const columnPattern='[A-Za-z]{1,3}';
const tidyColumn=(value:FormDataEntryValue|null)=>String(value??'').trim().toUpperCase();
const numberOrNull=(value:FormDataEntryValue|null)=>value?Number(value):null;

export function WorkbookPreparationMapping({id,version,sheet,knownSheets,initial,onReady,onCancel,onBusy}:{
  id:string; version:number; sheet:string; knownSheets:string[]; initial?:PreparationManualMapping|null;
  onReady:(source:PreparationSheet,mapping:PreparationManualMapping)=>void; onCancel:()=>void; onBusy:(value:boolean)=>void;
}) {
  const [sheetName,setSheetName]=useState(sheet||knownSheets[0]||'');
  const [axis,setAxis]=useState<PreparationManualMapping['axis']>(initial?.axis??'days');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const sending=useRef(false);
  return <form className="workbook-preparation__body" onSubmit={async event=>{
    event.preventDefault();
    if(sending.current)return;
    const values=new FormData(event.currentTarget);
    const columns:Partial<Record<PreparationField,string>>={};
    for(const key of Object.keys(preparationFields) as PreparationField[]) {
      const column=tidyColumn(values.get('map-'+key));
      if(column)columns[key]=column;
    }
    const mapping:PreparationManualMapping={
      header_row:Number(values.get('header_row')),title_column:tidyColumn(values.get('title_column')),
      first_data_row:numberOrNull(values.get('first_data_row')),last_data_row:numberOrNull(values.get('last_data_row')),
      axis,columns,
      ...(axis==='operations'?{}:{
        calendar_start_column:tidyColumn(values.get('calendar_start_column')),
        calendar_end_column:tidyColumn(values.get('calendar_end_column')),
        period_row:numberOrNull(values.get('period_row')),
        period_start:numberOrNull(values.get('period_start')),
      }),
    };
    sending.current=true;
    setBusy(true);onBusy(true);setError('');
    try {
      const result=await workbooks.preparationSource(id,version,sheetName,mapping);
      const source=result.sheets.find(item=>item.name===sheetName);
      if(!source?.sections.length)throw new Error('В указанном диапазоне не удалось найти ни одной строки.');
      onReady(source,mapping);
    } catch(cause) {
      setError(cause instanceof Error?cause.message:'Не удалось прочитать указанный диапазон.');
    } finally {
      sending.current=false;
      setBusy(false);onBusy(false);
    }
  }}>
    <p className="text-sm text-muted">Укажите адреса в исходном листе. Буквы столбцов видны над таблицей, номера строк слева.</p>
    {error&&<div role="alert"><Callout tone="warning">{error}</Callout></div>}
    <fieldset className="workbook-preparation__block" disabled={busy}>
      <legend>Ручное сопоставление листа</legend>
      <div className="workbook-preparation__fields">
        <FormField label="Лист"><Select value={sheetName} required onChange={event=>setSheetName(event.target.value)}>
          {!knownSheets.length&&<option value="">{sheetName}</option>}
          {knownSheets.map(name=><option key={name} value={name}>{name}</option>)}
        </Select></FormField>
        <FormField label="Строка заголовков"><Input name="header_row" type="number" required min={1} max={1048576}
          defaultValue={initial?.header_row??1}/></FormField>
        <FormField label="Столбец с названием работы"><Input name="title_column" pattern={columnPattern} maxLength={3}
          required defaultValue={initial?.title_column} placeholder="B"/></FormField>
        <FormField label="Первая строка данных"><Input name="first_data_row" type="number" min={1} max={1048576}
          defaultValue={initial?.first_data_row??''} placeholder="После заголовков"/></FormField>
        <FormField label="Последняя строка данных"><Input name="last_data_row" type="number" min={1} max={1048576}
          defaultValue={initial?.last_data_row??''} placeholder="До конца листа"/></FormField>
        <FormField label="Период графика"><Select value={axis} onChange={event=>setAxis(event.target.value as PreparationManualMapping['axis'])}>
          <option value="days">По дням</option><option value="months">По месяцам</option><option value="operations">Только операции</option>
        </Select></FormField>
        {axis!=='operations'&&<>
          <FormField label="Первый столбец календаря"><Input name="calendar_start_column" pattern={columnPattern}
            maxLength={3} required defaultValue={initial?.calendar_start_column??''} placeholder="H"/></FormField>
          <FormField label="Последний столбец календаря"><Input name="calendar_end_column" pattern={columnPattern}
            maxLength={3} required defaultValue={initial?.calendar_end_column??''} placeholder="AL"/></FormField>
          <FormField label="Строка с номерами дней или месяцев"><Input name="period_row" type="number" min={1} max={1048576}
            defaultValue={initial?.period_row??''} placeholder="Строка заголовков"/></FormField>
          <FormField label="Первый день или месяц" hint="Введите, если номера периодов в книге отсутствуют">
            <Input name="period_start" type="number" min={1} max={axis==='days'?31:12} defaultValue={initial?.period_start??''}/>
          </FormField>
        </>}
      </div>
      <details open={!!Object.keys(initial?.columns??{}).length}>
        <summary>Дополнительные столбцы исходника</summary>
        <div className="workbook-preparation__fields mt-2">
          {(Object.entries(preparationFields) as [PreparationField,string][]).map(([key,label])=><FormField key={key} label={label}>
            <Input name={'map-'+key} pattern={columnPattern} maxLength={3} defaultValue={initial?.columns?.[key]}/>
          </FormField>)}
        </div>
      </details>
    </fieldset>
    <div className="flex flex-wrap gap-2">
      <Button type="submit" disabled={busy||!sheetName}>{busy?'Читаем лист…':'Проверить сопоставление'}</Button>
      <Button variant="secondary" disabled={busy} onClick={onCancel}>К настройкам</Button>
    </div>
  </form>;
}
