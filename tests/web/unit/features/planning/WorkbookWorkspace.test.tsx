import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterAll, beforeAll, beforeEach, expect, test, vi } from 'vitest';

const fakes=vi.hoisted(()=>({
  details:vi.fn(),versions:vi.fn(),cells:vi.fn(),saveCells:vi.fn(),scheduleCheck:vi.fn(),schedules:vi.fn(),upload:vi.fn(),
  orderRows:vi.fn(),orderPreview:vi.fn(),orderApply:vi.fn(),fromCatalog:vi.fn(),catalogPreview:vi.fn(),catalog:vi.fn(),
  diff:vi.fn(),previewReplacement:vi.fn(),saveReplacement:vi.fn(),
  workspaceRead:vi.fn(),workspaceUpdate:vi.fn(),
}));
vi.mock('@/shared/api/planningWorkspaces',()=>({planningWorkspacesApi:{read:fakes.workspaceRead,update:fakes.workspaceUpdate}}));
vi.mock('@/shared/api/workbooks',()=>({workbooks:{...fakes,download:()=>'/test/original.xlsx'}}));
vi.mock('@/shared/api/request',async importOriginal=>({
  ...await importOriginal<typeof import('@/shared/api/request')>(),DEMO_MODE:false,
}));
vi.mock('@/shared/session/SessionContext',()=>({
  useSession:()=>({
    profile:{role:'chief_engineer',userId:'chief',siteId:'site',timezone:'UTC'},
    registerSessionRecovery:()=>()=>{},
  }),
}));
vi.mock('react-data-grid',()=>({DataGrid:()=>null,renderTextEditor:()=>null}));
vi.mock('react-data-grid/lib/styles.css',()=>({}));

import { LegacyWorkbookPlanning, WorkbookOrderWorkspace, WorkbookWorkspace } from '@/features/planning/WorkbookWorkspace';
import { PlanningPage } from '@/pages/PlanningPage';
import { ApiError } from '@/shared/api/request';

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

test('attaches the exact open version and retries only the same preparation command after a lost response',async()=>{
  const chosen={...book,version:3,sha256:'c'.repeat(64)};
  const existing={source_kind:'workbook',book_id:'older',version:2,source_sha256:'a'.repeat(64),sheet:null,rows:null};
  fakes.details.mockResolvedValue(chosen);
  fakes.workspaceRead.mockResolvedValue({workspace_id:'preparation',title:'Подготовка',revision:7,source_refs:[existing],
    source_count:1,readiness:{select_source:{allowed:true}}});
  fakes.workspaceUpdate.mockRejectedValueOnce(new TypeError('Network unavailable')).mockImplementation(async(_id,command)=>{
    fakes.workspaceRead.mockResolvedValue({workspace_id:'preparation',title:'Подготовка',revision:8,
      source_refs:command.source_refs,source_count:2,readiness:{select_source:{allowed:true}}});
    return {};
  });
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>}],{
    initialEntries:['/planning?book=book&version=3&workspace=preparation']});
  render(<RouterProvider router={router}/>);
  fireEvent.click(await screen.findByRole('button',{name:'Прикрепить V3 к подготовке'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('прикрепление не подтверждено');
  const command=fakes.workspaceUpdate.mock.calls[0][1];
  expect(command).toEqual({request_id:expect.any(String),expected_revision:7,source_refs:[existing,{
    source_kind:'workbook',book_id:'book',version:3,source_sha256:'c'.repeat(64),sheet:null,rows:null,
  }]});
  fireEvent.click(screen.getByRole('button',{name:'Повторить только прикрепление'}));
  await vi.waitFor(()=>expect(fakes.workspaceUpdate).toHaveBeenCalledTimes(2));
  expect(fakes.workspaceUpdate.mock.calls[1]).toEqual(fakes.workspaceUpdate.mock.calls[0]);
  expect(fakes.upload).not.toHaveBeenCalled();
  expect(await screen.findByText('Версия V3 прикреплена к подготовке.')).toBeVisible();
});

test('opens the existing lightweight workbook explicitly from the catalog',async()=>{
  fakes.schedules.mockResolvedValue({items:[{book_id:null,catalog_id:'draft',filename:book.filename,
    created_at:book.created_at,document_type:'maintenance_schedule',state:'unchecked'}],total:1,site:'Объект'});
  fakes.fromCatalog.mockResolvedValue(book);
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>}],{initialEntries:['/planning?mode=workbooks']});
  render(<RouterProvider router={router}/>);
  const file=await screen.findByRole('button',{name:/Два листа.xlsx/});
  fireEvent.pointerEnter(file);
  expect(fakes.fromCatalog).not.toHaveBeenCalled();
  fireEvent.click(file);
  expect(await screen.findByRole('region',{name:'Редактор Excel'})).toBeVisible();
  expect(fakes.fromCatalog).toHaveBeenCalledWith('draft');
  expect(router.state.location.search).toMatch(/mode=workbooks.*book=book/);
  await vi.waitFor(()=>expect(fakes.cells).toHaveBeenCalledWith('book',1,'',0,'',false));
});

