import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { TaskTable } from '@/entities/task/TaskTable';
import { WorkdaySignals, type WorkdaySignal } from '@/features/navigation/Workday';
import { readQueries } from '@/shared/api/readQueries';
import { isTaskOverdue, matchesTaskFilter, taskPriority } from '@/shared/lib/operations';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { useSession } from '@/shared/session/SessionContext';
import type { MaintenanceTask, TaskState } from '@/shared/types/domain';
import { Button } from '@/shared/ui/Button';
import { Card } from '@/shared/ui/Card';
import { PageHeader } from '@/shared/ui/PageHeader';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import { TASK_LABELS } from '@/shared/ui/StatusBadge';
import { PerformanceOverview } from './PerformanceOverview';
import '@/pages/director-sections.css';

const stages: readonly TaskState[] = ['draft', 'assigned', 'in_progress', 'submitted', 'rework_required', 'accepted', 'cancelled'];

function orderedAttention(tasks: MaintenanceTask[]) {
  return tasks.filter(task => matchesTaskFilter(task, 'attention')).sort((left, right) =>
    taskPriority(left) - taskPriority(right) || (left.mandatoryDueDate ?? 'z').localeCompare(right.mandatoryDueDate ?? 'z') || left.id.localeCompare(right.id));
}

export function DirectorStatistics({exportTasks}: {exportTasks: (tasks: MaintenanceTask[]) => void}) {
  const {profile} = useSession();
  const [taskAttempt, retryTasks] = useState(0);
  const [equipmentAttempt, retryEquipment] = useState(0);
  const tasks = useApiQuery(readQueries.tasks.load, [taskAttempt], undefined, readQueries.tasks.key);
  const equipment = useApiQuery(readQueries.equipment.load, [equipmentAttempt], undefined, readQueries.equipment.key);
  const totals = useMemo(() => {
    if (!tasks.data) return null;
    const byState = Object.fromEntries(stages.map(stage => [stage, 0])) as Record<TaskState, number>;
    let overdue = 0;
    for (const task of tasks.data) {
      byState[task.state]++;
      if (isTaskOverdue(task)) overdue++;
    }
    return {all: tasks.data.length, byState, overdue, attention: orderedAttention(tasks.data)};
  }, [tasks.data]);
  const signals: WorkdaySignal[] = totals ? [
    {label: 'Всего нарядов', value: totals.all, to: '/tasks?status=all'},
    {label: 'Просрочено', value: totals.overdue, to: '/tasks?status=overdue', tone: 'danger'},
    {label: 'На проверке', value: totals.byState.submitted, to: '/tasks?status=submitted', tone: 'warning'},
    {label: 'Принято', value: totals.byState.accepted, to: '/tasks?status=accepted'},
  ] : [];

  return <div className="space-y-6 director-statistics">
    <PageHeader title="Статистика объекта" description={profile?.siteName} actions={
      <Button variant="secondary" disabled={!tasks.data?.length} onClick={() => {if (tasks.data) exportTasks(tasks.data);}}>Выгрузить задания CSV</Button>
    }/>
    {tasks.status === 'loading' && <LoadingState label="Загружаем статистику нарядов…"/>}
    {tasks.status === 'error' && <ErrorState description={tasks.error} action={<Button variant="secondary" onClick={() => retryTasks(value => value + 1)}>Повторить</Button>}/>}
    <WorkdaySignals label="Состояние нарядов объекта" signals={signals}/>

    <div className="director-statistics-layout">
      <Card className="director-panel" role="region" aria-label="Наряды по состояниям">
        <h2>Наряды по состояниям</h2>
        {totals?.all ? <ul className="director-stage-list">{stages.map(stage => <li key={stage}>
          <Link to={`/tasks?status=${stage}`}>
            <span>{TASK_LABELS[stage]}</span><strong>{totals.byState[stage]}</strong>
            <span className="director-stage-bar" aria-hidden="true"><span style={{width: `${totals.byState[stage] / totals.all * 100}%`}}/></span>
          </Link>
        </li>)}</ul> : <p className="text-sm text-muted">{totals ? 'На объекте пока нет нарядов.' : 'Показатели появятся после загрузки нарядов.'}</p>}
      </Card>
      <Card className="director-panel" role="region" aria-label="Состояние оборудования">
        <div className="director-panel-heading"><h2>Состояние оборудования</h2><Link className="fr-text-link" to="/equipment">Открыть реестр</Link></div>
        {equipment.status === 'loading' && <LoadingState label="Загружаем реестр…"/>}
        {equipment.status === 'error' && <ErrorState description={equipment.error} action={<Button variant="secondary" onClick={() => retryEquipment(value => value + 1)}>Повторить</Button>}/>}
        {equipment.data && <dl className="director-equipment">
          <div><dt>Всего единиц</dt><dd>{equipment.data.length}</dd></div>
          <div><dt>В эксплуатации</dt><dd>{equipment.data.filter(item => item.state === 'active').length}</dd></div>
          <div><dt>Вне эксплуатации</dt><dd>{equipment.data.filter(item => item.state === 'out_of_service').length}</dd></div>
          <div><dt>Списано</dt><dd>{equipment.data.filter(item => item.state === 'retired').length}</dd></div>
        </dl>}
      </Card>
    </div>

    <PerformanceOverview key={profile?.siteId} currentSite/>

    {totals && <Card className="director-attention" role="region" aria-label="Наряды, требующие внимания">
      <div className="director-panel director-panel-heading"><h2>Наряды, требующие внимания</h2><Link className="fr-text-link" to="/tasks?status=attention">Открыть очередь · {totals.attention.length}</Link></div>
      {totals.attention.length ? <TaskTable items={totals.attention.slice(0, 6)}/>
        : <p className="director-panel text-sm text-muted">Нарядов, требующих внимания, сейчас нет.</p>}
    </Card>}
  </div>;
}
