import { dateTimeFormatter } from "@/shared/lib/dateTimeFormatter";
import { readQueries } from "@/shared/api/readQueries";
import { Disclosure } from "@/shared/ui/Disclosure";
import { ConnectionRequired } from "@/shared/ui/ConnectionRequired";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { TASK_LABELS } from "@/shared/ui/StatusBadge";
import type { MaintenanceTask } from "@/shared/types/domain";
import { EmployeeCalendar } from "@/features/workforce/EmployeeCalendar";
import { managementApi } from "@/shared/api/management";
import { DEMO_MODE } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { formatDate,todayAt } from "@/shared/lib/format";
import { ROLE_LABELS, hasPermission } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import type { Role } from "@/shared/types/domain";
import type { CrewRecord,ShiftRule,StaffMember,Workforce } from "@/shared/types/management";
import { patternDefaults } from "@/shared/types/management";
import { readCalendarPattern } from "@/shared/lib/calendarPattern";
import { FormErrors, RuleSection, revealField, sectionErrors, type FieldError } from "@/features/settings/SectionForm";
import { CalendarPatternEditor } from "@/features/settings/CalendarPatternEditor";
import { Button } from "@/shared/ui/Button";
import { FieldCaption, Input,Select  } from "@/shared/ui/Form";
import { Card,CardHeader } from "@/shared/ui/Card";
import { Callout } from "@/shared/ui/Callout";
import { PageHeader } from "@/shared/ui/PageHeader";
import { LoadingState,ErrorState } from "@/shared/ui/States";
import { Icon } from "@/shared/ui/Icon";
import { Modal } from "@/shared/ui/Modal";
import "./workforce-e3.css";

type Run = (action:()=>Promise<unknown>,message:string)=>Promise<boolean>;

