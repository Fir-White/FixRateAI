import { useId, useState } from 'react';
import { Button } from '@/shared/ui/Button';
import { FormField, Input } from '@/shared/ui/Form';
import { Modal } from '@/shared/ui/Modal';

export function WorkbookSessionDialog({email, onClose, onRecover, portalTarget}: {
  email?:string;
  portalTarget?: HTMLElement | null;
  onClose:()=>void;
  onRecover:(password:string)=>Promise<void>;
}) {
  const id=useId();
  const [pending,setPending]=useState(false);
  const [error,setError]=useState('');

  return <Modal open title="Войдите снова" portalTarget={portalTarget} fitVisualViewport
    description="Оставьте вкладку открытой, чтобы продолжить редактирование." onClose={()=>{if(!pending)onClose();}}>
    <form className="grid gap-3" aria-busy={pending} onSubmit={async event=>{
      event.preventDefault();
      if(pending)return;
      const form=event.currentTarget;
      const password=String(new FormData(form).get('password')??'');
      setPending(true);
      setError('');
      try {await onRecover(password);}
      catch(reason) {
        form.reset();
        setError(reason instanceof Error?reason.message:'Не удалось восстановить сессию.');
      } finally {setPending(false);}
    }}>
      <p className="break-all text-sm text-muted">{email}</p>
      <input className="sr-only" name="email" type="email" value={email??''} autoComplete="username"
        aria-hidden="true" tabIndex={-1} readOnly/>
      <FormField label="Пароль" htmlFor={id+'-password'}>
        <Input id={id+'-password'} name="password" type="password" autoComplete="current-password"
          data-dialog-autofocus required disabled={pending}/>
      </FormField>
      {error&&<p role="alert" className="text-warning">{error}</p>}
      <Button type="submit" disabled={pending}>{pending?'Входим…':'Войти'}</Button>
    </form>
  </Modal>;
}
