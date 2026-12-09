import {expect,it} from 'vitest';
import {expectedPolicyFailure} from '../../../e2e/expectedPolicyFailure';

const url='http://127.0.0.1:1234/api/v1/maintenance/draft-plans/TEST-A/policy';
const original={url:()=>url,method:()=>'POST'};
const resourceMessage='Failed to load resource: the server responded with a status of 408 (Request Timeout)';

it('excludes precisely the original POST once, not a later GET or another draft',()=>{
  const expected=expectedPolicyFailure(original);
  expect(expected.response({...original,method:()=>'GET'},408)).toBe(false);
  expect(expected.response({...original,url:()=>url.replace('TEST-A','TEST-B')},408)).toBe(false);
  expect(expected.response({...original},408)).toBe(false);
  expect(expected.response(original,503)).toBe(false);
  expect(expected.response(original,408)).toBe(true);
  expect(expected.response(original,408)).toBe(false);
});

it('does not hide console errors before the precise injected response, or by substring alone',()=>{
  const expected=expectedPolicyFailure(original);
  expect(expected.console(url,resourceMessage)).toBe(false);
  expect(expected.response(original,408)).toBe(true);
  expect(expected.console(url,'TEST unrelated application error 408')).toBe(false);
  expect(expected.console(url.replace('TEST-A','TEST-B'),resourceMessage)).toBe(false);
  expect(expected.console(url,resourceMessage)).toBe(true);
  expect(expected.console(url,resourceMessage)).toBe(false);
});
