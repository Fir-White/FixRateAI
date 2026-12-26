import {useState} from 'react';
import type {ComponentInput,ComponentInstallCommand,ComponentReplacementCommand,ComponentResourceUpdate} from '@/shared/types/registry';
import {newComponentForm,serializeComponentForm,type ComponentForm} from './componentLifecycleForm';

export interface LifecycleTarget {kind:'install'|'replace'|'resource';id:string;revision?:number}
export type LifecycleAttempt=
  | {kind:'install';targetId:string;body:ComponentInstallCommand & {idempotency_key:string}}
  | {kind:'replace';targetId:string;body:ComponentReplacementCommand & {idempotency_key:string}}
  | {kind:'resource';targetId:string;body:ComponentResourceUpdate & {idempotency_key:string}};
export interface LifecycleDraft {form:ComponentForm;attempt:LifecycleAttempt|null}
const storageKey=(scope:string,target:LifecycleTarget)=>`fixrate.component-lifecycle.v1:${scope}:${target.kind}:${target.id}`;
const uuid=(value:unknown)=>typeof value==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
export function buildLifecycleAttempt(form:ComponentForm,target:LifecycleTarget,key:string):LifecycleAttempt|null {
  const {definition}=serializeComponentForm(form,target.kind==='replace'?'replace':'install');
  if(!definition||!uuid(key))return null;
  if(target.kind==='resource') {
    if(!Number.isSafeInteger(form.baseRevision)||form.baseRevision<1)return null;
    return {kind:'resource',targetId:target.id,body:{expected_revision:form.baseRevision,idempotency_key:key,
      name:definition.name,part_number:definition.part_number,serial_number:definition.serial_number,
      resource_limit:definition.resource_limit,resource_basis:definition.resource_basis,calendar_resource:definition.calendar_resource??null}};
  }
  return target.kind==='install'?{kind:'install',targetId:target.id,body:{...definition,idempotency_key:key}}:
    {kind:'replace',targetId:target.id,body:{expected_revision:form.baseRevision,removed_on:definition.installed_on,
      reason:form.reason.trim(),replacement:definition,idempotency_key:key}};
}
function same(left:unknown,right:unknown):boolean {
  if(left===right)return true;
  if(!left||!right||typeof left!=='object'||typeof right!=='object')return false;
  const a=left as Record<string,unknown>,b=right as Record<string,unknown>;
  return Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(key=>Object.hasOwn(b,key)&&same(a[key],b[key]));
}
function valid(value:unknown,target:LifecycleTarget):value is LifecycleDraft {
  if(!value||typeof value!=='object')return false;
  const row=value as LifecycleDraft,keys=Object.keys(newComponentForm({} as ComponentInput));
  if(!row.form||typeof row.form!=='object'||Object.keys(row).length!==2||Object.keys(row.form).length!==keys.length)return false;
  // The serialized 32KB limit bounds raw fields together. Padded text must not
  // make a successfully written canonical pending command unreadable.
  if(!keys.every(key=>key==='baseRevision'?Number.isSafeInteger(row.form.baseRevision)&&row.form.baseRevision>=(target.kind==='install'?0:1):
    typeof row.form[key as keyof ComponentForm]==='string'))return false;
  if(row.attempt===null)return true;
  const attempt=row.attempt;
  if(!attempt||attempt.kind!==target.kind||attempt.targetId!==target.id||!attempt.body||!uuid(attempt.body.idempotency_key))return false;
  const expected=buildLifecycleAttempt(row.form,target,attempt.body.idempotency_key);
  return expected!==null&&same(expected,attempt);
}
export function readLifecycleDraft(scope:string,target:LifecycleTarget):{draft:LifecycleDraft|null;warning:string} {
  try {
    const raw=sessionStorage.getItem(storageKey(scope,target));
    if(!raw)return {draft:null,warning:''};
    if(raw.length<=32000) {
      const draft:unknown=JSON.parse(raw);
      if(valid(draft,target))return {draft,warning:''};
    }
    return {draft:null,warning:'Локальный черновик повреждён. Проверьте историю детали перед новой командой.'};
  }catch{return {draft:null,warning:'Локальный черновик недоступен. Не обновляйте страницу до подтверждения сервера.'};}
}
export function writeLifecycleDraft(scope:string,target:LifecycleTarget,draft:LifecycleDraft) {
  try {
    const raw=JSON.stringify(draft);
    if(raw.length>32000)throw new Error('draft too large');
    sessionStorage.setItem(storageKey(scope,target),raw);return '';
  }catch{return 'Не удалось сохранить черновик в браузере. Не обновляйте страницу до подтверждения сервера.';}
}
export function useLifecycleDraft(scope:string,target:LifecycleTarget,initial:ComponentInput) {
  const [stored]=useState(()=>readLifecycleDraft(scope,target));
  const [value,setState]=useState<LifecycleDraft>(()=>stored.draft??{form:newComponentForm(initial,target.revision??0),attempt:null});
  const [warning,setWarning]=useState(stored.warning);
  const setValue=(next:LifecycleDraft)=>{setWarning(writeLifecycleDraft(scope,target,next));setState(next);};
  const resolve=(form:ComponentForm)=>{
    try{sessionStorage.removeItem(storageKey(scope,target));setWarning('');}
    catch{setWarning('Не удалось удалить локальный черновик. Проверьте историю детали перед новой командой.');}
    setState({form,attempt:null});
  };
  const clear=()=>resolve(newComponentForm(initial,target.revision??0));
  return {value,setValue,warning,clear,resolve};
}
