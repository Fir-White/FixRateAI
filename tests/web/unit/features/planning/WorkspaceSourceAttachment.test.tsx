import {fireEvent,render,screen} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import {expect,test,vi} from 'vitest';
import WorkspaceSourceAttachment from '@/features/planning/WorkspaceSourceAttachment';

const api=vi.hoisted(()=>({read:vi.fn(),update:vi.fn()}));
vi.mock('@/shared/api/planningWorkspaces',()=>({planningWorkspacesApi:api}));
vi.mock('@/shared/api/workbooks',()=>({workbooks:{details:async()=>({book_id:'b',version:1,sha256:'sha',filename:'test.xlsx'})}}));

test('attachment replay does not claim a link removed in a second tab still exists',async()=>{
  const prep={revision:1,source_count:0,source_refs:[],readiness:{select_source:{allowed:true}},title:'Подготовка'};
  api.read.mockResolvedValueOnce(prep).mockResolvedValue({...prep,revision:3});
  api.update.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({revision:2});
  render(<MemoryRouter><WorkspaceSourceAttachment workspaceId="w" bookId="b" version={1}/></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button',{name:'Прикрепить V1 к подготовке'}));
  fireEvent.click(await screen.findByRole('button',{name:'Повторить только прикрепление'}));
  await screen.findByRole('button',{name:'Прикрепить V1 к подготовке'});
  expect(api.read).toHaveBeenCalledTimes(2);
  expect(api.update.mock.calls[1]).toEqual(api.update.mock.calls[0]);
  expect(screen.queryByText('Версия V1 прикреплена к подготовке.')).toBeNull();
});
