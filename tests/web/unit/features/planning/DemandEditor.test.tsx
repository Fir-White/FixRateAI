import {useState} from 'react';
import {afterEach,expect,it,vi} from 'vitest';
import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {DemandEditor,type DemandDraft} from '@/features/planning/DemandEditor';
import {newDemandForm} from '@/features/planning/procurementForm';
import {procurementApi,type DemandReceipt} from '@/shared/api/procurement';
import {ApiError} from '@/shared/api/request';

afterEach(()=>vi.restoreAllMocks());
const initial=():DemandDraft=>({form:{...newDemandForm(),source:{kind:'component',component_id:'part'},
  source_label:'Насос / Фильтр',item_code:'A',name:'Фильтр',unit:'шт',quantity:'2',quantity_basis:'Ручное подтверждение'},attempt:null});
function Wrapper({revision=0,mayWrite=true,identityLocked=false}:{revision?:number;mayWrite?:boolean;identityLocked?:boolean}) {
  const [value,setValue]=useState(()=>({...initial(),form:{...initial().form,identity_key:identityLocked?'existing':null}}));
  return <DemandEditor value={value} onChange={setValue} draftId="draft" planRevision={1}
    sheetRevision={revision} mayWrite={mayWrite} onSaved={()=>{}}/>;
}
const receipt={sheet_revision:1,line:{...initial().form,unit_price:null,price_basis:null,price_on:null,
  lead_time_months:null,purchase_day:null,needed_on:null,source_snapshot:{equipment:{asset_code:'P',name:'Насос'},component:{name:'Фильтр'}}}} as unknown as DemandReceipt;

it('requires explicit confirmation and preserves unknown manual price and dates',async()=>{
  vi.spyOn(procurementApi,'save').mockResolvedValue(receipt);
  render(<Wrapper/>);
  expect(screen.getByRole('button',{name:'Подтвердить потребность'})).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Подтверждаю источник, количество и сохранение ведомости без изменения ППР'));
  await userEvent.click(screen.getByRole('button',{name:'Подтвердить потребность'}));
  await waitFor(()=>expect(procurementApi.save).toHaveBeenCalledTimes(1));
  expect(vi.mocked(procurementApi.save).mock.calls[0]).toEqual(['draft',1,expect.objectContaining({
    expected_sheet_revision:0,quantity:'2',unit_price:null,price_basis:null,price_on:null,needed_on:null,
    lead_time_months:null,purchase_day:null,source:{kind:'component',component_id:'part'},idempotency_key:expect.any(String),
  })]);
  expect(await screen.findByRole('status')).toHaveTextContent('Потребность сохранена');
});

it('retries the exact command and context after commit outcome is unknown even when revision changes',async()=>{
  vi.spyOn(procurementApi,'save').mockRejectedValueOnce(new ApiError(408,'TESTONLY outcome unknown')).mockResolvedValue(receipt);
  const view=render(<Wrapper/>);
  fireEvent.click(screen.getByLabelText('Подтверждаю источник, количество и сохранение ведомости без изменения ППР'));
  await userEvent.click(screen.getByRole('button',{name:'Подтвердить потребность'}));
  const retry=await screen.findByRole('button',{name:'Повторить ту же потребность'});
  expect(screen.getByLabelText('Количество')).toBeDisabled();
  view.rerender(<Wrapper revision={7}/>);
  await userEvent.click(retry);
  await waitFor(()=>expect(procurementApi.save).toHaveBeenCalledTimes(2));
  expect(vi.mocked(procurementApi.save).mock.calls[1]).toEqual(vi.mocked(procurementApi.save).mock.calls[0]);
});

it('does not submit a rounded invalid quantity and exposes actionable errors',()=>{
  vi.spyOn(procurementApi,'save');
  render(<Wrapper/>);
  fireEvent.change(screen.getByLabelText('Количество'),{target:{value:'0.0001'}});
  fireEvent.click(screen.getByLabelText('Подтверждаю источник, количество и сохранение ведомости без изменения ППР'));
  expect(screen.getByRole('button',{name:'Подтвердить потребность'})).toBeDisabled();
  expect(screen.getByText(/Количество больше нуля/)).toBeVisible();
  expect(procurementApi.save).not.toHaveBeenCalled();
});

it('retains quantity and requires reconfirmation on a definite conflict instead of retrying it',async()=>{
  vi.spyOn(procurementApi,'save').mockRejectedValue(new ApiError(409,'Ведомость изменилась'));
  render(<Wrapper/>);
  fireEvent.click(screen.getByLabelText('Подтверждаю источник, количество и сохранение ведомости без изменения ППР'));
  await userEvent.click(screen.getByRole('button',{name:'Подтвердить потребность'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('Ведомость изменилась');
  expect(screen.getByLabelText('Количество')).toHaveValue('2');
  expect(screen.queryByRole('button',{name:'Повторить ту же потребность'})).not.toBeInTheDocument();
  expect(screen.getByRole('button',{name:'Подтвердить потребность'})).toBeDisabled();
});

it('never exposes a mutation to a reader',()=>{
  render(<Wrapper mayWrite={false}/>);
  expect(screen.queryByRole('button',{name:'Подтвердить потребность'})).not.toBeInTheDocument();
});
it('does not turn editing an existing identity into an additional active demand',()=>{
  render(<Wrapper revision={1} identityLocked/>);
  expect(screen.getByLabelText('Код номенклатуры')).toBeDisabled();
  expect(screen.getByLabelText('Модификация')).toBeDisabled();
  expect(screen.getByLabelText('Единица количества')).toBeDisabled();
  expect(screen.getByLabelText('Количество')).not.toBeDisabled();
});
