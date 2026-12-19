import type {ChatModelPreference} from '@/shared/api/assistant';

type Props={friendlyLabel?:boolean;preference?:ChatModelPreference;disabled:boolean;onChange:(value:ChatModelPreference)=>void;onBusy:(value:boolean)=>void};

export function ChatModelPicker(_props:Props){
  return (
    <div className="assistant-model-picker">
      <span
        className="assistant-model-trigger cursor-default opacity-90"
        title="Подключена модель GigaChat"
      >
        <svg className="assistant-model-chip" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <rect x="5" y="5" width="14" height="14" rx="4"/>
          <path d="M9 1v4m6-4v4M9 19v4m6-4v4M1 9h4m-4 6h4m14-6h4m-4 6h4"/>
        </svg>
        <span className="assistant-model-name">GigaChat</span>
      </span>
    </div>
  );
}
