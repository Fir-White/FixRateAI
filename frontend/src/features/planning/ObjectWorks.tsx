import {Link,useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {WorkList,type Calendar} from './SourceCalendar';

const base='/api/v1/maintenance/document-analyses';
type Source={analysis_id:string;filename:string;version:number;manifest:{undone?:boolean};state:string};

export default function ObjectWorks(){
  const [params,setParams]=useSearchParams();
  const list=useApiQuery(()=>request<{items:Source[];total:number}>(base),[]);
  const sources=list.data?.items.filter(s=>!s.manifest.undone&&s.state!=='cancelled')??[];
  const id=params.get('source')||sources[0]?.analysis_id;
  if(list.error)return <p role="alert">{list.error}</p>;
  if(!id)return <p>{list.data?'Загрузите документы, чтобы увидеть работы объекта.':'Открываем документы…'}</p>;
  return <section className="space-y-3">
    <div className="flex flex-wrap items-center gap-3">
      <select value={id} aria-label="Источник работ" className="max-w-full rounded-lg border border-line bg-transparent p-2"
        onChange={event=>{const next=new URLSearchParams(params);next.set('source',event.target.value);setParams(next);}}>
        {sources.map(s=><option key={s.analysis_id} value={s.analysis_id}>{s.filename} · v{s.version}</option>)}
      </select>
      <Link className="text-accent" to={`/planning?mode=documents&analysis=${encodeURIComponent(id)}`}>Открыть в планировании</Link>
      {(list.data?.total??0)>25&&<Link className="text-accent" to="/planning?mode=documents">Все документы</Link>}
    </div>
    <Operations key={id} id={id}/>
  </section>;
}

function Operations({id}:{id:string}){
  const result=useApiQuery(()=>request<{calendar:Calendar|null}>(`${base}/${encodeURIComponent(id)}/source-calendar`),[id]);
  if(!result.data)return <p role="status">{result.error||'Открываем работы…'}</p>;
  const source=result.data.calendar;
  if(!source)return <p>Перечень работ не определён. Проверьте результат разбора документа.</p>;
  return <>
    {source.system&&<h2 className="text-xl font-semibold">{source.system}</h2>}
    <p className="text-sm text-muted">Данные из книги, не утверждённые регламенты. Физическое оборудование учитывается отдельно.</p>
    <WorkList plan={source}/>
  </>;
}
