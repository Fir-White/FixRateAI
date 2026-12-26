import { NavLink, useLocation } from 'react-router-dom';
import { useSession } from '@/shared/session/SessionContext';
import { canOpenSection, isChiefEquivalent } from '@/shared/lib/roles';
import { useApiQueryCache } from '@/shared/lib/ApiQueryProvider';
import { warmWorkspacePath } from '@/features/navigation/warmWorkspacePath';
import { PlanningNavigation } from '@/features/planning/PlanningNavigation';
import './journeys.css';

/** Related screens stay discoverable without giving every tool a sidebar entry. */
export function SectionNavigation() {
  const {profile}=useSession(),{pathname}=useLocation(),cache=useApiQueryCache();
  const equipment=pathname==='/equipment'||pathname.startsWith('/equipment/')||pathname==='/settings/equipment';
  const personalCalendar=profile?.role==='executor'&&['/calendar','/my-shifts'].includes(pathname);
  if(pathname==='/comparisons')return <PlanningNavigation active="extra"
    graphs={isChiefEquivalent(profile)||profile?.role==='engineer'} calendar={canOpenSection(profile,'calendar')}/>;
  const links=personalCalendar ? [
    {to:'/calendar',label:'Мой календарь',section:'calendar'},
    {to:'/my-shifts',label:'Мои смены',section:'executor'},
  ] : equipment&&profile?.role!=='executor' ? [
    {to:'/equipment',label:'Реестр оборудования',section:'equipment'},
    {to:'/settings/equipment',label:'Оборудование и регламенты',section:'service_settings'},
  ] : [];
  const visibleLinks=links.filter(link=>canOpenSection(profile,link.section));
  if(visibleLinks.length<2)return null;
  const label=personalCalendar?'Мой график':'Разделы оборудования';
  return <nav className="journey-section-nav" aria-label={label}>{visibleLinks.map(link=><NavLink key={link.to} to={link.to} onMouseEnter={()=>warmWorkspacePath(cache,link.to,profile?.timezone??'UTC',profile?.role)} onFocus={()=>warmWorkspacePath(cache,link.to,profile?.timezone??'UTC',profile?.role)}>{link.label}</NavLink>)}</nav>;
}
