export function workbookClipboardText(rows:string[][]) {
  return rows.map(row=>row.map(value=>/[\t\r\n"]/.test(value)?'"'+value.replaceAll('"','""')+'"':value).join('\t')).join('\r\n');
}

export function workingClipboardText(rows:Record<string,unknown>[],columns:{key:string}[],
  fallback:{rowIdx:number;idx:number},range:{top:number;bottom:number;left:number;right:number}|null) {
  const {top,bottom,left,right}=range??{top:fallback.rowIdx,bottom:fallback.rowIdx,left:fallback.idx,right:fallback.idx};
  return workbookClipboardText(rows.slice(top,bottom+1).map(row=>
    columns.slice(left,right+1).map(column=>String(row[column.key]??''))));
}

export async function writeWorkbookClipboard(text:string) {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch {
    // Fallback for browsers/contexts without async clipboard access.
  }
  const area=document.createElement('textarea');
  area.value=text;
  area.setAttribute('readonly','');
  area.style.position='fixed';
  area.style.left='-9999px';
  document.body.append(area);
  area.select();
  try {
    if (!document.execCommand('copy')) throw new Error('clipboard');
  } finally {
    area.remove();
  }
}

export function parseWorkbookClipboard(text:string) {
  const rows:string[][]=[];
  let row:string[]=[];
  let field='';
  let quoted=false;
  let endedRow=false;
  for(let index=0;index<text.length;index++) {
    const char=text[index];
    endedRow=false;
    if(char==='"') {
      if(quoted&&text[index+1]==='"') {field+='"';index++;}
      else if(quoted||!field) quoted=!quoted;
      else field+=char;
    } else if(!quoted&&char==='\t') {
      row.push(field);
      field='';
    } else if(!quoted&&(char==='\r'||char==='\n')) {
      if(char==='\r'&&text[index+1]==='\n')index++;
      row.push(field);
      rows.push(row);
      row=[];
      field='';
      endedRow=true;
    } else field+=char;
  }
  if(!endedRow)rows.push([...row,field]);
  return rows;
}
