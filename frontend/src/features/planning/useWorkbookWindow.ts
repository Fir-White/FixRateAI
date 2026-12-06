import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react';

type Size = { width?: number; height?: number };
type Edge = 'left'|'right'|'bottom'|'corner';
type Drag = { edge:Edge; pointer:number; x:number; y:number; start:Required<Size>; next:Size };
const storageKey='fixrate.workbook-window';
const clamp=(value:number,min:number,max:number)=>Math.min(max,Math.max(min,Math.round(value)));

function restore():Size {
  try {
    const size=JSON.parse(localStorage.getItem(storageKey)??'{}') as Size;
    return {width:Number.isFinite(size.width)?size.width:undefined,height:Number.isFinite(size.height)?size.height:undefined};
  } catch {return {};}
}

function bounds(element:HTMLElement) {
  const width=element.parentElement?.clientWidth??innerWidth;
  const height=Math.max(320,Math.min(1100,innerHeight-70));
  return {width:{min:Math.min(420,width),max:width},height:{min:Math.min(410,height),max:height}};
}

export function useWorkbookWindow(surface:RefObject<HTMLElement|null>,expanded:boolean) {
  const [preferred,setPreferred]=useState<Size>(restore);
  const drag=useRef<Drag|null>(null);
  const frame=useRef(0);
  const latest=useRef(preferred);

  function apply(size:Size) {
    const element=surface.current;
    if (!element) return;
    const limits=bounds(element);
    for (const axis of ['width','height'] as const) {
      const value=size[axis];
      const property='--workbook-window-'+axis;
      if (value===undefined) element.style.removeProperty(property);
      else element.style.setProperty(property,clamp(value,limits[axis].min,limits[axis].max)+'px');
    }
    element.toggleAttribute('data-window-height',size.height!==undefined);
  }

  function save(size:Size) {
    latest.current=size;
    apply(size);
    setPreferred(size);
    try {localStorage.setItem(storageKey,JSON.stringify(size));} catch { /* Sizing still works. */ }
  }

  useLayoutEffect(()=>{
    const element=surface.current;
    if (!element) return;
    const sync=()=>{if(!drag.current) apply(latest.current);};
    sync();
    const observer=new ResizeObserver(sync);
    if(element.parentElement)observer.observe(element.parentElement);
    window.addEventListener('resize',sync);
    return ()=>{
      observer.disconnect();
      window.removeEventListener('resize',sync);
      cancelAnimationFrame(frame.current);
    };
  },[expanded,surface]);

  function resize(dx:number,dy:number,edge:Edge,start:Required<Size>) {
    const element=surface.current;
    if (!element) return latest.current;
    const limits=bounds(element);
    return {
      width:edge==='bottom'?latest.current.width:clamp(start.width+dx*(edge==='left'?-2:2),limits.width.min,limits.width.max),
      height:edge==='left'||edge==='right'?latest.current.height:clamp(start.height+dy,limits.height.min,limits.height.max),
    };
  }

  function press(edge:Edge,event:PointerEvent<HTMLButtonElement>) {
    if (expanded||drag.current||event.button!==0||!surface.current) return;
    event.preventDefault();
    const {width,height}=surface.current.getBoundingClientRect();
    drag.current={edge,pointer:event.pointerId,x:event.clientX,y:event.clientY,start:{width,height},next:latest.current};
    event.currentTarget.setPointerCapture(event.pointerId);
    surface.current.setAttribute('data-resizing','');
  }

  function move(event:PointerEvent<HTMLButtonElement>) {
    const current=drag.current;
    if (!current||current.pointer!==event.pointerId) return;
    current.next=resize(event.clientX-current.x,event.clientY-current.y,current.edge,current.start);
    if(!frame.current) frame.current=requestAnimationFrame(()=>{
      frame.current=0;
      if(drag.current)apply(drag.current.next);
    });
  }

  function finish(event:PointerEvent<HTMLButtonElement>,commit:boolean) {
    const current=drag.current;
    if(!current||current.pointer!==event.pointerId) return;
    drag.current=null;
    cancelAnimationFrame(frame.current);
    frame.current=0;
    surface.current?.removeAttribute('data-resizing');
    if(commit) save(current.next);
    else apply(latest.current);
  }

  function keyResize(edge:Edge,event:KeyboardEvent<HTMLButtonElement>) {
    if (expanded||!surface.current) return;
    const step=event.shiftKey?64:16;
    const dx=event.key==='ArrowLeft'?-step:event.key==='ArrowRight'?step:0;
    const dy=event.key==='ArrowUp'?-step:event.key==='ArrowDown'?step:0;
    if (!(edge==='bottom'?dy:edge==='corner'?dx||dy:dx)) return;
    event.preventDefault();
    const {width,height}=surface.current.getBoundingClientRect();
    save(resize(dx,dy,edge,{width,height}));
  }

  return {preferred,reset:()=>save({}),handles:(edge:Edge)=>({
    onPointerDown:(event:PointerEvent<HTMLButtonElement>)=>press(edge,event),
    onPointerMove:move,
    onPointerUp:(event:PointerEvent<HTMLButtonElement>)=>finish(event,true),
    onPointerCancel:(event:PointerEvent<HTMLButtonElement>)=>finish(event,false),
    onLostPointerCapture:(event:PointerEvent<HTMLButtonElement>)=>finish(event,false),
    onKeyDown:(event:KeyboardEvent<HTMLButtonElement>)=>keyResize(edge,event),
  })};
}
