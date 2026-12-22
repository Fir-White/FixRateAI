import { useEffect, useRef, useState } from "react";
import type { ChecklistItem, EvidencePhoto, PhotoPhase, PhotoReadiness, PhotoRequirement } from "@/shared/types/domain";
import { photoPolicyLabel, photoRequirementProgress } from "@/shared/lib/evidence";
import { viewLabel } from "@/shared/lib/presentation";
import { pluralize } from "@/shared/lib/format";
import { maintenanceApi } from "@/shared/api/maintenance";
import { ApiError } from "@/shared/api/request";
import { Button } from "@/shared/ui/Button";
import { Icon } from "@/shared/ui/Icon";
import { Input } from "@/shared/ui/Form";
import { EvidenceGallery, EvidencePhotoView } from "./EvidenceGallery";
import "./photo-evidence-upload.css";

export interface PhotoUploadRequest { file: File; itemId: string; phase: PhotoPhase; viewKey: string }
export interface LocalEvidence { id: string; itemId: string; phase: PhotoPhase; viewKey: string }
type CapturePhoto = (itemId: string, phase: PhotoPhase, viewKey: string) => void;
const noLocalPhotos: LocalEvidence[] = [];
interface QueuedPhoto extends PhotoUploadRequest { id: number; status: "queued" | "uploading" | "error"; error?: string }
interface DraftPhotoContext { taskId: string; revision: number; executionId: string }
type AdviceState = { scope: string; photoId: string } & (
  { status: "pending" } | { status: "observation" | "error"; text: string }
);
interface AdviceControls {
  state: AdviceState | null;
  disabled: boolean;
  check: (photoId: string) => void;
}
const phaseLabel = (phase: PhotoPhase) => phase === "before" ? "до" : "после";
const acceptedTypes = ["image/jpeg", "image/png", "image/webp"];

function FilePreview({ file }: { file: File }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const value = URL.createObjectURL(file);
    setUrl(value);
    return () => URL.revokeObjectURL(value);
  }, [file]);
  return url ? <img src={url} alt="" className="fr-photo-local-preview" /> : null;
}

