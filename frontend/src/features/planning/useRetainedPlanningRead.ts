import {useRef} from 'react';
import {useApiQueryCache} from '@/shared/lib/ApiQueryProvider';
import type {ApiQuery} from '@/shared/lib/useApiQuery';

export function useRetainedPlanningRead<T>(query:ApiQuery<T>,identity:string):T|null {
  const cache=useApiQueryCache();
  const previous=useRef<{identity:string;cache:typeof cache;data:T}|null>(null);
  if(query.status==='success')previous.current={identity,cache,data:query.data};
  return previous.current?.identity===identity&&previous.current.cache===cache?previous.current.data:null;
}
