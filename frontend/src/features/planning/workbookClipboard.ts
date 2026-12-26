export function workbookClipboardText(rows:string[][]) {
  return rows.map(row=>row.map(value=>/[\t\r\n"]/.test(value)?'"'+value.replaceAll('"','""')+'"':value).join('\t')).join('\r\n');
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