test('lets the engineer change the default type and finish upload review without an edit',async()=>{
  fakes.schedules.mockResolvedValue({items:[],total:0,site:'Объект'});
  fakes.upload.mockRejectedValueOnce(new Error('Файл повреждён.')).mockResolvedValue(book);
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>},
    {path:'/planning/upload',element:<PlanningPage/>}],{initialEntries:['/planning?mode=workbooks']});
  render(<RouterProvider router={router}/>);
  fireEvent.click(await screen.findByRole('link',{name:'Загрузить график'}));
  expect(router.state.location.pathname).toBe('/planning/upload');
  expect(screen.getByRole('heading',{name:'Загрузить график'})).toBeVisible();
  expect(screen.getByText('Загрузка',{exact:true})).toHaveAttribute('aria-current','step');
  expect(screen.queryByRole('searchbox',{name:'Поиск графика'})).not.toBeInTheDocument();
  const file=new File(['xlsx'],'Годовой файл.xlsx');
  const proceed=screen.getByRole('button',{name:'Перейти к проверке'});
  fireEvent.change(screen.getByLabelText('Исходный XLSX'),{target:{files:[file]}});
  expect(screen.getByRole('combobox',{name:'Использовать документ как'})).toHaveValue('maintenance_schedule');
  fireEvent.change(screen.getByRole('combobox',{name:'Использовать документ как'}),{target:{value:'registry'}});
  expect(proceed).toBeEnabled();
  const form=screen.getByRole('form',{name:'Загрузить график'});
  fireEvent.submit(form);
  expect(await screen.findByRole('alert')).toHaveTextContent('Файл повреждён.');
  const replacement=new File(['xlsx'],'Годовой файл 2027.xlsx');
  fireEvent.change(screen.getByLabelText('Исходный XLSX'),{target:{files:[replacement]}});
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(proceed).toBeEnabled();
  fireEvent.submit(form);
  expect(fakes.upload).toHaveBeenCalledWith(file,'registry');
  expect(fakes.upload).toHaveBeenCalledWith(replacement,'registry');
  const reviewHeading=await screen.findByRole('heading',{name:/Шаг 2 из 2/});
  await vi.waitFor(()=>expect(reviewHeading).toHaveFocus());
  expect(router.state.location.pathname).toBe('/planning/upload');
  expect(router.state.location.search).toContain('upload_type=registry');
  fireEvent.click(await screen.findByRole('button',{name:'Завершить проверку'}));
  await vi.waitFor(()=>expect(screen.queryByRole('heading',{name:/Шаг 2 из 2/})).not.toBeInTheDocument());
  expect(router.state.location.pathname).toBe('/planning');
  expect(router.state.location.search).not.toContain('upload_type');
  expect(screen.getByLabelText('Тип графика')).toHaveValue('registry');
  expect(fakes.saveCells).not.toHaveBeenCalled();
});

