import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { preloadPage } from '@/app/pageModules';
import { assistantApi, type ChatModelPreference } from '@/shared/api/assistant';
import { DEMO_MODE } from '@/shared/api/request';
import { useApiQueryCache } from '@/shared/lib/ApiQueryProvider';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Callout } from '@/shared/ui/Callout';
import { Icon } from '@/shared/ui/Icon';
import { useSession } from '@/shared/session/SessionContext';
import { AssistantComposer, type ComposerHandle } from './AssistantComposer';
import { WORKDAY_STARTERS, transferAssistantDraft } from './assistantEntry';
import { useConversationStart } from './useConversationStart';

export function WorkdayAssistant() {
  const {profile} = useSession();
  const composer = useRef<ComposerHandle>(null);
  const draft = useRef('');
  const [model, setModel] = useState<ChatModelPreference>();
  const entry = useRef<HTMLElement>(null);
  const cache = useApiQueryCache();
  const navigate = useNavigate();
  const capabilities = useApiQuery(() => DEMO_MODE ? Promise.resolve(null) : assistantApi.capabilities(),
    [], undefined, DEMO_MODE ? undefined : 'assistant:capabilities');
  const serverModel = capabilities.data?.model_preference;
  const preference = model && model.revision >= (serverModel?.revision ?? 0) ? model : serverModel;
  const start = useConversationStart({
    model: preference,
    readDraft: () => draft.current,
    onModelChange: setModel,
    onOpen(id, remainingDraft, attachments) {
      transferAssistantDraft(cache, id, remainingDraft, entry.current?.querySelector('form')?.getBoundingClientRect(), attachments);
      composer.current?.replaceDraft('');
      navigate(`/assistant?chat=${encodeURIComponent(id)}`);
    },
  });
  const starters = profile ? WORKDAY_STARTERS[profile.role] : [];
  const available = capabilities.data?.available ?? false;
  const warm = () => { void preloadPage('/assistant')?.catch(() => {}); };

  return <section ref={entry} className="e3-workday-assistant" aria-label="FixRate AI" onFocus={warm} onPointerEnter={warm}>
    <AssistantComposer ref={composer} showMark workday available={available} running={false} onDraftChange={text => { draft.current = text; }}
      busy={start.operation === 'send'} uploading={start.operation === 'upload'}
      onSend={text => void start.start(text)} onUpload={(files, text) => void start.start(text, {files})}
      modelPreference={preference} onModelChange={setModel}/>
    <div className="e3-assistant-footer">
      <div className="e3-starters" role="group" aria-label="Подсказки для вашей роли">
        {starters.map(preset => <button type="button" key={preset.label} disabled={!!start.operation || !(preference?.available ?? available)}
          onClick={() => void start.start(preset.prompt, {remainingDraft: draft.current})}>{preset.label}</button>)}
      </div>
      <Link to="/assistant" state={{openHistory: true}} className="e3-chat-link"><Icon name="sidebar" size={17}/>Диалоги<Icon name="chevron" size={14}/></Link>
    </div>
    {(start.error || capabilities.error) && <div role="alert"><Callout tone="danger">{start.error || capabilities.error}</Callout></div>}
  </section>;
}
