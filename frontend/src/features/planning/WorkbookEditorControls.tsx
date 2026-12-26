import type { CSSProperties, ComponentPropsWithRef, ReactNode } from 'react';
import { Icon, type IconName } from '@/shared/ui/Icon';
import type { WorkbookCellStyle } from '@/shared/api/workbooks';

const extraIcons = {
  table: <><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M10 9v12"/></>,
  download: <path d="M12 3v12m-4-4 4 4 4-4M4 15v5h16v-5"/>,
  undo: <path d="M9 6 4 11l5 5m-5-5h10a5 5 0 0 1 0 10"/>,
  redo: <path d="m15 6 5 5-5 5m5-5H10a5 5 0 0 0 0 10"/>,
  copy: <><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></>,
  paste: <><path d="M9 5H6a2 2 0 0 0-2 2v13h16V7a2 2 0 0 0-2-2h-3"/><rect x="9" y="3" width="6" height="4" rx="1"/></>,
  height: <path d="M4 5h16M4 19h16M12 8v8m-2-6 2-2 2 2m-4 4 2 2 2-2"/>,
  expand: <path d="M14 4h6v6M20 4l-5 5M10 20H4v-6m0 6 5-5"/>,
  collapse: <path d="M20 10h-6V4m0 6 6-6M4 14h6v6m0-6-6 6"/>,
  minus: <path d="M5 12h14"/>,
  view: <path d="M3 12s3-6 9-6 9 6 9 6-3 6-9 6-9-6-9-6Zm12 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"/>,
  settings: <path d="M4 7h16M4 17h16M9 4v6m6 4v6"/>,
  rowUp: <><path d="M5 4h14"/><path d="M12 20V9m-4 4 4-4 4 4"/></>,
  rowDown: <><path d="M5 20h14"/><path d="M12 4v11m-4-4 4 4 4-4"/></>,
  keyboard: <><rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10"/></>,
};

type EditorIcon = IconName | keyof typeof extraIcons;

export function WorkbookIcon({name}: {name:EditorIcon}) {
  if (!Object.hasOwn(extraIcons,name)) return <Icon name={name as IconName}/>;
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65"
    strokeLinecap="round" strokeLinejoin="round">{extraIcons[name as keyof typeof extraIcons]}</svg>;
}

export function WorkbookControl({label,icon,children,className='',shortcut,...props}: ComponentPropsWithRef<'button'> & {
  label:string; icon?:EditorIcon; children?:ReactNode; shortcut?:string;
}) {
  return <button {...props} type={props.type??'button'} title={shortcut?`${label} · ${shortcut}`:label} aria-label={label}
    className={`workbook-editor__control ${className}`}>{icon&&<WorkbookIcon name={icon}/>} {children}</button>;
}

export type WorkbookView = 'dark' | 'light' | 'original';

const sheetBackground = {dark:'#0b171d',light:'#f8fbfa',original:'#ffffff'};
const neutral = (color:string) => {
  const rgb=channels(color);
  return Math.max(...rgb)-Math.min(...rgb)<=22;
};

export function cellAppearance(style:WorkbookCellStyle, view:WorkbookView): CSSProperties {
  let fill=style.fill;
  if (fill&&view==='dark'&&neutral(fill)) {
    const tone=luminance(fill);
    fill=tone>.75?'#12232a':tone>.3?'#243841':tone>.09?'#344b53':'#081219';
  }
  const background=fill??sheetBackground[view];
  const ink=view==='dark'&&style.color&&neutral(style.color)&&luminance(style.color)<.14?'#d5e4e5':style.color;
  const color=view==='original'?style.color??'#000000':
    (ink||fill)?readableInk(ink,background):undefined;
  const css: CSSProperties = {
    backgroundColor:fill, color,
    fontWeight:style.bold?600:undefined, fontStyle:style.italic?'italic':undefined,
    textDecoration:style.underline?'underline':undefined,
  };
  for (const side of ['top','bottom','left','right'] as const) {
    const edge=style.borders?.[side];
    if (edge) {
      const name=(`border${side[0].toUpperCase()}${side.slice(1)}`) as 'borderTop'|'borderBottom'|'borderLeft'|'borderRight';
      const edgeColor=edge.color;
      const border=view==='dark'&&edgeColor&&neutral(edgeColor)?
        edge.width===1?'var(--sheet-border-line)':'var(--sheet-border-ink)':edgeColor;
      css[name]=`${edge.width}px ${edge.line} ${border??'var(--sheet-border-ink)'}`;
    }
  }
  return css;
}

function channels(color:string) {
  return [1,3,5].map(index=>Number.parseInt(color.slice(index,index+2),16));
}

function luminance(fill:string) {
  const rgb=channels(fill).map(value=>{
    const channel=value/255;
    return channel<=.04045?channel/12.92:((channel+.055)/1.055)**2.4;
  });
  return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722;
}

function readableInk(ink:string|undefined,background:string) {
  const shade=luminance(background);
  const contrast=(color:string)=>{
    const light=luminance(color);
    return (Math.max(shade,light)+.05)/(Math.min(shade,light)+.05);
  };
  if(ink&&contrast(ink)>=4.5)return ink;
  const target=contrast('#ffffff')>=contrast('#000000')?'#ffffff':'#000000';
  if(!ink)return target;
  const end=target==='#ffffff'?255:0;
  const start=channels(ink);
  for(let step=1;step<10;step++){
    const candidate='#'+start.map(value=>Math.round(value+(end-value)*step/10).toString(16).padStart(2,'0')).join('');
    if(contrast(candidate)>=4.5)return candidate;
  }
  return target;
}
