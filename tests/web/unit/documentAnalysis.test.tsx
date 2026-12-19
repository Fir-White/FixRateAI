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
    manifest:{progress:{finished:1,total:4,skipped:0,mapped:40,reused:0}}};
  const calls:string[]=[];
  vi.stubGlobal('fetch',async(url:string)=>{
    calls.push(url);
    return new Response(JSON.stringify(url.endsWith('/source-calendar')?{calendar:null}:
      url.endsWith('/running')?run:{items:[run],total:1}));
  });
  wrap('/?analysis=running');
  expect(await screen.findByRole('progressbar')).toHaveValue(1);
  await waitFor(()=>expect(calls.some(url=>url.endsWith('/running/source-calendar'))).toBe(true));
  expect(calls.some(url=>url.includes('/candidates'))).toBe(false);
});
it('uploads one package, opens evidence and confirms only a reviewed exact match',async()=>{
  const run={analysis_id:'a',filename:'График.xlsx',version:1,state:'partial',
    manifest:{provider:'gigachat',candidate_count:1,linked_rows:1}};
  const candidate={id:'b',kind:'equipment',value:'TEST-23',evidence:{sheet:'Лист1',address:'A2'}};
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
