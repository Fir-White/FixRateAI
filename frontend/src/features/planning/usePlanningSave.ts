import {useRef,useState} from 'react';
import type {DraftRecord} from '@/shared/api/draftPlans';
import {ApiError} from '@/shared/api/request';

export function usePlanningSave<Args extends unknown[]>(write:(...args:Args)=>Promise<DraftRecord>,onSaved:(record:DraftRecord)=>void) {
  const [busy,setBusy]=useState(false),[pending,setPending]=useState(false),[error,setError]=useState('');
  const active=useRef(false),snapshot=useRef<Args|null>(null);
  const execute=async(args:Args)=>{
    if(active.current)return;
    active.current=true;setBusy(true);setError('');
    try{
      const record=await write(...args);
      snapshot.current=null;setPending(false);onSaved(record);
    }catch(failure){
      const definite=failure instanceof ApiError&&failure.status>=400&&failure.status<500&&failure.status!==408;
      if(snapshot.current||!definite){snapshot.current=args;setPending(true);}
      setError(failure instanceof Error?failure.message:'Не удалось сохранить план');
    }finally{active.current=false;setBusy(false);}
  };
  const save=(...args:Args)=>{
    if(active.current||snapshot.current)return Promise.resolve();
    return execute(structuredClone(args));
  };
  const retry=()=>snapshot.current?execute(snapshot.current):Promise.resolve();
  return {busy,pending,error,save,retry,clearError:()=>setError('')};
}
