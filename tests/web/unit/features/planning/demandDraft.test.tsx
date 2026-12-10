import {useState} from 'react';
import {afterEach,expect,it} from 'vitest';
import {fireEvent,render,screen} from '@testing-library/react';
import {useDemandDraft} from '@/features/planning/useDemandDraft';
import {newDemandForm} from '@/features/planning/procurementForm';

afterEach(()=>sessionStorage.clear());
function Draft({scope='chief:site:draft:1'}:{scope?:string}) {
  const {value,setValue}=useDemandDraft(scope,'draft',1);
  const [key]=useState('11111111-1111-4111-8111-111111111111');
  return <><input aria-label="raw" value={value.form.quantity} onChange={e=>setValue({...value,form:{...value.form,quantity:e.target.value}})}/>
    <button onClick={()=>setValue({form:{...newDemandForm(),quantity:'2'},attempt:{draft_id:'draft',plan_revision:1,
      body:{expected_sheet_revision:4,idempotency_key:key,source:{kind:'component',component_id:'22222222-2222-4222-8222-222222222222'},
        item_code:'A',modification:'',unit:'шт',name:'Фильтр',quantity:'2',quantity_basis:'Тест',needed_on:null,
        unit_price:null,price_basis:null,price_on:null,lead_time_months:null,purchase_day:null,active:true}}})}>uncertain</button>
    <output>{value.attempt?JSON.stringify(value.attempt):'none'}</output></>;
}
it('restores raw input and the exact pending key/body/context after remount',()=>{
  const one=render(<Draft/>);
  fireEvent.change(screen.getByLabelText('raw'),{target:{value:'2.0001'}});
  one.unmount();
  const two=render(<Draft/>);
  expect(screen.getByLabelText('raw')).toHaveValue('2.0001');
  fireEvent.click(screen.getByText('uncertain'));
  const snapshot=screen.getByRole('status').textContent;
  two.unmount();render(<Draft/>);
  expect(screen.getByRole('status').textContent).toBe(snapshot);
  expect(screen.getByRole('status')).toHaveTextContent('"expected_sheet_revision":4');
});
it('does not expose another user/object context or a malformed stored draft',()=>{
  const one=render(<Draft/>);fireEvent.change(screen.getByLabelText('raw'),{target:{value:'SECRET TESTONLY OTHER SCOPE'}});
  one.unmount();render(<Draft scope="director:other:draft:1"/>);
  expect(screen.getByLabelText('raw')).toHaveValue('');
});
it('rejects a malformed pending body instead of restoring an endless 422 retry',()=>{
  sessionStorage.setItem('fixrate.demand-draft.v1:chief:site:draft:1',JSON.stringify({form:newDemandForm(),
    attempt:{draft_id:'draft',plan_revision:1,body:{expected_sheet_revision:0,
      idempotency_key:'11111111-1111-4111-8111-111111111111',source:null}}}));
  render(<Draft/>);
  expect(screen.getByRole('status')).toHaveTextContent('none');
});
it.each([{needed_on:''},{quantity:'2,5'}])('validates the original wire body instead of silently normalizing it: %j',change=>{
  const body={expected_sheet_revision:0,idempotency_key:'11111111-1111-4111-8111-111111111111',
    source:{kind:'component',component_id:'22222222-2222-4222-8222-222222222222'},item_code:'A',modification:'',
    unit:'шт',name:'Фильтр',quantity:'2',quantity_basis:'Тест',needed_on:null,unit_price:null,price_basis:null,
    price_on:null,lead_time_months:null,purchase_day:null,active:true,...change};
  sessionStorage.setItem('fixrate.demand-draft.v1:chief:site:draft:1',JSON.stringify({form:newDemandForm(),
    attempt:{draft_id:'draft',plan_revision:1,body}}));
  render(<Draft/>);
  expect(screen.getByRole('status')).toHaveTextContent('none');
});
