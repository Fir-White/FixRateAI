import {useState} from 'react';
import {expect,it} from 'vitest';
import {fireEvent,render,screen,within} from '@testing-library/react';
import {PolicyFields} from '@/features/planning/PolicyFields';
import {policyForm} from '@/features/planning/policyForm';
import {shiftPolicy} from './shiftBudgetFixture';

function Form(){
  const [value,setValue]=useState(()=>policyForm(shiftPolicy));
  return <PolicyFields value={value} onChange={setValue} timezone="Asia/Yekaterinburg"/>;
}

it('uses a short readable access choice without changing its stored value',()=>{
  render(<Form/>);
  const access=screen.getByLabelText('Режим доступа к объекту');
  expect(within(access).getByRole('option',{name:'Без ограничений'})).toHaveValue('unrestricted');
  expect(access).toHaveValue('unrestricted');
});

it('identifies invalid minutes as an error and repeats the cause at the end of the form',()=>{
  render(<Form/>);
  const input=screen.getByLabelText('Плановый фонд на смену, мин');
  fireEvent.change(input,{target:{value:'1321'}});
  expect(input).toHaveAttribute('aria-invalid','true');
  const description=document.getElementById(input.getAttribute('aria-describedby')!);
  expect(description).toHaveTextContent('Ошибка:');
  const summary=screen.getByRole('alert',{name:'Ошибки условий расчёта'});
  expect(summary).toHaveTextContent('Исправьте условия расчёта перед проверкой или сохранением.');
  expect(summary).toHaveTextContent('Плановый фонд');
  fireEvent.change(input,{target:{value:'880'}});
  expect(screen.queryByRole('alert',{name:'Ошибки условий расчёта'})).not.toBeInTheDocument();
});
