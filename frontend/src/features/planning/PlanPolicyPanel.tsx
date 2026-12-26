import { useRef,useState } from 'react';
import { draftPlansApi as api,type DraftPolicy,type DraftRecord } from '@/shared/api/draftPlans';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { FieldCaption,Textarea } from '@/shared/ui/Form';
import { LoadingState,ErrorState } from '@/shared/ui/States';
import { Callout } from '@/shared/ui/Callout';
import { PolicyFields,PolicySummary,reviewedPolicy } from './PolicyFields';
import {policyForm,serializePolicyForm} from './policyForm';
import {usePlanningSave} from './usePlanningSave';
import {useRetainedPlanningRead} from './useRetainedPlanningRead';

export default function PlanPolicyPanel({record,mayEdit,mayEditLatest,timezone,onSaved}:{record:DraftRecord;mayEdit:boolean;mayEditLatest?:boolean;timezone:string;onSaved:(r:DraftRecord)=>void}) {
  const [open,setOpen]=useState(false),[visited,setVisited]=useState(false),[retry,setRetry]=useState(0);
  const query=useApiQuery(()=>api.policy(record.draft_id,record.revision),[record.draft_id,record.revision,retry],undefined,`plan-policy:${record.draft_id}:${record.revision}`);
  const retained=useRetainedPlanningRead(query,`${record.draft_id}:${record.revision}`),permission=mayEditLatest??mayEdit;
  return <section className="space-y-3 rounded-xl border border-line p-4" aria-label="Параметры расчёта и доступ объекта"><h3 className="font-semibold">Параметры расчёта и доступ объекта</h3>
    {query.status==='loading'&&<LoadingState/>}{query.status==='error'&&<><ErrorState description={query.error}/><Button variant="secondary" onClick={()=>setRetry(n=>n+1)}>Повторить загрузку параметров</Button></>}
    {query.status==='success'&&<><PolicySummary value={query.data.policy} timezone={timezone}/>{(query.data.policy.format_version!==2||query.data.policy.access_status!=='confirmed'||!query.data.policy.capacity_confirmed)&&<Callout>Уточните и подтвердите условия перед расчётом и выпуском. Неизвестные значения блокируют утверждение.</Callout>}
    </>}
    {permission&&retained&&(mayEdit||visited)&&<Button variant="secondary" aria-expanded={open} onClick={()=>{setVisited(true);setOpen(v=>!v);}}>{open?'Свернуть параметры':'Изменить условия расчёта'}</Button>}
    {permission&&retained&&visited&&<div hidden={!open} inert={!open}>{query.status!=='success'&&<Callout>Повторное чтение параметров недоступно. Введённые значения сохранены; новая запись заблокирована.</Callout>}<Editor key={`${record.draft_id}:${record.revision}`} record={record} policy={retained.policy} mayEdit={mayEdit&&query.status==='success'} timezone={timezone} onSaved={onSaved}/></div>}
  </section>;
}

function Editor({record,policy,mayEdit,timezone,onSaved}:{record:DraftRecord;policy:DraftPolicy;mayEdit:boolean;timezone:string;onSaved:(r:DraftRecord)=>void}) {
  const [value,setValue]=useState(()=>policyForm(reviewedPolicy(policy))),[reason,setReason]=useState('');
  const writer=usePlanningSave(api.changePolicy,onSaved),parsed=serializePolicyForm(value),locked=!mayEdit||writer.busy||writer.pending;
  const requestKey=useRef({signature:'',key:crypto.randomUUID()});
  const save=async()=>{if(locked||!parsed.policy||!reason.trim())return;const signature=JSON.stringify({value:parsed.policy,reason});if(requestKey.current.signature!==signature)requestKey.current={signature,key:crypto.randomUUID()};await writer.save(record.draft_id,{expected_revision:record.revision,idempotency_key:requestKey.current.key,reason,policy:parsed.policy});};
  return <div className="space-y-3 border-t border-line pt-4"><p className="text-sm text-muted">Сохранение создаёт новую версию. Часы, бригады и ручные закрепления сохраняются; их соответствие новым условиям будет проверено заново. Действующие задания не изменяются.</p>
    <fieldset disabled={locked} className="min-w-0 space-y-4"><legend className="sr-only">Редактирование условий расчёта</legend><PolicyFields value={value} onChange={setValue} timezone={timezone}/>
      <label className="block"><FieldCaption>Причина изменения условий</FieldCaption><Textarea aria-label="Причина изменения условий" value={reason} maxLength={2000} onChange={e=>setReason(e.target.value)}/></label>
      <Button disabled={!reason.trim()||!parsed.policy} onClick={()=>void save()}>{writer.busy?'Сохранение…':'Сохранить условия новой версией'}</Button>
    </fieldset>{writer.pending&&<><Callout>Результат сохранения неизвестен. Поля сохранены и заблокированы; повторяется только исходная команда с прежним ключом.</Callout><Button variant="secondary" disabled={writer.busy} onClick={()=>void writer.retry()}>Повторить ту же попытку сохранения</Button></>}{writer.error&&<div role="alert" className="space-y-2"><Callout tone="danger">{writer.error}</Callout><p className="text-sm">Введённые значения сохранены в форме. Если план изменён другим инженером, откройте актуальную версию перед повторным изменением.</p></div>}
  </div>;
}
