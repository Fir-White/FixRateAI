import {describe,expect,it} from 'vitest';
import {arrangeDraftRows,insertRowShortcut,splitDraftRows} from '@/features/planning/workbookRows';

const base=(numbers:number[])=>numbers.map(number=>({number}));

describe('splitDraftRows',()=>{
  it('groups inserted rows by anchor and keeps appended rows apart',()=>{
    const result=splitDraftRows([
      {key:'a',before:5,values:{A:'x',B:'  '}},
      {key:'b',values:{A:'end'}},
      {key:'c',before:6,values:{A:'y'}},
      {key:'d',before:5,values:{A:'z'}},
    ]);
    expect(result.inserts).toEqual([
      {before_row:5,values:[{A:'x'},{A:'z'}]},
      {before_row:6,values:[{A:'y'}]},
    ]);
    expect(result.appended).toEqual([{A:'end'}]);
  });
});

describe('arrangeDraftRows',()=>{
  it('places inserted rows before the anchor and numbers them with base rows',()=>{
    const placements=arrangeDraftRows(base([1,2,3]),[
      {key:'above',before:2,values:{A:'new'}},
      {key:'last',before:4,values:{A:'tail'}},
      {key:'appended',values:{A:'end'}},
    ]);
    expect(placements.map(item=>['number' in item.row?item.row.number:item.row.key,item.displayNumber])).toEqual([
      [1,1],['above',2],[2,3],[3,4],['last',5],['appended',6],
    ]);
  });

  it('keeps insertion order inside one anchor and numbers following rows',()=>{
    const placements=arrangeDraftRows(base([1,2,3]),[
      {key:'first',before:3,values:{}},
      {key:'second',before:3,values:{}},
    ]);
    expect(placements.map(item=>['number' in item.row?item.row.number:item.row.key,item.displayNumber])).toEqual([
      [1,1],[2,2],['first',3],['second',4],[3,5],
    ]);
  });

  it('keeps base numbering gaps after removed rows and shifts by earlier inserts',()=>{
    const placements=arrangeDraftRows(base([1,2,4,6]),[
      {key:'insert',before:4,values:{}},
    ]);
    expect(placements.map(item=>['number' in item.row?item.row.number:item.row.key,item.displayNumber])).toEqual([
      [1,1],[2,2],['insert',4],[4,5],[6,7],
    ]);
  });
});

describe('insertRowShortcut',()=>{
  const key=(overrides:Partial<Parameters<typeof insertRowShortcut>[0]>)=>({
    key:'',code:'',ctrlKey:false,metaKey:false,shiftKey:false,altKey:false,...overrides,
  });

  it('uses Insert to add a row below and Ctrl+Shift++ to add above',()=>{
    expect(insertRowShortcut(key({key:'Insert'}))).toBe('after');
    expect(insertRowShortcut(key({key:'+',code:'Equal',ctrlKey:true,shiftKey:true}))).toBe('before');
    expect(insertRowShortcut(key({key:'+',code:'NumpadAdd',metaKey:true,shiftKey:true}))).toBe('before');
  });

  it('ignores plain plus, shifted Insert and modified variants of Insert',()=>{
    expect(insertRowShortcut(key({key:'+',code:'Equal',shiftKey:true}))).toBeNull();
    expect(insertRowShortcut(key({key:'Insert',shiftKey:true}))).toBeNull();
    expect(insertRowShortcut(key({key:'Insert',altKey:true}))).toBeNull();
    expect(insertRowShortcut(key({key:'+',code:'NumpadAdd',ctrlKey:true}))).toBeNull();
    expect(insertRowShortcut(key({key:'=',ctrlKey:true,shiftKey:true,altKey:true}))).toBeNull();
  });
});
