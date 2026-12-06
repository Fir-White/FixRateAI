import { act, fireEvent, render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider, useSearchParams } from 'react-router-dom';
import { afterAll, beforeAll, beforeEach, expect, test, vi } from 'vitest';

const fakes=vi.hoisted(()=>({
  details:vi.fn(),versions:vi.fn(),cells:vi.fn(),saveCells:vi.fn(),
  orderRows:vi.fn(),orderPreview:vi.fn(),orderApply:vi.fn(),fromCatalog:vi.fn(),catalogPreview:vi.fn(),catalog:vi.fn(),
}));
vi.mock('@/shared/api/workbooks',()=>({workbooks:{...fakes,download:()=>'/test/original.xlsx'}}));
vi.mock('@/shared/api/request',async importOriginal=>({
  ...await importOriginal<typeof import('@/shared/api/request')>(),DEMO_MODE:false,
}));
vi.mock('@/shared/session/SessionContext',()=>({
  useSession:()=>({profile:{role:'chief_engineer',userId:'chief',siteId:'site',timezone:'UTC'}}),
}));
vi.mock('react-data-grid',()=>({DataGrid:()=>null,renderTextEditor:()=>null}));
vi.mock('react-data-grid/lib/styles.css',()=>({}));

import { WorkbookWorkspace } from '@/features/planning/WorkbookWorkspace';
import { PlanningPage } from '@/pages/PlanningPage';
import { catalogImportsApi } from '@/shared/api/catalogImports';

const book={book_id:'book',version:1,filename:'Два листа.xlsx',created_at:'2026-11-27T09:00:00Z',document_type:'registry'};
const sheet={sheets:['Оборудование'],sheet:'Оборудование',latest_version:1,total:0,limit:100,
  registry:true,registry_kind:'equipment',can_add:true,columns:[{key:'A',title:'Название',editable:true}],rows:[]};
const select=vi.fn();
const originalWeakMapMethod=Object.getOwnPropertyDescriptor(WeakMap.prototype,'getOrInsertComputed');
beforeAll(()=>{
  if(!originalWeakMapMethod)Object.defineProperty(WeakMap.prototype,'getOrInsertComputed',{
    configurable:true,value(this:WeakMap<object,unknown>,key:object,create:()=>unknown) {
      if(!this.has(key))this.set(key,create());
      return this.get(key);
    },
  });
});
afterAll(()=>{
  if(!originalWeakMapMethod)Reflect.deleteProperty(WeakMap.prototype,'getOrInsertComputed');
  vi.unstubAllGlobals();
});
beforeEach(()=>{
  vi.restoreAllMocks();
  vi.resetAllMocks();
  vi.stubGlobal('ResizeObserver',class {observe(){} unobserve(){} disconnect(){}});
  if(!HTMLElement.prototype.scrollIntoView)Object.defineProperty(HTMLElement.prototype,'scrollIntoView',{value:()=>{},configurable:true});
  fakes.details.mockResolvedValue(book);
  fakes.versions.mockResolvedValue({items:[book],total:1});
  fakes.cells.mockResolvedValue(sheet);
});

test('opens the existing lightweight workbook explicitly from the catalog',async()=>{
  vi.spyOn(catalogImportsApi,'list').mockResolvedValue({items:[{
    import_id:'draft',filename:book.filename,source_sha256:'a'.repeat(64),parser_version:'test',
    status:'draft',created_at:book.created_at,summary:{operation_count:2,group_count:1,
      top_level_group_count:1,maintenance_types:{},empty_duration_count:0,mark_count:0,readiness_counts:{},
      ready_count:0,ready_for_real_plan:false,issue_count:0},
  }],total:1});
  fakes.fromCatalog.mockResolvedValue(book);
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>}],{initialEntries:['/planning']});
  render(<RouterProvider router={router}/>);
  const file=await screen.findByRole('button',{name:/Два листа.xlsx/});
  fireEvent.pointerEnter(file);
  expect(fakes.fromCatalog).not.toHaveBeenCalled();
  expect(screen.getByRole('button',{name:'Подготовка и график ППР'})).toBeVisible();
  fireEvent.click(file);
  expect(await screen.findByRole('region',{name:'Редактор Excel'})).toBeVisible();
  expect(fakes.fromCatalog).toHaveBeenCalledWith('draft');
  expect(router.state.location.search).toMatch(/mode=workbooks.*book=book/);
  expect(fakes.cells).toHaveBeenCalledWith('book',1,'',0);
});

function ControlledWorkspace() {
  const [params,setParams]=useSearchParams();
  return <WorkbookWorkspace bookId="book" version={1} autoOpen={params.get('edit')==='1'} mayEdit timezone="UTC"
    onSelect={(id,version,edit,sheet)=>{
      if(version!==1)select(id,version,edit,sheet);
      else setParams(edit?{edit:'1'}:{}, {replace:true});
    }} onCatalog={vi.fn()}/>;
}

function mount() {
  const router=createMemoryRouter([{path:'*',element:<ControlledWorkspace/>}]);
  render(<RouterProvider router={router}/>);
  return router;
}