export function WorkforceSettingsPage() {
  return DEMO_MODE ? <ConnectionRequired title="Команда и смены" description="Роли, состав бригад, квалификации и рабочие интервалы." capabilities={["Роли и периоды работы сотрудников", "Бригады, квалификации и правила смен", "Исключения и календарь доступности"]}/> : <LiveWorkforceSettingsPage/>;
}
function LiveWorkforceSettingsPage() {
  const {profile}=useSession();const [refresh,setRefresh]=useState(0);
  const [params,setParams]=useSearchParams();
  const [search,setSearch]=useState("");
  const [busy,setBusy]=useState(false);const [error,setError]=useState("");const [notice,setNotice]=useState("");
  const query=useApiQuery(readQueries.workforce.load,[refresh],undefined,readQueries.workforce.key);
  const tasksQuery=useApiQuery(readQueries.tasks.load,[],undefined,readQueries.tasks.key);
  const allTasks: MaintenanceTask[] = tasksQuery.status==="success" ? tasksQuery.data.filter(t=>t.state!=="cancelled") : [];
  const isAdmin = profile?.role === "admin" || profile?.role === "chief_engineer" || hasPermission(profile,"site_access");
  const managesAccess=query.data?.capabilities?.manage_access===true;
  const pendingApps = query.data?.applications?.length ?? 0;
  const sections: [string,string][] = isAdmin
    ? [
        ["staff", `Сотрудники`],
        ...(managesAccess ? [["access", pendingApps > 0 ? `Доступ и заявки (${pendingApps})` : "Доступ и заявки"] as [string,string]] : []),
        ["settings", "Бригады и допуски"],
      ]
    : [["staff","Сотрудники"]];
  const area = sections.find(([key])=>key===params.get("view"))?.[0]??"staff";
  const selected = params.get("staff")??"";
  function navigateSection(view: string, staff?: string) {
    setParams(old => {
      const next = new URLSearchParams(old);
      next.delete("panel");
      if (view === "staff") next.delete("view"); else next.set("view",view);
      if (staff) next.set("staff",staff); else next.delete("staff");
      return next;
    });
  }
  const mayEdit=query.data?.capabilities?.edit_workforce===true;
  const today=todayAt(profile?.timezone??"Asia/Yekaterinburg");
  const run:Run=async(action,message)=>{if(busy)return false;setBusy(true);setError("");setNotice("");try{await action();setNotice(message);setRefresh(n=>n+1);return true;}catch(failure){setError(failure instanceof Error?failure.message:"Не удалось сохранить");return false;}finally{setBusy(false);}};

  if(query.status==="loading")return <LoadingState label="Загрузка сотрудников и смен"/>;
  if(query.status==="error")return <ErrorState description={query.error}/>;
  const data=query.data;
  const member=data.staff.find(m=>m.user_id===selected);
  const activeExecutors = data.staff.filter(s => s.role === "executor" && s.is_active);
  const managersCount = data.staff.filter(s => s.role !== "executor" && s.is_active).length;
  const freeExecutors = activeExecutors.filter(ex => !allTasks.some(t => t.assignees.some(a => a.executorId === ex.user_id)));
  const totalAssignedHours = allTasks.reduce((sum, t) => sum + Number(t.normHours || 0), 0);

  return <div className="space-y-5">
    <PageHeader
      title="Команда и смены"
      description="Сотрудники объекта, распределение нарядов, доступы и настройки команды."
    />
    {error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}{notice&&<Callout tone="success">{notice}</Callout>}

    {!member && (
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
          <p className="text-xs font-medium text-muted">Команда объекта</p>
          <p className="mt-1.5 text-2xl font-semibold tracking-tight text-ink tabular-nums">{data.staff.length}</p>
          <p className="mt-1 text-xs text-muted">{activeExecutors.length} исполн. · {managersCount} управл.</p>
        </div>
        <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
          <p className="text-xs font-medium text-muted">Назначено нарядов</p>
          <p className="mt-1.5 text-2xl font-semibold tracking-tight text-accent tabular-nums">{allTasks.length}</p>
          <p className="mt-1 text-xs text-muted tabular-nums">{totalAssignedHours.toFixed(0)} ч плановой нагрузки</p>
        </div>
        <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
          <p className="text-xs font-medium text-muted">Свободны сейчас</p>
          <p className="mt-1.5 text-2xl font-semibold tracking-tight text-ink tabular-nums">{freeExecutors.length}</p>
          <p className="mt-1 truncate text-xs text-muted">
            {freeExecutors.length > 0 ? freeExecutors[0].full_name : "Все исполнители загружены"}
          </p>
        </div>
        <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
          <p className="text-xs font-medium text-muted">Заявки на доступ</p>
          <p className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${data.applications.length > 0 ? "text-amber-200" : "text-ink"}`}>
            {data.applications.length}
          </p>
          <p className="mt-1 text-xs text-muted">
            {data.applications.length > 0 ? "Ожидают подтверждения" : "Новых заявок нет"}
          </p>
        </div>
      </div>
    )}

    {sections.length>1 && !member && (
      <div role="tablist" aria-label="Раздел команды" className="inline-flex flex-wrap gap-1.5 rounded-xl border border-[#1a2a31] bg-[#101c22] p-1">
        {sections.map(([key,title])=>(
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={area===key}
            disabled={busy}
            onClick={()=>navigateSection(key)}
            className={`rounded-lg px-3.5 py-2 text-xs font-medium transition ${
              area===key
                ? "border border-accent/40 bg-accent/15 text-accent"
                : "border border-transparent text-muted hover:text-ink"
            }`}
          >
            {title}
          </button>
        ))}
      </div>
    )}

    <div hidden={area!=="staff"} className="space-y-5">
    {member ? <>
      <Button type="button" variant="ghost" onClick={()=>navigateSection("staff")}><Icon name="back" size={15}/>Все сотрудники</Button>
      <Employee key={`${member.user_id}:${refresh}`} person={member} data={data} tasks={allTasks} isAdmin={isAdmin} managesAccess={managesAccess} mayEdit={mayEdit} today={today} busy={busy} run={run}/>
    </> : <StaffDirectory staff={data.staff} tasks={allTasks} search={search} onSearch={setSearch} onSelect={id=>navigateSection("staff",id)}
        managesAccess={managesAccess} busy={busy} run={run}/>}
    </div>

    {area==="access"&&<Enrollment data={data} today={today} busy={busy} run={run}/>}

    {area==="settings"&&(
      <div className="grid gap-5 lg:grid-cols-2">
        <CrewSettings key={`crews:${refresh}`} data={data} today={today} mayEdit={mayEdit} busy={busy} run={run}/>
        <div className="space-y-4">
          <Card className="space-y-3 p-5">
            <div>
              <h2 className="text-lg font-semibold">Виды допусков</h2>
              <p className="mt-0.5 text-xs text-muted">Справочник квалификаций и обязательных сроков проверки.</p>
            </div>
            {data.skills.length ? (
              <ul className="divide-y divide-line/60 text-sm">
                {data.skills.map(skill=>(
                  <li key={skill.id} className="flex items-center justify-between gap-3 py-2.5">
                    <span className="font-medium text-ink">{skill.name}</span>
                    <span className="text-xs text-muted">{skill.validity_required ? "Со сроком действия" : "Бессрочный"}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted">Виды допусков ещё не заданы.</p>
            )}
          </Card>
          {mayEdit&&<SkillCreate busy={busy} run={run}/>}
        </div>
      </div>
    )}
  </div>;
}

function initialsOf(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return name.slice(0, 2).toUpperCase() || "С";
}

function StaffDirectory({staff, tasks, search, onSearch, onSelect, managesAccess, busy, run}: {
  staff: StaffMember[]; tasks: MaintenanceTask[]; search: string; onSearch: (search:string)=>void; onSelect: (id:string)=>void;
  managesAccess: boolean; busy: boolean; run: Run;
}) {
  const [createOpen,setCreateOpen]=useState(false);
  const [roleFilter,setRoleFilter]=useState<"all"|"executor"|"management">("all");
  const [newName,setNewName]=useState("");const [newEmail,setNewEmail]=useState("");
  const [newPassword,setNewPassword]=useState("");const [newRole,setNewRole]=useState<Role>("executor");
  const [newActive,setNewActive]=useState(true);
  const term = search.trim().toLocaleLowerCase("ru");
  const matches = staff.filter(person => {
    if (roleFilter === "executor" && person.role !== "executor") return false;
    if (roleFilter === "management" && person.role === "executor") return false;
    return `${person.full_name} ${person.email} ${ROLE_LABELS[person.role]}`.toLocaleLowerCase("ru").includes(term);
  });
  const [offset,setOffset] = useState(0);
  const pageStart = Math.min(offset, 25*Math.max(0,Math.ceil(matches.length/25)-1));
  async function createAccount(event: React.FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!managesAccess||busy)return;
    let created="";
    const saved=await run(async()=>{
      const result=await managementApi.createStaff({full_name:newName.trim(),email:newEmail.trim(),password:newPassword,role:newRole,is_active:newActive});
      created=result.user_id;
    },"Сотрудник создан");
    if(saved){
      setNewName("");setNewEmail("");setNewPassword("");setNewRole("executor");setNewActive(true);setCreateOpen(false);
      if(created)onSelect(created);
    }
  }
  return <section className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="w-64">
          <Input leadingIcon={<Icon name="search" size={16}/>} value={search} placeholder="Имя, почта или роль…" onChange={event=>{onSearch(event.target.value);setOffset(0);}}/>
        </div>
        <div className="inline-flex rounded-lg border border-[#1a2a31] bg-[#101c22] p-0.5 text-xs">
          {([["all","Все"],["executor","Исполнители"],["management","Управление"]] as const).map(([key,label])=>(
            <button
              key={key}
              type="button"
              onClick={()=>{setRoleFilter(key);setOffset(0);}}
              className={`rounded-md px-2.5 py-1.5 font-medium transition ${roleFilter===key?"bg-[#113834] text-[#9bf0e4]":"text-muted hover:text-ink"}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {managesAccess&&!createOpen&&<Button size="sm" onClick={()=>setCreateOpen(true)}>+ Добавить сотрудника</Button>}
    </div>

    {managesAccess&&createOpen&&<Card className="space-y-4 border-accent/30 p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div><h3 className="font-semibold">Новый сотрудник</h3>
          <p className="text-xs text-muted">Создайте учётную запись и сразу выдайте доступ к объекту. Пароль передайте сотруднику лично.</p></div>
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={()=>setCreateOpen(false)}>Закрыть</Button>
      </div>
      <form className="space-y-4" onSubmit={e=>void createAccount(e)}>
        <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
          <label className="text-sm"><FieldCaption>ФИО нового сотрудника</FieldCaption>
            <Input aria-label="ФИО нового сотрудника" required value={newName} onChange={e=>setNewName(e.target.value)}/></label>
          <label className="text-sm"><FieldCaption>Email нового сотрудника</FieldCaption>
            <Input aria-label="Email нового сотрудника" type="email" required value={newEmail} onChange={e=>setNewEmail(e.target.value)}/></label>
          <label className="text-sm"><FieldCaption>Начальный пароль</FieldCaption>
            <Input aria-label="Начальный пароль" type="text" minLength={12} autoComplete="new-password" required value={newPassword} onChange={e=>setNewPassword(e.target.value)}/></label>
          <label className="text-sm"><FieldCaption>Роль нового сотрудника</FieldCaption>
            <RoleSelect value={newRole} onChange={setNewRole}/></label>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={newActive} onChange={e=>setNewActive(e.target.checked)}/>Учётная запись и доступ активны</label>
        </fieldset>
        <p className="text-xs text-muted">Пароль — не менее 12 символов. Сотрудник сможет войти сразу и сменить пароль в профиле.</p>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy||!newName.trim()||!newEmail.trim()||newPassword.length<12}>Создать сотрудника</Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={()=>setCreateOpen(false)}>Отмена</Button>
        </div>
      </form>
    </Card>}

    {matches.length>0 ? <>
      <div className="overflow-x-auto rounded-xl border border-[#1a2a31] bg-[#101c22]">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[#1a2a31] bg-[#142329]/55 text-[11px] font-medium text-muted">
            <tr>
              <th className="px-4 py-3">Сотрудник</th>
              <th className="px-4 py-3">Роль</th>
              <th className="px-4 py-3">Загрузка</th>
              <th className="px-4 py-3">Доступ</th>
              <th className="px-4 py-3 text-right"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1a2a31]">
            {matches.slice(pageStart,pageStart+25).map(person => {
              const personTasks = tasks.filter(t => t.assignees.some(a => a.executorId === person.user_id));
              const personHours = personTasks.reduce((s, t) => s + Number(t.normHours || 0), 0);
              return (
                <tr
                  key={person.user_id}
                  onClick={()=>onSelect(person.user_id)}
                  className="cursor-pointer transition hover:bg-[#142329]/70"
                >
                  <td className="px-4 py-3.5">
                    <div className="flex items-center gap-3">
                      <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#113834] text-xs font-semibold text-[#9bf0e4]">
                        {initialsOf(person.full_name)}
                      </span>
                      <div className="min-w-0">
                        <p className="font-medium text-ink">{person.full_name}</p>
                        <p className="truncate text-[11px] text-muted">{person.email}</p>
                      </div>
                    </div>
                  </td>
                  <td className="px-4 py-3.5 whitespace-nowrap">
                    <span className="rounded-md bg-white/[0.06] px-2.5 py-1 text-[11px] font-medium text-ink-soft">
                      {ROLE_LABELS[person.role]}
                    </span>
                  </td>
                  <td className="px-4 py-3.5 whitespace-nowrap tabular-nums">
                    {personTasks.length > 0 ? (
                      <span className="text-ink">
                        <strong>{personTasks.length}</strong> наряд.{' '}
                        <span className="text-muted">· {personHours.toFixed(0)} ч</span>
                      </span>
                    ) : (
                      <span className="text-muted">—</span>
                    )}
                  </td>
                  <td className="px-4 py-3.5 whitespace-nowrap">
                    <span className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium ${
                      person.is_active ? "bg-[#103228] text-[#9bf0cf]" : "bg-white/[0.06] text-muted"
                    }`}>
                      <span className={`h-1.5 w-1.5 rounded-full ${person.is_active ? "bg-[#4fd1a5]" : "bg-muted"}`} aria-hidden="true"/>
                      {person.is_active ? "Активен" : "Отключён"}
                    </span>
                  </td>
                  <td className="px-4 py-3.5 text-right text-muted">
                    <Icon name="chevron" size={14}/>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {matches.length>25&&<nav className="fr-pagination" aria-label="Страницы списка сотрудников">
        <Button variant="secondary" disabled={pageStart===0} onClick={()=>setOffset(pageStart-25)}>Предыдущая</Button>
        <span>{pageStart+1}–{Math.min(pageStart+25,matches.length)} из {matches.length}</span>
        <Button variant="secondary" disabled={pageStart+25>=matches.length} onClick={()=>setOffset(pageStart+25)}>Следующая</Button>
      </nav>}
    </> : <p className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-6 text-center text-sm text-muted">{term || roleFilter !== "all" ? "По этому фильтру сотрудников нет." : "В объекте пока нет сотрудников."}</p>}
  </section>;
}

function Enrollment({data,today,busy,run}: {data:Workforce;today:string;busy:boolean;run:Run}) {
  const query=useApiQuery(()=>managementApi.enrollment(),[]);
  const [role,setRole]=useState<Role>("executor");
  const [copied,setCopied]=useState(false);
  const [rejection, setRejection]=useState<Workforce["applications"][number]>();
  const copyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch { /* ignore */ }
  };
  return <div className="grid gap-5 lg:grid-cols-2">
    <Card className="space-y-4 p-5">
      <div>
        <h2 className="text-base font-semibold">Код компании для регистрации</h2>
        <p className="mt-1 text-xs text-muted">Передайте код сотруднику — он введёт его на странице регистрации, после чего заявка появится справа.</p>
      </div>
      {query.status==="success"&&query.data.code&&(
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#1a2a31] bg-canvas-soft/60 px-4 py-3">
          <code className="break-all font-mono text-sm font-semibold text-accent">{query.data.code}</code>
          <Button size="sm" variant="secondary" onClick={()=>void copyCode(query.data.code!)}>
            {copied ? "Скопировано ✓" : "Скопировать код"}
          </Button>
        </div>
      )}
      {query.status==="success"&&!query.data.code&&<Button variant="secondary" disabled={busy} onClick={()=>run(()=>managementApi.createEnrollment(),"Код компании создан")}>Создать код регистрации</Button>}
      {query.status==="error"&&<div role="alert">{query.error}</div>}
    </Card>

    <Card className="space-y-4 p-5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Входящие заявки на доступ</h2>
        <span className="rounded-md bg-white/[0.06] px-2 py-0.5 text-xs tabular-nums text-muted">{data.applications.length}</span>
      </div>
      {!data.applications.length && <p className="text-sm text-muted">Новых заявок на доступ сейчас нет.</p>}
      {!!data.applications.length&&<label className="block space-y-1 text-sm"><FieldCaption>Роль для одобрения</FieldCaption><RoleSelect value={role} onChange={setRole}/></label>}
      {data.applications.map(person=><div key={person.application_id} className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3"><p className="min-w-0 break-words text-sm font-medium">{person.full_name}<span className="block text-xs font-normal text-muted">{person.email}</span></p><div className="flex flex-wrap gap-2"><Button size="sm" disabled={busy} onClick={()=>run(()=>managementApi.decideApplication(person.application_id,person.revision,role,"accepted",today),"Доступ сотруднику выдан")}>Одобрить</Button><Button size="sm" variant="ghost" disabled={busy} onClick={()=>setRejection(person)}>Отклонить</Button></div></div>)}
      <Modal open={!!rejection} title="Отклонить заявку?" onClose={()=>setRejection(undefined)}
        footer={<><Button variant="secondary" onClick={()=>setRejection(undefined)}>Отмена</Button>
          <Button variant="danger" disabled={busy} onClick={async()=>{
            if (rejection&&await run(()=>managementApi.decideApplication(rejection.application_id,rejection.revision,role,"rejected",today),"Заявка отклонена")) setRejection(undefined);
          }}>Отклонить заявку</Button></>}>
        <p className="font-semibold">{rejection?.full_name}</p>
        <p className="mt-2 text-muted">У сотрудника не будет доступа к этому объекту.</p>
      </Modal>
    </Card>
  </div>;
}

const TARGET_ROLES: Role[] = ["executor", "chief_engineer", "director"];

function RoleSelect({value,onChange,includeAll=false}: {value:Role;onChange:(role:Role)=>void;includeAll?:boolean}) {
  const options: Role[] = includeAll
    ? (Object.keys(ROLE_LABELS) as Role[])
    : (TARGET_ROLES.includes(value) ? TARGET_ROLES : [...TARGET_ROLES, value]);
  return <Select aria-label="Роль сотрудника" value={value} onChange={e=>onChange(e.target.value as Role)}>{options.map(role=><option key={role} value={role}>{ROLE_LABELS[role]}</option>)}</Select>;
}

function Employee({person,data,tasks,isAdmin,managesAccess,mayEdit,today,busy,run}: {person:StaffMember;data:Workforce;tasks:MaintenanceTask[];isAdmin:boolean;managesAccess:boolean;mayEdit:boolean;today:string;busy:boolean;run:Run}) {
  const [role,setRole]=useState(person.role);const [active,setActive]=useState(person.membership_is_active??person.is_active);
  const [from,setFrom]=useState(person.employed_from??"");const [until,setUntil]=useState(person.employed_until??"");
  const [accountName,setAccountName]=useState(person.full_name);const [accountEmail,setAccountEmail]=useState(person.email);
  const [accountActive,setAccountActive]=useState(person.account_is_active??person.is_active);
  const [newPassword,setNewPassword]=useState("");
  const [shift,setShift]=useState<ShiftRule|null|undefined>();
  const myTasks = tasks
    .filter(t => t.assignees.some(a => a.executorId === person.user_id))
    .sort((a, b) => (a.scheduledStart || a.mandatoryDueDate || "z").localeCompare(b.scheduledStart || b.mandatoryDueDate || "z"));
  const totalHours = myTasks.reduce((s, t) => s + Number(t.normHours || 0), 0);
  const inWorkCount = myTasks.filter(t => t.state === "in_progress").length;
  const reviewCount = myTasks.filter(t => t.state === "submitted").length;
  return <section aria-label="Карточка сотрудника" className="space-y-5">
    <Card className="p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-ink">{person.full_name}</h2>
          <p className="text-xs text-muted">{ROLE_LABELS[person.role]} · {person.email} · {person.is_active ? "Доступ включён" : "Доступ отключён"}</p>
        </div>
        {myTasks.length > 0 && (
          <Link to={`/tasks?assignee=${encodeURIComponent(person.user_id)}`} className="text-xs font-medium text-accent hover:underline">
            Открыть все в «Нарядах» →
          </Link>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-lg border border-line/70 bg-canvas-soft/60 px-3 py-2.5">
          <p className="text-[11px] text-muted">Активных нарядов</p>
          <p className="mt-0.5 text-lg font-semibold tabular-nums text-accent">{myTasks.length}</p>
        </div>
        <div className="rounded-lg border border-line/70 bg-canvas-soft/60 px-3 py-2.5">
          <p className="text-[11px] text-muted">Плановая нагрузка</p>
          <p className="mt-0.5 text-lg font-semibold tabular-nums text-ink">{totalHours.toFixed(1)} ч</p>
        </div>
        <div className="rounded-lg border border-line/70 bg-canvas-soft/60 px-3 py-2.5">
          <p className="text-[11px] text-muted">В работе</p>
          <p className="mt-0.5 text-lg font-semibold tabular-nums text-sky-300">{inWorkCount}</p>
        </div>
        <div className="rounded-lg border border-line/70 bg-canvas-soft/60 px-3 py-2.5">
          <p className="text-[11px] text-muted">На приёмке</p>
          <p className="mt-0.5 text-lg font-semibold tabular-nums text-amber-300">{reviewCount}</p>
        </div>
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-ink">Назначенные задачи</h3>
        {!myTasks.length ? (
          <p className="text-sm text-muted">На этого сотрудника сейчас нет назначенных нарядов.</p>
        ) : (
          <ul className="divide-y divide-line/60 rounded-xl border border-line/70">
            {myTasks.slice(0, 12).map(t => {
              const dt = (t.scheduledStart || t.mandatoryDueDate || "").slice(0, 10);
              const dtLabel = dt ? dt.split("-").reverse().join(".") : "—";
              return (
                <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs">
                  <Link to={`/tasks/${t.id}`} className="min-w-0 flex-1 font-medium text-ink hover:text-accent">
                    <span className="mr-2 font-mono text-muted">{t.code}</span>
                    <span>{t.title}</span>
                  </Link>
                  <div className="flex items-center gap-3 tabular-nums text-muted">
                    <span>{dtLabel}</span>
                    {t.normHours ? <span>{Number(t.normHours).toFixed(1)} ч</span> : null}
                    <span className="rounded bg-[#113834] px-2 py-0.5 text-[11px] text-[#9bf0e4]">
                      {TASK_LABELS[t.state] ?? t.state}
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {myTasks.length > 12 && (
          <p className="text-xs text-muted">
            Показаны первые 12 из {myTasks.length}.{' '}
            <Link to={`/tasks?assignee=${encodeURIComponent(person.user_id)}`} className="text-accent hover:underline">
              Показать все →
            </Link>
          </p>
        )}
      </div>
    </Card>

    <Card><details className="fr-rule-section px-5" open={managesAccess||undefined}><summary className="cursor-pointer py-3 text-sm font-medium">Роль и период работы{!managesAccess&&" · только просмотр"}</summary>
      <form className="space-y-4 p-5" onSubmit={e=>{e.preventDefault();if(managesAccess)run(()=>managementApi.saveStaff(person.user_id,{expected_revision:person.revision,role,is_active:active,employed_from:from||null,employed_until:until||null}),"Роль и период работы сохранены");}}><fieldset disabled={busy||!managesAccess} className="grid gap-4 sm:grid-cols-3"><label className="text-sm"><FieldCaption>Роль</FieldCaption><RoleSelect value={role} onChange={setRole} includeAll={isAdmin}/></label><label className="text-sm"><FieldCaption>Работает с</FieldCaption><Input aria-label="Работает с" type="date" value={from} onChange={e=>setFrom(e.target.value)}/></label><label className="text-sm"><FieldCaption>Работает по</FieldCaption><Input aria-label="Работает по" type="date" value={until} onChange={e=>setUntil(e.target.value)}/></label><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={e=>setActive(e.target.checked)}/>Доступ к объекту включён</label></fieldset>{managesAccess&&<Button type="submit" disabled={busy}>Сохранить роль и период работы</Button>}</form>
    </details></Card>
    {managesAccess&&<Card className="px-5 py-3"><details open={managesAccess||undefined}>
      <summary className="cursor-pointer py-1 text-sm font-medium">Настройки учётной записи и сброс пароля</summary>
      <div className="mt-4 space-y-4 pb-2">
        <p className="text-sm text-muted">Вход в систему, ФИО и email. Отключение учётной записи завершает активные сессии сотрудника на всех объектах.</p>
        <p className="text-sm" role="status">{person.account_is_active===false?"Учётная запись отключена":"Учётная запись активна"}{person.membership_is_active===false?" · доступ к объекту отключён":" · доступ к объекту включён"}</p>
        <form className="space-y-4" onSubmit={e=>{e.preventDefault();if(managesAccess)void run(()=>managementApi.saveAccount(person.user_id,{expected_revision:person.account_revision??person.revision,full_name:accountName.trim(),email:accountEmail.trim(),is_active:accountActive}),"Учётная запись сохранена");}}>
          <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
            <label className="text-sm"><FieldCaption>ФИО в учётной записи</FieldCaption>
              <Input aria-label="ФИО в учётной записи" required value={accountName} onChange={e=>setAccountName(e.target.value)}/></label>
            <label className="text-sm"><FieldCaption>Email учётной записи</FieldCaption>
              <Input aria-label="Email учётной записи" type="email" required value={accountEmail} onChange={e=>setAccountEmail(e.target.value)}/></label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={accountActive} onChange={e=>setAccountActive(e.target.checked)}/>Учётная запись активна (вход разрешён)</label>
          </fieldset>
          <Button type="submit" disabled={busy}>Сохранить учётную запись</Button>
        </form>
        <details className="border-t border-line pt-3">
          <summary className="cursor-pointer text-sm font-medium">Сбросить пароль сотрудника</summary>
          <form className="mt-3 space-y-3" onSubmit={async e=>{e.preventDefault();if(newPassword.length<12)return;const saved=await run(()=>managementApi.resetPassword(person.user_id,{expected_revision:person.account_revision??person.revision,password:newPassword}),"Пароль изменён, активные сессии сотрудника завершены");if(saved)setNewPassword("");}}>
            <fieldset disabled={busy} className="space-y-2">
              <label className="block max-w-md space-y-1 text-sm"><FieldCaption>Новый пароль сотрудника</FieldCaption>
                <Input aria-label="Новый пароль сотрудника" type="text" minLength={12} autoComplete="new-password" required value={newPassword} onChange={e=>setNewPassword(e.target.value)}/></label>
              <p className="text-xs text-muted">Не менее 12 символов. После смены пароля все сессии сотрудника будут завершены.</p>
            </fieldset>
            <Button type="submit" variant="secondary" disabled={busy||newPassword.length<12}>Сменить пароль сотрудника</Button>
          </form>
        </details>
      </div>
    </details></Card>}
  {person.role==="executor"&&<>
    <Card className="space-y-3 p-5"><div className="flex flex-wrap items-center justify-between gap-3"><h3 className="font-semibold">Регулярные смены</h3>{mayEdit&&<Button variant="secondary" disabled={busy} onClick={()=>setShift(null)}>Добавить смену</Button>}</div>
      {!person.shifts.length&&<p className="text-sm text-muted">Смен нет. Для назначения нужно задать смену или отдельный рабочий интервал.</p>}
      {person.shifts.map(row=><div key={row.shift_rule_id} className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3"><p>{row.label} · {row.starts_local.slice(0,5)}–{row.ends_local.slice(0,5)}<span className="block text-xs text-muted">{row.is_active ? "Действует" : "Отключена"} · с {formatDate(row.valid_from)}{row.valid_until ? ` по ${formatDate(row.valid_until)}` : ""} · {row.status==="available" ? "Рабочее время" : "Не работает"}</span></p>{mayEdit&&<Button variant="ghost" disabled={busy} onClick={()=>setShift(row)}>Изменить смену</Button>}</div>)}
    </Card>
    {mayEdit&&shift!==undefined&&<ShiftEditor key={shift?.shift_rule_id??"new"} initial={shift} today={today} busy={busy} onClose={()=>setShift(undefined)} onSave={value=>run(()=>managementApi.saveShift(person.user_id,value),"Смена сохранена")}/>}
    <RuleSection title="Отсутствия и отдельные интервалы" summary={`Записей: ${person.exceptions.length}`}><Exceptions person={person} today={today} busy={busy} mayEdit={mayEdit} timezone={data.timezone} run={run}/></RuleSection>
    <RuleSection title="Квалификации и допуски" summary={`Записей: ${person.qualifications.length}`}><Qualifications person={person} data={data} today={today} busy={busy} mayEdit={mayEdit} run={run}/></RuleSection>
    <EmployeeCalendar person={person} today={today} timezone={data.timezone}/>
  </>}
  </section>;
}

function ShiftEditor({initial,today,busy,onSave,onClose}: {initial:ShiftRule|null;today:string;busy:boolean;onSave:(value:ShiftRule)=>Promise<boolean>;onClose:()=>void}) {
  const [storedPattern] = useState(() => initial ? readCalendarPattern(initial.pattern) : null);
  const [value,setValue]=useState<ShiftRule>(initial ? {...initial,pattern:storedPattern?.ok ? storedPattern.value : initial.pattern,expected_revision:initial.revision} : {label:"Дневная смена",pattern:patternDefaults(today),valid_from:today,valid_until:null,starts_local:"09:00",ends_local:"17:00",status:"available",is_active:true});
  const [errors,setErrors]=useState<FieldError[]>([]);
  const set=(part:Partial<ShiftRule>)=>setValue({...value,...part});
  if (storedPattern && !storedPattern.ok) return <Card className="space-y-4 p-5"><h3 className="font-semibold">{initial?.label}</h3><div role="alert"><Callout tone="danger">{storedPattern.error}</Callout></div><Button type="button" variant="ghost" onClick={onClose}>Закрыть смену</Button></Card>;
  return <Card><CardHeader title={initial ? "Изменить смену" : "Новая регулярная смена"}/><form noValidate className="space-y-4 p-5" onSubmit={async e=>{e.preventDefault();const invalid=sectionErrors(e.currentTarget);setErrors(invalid);if(invalid.length){revealField(invalid[0].field);return;}if(await onSave(value))onClose();}}><FormErrors errors={errors}/><fieldset disabled={busy} className="space-y-4"><div className="grid gap-3 sm:grid-cols-2">
    <label className="text-sm"><FieldCaption>Название смены</FieldCaption><Input aria-label="Название смены" required value={value.label} onChange={e=>set({label:e.target.value})}/></label>
    <label className="text-sm"><FieldCaption>Режим смены</FieldCaption><Select aria-label="Режим смены" value={value.status} onChange={e=>set({status:e.target.value as "available"|"unavailable"})}><option value="available">Рабочее время</option><option value="unavailable">Регулярно не работает</option></Select></label>
    <label className="text-sm"><FieldCaption>Начало смены</FieldCaption><Input aria-label="Начало смены" type="time" required value={value.starts_local} onChange={e=>set({starts_local:e.target.value})}/></label>
    <label className="text-sm"><FieldCaption>Конец смены</FieldCaption><Input aria-label="Конец смены" type="time" required value={value.ends_local} onChange={e=>set({ends_local:e.target.value})}/></label>
    <label className="text-sm"><FieldCaption>Смена действует с</FieldCaption><Input aria-label="Смена действует с" type="date" required value={value.valid_from} onChange={e=>set({valid_from:e.target.value})}/></label>
    <label className="text-sm"><FieldCaption>Смена действует по</FieldCaption><Input aria-label="Смена действует по" type="date" min={value.valid_from} value={value.valid_until??""} onChange={e=>set({valid_until:e.target.value||null})}/></label>
  </div><p className="text-xs text-muted">Конец раньше начала — окончание на следующий день. Одинаковое время начала и конца — суточная смена. Смены ограничиваются периодом работы сотрудника.</p>
  <CalendarPatternEditor value={value.pattern} context="shift" onChange={pattern=>set({pattern})}/>
  <p className="border-t border-line pt-4 text-sm">{value.status==="available" ? "Рабочее время" : "Регулярно не работает"}: {value.starts_local.slice(0,5)}–{value.ends_local.slice(0,5)} · с {formatDate(value.valid_from)}{value.valid_until ? ` по ${formatDate(value.valid_until)}` : ""}. Исключённых дат: {value.pattern.excluded_dates.length}. Это правило смены, а не подтверждённое назначение.</p>
  <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={value.is_active} onChange={e=>set({is_active:e.target.checked})}/>Смена включена</label>
  <div className="flex gap-3"><Button type="submit" disabled={busy}>Сохранить смену</Button><Button variant="ghost" type="button" disabled={busy} onClick={onClose}>Закрыть смену</Button></div></fieldset></form></Card>;
}

function Qualifications({person,data,today,busy,mayEdit,run}: {person:StaffMember;data:Workforce;today:string;busy:boolean;mayEdit:boolean;run:Run}) {
  const [skill,setSkill]=useState(data.skills[0]?.id??"");const [verified,setVerified]=useState(today);const [until,setUntil]=useState("");
  return <Card className="space-y-3 p-5"><h3 className="font-semibold">Квалификации и допуски</h3>
    {!person.qualifications.length&&<p className="text-sm text-muted">Допуски не заданы.</p>}{person.qualifications.map(fact=><div key={fact.skill_id} className="flex flex-wrap items-center justify-between gap-3"><p className="text-sm">{data.skills.find(s=>s.id===fact.skill_id)?.name??"Допуск"} · {fact.verified_at ? "проверен" : "не проверен"}{fact.valid_until ? ` · действует по ${formatDate(fact.valid_until)}` : ""}</p>{mayEdit&&fact.verified_at&&<Button variant="ghost" disabled={busy} onClick={()=>run(()=>managementApi.revokeQualification(person.user_id,fact.skill_id,fact.revision),"Допуск отозван")}>Отозвать допуск</Button>}</div>)}
    {mayEdit&&<form className="space-y-3" onSubmit={e=>{e.preventDefault();run(()=>managementApi.qualification(person.user_id,skill,{verified_local:verified+"T00:00",valid_until:until||null,expected_revision:person.qualifications.find(row=>row.skill_id===skill)?.revision}),"Допуск сохранён");}}><fieldset disabled={busy} className="grid gap-3 sm:grid-cols-3"><label className="text-sm"><FieldCaption>Допуск</FieldCaption><Select aria-label="Допуск" required value={skill} onChange={e=>setSkill(e.target.value)}>{data.skills.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</Select></label><label className="text-sm"><FieldCaption>Дата проверки допуска</FieldCaption><Input aria-label="Дата проверки допуска" type="date" required max={today} value={verified} onChange={e=>setVerified(e.target.value)}/></label><label className="text-sm"><FieldCaption>Допуск действует по</FieldCaption><Input aria-label="Допуск действует по" type="date" value={until} required={data.skills.find(s=>s.id===skill)?.validity_required} onChange={e=>setUntil(e.target.value)}/></label></fieldset><Button type="submit" variant="secondary" disabled={busy||!skill}>Сохранить допуск</Button></form>}
  </Card>;
}

function Exceptions({person,today,busy,mayEdit,timezone,run}: {person:StaffMember;today:string;busy:boolean;mayEdit:boolean;timezone:string;run:Run}) {
  const [from,setFrom]=useState(today+"T09:00");const [until,setUntil]=useState(today+"T17:00");const [reason,setReason]=useState("");const [status,setStatus]=useState<"available"|"unavailable">("unavailable");
  const stamp=(value:string)=>dateTimeFormatter("ru-RU",{timeZone:timezone,dateStyle:"short",timeStyle:"short"}).format(new Date(value));
  return <Card className="space-y-3 p-5"><h3 className="font-semibold">Отсутствия и отдельные рабочие интервалы</h3>
    {person.exceptions.map(row=><div key={row.id} className="flex flex-wrap justify-between gap-3 border-t border-line pt-3"><p className="text-sm">{stamp(row.start_at)} — {stamp(row.end_at)} · {row.status==="unavailable" ? "Не работает" : "Дополнительное рабочее время"}<span className="block text-xs text-muted">{row.reason}</span></p>{mayEdit&&<Button variant="ghost" disabled={busy} onClick={()=>run(()=>managementApi.cancelAvailability(person.user_id,row.id,row.revision),"Исключение отменено")}>Отменить исключение</Button>}</div>)}
    {mayEdit&&<form className="space-y-3" onSubmit={e=>{e.preventDefault();run(()=>managementApi.availability(person.user_id,{start_local:from,end_local:until,status,reason}),"Интервал сохранён");}}><fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2"><label className="text-sm"><FieldCaption>С начала</FieldCaption><Input aria-label="Исключение: начало" type="datetime-local" required value={from} onChange={e=>setFrom(e.target.value)}/></label><label className="text-sm"><FieldCaption>До конца</FieldCaption><Input aria-label="Исключение: конец" type="datetime-local" required value={until} onChange={e=>setUntil(e.target.value)}/></label><label className="text-sm"><FieldCaption>Вид исключения</FieldCaption><Select aria-label="Вид исключения" value={status} onChange={e=>setStatus(e.target.value as "available"|"unavailable")}><option value="unavailable">Не работает: отпуск, отгул, больничный</option><option value="available">Дополнительное рабочее время</option></Select></label><label className="text-sm"><FieldCaption>Причина исключения</FieldCaption><Input aria-label="Причина исключения" required value={reason} onChange={e=>setReason(e.target.value)}/></label></fieldset><p className="text-xs text-muted">Отсутствия имеют приоритет над рабочими сменами. Подтверждённые назначения не переносятся автоматически.</p><Button type="submit" variant="secondary" disabled={busy}>Сохранить исключение</Button></form>}
  </Card>;
}

export { EmployeeCalendar } from "@/features/workforce/EmployeeCalendar";

function CrewSettings({data,today,mayEdit,busy,run}: {data:Workforce;today:string;mayEdit:boolean;busy:boolean;run:Run}) {
  const [selected,setSelected]=useState("");const [name,setName]=useState("");const [active,setActive]=useState(true);const [members,setMembers]=useState<CrewRecord["members"]>([]);
  const choose=(id:string)=>{setSelected(id);const crew=data.crews.find(c=>c.id===id);setName(crew?.name??"");setActive(crew?.is_active??true);setMembers(crew?.members??[]);};
  return <Card className="space-y-4 p-5"><h2 className="text-lg font-semibold">Бригады</h2><p className="text-sm text-muted">Участие в бригаде не создаёт смену и не резервирует работника. Доступность каждого участника проверяется отдельно.</p>
    <label className="block text-sm"><FieldCaption>Бригада</FieldCaption><Select aria-label="Бригада" value={selected} onChange={e=>choose(e.target.value)}><option value="">Новая бригада</option>{data.crews.map(crew=><option key={crew.id} value={crew.id}>{crew.name}</option>)}</Select></label>
    <form className="space-y-4" onSubmit={e=>{e.preventDefault();if(!mayEdit||busy)return;run(()=>managementApi.saveCrew({name,is_active:active,members,expected_revision:data.crews.find(c=>c.id===selected)?.revision},selected||undefined),"Бригада сохранена");}}><fieldset disabled={!mayEdit||busy} className="space-y-3"><label className="block text-sm"><FieldCaption>Название бригады</FieldCaption><Input aria-label="Название бригады" required value={name} onChange={e=>setName(e.target.value)}/></label><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={e=>setActive(e.target.checked)}/>Бригада действует</label>
      {data.staff.filter(person=>person.role==="executor").map(person=>{const member=members.find(m=>m.user_id===person.user_id);return <div key={person.user_id} className="grid gap-3 rounded-lg border border-line p-3 sm:grid-cols-3"><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={!!member} onChange={e=>setMembers(e.target.checked?[...members,{user_id:person.user_id,valid_from:today,valid_to:null}]:members.filter(m=>m.user_id!==person.user_id))}/>{person.full_name}</label>{member&&<><label className="text-sm"><FieldCaption>В бригаде с</FieldCaption><Input aria-label={`В бригаде с: ${person.full_name}`} type="date" required value={member.valid_from} onChange={e=>setMembers(members.map(m=>m.user_id===person.user_id?{...m,valid_from:e.target.value}:m))}/></label><label className="text-sm"><FieldCaption>В бригаде по</FieldCaption><Input aria-label={`В бригаде по: ${person.full_name}`} type="date" value={member.valid_to??""} onChange={e=>setMembers(members.map(m=>m.user_id===person.user_id?{...m,valid_to:e.target.value||null}:m))}/></label></>}</div>;})}
      {mayEdit&&<Button type="submit" disabled={busy}>Сохранить бригаду</Button>}
    </fieldset></form>
  </Card>;
}

function SkillCreate({busy,run}: {busy:boolean;run:Run}) {
  const [code,setCode]=useState("");const [name,setName]=useState("");const [expiry,setExpiry]=useState(false);
  return <Disclosure title="Новый вид квалификации / допуска"><form className="mt-4 space-y-3" onSubmit={e=>{e.preventDefault();run(()=>managementApi.createReference("skills",{code,name,validity_required:expiry}),"Вид допуска добавлен");}}><fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2"><label className="text-sm"><FieldCaption>Код допуска</FieldCaption><Input aria-label="Код допуска" required value={code} onChange={e=>setCode(e.target.value)}/></label><label className="text-sm"><FieldCaption>Название допуска</FieldCaption><Input aria-label="Название допуска" required value={name} onChange={e=>setName(e.target.value)}/></label><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={expiry} onChange={e=>setExpiry(e.target.checked)}/>Обязателен срок действия</label></fieldset><Button type="submit" variant="secondary" disabled={busy}>Создать вид допуска</Button></form></Disclosure>;
}
