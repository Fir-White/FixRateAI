import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import './planning-navigation.css';

export function PlanningNavigation({active,graphs,procurement,calendar,extra}:{active:'graphs'|'procurement'|'calendar'|'resources'|'extra';
  graphs:boolean;procurement?:boolean;calendar:boolean;extra?:ReactNode}) {
  return <nav className="planning-navigation" aria-label="Навигация планирования">
    {graphs&&<Link to="/planning" aria-current={active==='graphs'?'page':undefined}>Графики</Link>}
    {procurement&&<Link to="/procurement" aria-current={active==='procurement'?'page':undefined}>Закупки</Link>}
    {calendar&&<>
      <Link to="/calendar" aria-current={active==='calendar'?'page':undefined}>Календарь ППР</Link>
      <Link to="/calendar?section=resources" aria-current={active==='resources'?'page':undefined}>Ресурсы</Link>
    </>}
    {extra&&<details className="planning-navigation__more"><summary>Дополнительно</summary><div>{extra}</div></details>}
  </nav>;
}
