import { useId } from 'react';
import type { CatalogCompositionAxis } from '@/shared/api/draftPlans';
import { FieldCaption,Select } from '@/shared/ui/Form';

export function CatalogCompositionField({value,onChange}:{value:CatalogCompositionAxis;onChange:(axis:CatalogCompositionAxis)=>void}) {
  const hint=useId();
  return <div className="space-y-1">
    <label className="block"><FieldCaption>Отбор каталожных работ</FieldCaption>
      <Select value={value} aria-describedby={hint} onChange={event=>onChange(event.target.value==='source'?'source':'window')}>
        <option value="window">По пересечению допустимого окна</option>
        <option value="source">По исходной дате</option>
      </Select>
    </label>
    <p id={hint} className="text-sm text-muted">Для сверки месяцев с годом выберите исходную дату. Отбор не меняет окна и правила размещения.</p>
  </div>;
}