function DropZone({ phase, item, viewKey, disabled, captureDisabled, compact, directCapture, onFiles, onCapture }: {
  phase: PhotoPhase; item: ChecklistItem; viewKey: string; disabled: boolean; captureDisabled: boolean; compact: boolean; directCapture: boolean;
  onFiles: (files: File[], itemId: string, phase: PhotoPhase, viewKey: string) => void;
  onCapture?: CapturePhoto;
}) {
  const input = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  const [dragging, setDragging] = useState(false);
  if (directCapture) return <div className="fr-photo-field-actions">
    <Button disabled={disabled||captureDisabled} aria-label={`Снять фото ${phaseLabel(phase)}: ${item.text}`}
      onClick={()=>onCapture ? onCapture(item.id,phase,viewKey) : camera.current?.click()}>
      <Icon name="camera" size={18} />Снять фото {phaseLabel(phase)}
    </Button>
    <Button variant="secondary" disabled={disabled} aria-label={`Прикрепить фото ${phaseLabel(phase)}: ${item.text}`} onClick={()=>input.current?.click()}>
      <Icon name="upload" size={18} />Выбрать снимок
    </Button>
    <input ref={camera} className="sr-only" tabIndex={-1} aria-label={`Камера: фото ${phaseLabel(phase)} · ${item.text}`}
      type="file" accept="image/jpeg,image/png,image/webp" capture="environment" disabled={disabled}
      onChange={event=>{onFiles(Array.from(event.currentTarget.files??[]),item.id,phase,viewKey);event.currentTarget.value="";}} />
    <input ref={input} className="sr-only" tabIndex={-1} aria-label={`Фото ${phaseLabel(phase)}: ${item.text}${viewKey === "front" ? "" : ` · ${viewLabel(viewKey)}`}`}
      type="file" accept="image/jpeg,image/png,image/webp" multiple disabled={disabled}
      onChange={event=>{onFiles(Array.from(event.currentTarget.files??[]),item.id,phase,viewKey);event.currentTarget.value="";}} />
  </div>;
  return <div className={`fr-photo-drop${compact ? " is-compact" : ""}${dragging ? " is-dragging" : ""}`} data-disabled={disabled || undefined}
    onDragEnter={event => { event.preventDefault(); if (!disabled && ++depth.current === 1) setDragging(true); }}
    onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = disabled ? "none" : "copy"; }}
    onDragLeave={event => { event.preventDefault(); if (--depth.current <= 0) { depth.current = 0; setDragging(false); } }}
    onDrop={event => { event.preventDefault(); event.stopPropagation(); depth.current = 0; setDragging(false); if (!disabled) onFiles(Array.from(event.dataTransfer.files), item.id, phase, viewKey); }}>
    <button type="button" disabled={disabled} onClick={() => input.current?.click()} aria-label={`Прикрепить фото ${phaseLabel(phase)}: ${item.text}`}>
      <Icon name="camera" size={24} /><strong>{compact ? "Добавить ещё фото" : "Прикрепите фото"} {phaseLabel(phase)}</strong>
      <span className="fr-photo-drop-desktop">Перетащите сюда или выберите файл</span>
      <span className="fr-photo-drop-mobile">Выберите фото или сделайте снимок</span>
      <small>JPEG, PNG, WebP · до 10 МБ на файл</small>
    </button>
    <input ref={input} className="sr-only" tabIndex={-1} aria-label={`Фото ${phaseLabel(phase)}: ${item.text}${viewKey === "front" ? "" : ` · ${viewLabel(viewKey)}`}`} type="file" multiple accept="image/jpeg,image/png,image/webp" disabled={disabled}
      onChange={event => { onFiles(Array.from(event.target.files ?? []), item.id, phase, viewKey); event.target.value = ""; }} />
  </div>;
}

function FrameAdvice({ photo, description, controls }: { photo: EvidencePhoto; description: string; controls: AdviceControls }) {
  const state = controls.state?.photoId === photo.id ? controls.state : null;
  const action = state?.status === "error" ? "Повторить проверку кадра" : "Проверить кадр";
  return <section className="min-w-0 space-y-2">
    <Button variant="secondary" aria-label={`${action}: ${description}`}
      disabled={controls.disabled} onClick={() => controls.check(photo.id)}>
      {action}
    </Button>
    {state?.status === "pending" && <p role="status" className="text-sm text-muted">Проверяем кадр локальной моделью…</p>}
    {state?.status === "error" && <p role="alert" className="text-sm [overflow-wrap:anywhere]">{state.text}</p>}
    {state?.status === "observation" && <div role="status" className="space-y-1 text-sm [overflow-wrap:anywhere]">
      <strong>ИИ-подсказка по кадру</strong>
      <p>{state.text}</p>
      <p className="text-muted">Не меняет комплектность и не подтверждает выполнение. При необходимости переснимите кадр.</p>
    </div>}
  </section>;
}

