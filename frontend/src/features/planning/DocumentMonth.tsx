import {useState} from 'react';
import {useNavigate} from 'react-router-dom';
import {request} from '@/shared/api/request';
import type {RequirementsRequest} from '@/shared/api/requirements';
import {Button} from '@/shared/ui/Button';
import {Input} from '@/shared/ui/Form';
import {Results} from './RequirementsPanel';
import {SavePortfolio} from './PortfolioPlans';

export default function DocumentMonth({path,timezone}:{path:string;timezone:string}){
  const [month,setMonth]=useState('');
  const [scope,setScope]=useState<RequirementsRequest>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [saving,setSaving]=useState(false);
  const navigate=useNavigate();
  async function prepare(){
    setBusy(true);setScope(undefined);setError('');
    try {
      const {approved_scope}=await request<{approved_scope:RequirementsRequest}>(`${path}?month=${encodeURIComponent(month)}`);
      if(!approved_scope?.binding_ids?.length)throw new Error('Нет подтверждённых привязок для расчёта.');
      setScope(approved_scope);
    } catch(e){setError(e instanceof Error?e.message:'Не удалось сверить регламенты');}
    finally{setBusy(false);}
  }
  return <details className="rounded-xl border border-line p-3">
    <summary className="cursor-pointer font-semibold">Рассчитать месяц по связанному оборудованию</summary>
    <div className="mt-3 space-y-3">
      <p>Только активы с проверенными ссылками из этой книги и их действующие утверждённые регламенты.
        Предположения модели и даты из Excel в расчёт не входят. Источником плана служат регламенты.</p>
      <label className="block">Месяц расчёта<Input aria-label="Месяц расчёта" type="month" min="2000-01" max="2200-12" value={month}
        disabled={busy||saving} onChange={e=>{setMonth(e.target.value);setScope(undefined);setError('');}}/></label>
      <Button disabled={!month||busy||saving} onClick={()=>void prepare()}>Рассчитать обязательства</Button>
      {error&&<p role="alert">{error}</p>}
      {scope&&<>
        <p>Выбрано нормативных привязок: {scope.binding_ids?.length}</p>
        <Results input={scope} timezone={timezone} mayViewTasks={false} mayConfigure={false} onPrepare={()=>{}}/>
        <SavePortfolio requirements={scope} timezone={timezone} onPendingChange={setSaving}
          onSaved={plan=>navigate(`/planning?mode=requirements&portfolio=${plan.draft_id}&portfolio_revision=${plan.revision}`)}/>
      </>}
    </div>
  </details>;
}