function ControlledWorkspace() {
  return <WorkbookWorkspace bookId="book" version={1} mayEdit timezone="UTC" onSelect={select} onOpenCatalog={vi.fn()}/>;
}

function mount(element=<ControlledWorkspace/>) {
  const router=createMemoryRouter([{path:'*',element}]);
  render(<RouterProvider router={router}/>);
  return router;
}

async function addDraft() {
  const add=await screen.findByRole('button',{name:'Добавить строку'});
  await vi.waitFor(()=>expect(add).toBeEnabled());
  fireEvent.click(add);
  fireEvent.change(await screen.findByLabelText('Название'),{target:{value:'Насос'}});
}

test('shows download when the sheet API fails',async()=>{
  fakes.cells.mockRejectedValue(new Error('Лист временно недоступен.'));
  mount();
  expect(await screen.findByText('Лист временно недоступен.')).toBeVisible();
  fireEvent.click(screen.getByText('Ещё',{selector:'summary'}));
  expect(screen.getByRole('link',{name:'Скачать XLSX'})).toHaveAttribute('href','/test/original.xlsx');
});

const diffPage = {
  base:{version:2,sha256:'base'},target:{version:1,sha256:'target'},same_bytes:false,total:1,next_offset:null,offset:0,limit:25,
  items:[{kind:'cell',sheet:'Оборудование',row:2,column:'A',change:'modified',fields:['value'],
    before:{text:{text:'Ранее',truncated:false}},after:{text:{text:'Теперь',truncated:false}}}],
};

test('opens a link to a comparison without discarding editor input on Back',async()=>{
  fakes.versions.mockResolvedValue({items:[{...book,version:2},book],total:2});
  fakes.diff.mockResolvedValue(diffPage);
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>}],{
    initialEntries:['/planning?book=book&version=1'],
  });
  render(<RouterProvider router={router}/>);
  await addDraft();
  fireEvent.click(screen.getByText('Ещё',{selector:'summary'}));
  expect(screen.getByRole('button',{name:'Загрузить новую версию'})).toBeDisabled();
  fireEvent.click(screen.getByText('Версия 1',{selector:'summary'}));
  fireEvent.click(await screen.findByRole('button',{name:'Сравнить с версией 2'}));
  const dialog=await screen.findByRole('dialog',{name:'Сравнение версий Excel'});
  expect(dialog).toHaveTextContent('Ранее');
  expect(dialog).toHaveTextContent('Теперь');
  expect(router.state.location.search).toContain('compare=2');
  await act(()=>router.navigate(-1));
  expect(screen.queryByRole('dialog',{name:'Сравнение версий Excel'})).not.toBeInTheDocument();
  expect(screen.getByLabelText('Название')).toHaveValue('Насос');
  await act(()=>router.navigate(1));
  expect(await screen.findByRole('dialog',{name:'Сравнение версий Excel'})).toBeVisible();
  expect(fakes.saveCells).not.toHaveBeenCalled();
});

