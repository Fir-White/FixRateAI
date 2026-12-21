import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {it,expect,vi,afterEach} from 'vitest';
import DocumentAnalysis from '@/features/planning/DocumentAnalysis';
import {SessionProvider} from '@/shared/session/SessionContext';

afterEach(()=>vi.unstubAllGlobals());
function wrap(entry='/'){
  window.localStorage.setItem('fixrate.demo.role','chief_engineer');
  return render(<SessionProvider><MemoryRouter initialEntries={[entry]}><DocumentAnalysis timezone="UTC"/></MemoryRouter></SessionProvider>);
}
it('opens local preview while the remote worker is still running',async()=>{
  const run={analysis_id:'running',filename:'Schedule.xlsx',version:1,state:'running',revision:2,
    manifest:{dispatch_pending:true,sent_at:new Date().toISOString(),
      progress:{finished:1,total:4,skipped:0,mapped:40,reused:0,done:3,steps:11,cells:120,checked:40}}};
  const calls:string[]=[];
  vi.stubGlobal('fetch',async(url:string)=>{
    calls.push(url);
    return new Response(JSON.stringify(url.endsWith('/source-calendar')?{calendar:null}:
      url.endsWith('/running')?run:{items:[run],total:1}));
  });
  wrap('/?analysis=running');
  expect(await screen.findByRole('progressbar')).toHaveValue(3);
  expect(screen.getByText('27%')).toBeVisible();
  expect(screen.getByText(/Проверено ячеек: 40 из 120/)).toBeVisible();
  expect(screen.getByText(/Ждём ответ GigaChat/)).toBeVisible();
  await waitFor(()=>expect(calls.some(url=>url.endsWith('/running/source-calendar'))).toBe(true));
  expect(calls.some(url=>url.includes('/candidates'))).toBe(false);
});
it('lets the chief engineer permanently delete a document only after password and acknowledgement',async()=>{
  const run={analysis_id:'book-a',book_id:'b',filename:'Удалить.xlsx',version:1,state:'partial',revision:3,deletable:true,delete_token:'a'.repeat(64),manifest:{}};
  const listed={...run,delete_token:null};
  const posts:{url:string;body:unknown}[]=[];
  vi.stubGlobal('fetch',async(url:string,options:RequestInit={})=>{
    if(options.method==='POST'){
      posts.push({url,body:JSON.parse(String(options.body))});
      return Response.json({deleted:true,counts:{}});
    }
    if(url.endsWith('/source-calendar'))return Response.json({calendar:null});
    if(url.includes('/document-analyses/book-a'))return Response.json(run);
    return Response.json({items:[listed],total:1});
  });
  wrap();
  fireEvent.click(await screen.findByRole('button',{name:'Удалить документ: Удалить.xlsx'}));
  expect(await screen.findByRole('dialog')).toBeVisible();
  const submit=screen.getByRole('button',{name:'Удалить навсегда'});
  expect(submit).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Пароль главного инженера'),{target:{value:'secret-password'}});
  fireEvent.click(screen.getByLabelText(/Подтверждаю полное удаление/));
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  await waitFor(()=>expect(posts).toHaveLength(1));
  expect(posts[0].url).toContain('/document-analyses/book-a/delete');
  expect(posts[0].body).toMatchObject({expected_revision:3,password:'secret-password',acknowledge_permanent:true,delete_token:'a'.repeat(64)});
  expect(await screen.findByText('Документ и все связанные данные удалены.')).toBeVisible();
});
it('offers only local recovery for an unknown external charge',async()=>{
  const run={analysis_id:'failed',book_id:'book',version:3,source_sha256:'a'.repeat(64),state:'failed',
    filename:'source.xlsx',external_consent:true,error_code:'EXTERNAL_OUTCOME_UNKNOWN',revision:4,manifest:{}};
  const posts:{url:string;body:unknown}[]=[];
  vi.stubGlobal('fetch',async(url:string,options:RequestInit)=>{
    if(options.method==='POST'){
      posts.push({url,body:JSON.parse(String(options.body))});
      return Response.json({analysis_id:'local'});
    }
    return Response.json(url.endsWith('/source-calendar')?{calendar:null}:url.endsWith('/failed')?run:
      url.endsWith('/local')?{...run,analysis_id:'local',error_code:null,state:'partial',filename:'local.xlsx'}:
      {items:[run],total:1});
  });
  wrap('/documents?analysis=failed');
  await screen.findByRole('tab',{name:'История'});
  expect(screen.getAllByText(/списан/i)).toHaveLength(1);
  expect(posts).toHaveLength(0);
  fireEvent.click(screen.getByRole('button',{name:'Разобрать локально'}));
  await screen.findByRole('heading',{name:/local.xlsx/});
  expect(posts).toEqual([{url:expect.stringMatching(/document-analyses\/existing$/),body:{
    request_id:expect.any(String),book_id:'book',version:3,source_sha256:run.source_sha256,
    external_consent:false,include_analysis:true}}]);
});
it('uploads one package, opens evidence and confirms only a reviewed exact match',async()=>{
  const run={analysis_id:'a',filename:'График.xlsx',version:1,state:'partial',
    manifest:{provider:'gigachat',candidate_count:1,linked_rows:1,engineering:{entities:0,rules:1,rows:1,ambiguities:0,context_cells:6,rejected:2}}};
  const candidate={id:'b',kind:'equipment',value:'TEST-23',evidence:{sheet:'Лист1',address:'A2'},
    attributes:{system_code:{sheet:'Лист1',address:'B2',text:'SYS-002'}}};
  const posts:RequestInit[]=[];
  vi.stubGlobal('fetch',async(url:string,options:RequestInit)=>{
    if(options.method==='POST')posts.push(options);
    const data=url.endsWith('/confirm')?{state:'confirmed'}:url.endsWith('/matches')?
      {state:'exact',matches:[{equipment_id:'e',name:'Насос',revision:2}],preview_sha256:'digest'}:
      url.endsWith('/source-calendar')?{calendar:null}:
      url.includes('/candidates')?{items:[candidate],total:1}:url.endsWith('/a')?run:
      {items:posts.length?[run]:[],total:posts.length?1:0};
    return new Response(JSON.stringify(data),{status:200});
  });
  wrap();
  fireEvent.change(screen.getByLabelText('Выбрать файлы Excel'),{target:{files:[
    new File(['1'],'one.xlsx'),new File(['2'],'two.xlsx')]}});
  fireEvent.click(screen.getByRole('button',{name:/Загрузить и проверить/}));
  expect(await screen.findByRole('tab',{name:'Проверка'})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab',{name:'Проверка'}));
  expect(await screen.findByText(/Лист1!A2/)).toBeInTheDocument();
  expect(screen.getByText(/Код системы: SYS-002/)).toHaveTextContent('Лист1!B2');
  fireEvent.click(screen.getByText('Сводка автоматического разбора'));
  expect(screen.getByText(/Строк по правилам: 1/)).toBeVisible();
  expect(screen.getByText(/Отклонено предложений: 2/)).toBeVisible();
  const body=posts[0].body as FormData;
  expect(body.getAll('file')).toHaveLength(2);
  expect(body.get('external_consent')).toBe('false');
  fireEvent.click(screen.getByRole('button',{name:'Сверить с реестром'}));
  expect(await screen.findByText(/Насос/)).toBeInTheDocument();
  expect(posts).toHaveLength(1);
  fireEvent.change(screen.getByLabelText('Основание связи'),{target:{value:'Проверено по инвентарному номеру'}});
  fireEvent.click(screen.getByRole('button',{name:'Подтвердить связь'}));
  await waitFor(()=>expect(posts).toHaveLength(2));
  expect(JSON.parse(String(posts[1].body))).toMatchObject({equipment_revision:2,preview_sha256:'digest'});
});
