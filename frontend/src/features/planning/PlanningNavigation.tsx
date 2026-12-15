import { useEffect, useRef, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import './planning-navigation.css';

export function PlanningNavigation({active,graphs,procurement,calendar,extra}:{active:'graphs'|'procurement'|'calendar'|'resources'|'extra';
  graphs:boolean;procurement?:boolean;calendar:boolean;extra?:ReactNode}) {
  const more=useRef<HTMLDetailsElement>(null);
  const location=useLocation();
  useEffect(()=>{if(more.current)more.current.open=false;},[location.key]);
  useEffect(()=>{
    const outside=(event:PointerEvent)=>{
      if(more.current?.open&&event.target instanceof Node&&!more.current.contains(event.target))more.current.open=false;
    };
    const escape=(event:KeyboardEvent)=>{
      if(event.key==='Escape'&&more.current?.open) {
        more.current.open=false;
        more.current.querySelector('summary')?.focus();
      }
    };
    document.addEventListener('pointerdown',outside);
    document.addEventListener('keydown',escape);
    return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape);};
  },[]);
  return <nav className="planning-navigation" aria-label="Навигация планирования">
    {graphs&&<Link to="/planning" aria-current={active==='graphs'?'page':undefined}>Графики</Link>}
    {procurement&&<Link to="/procurement" aria-current={active==='procurement'?'page':undefined}>Закупки</Link>}
    {calendar&&<>
      <Link to="/calendar" aria-current={active==='calendar'?'page':undefined}>Календарь ППР</Link>
      <Link to="/calendar?section=resources" aria-current={active==='resources'?'page':undefined}>Ресурсы</Link>
    </>}
    {extra&&<details ref={more} className="planning-navigation__more"><summary>Дополнительно</summary><div onClick={event=>{
      if(event.target instanceof Element&&event.target.closest('a')&&more.current)more.current.open=false;
    }}>{extra}</div></details>}
  </nav>;
}