async function addDraft() {
  fireEvent.click(await screen.findByRole('button',{name:'Редактировать книгу'}));
  fireEvent.click(await screen.findByRole('button',{name:'Добавить строку'}));
  fireEvent.change(screen.getByLabelText('Название'),{target:{value:'Насос'}});
}

test('shows download when the sheet API fails',async()=>{
  fakes.cells.mockRejectedValue(new Error('Лист временно недоступен.'));
  mount();
  fireEvent.click(await screen.findByRole('button',{name:'Редактировать книгу'}));
  expect(await screen.findByText('Лист временно недоступен.')).toBeVisible();
  expect(screen.getByRole('link',{name:'Скачать XLSX'})).toHaveAttribute('href','/test/original.xlsx');
});

test('waits for the server before showing the new version and retains the draft on failure',async()=>{
  let finish!: (value: unknown)=>void;
  fakes.saveCells.mockRejectedValueOnce(new Error('Версия изменилась.'))
    .mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
  mount();
  await addDraft();
  fireEvent.click(screen.getByRole('button',{name:/^Сохранить$/}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Версия изменилась.');
  expect(await screen.findByLabelText('Название')).toHaveValue('Насос');
  expect(select).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:/^Сохранить$/}));
  await vi.waitFor(()=>expect(fakes.saveCells).toHaveBeenCalledTimes(2));
  expect(fakes.saveCells.mock.calls[1][2].request_id).toBe(fakes.saveCells.mock.calls[0][2].request_id);
  await act(async()=>finish({workbook:{...book,version:2},registry_saved:1,last_row:2}));
  expect(await screen.findByText(/Версия 2 сохранена/)).toBeVisible();
  expect(select).toHaveBeenCalledWith('book',2,true,'Оборудование');
});

test('keeps the draft when Back is blocked',async()=>{
  const router=mount();
  await act(()=>router.navigate('/planning'));
  await addDraft();
  await act(()=>router.navigate(-1));
  expect(await screen.findByText('Правки ещё не сохранены.')).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'Остаться в таблице'}));
  expect(router.state.location.pathname).toBe('/planning');
  expect(screen.getByLabelText('Название')).toHaveValue('Насос');
});

test('finds an issued order by title from the saved workbook and asks for confirmation',async()=>{
  fakes.orderRows.mockResolvedValue({items:[{row_number:4,title:'Проверка вентиляции',task_id:'12345678-1234-1234-1234-123456789012',issue:null}],total:1,has_sheet:true});
  fakes.orderPreview.mockResolvedValue({can_apply:true,requires_assigned_confirmation:true,preview_digest:'digest',
    items:[{action:'reschedule',title:'Проверка вентиляции',task_id:'12345678-1234-1234-1234-123456789012',
      before_start:'2027-01-02T09:00',planned_start:'2027-01-02T10:00',worker_names:['Дежурный техник'],due_date:'2027-01-02'}]});
  fakes.orderApply.mockResolvedValue({items:[{task_id:'12345678-1234-1234-1234-123456789012',revision:2}]});
  mount();
  fireEvent.click(await screen.findByRole('button',{name:'Изменить наряд'}));
  expect(await screen.findByRole('option',{name:/Проверка вентиляции.*строка 4/})).toBeVisible();
  fireEvent.change(screen.getByRole('textbox',{name:'Основание правки'}),{target:{value:'Подтверждён перенос'}});
  fireEvent.click(screen.getByRole('button',{name:'Проверить изменения наряда'}));
  expect(fakes.orderPreview).toHaveBeenCalledWith('book',1,{row_number:4,reason:'Подтверждён перенос'});
  const apply=await screen.findByRole('button',{name:'Подтвердить и применить к наряду'});
  expect(apply).toBeDisabled();
  expect(fakes.orderApply).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('checkbox',{name:/Подтверждаю перенос/}));
  fireEvent.click(apply);
  expect(await screen.findByRole('link',{name:'Открыть этот наряд'})).toHaveAttribute('href','/tasks/12345678-1234-1234-1234-123456789012');
});

test('checks saved workbook data before creating a planning draft',async()=>{
  fakes.catalogPreview.mockResolvedValue({summary:{operation_count:1,mark_count:2,empty_duration_count:1,readiness_counts:{NEEDS_DURATION:1}},
    groups:[],operations:[],issues:[],can_save_draft:true});
  fakes.catalog.mockResolvedValue({import_id:'draft'});
  mount();
  fireEvent.click(await screen.findByRole('button',{name:'Редактировать книгу'}));
  fireEvent.click(await screen.findByRole('button',{name:'Проверить данные для ППР'}));
  expect(await screen.findByText('Результаты проверки для ППР')).toBeVisible();
  expect(fakes.catalogPreview).toHaveBeenCalledWith('book',1);
  expect(fakes.catalog).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'Перейти к подготовке ППР'}));
  expect(fakes.catalog).toHaveBeenCalledWith('book',1);
});
