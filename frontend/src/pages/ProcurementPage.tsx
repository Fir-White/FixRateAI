import { useEffect,useState } from 'react';
import { Link,useSearchParams } from 'react-router-dom';
import {canOpenSection,isChiefEquivalent} from '@/shared/lib/roles';
import { DEMO_MODE } from '@/shared/api/request';
import { procurementPlansQuery, workbooks } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import { Button } from '@/shared/ui/Button';
import { Card } from '@/shared/ui/Card';
import { PageHeader } from '@/shared/ui/PageHeader';
import { EmptyState, ErrorState, LoadingState } from '@/shared/ui/States';
import { ProcurementMonths } from '@/features/planning/ProcurementMonths';
import { DemandWorkspace } from '@/features/planning/DemandWorkspace';
import { AnnualProcurementBoard } from '@/features/planning/AnnualProcurementBoard';
import '@/features/planning/workbook-workspace.css';
import './director-sections.css';

function ProcurementPlans() {
  const [params, setParams] = useSearchParams();
  const [offset, setOffset] = useState(0);
  const [attempt, retry] = useState(0);
  const version = Number(params.get('version') ?? 1);
  const book = Number.isSafeInteger(version) && version > 0 ? params.get('book') : null;
  const source = procurementPlansQuery(offset);
  const files = useApiQuery(source.load, [offset, attempt], undefined, source.key);
  const check = useApiQuery(() => book ? workbooks.scheduleCheck(book, version, 'procurement_plan') : Promise.resolve(null),
    [book, version, attempt], undefined, book ? `procurement:${book}:${version}` : undefined);
  const selected = files.data?.items.find(item => item.book_id === book && item.version === version);

  function select(bookId: string | null, nextVersion: number | null) {
    if (bookId && nextVersion != null) setParams(old=>{
      const next=new URLSearchParams(old);next.set('section','xlsx');next.set('book',bookId);next.set('version',String(nextVersion));return next;
    });
  }

  const retryButton = <Button variant="secondary" onClick={() => retry(count => count + 1)}>Повторить</Button>;
  return <div className="director-procurement-layout">
    <Card className="director-panel" role="region" aria-label="Планы закупок">
      <h2>Планы закупок</h2>
      {files.status === 'loading' && <LoadingState label="Загружаем планы закупок…"/>}
      {files.status === 'error' && <ErrorState description={files.error} action={retryButton}/>}
      {files.status === 'success' && (files.data.items.length > 0 ? <>
        <ul className="schedule-files__list">
          {files.data.items.map(item => item.book_id && item.version != null && <li key={item.book_id}>
            <button type="button" className="schedule-files__row" aria-pressed={selected === item}
              onClick={() => select(item.book_id, item.version)}>
              <strong>{item.filename}</strong><span>Версия {item.version}</span>
            </button>
          </li>)}
        </ul>
        {files.data.total > 25 && <nav className="fr-pagination" aria-label="Страницы планов закупок">
          <span>{offset + 1}–{Math.min(offset + 25, files.data.total)} из {files.data.total}</span>
          <div><Button variant="secondary" disabled={!offset} onClick={() => setOffset(value => value - 25)}>Назад</Button>
          <Button variant="secondary" disabled={offset + 25 >= files.data.total} onClick={() => setOffset(value => value + 25)}>Далее</Button></div>
        </nav>}
      </> : <EmptyState title="Сохранённых планов закупок пока нет" description="Сводка появится после сохранения плана главным инженером."/>)}
    </Card>
    <Card className="director-panel workbook-review" role="region" aria-label="Сводка плана закупок">
      <h2>Суммы по месяцам</h2>
      {selected && <p className="text-sm text-muted">{selected.filename} · версия {selected.version}</p>}
      {!book && <p className="text-sm text-muted">Выберите план, чтобы увидеть позиции и плановые суммы.</p>}
      {book && check.status === 'loading' && <LoadingState label="Открываем сводку…"/>}
      {book && check.status === 'error' && <ErrorState description={check.error} action={retryButton}/>}
      {check.data && (check.data.procurement?.length ? <ProcurementMonths rows={check.data.procurement} incomplete={check.data.issue_count > 0}/>
        : <p className="text-sm text-muted">В этой версии нет проверенных позиций.</p>)}
    </Card>
  </div>;
}

export function ProcurementPage() {
  const {profile} = useSession();
  const [params,setParams]=useSearchParams();
  const section=params.get('section')??(params.has('book')?'xlsx':'annual');
  const [visited,setVisited]=useState({annual:section==='annual',demand:section==='demand',xlsx:section==='xlsx'});
  useEffect(()=>setVisited(current=>({...current,[section==='xlsx'?'xlsx':section==='demand'?'demand':'annual']:true})),[section]);
  const scope=`${profile?.userId}:${profile?.siteId}:${profile?.role}`;
  return <div className="space-y-6">
    <PageHeader title="Закупки" description={profile?.siteName}/>
    {params.get('workspace')&&canOpenSection(profile,'planning')&&<Link className="text-sm text-accent underline"
      to={`/planning?${new URLSearchParams({mode:'workspace',workspace:params.get('workspace')!})}`}>Вернуться к подготовке обслуживания</Link>}
    {DEMO_MODE ? <EmptyState title="Нет сохранённых планов" description="Планы закупок доступны на рабочем сервере."/>
      : <div key={scope} className="space-y-4">
        <nav aria-label="Виды потребности" className="flex flex-wrap gap-2">
          <Button variant="secondary" aria-pressed={section==='annual'} onClick={()=>setParams(old=>{const next=new URLSearchParams(old);next.set('section','annual');return next;})}>Годовой план закупок</Button>
          <Button variant="secondary" aria-pressed={section==='demand'} onClick={()=>setParams(old=>{const next=new URLSearchParams(old);next.set('section','demand');return next;})}>Потребность по версии плана</Button>
          <Button variant="secondary" aria-pressed={section==='xlsx'} onClick={()=>setParams(old=>{const next=new URLSearchParams(old);next.set('section','xlsx');return next;})}>Сводки из XLSX</Button>
        </nav>
        {(visited.annual||section==='annual')&&<div hidden={section!=='annual'} inert={section!=='annual'}>
          <AnnualProcurementBoard/>
        </div>}
        {(visited.demand||section==='demand')&&<div hidden={section!=='demand'} inert={section!=='demand'}>
          <DemandWorkspace role={profile?.role??'director'} mayWrite={isChiefEquivalent(profile)} scope={scope}/>
        </div>}
        {(visited.xlsx||section==='xlsx')&&<div hidden={section!=='xlsx'} inert={section!=='xlsx'}><ProcurementPlans/></div>}
      </div>}
  </div>;
}
