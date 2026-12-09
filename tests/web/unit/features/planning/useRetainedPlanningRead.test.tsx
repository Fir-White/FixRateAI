import {expect,it} from 'vitest';
import {render,screen} from '@testing-library/react';
import {ApiQueryProvider} from '@/shared/lib/ApiQueryProvider';
import type {ApiQuery} from '@/shared/lib/useApiQuery';
import {useRetainedPlanningRead} from '@/features/planning/useRetainedPlanningRead';

function Retained({query,identity}:{query:ApiQuery<{label:string}>;identity:string}) {
  const data=useRetainedPlanningRead(query,identity);
  return <output data-testid="retained">{data?.label??'none'}</output>;
}
const success:ApiQuery<{label:string}>={status:'success',data:{label:'TEST ONLY private version A'},error:null};
const unavailable:ApiQuery<{label:string}>={status:'error',data:null,error:'TEST ONLY unavailable'};

it('retains only the same selected identity after a temporary read failure',()=>{
  const {rerender}=render(<Retained query={success} identity="draft:A:1"/>);
  expect(screen.getByTestId('retained')).toHaveTextContent('TEST ONLY private version A');
  rerender(<Retained query={unavailable} identity="draft:A:1"/>);
  expect(screen.getByTestId('retained')).toHaveTextContent('TEST ONLY private version A');
  rerender(<Retained query={unavailable} identity="draft:A:2"/>);
  expect(screen.getByTestId('retained')).toHaveTextContent(/^none$/);
  rerender(<Retained query={unavailable} identity="draft:B:1"/>);
  expect(screen.getByTestId('retained')).toHaveTextContent(/^none$/);
});

it('does not expose a retained response after the user/site/role cache scope changes',()=>{
  const {rerender}=render(<ApiQueryProvider scope="TEST user-A/site-A/chief"><Retained query={success} identity="draft:A:1"/></ApiQueryProvider>);
  expect(screen.getByTestId('retained')).toHaveTextContent('TEST ONLY private version A');
  rerender(<ApiQueryProvider scope="TEST user-B/site-A/director"><Retained query={unavailable} identity="draft:A:1"/></ApiQueryProvider>);
  expect(screen.getByTestId('retained')).toHaveTextContent(/^none$/);
});
