import {fireEvent,render,screen} from '@testing-library/react';
import {createMemoryRouter,RouterProvider} from 'react-router-dom';
import {expect,test,vi} from 'vitest';
const mocks=vi.hoisted(()=>({read:vi.fn(),update:vi.fn(),preparation:vi.fn(),rowLinkHistory:vi.fn()}));
vi.mock('@/shared/api/planningWorkspaces',()=>({planningWorkspacesApi:{read:mocks.read,update:mocks.update}}));
vi.mock('@/shared/api/workbooks',()=>({workbooks:{preparation:mocks.preparation,rowLinkHistory:mocks.rowLinkHistory}}));
import PlanningWorkspaceEntry from '@/features/planning/PlanningWorkspaceEntry';

test('after a lost PATCH response the receipt is not the latest preparation',async()=>{
  const record={workspace_id:'preparation',title:'Начало',revision:1,source_refs:[],source_count:0,
    source_states:[],readiness:{save_preparation:{allowed:true},select_source:{allowed:true}},issues:[],
    period:null,intent:'calculate',timezone:'UTC',updated_at:'2026-12-11T00:00:00Z'};
  mocks.read.mockResolvedValueOnce(record).mockResolvedValueOnce({...record,revision:3,title:'Другая вкладка'});
  mocks.update.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({...record,revision:2,title:'Первый ввод'});
  const router=createMemoryRouter([{path:'/',element:<PlanningWorkspaceEntry workspaceId="preparation" siteName="Объект" mayEdit onSelect={()=>{}}/>}]);
  render(<RouterProvider router={router}/>);
  fireEvent.change(await screen.findByLabelText('Название подготовки'),{target:{value:'Первый ввод'}});
  fireEvent.click(screen.getByRole('button',{name:'Сохранить подготовку'}));
  fireEvent.click(await screen.findByRole('button',{name:'Проверить и повторить сохранение'}));
  expect(await screen.findByRole('heading',{name:'Другая вкладка'})).toBeVisible();
  expect(mocks.update.mock.calls[1]).toEqual(mocks.update.mock.calls[0]);
});

test('preserves explicit selected rows across source pages and saves the full scope',async()=>{
  mocks.read.mockReset();
  mocks.update.mockReset();
  const ref={source_kind:'workbook',book_id:'book',version:3,source_sha256:'a'.repeat(64),sheet:null,rows:null};
  const record={workspace_id:'preparation',title:'Подготовка',revision:1,source_refs:[ref],source_count:1,
    source_states:[],readiness:{save_preparation:{allowed:true},select_source:{allowed:true}},issues:[],
    period:null,intent:'calculate',timezone:'UTC',updated_at:'2026-12-11T00:00:00Z'};
  mocks.read.mockResolvedValue(record);
  mocks.preparation.mockResolvedValue({source_sheets:['Январь'],source_sha256:ref.source_sha256,sheets:[]});
  mocks.rowLinkHistory.mockImplementation(async(_book,_version,_sheet,_history,offset)=>({
    items:[{row:offset?79:3,address:offset?'B79':'B3',revision:1,edition_code:'R1',target:{binding_id:'b'}}],
    next_offset:offset?null:50,
  }));
  mocks.update.mockImplementation(async(_id,body)=>({...record,revision:2,source_refs:body.source_refs}));
  const router=createMemoryRouter([{path:'/',element:<PlanningWorkspaceEntry workspaceId="preparation" siteName="Объект" mayEdit onSelect={()=>{}}/>}]);
  render(<RouterProvider router={router}/>);
  fireEvent.click(await screen.findByRole('button',{name:'Выбрать строки для расчёта'}));
  fireEvent.change(await screen.findByLabelText('Лист источника'),{target:{value:'Январь'}});
  fireEvent.click(await screen.findByRole('checkbox',{name:/Строка 3 · B3/}));
  fireEvent.click(screen.getByRole('button',{name:'Выбрать строки для расчёта'}));
  fireEvent.click(screen.getByRole('button',{name:'Выбрать строки для расчёта'}));
  expect(await screen.findByRole('checkbox',{name:/Строка 3 · B3/})).toBeChecked();
  expect(screen.getByText('Есть несохранённые изменения')).toBeVisible();
  expect(screen.getByRole('button',{name:'Перечитать сохранённое'})).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Следующие строки источника'}));
  fireEvent.click(await screen.findByRole('checkbox',{name:/Строка 79 · B79/}));
  expect(screen.getByText('Выбрано строк: 2 / 300')).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'Сохранить выбранные строки'}));
  await vi.waitFor(()=>expect(mocks.update).toHaveBeenCalledOnce());
  expect(mocks.update.mock.calls[0]).toEqual(['preparation',{
    request_id:expect.any(String),expected_revision:1,source_refs:[{...ref,sheet:'Январь',rows:[3,79]}],
  }]);
});