test('Forward opens the saved comparison instead of keeping a replacement preview',async()=>{
  fakes.versions.mockResolvedValue({items:[book,{...book,version:2}],total:2});
  fakes.diff.mockResolvedValue(diffPage);
  const router=createMemoryRouter([{path:'/planning',element:<PlanningPage/>}],{
    initialEntries:['/planning?book=book&version=1','/planning?book=book&version=1&compare=2'],initialIndex:0,
  });
  render(<RouterProvider router={router}/>);
  fireEvent.click(await screen.findByText('Ещё',{selector:'summary'}));
  const load=screen.getByRole('button',{name:'Загрузить новую версию'});
  await vi.waitFor(()=>expect(load).toBeEnabled());
  fireEvent.click(load);
  expect(await screen.findByRole('dialog',{name:'Загрузить новую версию Excel'})).toBeVisible();
  await act(()=>router.navigate(1));
  expect(await screen.findByRole('dialog',{name:'Сравнение версий Excel'})).toBeVisible();
  expect(screen.queryByRole('dialog',{name:'Загрузить новую версию Excel'})).not.toBeInTheDocument();
  await act(()=>router.navigate(-1));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('previews without a write and keeps the identical attempt after 408 followed by 422',async()=>{
  const file=new File(['xlsx'],'Следующая версия.xlsx');
  fakes.previewReplacement.mockResolvedValue({...diffPage,base:{version:1,sha256:'base'},target:{version:null,sha256:'target'}});
  fakes.saveReplacement.mockRejectedValueOnce(new ApiError(408,'No receipt'))
    .mockRejectedValueOnce(new ApiError(422,'Истёк бюджет проверки книги.'))
    .mockResolvedValue({...book,version:2});
  mount();
  fireEvent.click(await screen.findByText('Ещё',{selector:'summary'}));
  const load=screen.getByRole('button',{name:'Загрузить новую версию'});
  await vi.waitFor(()=>expect(load).toBeEnabled());
  fireEvent.click(load);
  fireEvent.change(await screen.findByLabelText('Файл новой версии'),{target:{files:[file]}});
  fireEvent.click(screen.getByRole('button',{name:'Проверить отличия'}));
  await screen.findByText('Теперь',{exact:true});
  expect(fakes.saveReplacement).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'Сохранить новой версией без публикации'}));
  expect(await screen.findByRole('alert')).toHaveTextContent(/Ответ о сохранении не получен/);
  expect(select).not.toHaveBeenCalled();
  expect(screen.getByLabelText('Файл новой версии')).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Повторить сохранение'}));
  await vi.waitFor(()=>expect(screen.getByRole('button',{name:'Повторить сохранение'})).toBeEnabled());
  expect(screen.getByLabelText('Файл новой версии')).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Повторить сохранение'}));
  await vi.waitFor(()=>expect(select).toHaveBeenCalledWith('book',2,true,undefined));
  expect(fakes.saveReplacement.mock.calls).toHaveLength(3);
  expect(fakes.saveReplacement.mock.calls[0]).toEqual(fakes.saveReplacement.mock.calls[1]);
  expect(fakes.saveReplacement.mock.calls[0]).toEqual(fakes.saveReplacement.mock.calls[2]);
  expect(fakes.saveReplacement.mock.calls[0].slice(0,3)).toEqual(['book',1,file]);
});

test('requires a new preview against an explicitly chosen base after a replacement conflict',async()=>{
  const file=new File(['xlsx'],'Кандидат.xlsx');
  fakes.previewReplacement.mockResolvedValueOnce({...diffPage,base:{version:1,sha256:'v1'}})
    .mockResolvedValueOnce({...diffPage,base:{version:2,sha256:'v2'}});
  fakes.saveReplacement.mockRejectedValueOnce(new ApiError(409,'Версия уже изменилась.'));
  mount();
  fireEvent.click(await screen.findByText('Ещё',{selector:'summary'}));
  const open=screen.getByRole('button',{name:'Загрузить новую версию'});
  await vi.waitFor(()=>expect(open).toBeEnabled());
  fireEvent.click(open);
  fireEvent.change(await screen.findByLabelText('Файл новой версии'),{target:{files:[file]}});
  fireEvent.click(screen.getByRole('button',{name:'Проверить отличия'}));
  const save='Сохранить новой версией без публикации';
  fireEvent.click(await screen.findByRole('button',{name:save}));
  const latest=await screen.findByRole('button',{name:'Выбрать актуальную версию'});
  expect(screen.queryByRole('button',{name:save})).not.toBeInTheDocument();
  fakes.versions.mockResolvedValue({items:[{...book,version:2},book],total:2});
  fireEvent.click(latest);
  fireEvent.click(await screen.findByRole('button',{name:'Проверить отличия'}));
  expect(await screen.findByRole('button',{name:save})).toBeEnabled();
  expect(fakes.previewReplacement.mock.calls.map(args=>args.slice(0,4))).toEqual([
    ['book',1,file,0],['book',2,file,0],
  ]);
  expect(fakes.saveReplacement).toHaveBeenCalledTimes(1);
});