function PhotoItem({ item, number, photos, localPhotos, queue, disabled, directCapture, result, legacyComplete, uploadedPair, advice, onFiles, onRetry, onRemove,
  onCapture, onPreview, onRemoveLocal }: {
  item: ChecklistItem; number: number; photos: EvidencePhoto[]; localPhotos: LocalEvidence[]; queue: QueuedPhoto[]; disabled: boolean; directCapture: boolean;
  result?: PhotoRequirement; legacyComplete?: boolean; uploadedPair?: boolean;
  advice?: AdviceControls;
  onFiles: (files: File[], itemId: string, phase: PhotoPhase, viewKey: string) => void;
  onRetry: (id: number) => void; onRemove: (id: number) => void;
  onCapture?: CapturePhoto; onPreview?: (photo: LocalEvidence) => void; onRemoveLocal?: (id: string) => void;
}) {
  const saved = localPhotos.filter(photo => photo.itemId === item.id);
  const server = photos.filter(photo => photo.checklistItemId === item.id && (photo.phase==="before"||photo.phase==="after"));
  const policy = item.photoPolicy;
  const viewKeys = [...new Set([...(policy?.view_key ? [policy.view_key] : []),
    ...[...server, ...saved, ...queue.filter(row => row.itemId === item.id)].map(row => row.viewKey)])];
  if (!viewKeys.length) viewKeys.push("front");
  const [extraOpen, setExtraOpen] = useState(false);
  const [extraView, setExtraView] = useState("");
  const complete = result?.ready ?? legacyComplete;
  const renderView = (viewKey: string, extra = false) => <div key={viewKey} className="fr-photo-view">
    {!extra && (viewKeys.length > 1 || viewKey !== "front" || policy?.view_key) && <p className="fr-photo-view-label [overflow-wrap:anywhere]">
      Ракурс · {viewLabel(viewKey)}{policy?.view_key === viewKey ? " · по регламенту" : ""}
    </p>}
    <div className="fr-photo-pair-inputs">{(["before", "after"] as const).map(phase => {
      const uploaded = server.filter(photo => photo.viewKey === viewKey && photo.phase === phase);
      const onDevice = saved.filter(photo => photo.viewKey === viewKey && photo.phase === phase);
      const pending = queue.filter(row => row.itemId === item.id && row.viewKey === viewKey && row.phase === phase);
      return <div key={phase} className="fr-photo-phase">
        <div className="fr-photo-phase-heading"><span>{phase === "before" ? "01 / До выполнения" : "02 / После выполнения"}{policy && policy[phase] === 0 ? " · не требуется" : ""}</span>{uploaded.length > 0 && <span><Icon name="check" size={14} />{uploaded.length} загружено</span>}</div>
        {uploaded.map((photo, index) => <EvidencePhotoView key={photo.id} photo={photo} label={phase === "before" ? "До выполнения" : "После выполнения"}>
          {advice && photo.status === "uploaded" && photo.viewKey && <FrameAdvice photo={photo} controls={advice}
            description={`фото ${phaseLabel(phase)} ${index + 1} · ${item.text} · ${viewLabel(viewKey)}`} />}
        </EvidencePhotoView>)}
        {onDevice.map(photo=><div key={photo.id} className="fr-photo-queued">
          <div><strong>На телефоне · не отправлено</strong><div className="fr-photo-queue-actions">
            <Button variant="secondary" size="sm" onClick={()=>onPreview?.(photo)}>Открыть фото {phaseLabel(phase)} на телефоне</Button>
            {onRemoveLocal&&<Button variant="ghost" size="sm" disabled={disabled} onClick={()=>onRemoveLocal(photo.id)}>Убрать фото</Button>}
          </div></div>
        </div>)}
        {pending.map(row => <div key={row.id} className="fr-photo-queued">
          <FilePreview file={row.file} /><div><strong>{row.file.name}</strong><span>{row.status === "uploading" ? "Загружаем…" : row.status === "error" ? "Не загружено" : "В очереди"}</span>
          {row.status === "error" && <p role="alert">{row.error}</p>}
          {row.status !== "uploading" && <div className="fr-photo-queue-actions">{row.status === "error" && <Button variant="secondary" size="sm" disabled={disabled} onClick={() => onRetry(row.id)}>Повторить</Button>}<Button variant="ghost" size="sm" disabled={disabled} onClick={() => onRemove(row.id)}>Убрать из очереди</Button></div>}</div>
        </div>)}
        <DropZone phase={phase} item={item} viewKey={viewKey} compact={uploaded.length > 0 || onDevice.length > 0 || pending.length > 0}
          disabled={disabled || !viewKey.trim()} captureDisabled={!!onCapture&&queue.length>0}
          directCapture={directCapture} onFiles={onFiles} onCapture={onCapture} />
      </div>;
    })}</div>
  </div>;
  return <section id={`execution-photo-${item.id}`} tabIndex={-1} className="fr-photo-item" aria-label={`Фотографии: ${item.text}`}>
    <header><span className="fr-photo-item-number">{String(number).padStart(2, "0")}</span><h3>{item.text}</h3><span className={complete ? "fr-photo-item-complete" : "fr-photo-item-requirement"}>{policy ? photoPolicyLabel(policy) : item.photoRequired ? complete ? uploadedPair || result?.ready ? "Пара загружена" : "Пара на телефоне" : "Нужны фото до и после" : "Необязательно"}</span></header>
    {policy?.view_note && <p className="text-sm [overflow-wrap:anywhere]">{policy.view_note}</p>}
    {result?.mode === "minimums" && <div className="space-y-1 text-sm" aria-live="polite">
      <div className="flex flex-wrap gap-x-4">
        {result.minimums.before > 0 && <span>До: {result.counts.before} из {result.minimums.before} засчитано</span>}
        {result.minimums.after > 0 && <span>После: {result.counts.after} из {result.minimums.after} засчитано</span>}
      </div>
      {!result.ready && result.phase_conflicts.length > 0 && <p className="text-muted">Одинаковый файл отмечен и «до», и «после» — переснимите отдельные кадры.</p>}
      {!result.ready && result.item_conflict && <p className="text-muted">Один и тот же файл отмечен в разных пунктах — нужны отдельные кадры.</p>}
      {!result.ready && (result.duplicate_phases?.some(phase => result.counts[phase] < result.minimums[phase])) && <p className="text-muted">Повторяющийся файл засчитан один раз; добавьте отдельный снимок.</p>}
    </div>}
    {viewKeys.map(viewKey => renderView(viewKey))}
    <details className="fr-photo-extra" onToggle={event => setExtraOpen(event.currentTarget.open)}><summary>Дополнительный ракурс</summary>{extraOpen && <>
      <label>Название ракурса<Input maxLength={200} value={extraView} disabled={disabled} onChange={event => setExtraView(event.target.value)} placeholder="Например, вид сбоку" /></label>
      <p>{policy?.view_key ? "Дополнительные ракурсы не покрывают минимум." : policy ? "Укажите, откуда сделан снимок." : "Для новой пары используйте одно название и одинаковый ракурс."}</p>
      {extraView.trim() && !viewKeys.includes(extraView.trim()) && renderView(extraView.trim(), true)}
    </>}</details>
  </section>;
}

