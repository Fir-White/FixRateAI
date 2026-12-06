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
};

type EditorIcon = IconName | keyof typeof extraIcons;

export function WorkbookIcon({name}: {name:EditorIcon}) {
  if (!Object.hasOwn(extraIcons,name)) return <Icon name={name as IconName}/>;
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65"
    strokeLinecap="round" strokeLinejoin="round">{extraIcons[name as keyof typeof extraIcons]}</svg>;
}

export function WorkbookControl({label,icon,children,className='',...props}: ComponentPropsWithRef<'button'> & {
  label:string; icon?:EditorIcon; children?:ReactNode;
}) {
  return <button {...props} type={props.type??'button'} title={label} aria-label={label}
    className={`workbook-editor__control ${className}`}>{icon&&<WorkbookIcon name={icon}/>} {children}</button>;
}

export function cellAppearance(style?:WorkbookCellStyle): CSSProperties | undefined {
  if (!style) return undefined;
  const color=style.fill?style.color??(luminance(style.fill)>.179?'#121b1e':'#f2f7f7'):
    style.color&&luminance(style.color)<.13?`color-mix(in srgb, ${style.color} 40%, var(--color-ink))`:style.color;
  const css: CSSProperties = {
    backgroundColor:style.fill, color,
    fontWeight:style.bold?600:undefined, fontStyle:style.italic?'italic':undefined,
    textDecoration:style.underline?'underline':undefined,
  };
  for (const side of ['top','bottom','left','right'] as const) {
    const edge=style.borders?.[side];
    if (edge) {
      const name=(`border${side[0].toUpperCase()}${side.slice(1)}`) as 'borderTop'|'borderBottom'|'borderLeft'|'borderRight';
      css[name]=`${edge.width}px ${edge.line} ${edge.color??css.color??'var(--color-line-strong)'}`;
    }
  }
  return css;
}

function luminance(fill:string) {
  const rgb=[1,3,5].map(index=>{
    const channel=Number.parseInt(fill.slice(index,index+2),16)/255;
    return channel<=.04045?channel/12.92:((channel+.055)/1.055)**2.4;
  });
  return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722;
}