test.each(['network', '408'] as const)('retains the draft and retries the same save after %s',async(failure)=>{
  let finish!: (value: unknown)=>void;
  const error=failure==='network'?new TypeError('Failed to fetch'):new ApiError(408,'Ответ сервера не получен вовремя.');
  fakes.saveCells.mockRejectedValueOnce(error)
    .mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
  mount();
  await addDraft();
  fireEvent.click(screen.getByRole('button',{name:'Сохранить график'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Ответ о сохранении не получен.');
  expect(await screen.findByLabelText('Название')).toHaveValue('Насос');
  expect(select).not.toHaveBeenCalled();
  expect(screen.getByRole('button',{name:'Сохранить график'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Повторить сохранение'}));
  await vi.waitFor(()=>expect(fakes.saveCells).toHaveBeenCalledTimes(2));
  expect(fakes.saveCells.mock.calls[1]).toEqual(fakes.saveCells.mock.calls[0]);
  expect(fakes.saveCells.mock.calls[1][2].sync_schedule).toBe(false);
  expect(select).not.toHaveBeenCalled();
  await act(async()=>finish({workbook:{...book,version:2},registry_saved:1,last_row:2}));
  expect(await screen.findByText('Файл сохранён',{exact:true})).toBeVisible();
  expect(select).toHaveBeenCalledWith('book',2,true,'Оборудование');
});

test('shows a distinct publication status while retrying the saved workbook',async()=>{
  const schedule={...book,document_type:'maintenance_schedule'};
  const failed={state:'update_failed',recognized:1,issue_count:1,issues:[{message:'Календарь изменился параллельно.'}]};
  fakes.details.mockResolvedValue(schedule);
  fakes.scheduleCheck.mockResolvedValue(failed);
  let finish!: (value:unknown)=>void;
  fakes.saveCells.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
  mount();
  const retry=await screen.findByRole('button',{name:'Повторить обновление'});
  await vi.waitFor(()=>expect(retry).toBeEnabled());
  expect(screen.getByText('Excel сохранён. Ошибка обновления расписания')).toBeVisible();
   fireEvent.click(retry);
  const confirmation=screen.getByRole('dialog',{name:'Применить к календарю ППР'});
  expect(confirmation).toHaveTextContent('Версия 1');
  expect(fakes.saveCells).not.toHaveBeenCalled();
  fireEvent.click(within(confirmation).getByRole('button',{name:'Подтвердить применение'}));
  expect(fakes.saveCells).toHaveBeenCalledWith('book',1,expect.objectContaining({publish_schedule:true,edits:[]}),false);
  expect(screen.getByRole('button',{name:'Обновляем расписание…'})).toBeDisabled();
  expect(screen.queryByText('Сохраняем файл…')).not.toBeInTheDocument();
  await act(async()=>finish({workbook:schedule,registry_saved:0,last_row:0,schedule:{...failed,state:'updated',issues:[],issue_count:0}}));
  expect(screen.getByRole('link',{name:'Открыть календарь ППР'})).toBeVisible();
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
  mount(<WorkbookOrderWorkspace id="book" version={1} timezone="UTC"/>);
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
  mount(<LegacyWorkbookPlanning id="book" version={1} onPrepared={vi.fn()}/>);
  expect(await screen.findByText('Результаты проверки для ППР')).toBeVisible();
  expect(fakes.catalogPreview).toHaveBeenCalledWith('book',1);
  expect(fakes.catalog).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:'Перейти к подготовке ППР'}));
  expect(fakes.catalog).toHaveBeenCalledWith('book',1);
});
