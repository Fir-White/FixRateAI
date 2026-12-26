import {useEffect,useRef,useState} from 'react';
import {Link} from 'react-router-dom';
import {ApiError} from '@/shared/api/request';
import {planningWorkspacesApi as api,type UpdatePreparation} from '@/shared/api/planningWorkspaces';
import {workbooks} from '@/shared/api/workbooks';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';

export default function WorkspaceSourceAttachment({workspaceId,bookId,version}:{workspaceId:string;bookId:string;version:number}) {
  const [refresh,setRefresh]=useState(0),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [pending,setPending]=useState<UpdatePreparation|null>(null),[conflict,setConflict]=useState(false);
  const running=useRef(false),mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  const query=useApiQuery(async()=>{
    const [preparation,book]=await Promise.all([api.read(workspaceId),workbooks.details(bookId,version)]);
    return {preparation,book};
  },[workspaceId,bookId,version,refresh]);
  const returnPath=`/planning?${new URLSearchParams({mode:'workspace',workspace:workspaceId})}`;
  async function save(command:UpdatePreparation) {
    if(running.current)return;
    running.current=true;setBusy(true);setError('');setPending(command);
    try {
      await api.update(workspaceId,command);
      if(mounted.current){setPending(null);setRefresh(value=>value+1);}
    } catch(reason) {
      if(!mounted.current)return;
      setError(reason instanceof ApiError&&reason.status===409?'Подготовка изменилась. Сверьте её перед новым прикреплением.':
        reason instanceof Error?reason.message:'Нет ответа сервера.');
      if(reason instanceof ApiError&&reason.status>=400&&reason.status<500&&![401,408].includes(reason.status)) {
        setPending(null);setConflict(true);
      }
    } finally {running.current=false;if(mounted.current)setBusy(false);}
  }
  const readAgain=()=>{setConflict(false);setError('');setRefresh(value=>value+1);};
  if(query.status==='loading')return <p role="status">Проверяем связь сохранённой версии с подготовкой…</p>;
  if(query.status==='error')return <Callout tone="warning"><p>Связь с подготовкой прочитать не удалось: {query.error}</p>
    <Button variant="secondary" onClick={readAgain}>Проверить связь с подготовкой</Button></Callout>;
  const {preparation,book}=query.data;
  const existing=preparation.source_refs.some(ref=>ref.book_id===book.book_id&&ref.version===book.version&&ref.source_sha256===book.sha256);
  const mayAttach=preparation.readiness.select_source?.allowed===true;
  return <section aria-label="Связь Excel с подготовкой" className="space-y-2 rounded-xl border border-line p-3">
    <p className="break-words">{book.filename} · V{book.version} → {preparation.title}</p>
    {existing?<p role="status">Версия V{book.version} прикреплена к подготовке.</p>:<>
      <p className="text-sm text-muted">Файл сохранён. Прикрепление этой версии не подтверждает строки и не изменяет календарь. Правки Excel сохраняются отдельно.</p>
      {error&&<div role="alert"><Callout tone="warning"><p>Файл сохранён, прикрепление не подтверждено.</p><p>{error}</p></Callout></div>}
      {pending?<Button variant="secondary" disabled={busy} onClick={()=>void save(pending)}>
        {busy?'Прикрепляем…':'Повторить только прикрепление'}</Button>:
        mayAttach&&!conflict&&preparation.source_count<20?<Button onClick={()=>void save({
          request_id:crypto.randomUUID(),expected_revision:preparation.revision,source_refs:[...preparation.source_refs,{
            source_kind:'workbook',book_id:book.book_id,version:book.version,source_sha256:book.sha256,sheet:null,rows:null,
          }],
        })}>Прикрепить V{book.version} к подготовке</Button>:
        !mayAttach?<p>Нет права изменять источники этой подготовки.</p>:
        preparation.source_count>=20?<p>Достигнут предел 20 источников в подготовке.</p>:null}
      {!pending&&<Button variant="secondary" disabled={busy} onClick={readAgain}>Сверить подготовку перед прикреплением</Button>}
    </>}
    <Link className="block text-sm text-accent underline" to={returnPath}>Вернуться к подготовке обслуживания</Link>
  </section>;
}