export function PhotoEvidenceUpload({ checklist, photos, disabled, onUpload, onPendingChange, localMode = false, directCapture = false,
  localPhotos = noLocalPhotos, onCapture, onPreview, onRemoveLocal, serverCheck, serverRequired = false, draft }: {
  serverCheck?: PhotoReadiness | null;
  serverRequired?: boolean;
  draft?: DraftPhotoContext;
  checklist: ChecklistItem[]; photos: EvidencePhoto[]; disabled: boolean;
  onUpload: (request: PhotoUploadRequest) => Promise<void>;
  onPendingChange?: (count: number) => void;
  localMode?: boolean;
  directCapture?: boolean;
  localPhotos?: LocalEvidence[];
  onCapture?: CapturePhoto;
  onPreview?: (photo: LocalEvidence) => void;
  onRemoveLocal?: (id: string) => void;
}) {
  const [queue, setQueue] = useState<QueuedPhoto[]>([]);
  const queueRef = useRef<QueuedPhoto[]>([]);
  const running = useRef(false);
  const sequence = useRef(0);
  const mounted = useRef(true);
  const callback = useRef(onUpload);
  callback.current = onUpload;
  const [issues, setIssues] = useState<string[]>([]);
  const [feedback, setFeedback] = useState("");
  const [advice, setAdvice] = useState<AdviceState | null>(null);
  const adviceScope = draft ? `${draft.taskId}:${draft.executionId}:${draft.revision}` : null;
  // Hide the old result on the first render of a new revision, without remounting the upload queue.
  const currentAdvice = advice?.scope === adviceScope ? advice : null;
  const adviceDisabled = disabled || queue.length > 0 || currentAdvice?.status === "pending";
  const checkFrame = async (photoId: string) => {
    if (!draft || !adviceScope || adviceDisabled || queueRef.current.length > 0) return;
    const pending = { scope: adviceScope, photoId, status: "pending" } as const;
    setAdvice(pending);
    const finish = (status: "error" | "observation", text: string) =>
      setAdvice(previous => previous === pending ? { ...pending, status, text } : previous);
    try {
      const receipt = await maintenanceApi.draftPhotoAdvice(draft.taskId, draft.revision, draft.executionId, photoId);
      if (receipt.scope !== "draft_advice" || receipt.taskId !== draft.taskId || receipt.taskRevision !== draft.revision ||
          receipt.executionId !== draft.executionId || receipt.photoId !== photoId) {
        finish("error", "Ответ не относится к выбранному кадру текущей попытки.");
      } else if (receipt.status === "unavailable") {
        finish("error", "Локальная модель недоступна. Можно продолжить отчёт без подсказки.");
      } else if (receipt.status === "failed" || !receipt.observation?.trim()) {
        finish("error", "Не удалось получить подсказку. Можно повторить проверку или продолжить отчёт.");
      } else {
        finish("observation", receipt.observation);
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        finish("error", "Наряд изменился. Откройте актуальную версию перед повторной проверкой кадра.");
      } else if (error instanceof ApiError && error.code === "LOCAL_VISION_CONFIGURATION_INVALID") {
        finish("error", "Локальная модель не настроена. Можно продолжить отчёт без подсказки.");
      } else {
        finish("error", error instanceof Error ? error.message : "Не удалось проверить кадр.");
      }
    }
  };
  useEffect(() => { onPendingChange?.(queue.length); }, [queue.length, onPendingChange]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const updateQueue = (update: (rows: QueuedPhoto[]) => QueuedPhoto[]) => {
    queueRef.current = update(queueRef.current);
    if (mounted.current) setQueue(queueRef.current);
  };
  const pump = async () => {
    if (running.current || queueRef.current.some(row => row.status === "error")) return;
    running.current = true;
    try {
      while (mounted.current) {
        const next = queueRef.current.find(row => row.status === "queued");
        if (!next) break;
        updateQueue(rows => rows.map(row => row.id === next.id ? { ...row, status: "uploading" } : row));
        try {
          await callback.current(next);
          updateQueue(rows => rows.filter(row => row.id !== next.id));
          if (mounted.current) setFeedback(`${localMode ? "Сохранено на телефоне" : "Загружено"}: ${next.file.name}`);
        } catch (error) {
          const message = error instanceof TypeError ? "Нет связи. Снимок остался в этом окне. Повторите загрузку, когда появится интернет."
            : error instanceof Error ? error.message : "Не удалось загрузить фото. Попробуйте ещё раз.";
          updateQueue(rows => rows.map(row => row.id === next.id ? { ...row, status: "error", error: message } : row));
          break;
        }
      }
    } finally { running.current = false; }
  };
  const addFiles = (files: File[], itemId: string, phase: PhotoPhase, viewKey: string) => {
    if (disabled) return;
    const errors: string[] = [];
    const accepted: QueuedPhoto[] = [];
    for (const file of files) {
      if (!(acceptedTypes.includes(file.type) || (!file.type && /\.(jpe?g|png|webp)$/i.test(file.name)))) { errors.push(`${file.name}: выберите JPEG, PNG или WebP.`); continue; }
      if (file.size === 0 || file.size > 10_485_760) { errors.push(`${file.name}: файл должен быть непустым и не больше 10 МБ.`); continue; }
      accepted.push({ id: ++sequence.current, file, itemId, phase, viewKey, status: "queued" });
    }
    setIssues(errors);
    if (accepted.length) { setFeedback(""); updateQueue(rows => [...rows, ...accepted]); void pump(); }
  };
  const retry = (id: number) => { updateQueue(rows => rows.map(row => row.id === id ? { ...row, status: "queued", error: undefined } : row)); void pump(); };
  const remove = (id: number) => { updateQueue(rows => rows.filter(row => row.id !== id)); void pump(); };
  const entries = checklist.map((item,index) => ({
    item, number:index+1, minimum:item.photoPolicy ? item.photoPolicy.before + item.photoPolicy.after : item.photoRequired ? 2 : 0,
  }));
  const required = entries.filter(row => row.minimum > 0);
  const optional = entries.filter(row => row.minimum === 0);
  const legacy = serverRequired ? null : photoRequirementProgress(checklist, photos, localPhotos);
  const legacyById = new Map(legacy?.items.map(row => [row.item.id, row.complete]));
  const uploadedById = new Map(legacy && (localPhotos.length ? photoRequirementProgress(checklist, photos) : legacy).items.map(row => [row.item.id, row.complete]) || undefined);
  const checked = new Map((serverCheck?.photo_requirements ?? []).map(row => [row.checklist_item_id, row]));
  const total = required.reduce((sum,row) => sum+row.minimum,0);
  const adviceControls = draft ? { state: currentAdvice, disabled: adviceDisabled, check: checkFrame } : undefined;
  const renderItem = ({item,number}:typeof entries[number]) => <PhotoItem key={item.id} item={item} number={number} photos={photos} queue={queue}
    disabled={disabled} result={checked.get(item.id)} legacyComplete={legacyById.get(item.id)} uploadedPair={uploadedById.get(item.id)}
    advice={adviceControls} onFiles={addFiles} onRetry={retry} onRemove={remove} localPhotos={localPhotos}
    directCapture={directCapture} onCapture={onCapture} onPreview={onPreview} onRemoveLocal={onRemoveLocal} />;
  const known = new Set(checklist.map(item => item.id));
  const other = photos.filter(photo => !known.has(photo.checklistItemId) || (photo.phase !== "before" && photo.phase !== "after"));
  return <div className="fr-photo-upload">
    <div className="fr-photo-requirements"><div><strong>{total ? `По регламенту: ${required.length} ${pluralize(required.length, "пункт", "пункта", "пунктов")} · минимум ${total} фото` : "Обязательных фотографий по регламенту нет"}</strong>
      <p>{serverRequired ? "Засчитываются подходящие уникальные снимки этой попытки." : "Прикрепляйте снимки к указанному пункту. Для сравнения «до / после» сохраняйте одинаковый ракурс."}</p></div>
      {legacy && total > 0 && <span>{legacy.covered} / {legacy.minimum}<small>обязательных фото</small></span>}
    </div>
    {issues.length > 0 && <div className="fr-photo-errors" role="alert">{issues.map((issue, index) => <p key={index}>{issue}</p>)}</div>}
    <p role="status" className="fr-photo-upload-status">{queue.length ? `Файлов в очереди: ${queue.length}.${queue.some(row => row.status === "error") ? " Обработка приостановлена. Повторите ошибочный файл или уберите его из очереди." : localMode ? " Сохраняем снимки на телефоне." : " Фотографии загружаются автоматически."}` : feedback}</p>
    {required.map(renderItem)}
    {optional.length > 0 && <details className="fr-photo-optional"><summary>Фото к другим пунктам · необязательно ({optional.length})</summary>{optional.map(renderItem)}</details>}
    {other.length > 0 && <EvidenceGallery photos={other} />}
  </div>;
}
