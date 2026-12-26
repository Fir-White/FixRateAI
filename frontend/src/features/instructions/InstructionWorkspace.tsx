import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { technicalInstructions, type InstructionDetails, type InstructionFormData, type InstructionStatus, type InstructionSummary } from "@/shared/api/technicalInstructions";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { Button } from "@/shared/ui/Button";
import { Callout } from "@/shared/ui/Callout";
import { Card } from "@/shared/ui/Card";
import { FormField, Input, Select, Textarea } from "@/shared/ui/Form";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { InstructionContent } from "./InstructionContent";
import { InstructionXlsxEdit } from "./InstructionXlsxEdit";

const STATUS: Record<InstructionStatus, string> = { draft: "Черновик", approved: "Утверждена", archived: "В архиве" };
const PAGE = 25;
type Operation = { id: string; label: string };
type Mode = "new" | "upload" | "edit" | "replace";

function EditionLinks({ items, revisionLink, equipmentId }: {
  items: InstructionSummary[]; revisionLink: (item: InstructionSummary) => string; equipmentId: string;
}) {
  return <ul className="space-y-2">{items.map(item => <li key={`${item.document_id}:${item.revision}`}>
    <Link className="font-medium text-accent hover:underline" to={revisionLink(item)}>
      {item.title} · ред. {item.edition_label || item.revision}
    </Link>
    <span className="ml-2 text-xs text-muted">{STATUS[item.status]}</span>
    {item.equipment_id && <span className="ml-2 text-xs text-muted">
      {item.equipment_id === equipmentId ? "Выбранная единица" : "Другая единица оборудования"}
    </span>}
  </li>)}</ul>;
}

function Pager({ offset, hasMore, onChange }: { offset: number; hasMore: boolean; onChange: (offset: number) => void }) {
  if (!offset && !hasMore) return null;
  return <div className="flex flex-wrap gap-2">
    {offset > 0 && <Button variant="ghost" onClick={() => onChange(offset - PAGE)}>Предыдущая страница</Button>}
    {hasMore && <Button variant="ghost" onClick={() => onChange(offset + PAGE)}>Следующая страница</Button>}
  </div>;
}

export function InstructionWorkspace({ operationId, operationTitle, equipmentId, operations, mayEdit, mayEditWorkbook = false }: {
  operationId: string; operationTitle: string; equipmentId: string; operations: Operation[]; mayEdit: boolean; mayEditWorkbook?: boolean;
}) {
  const [params, setParams] = useSearchParams();
  const selected = params.get("instruction");
  const revision = Number(params.get("instruction_revision"));
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [mode, setMode] = useState<Mode | "generate" | null>(null);
  const list = useApiQuery(() => technicalInstructions.list(operationId, offset), [operationId, offset, refresh], undefined,
    `instructions:list:${operationId}:${offset}`);
  const validRevision = Number.isSafeInteger(revision) && revision > 0;
  const retry = () => setRefresh(value => value + 1);
  function destination(item: Pick<InstructionSummary, "document_id" | "revision">) {
    const next = new URLSearchParams(params);
    next.set("instruction", item.document_id);
    next.set("instruction_revision", String(item.revision));
    return next;
  }
  function saved(item: InstructionDetails) {
    setMode(null);
    setParams(destination(item));
    retry();
  }
  return <Card className="space-y-4 p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h3 className="text-lg font-semibold">Технологические инструкции</h3>
        <p className="text-sm text-muted">{operationTitle}</p>
      </div>
      {mayEdit && !mode && <div className="flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => setMode("upload")}>Загрузить документ</Button>
        <Button variant="secondary" onClick={() => setMode("generate")}>Подготовить проект с ИИ</Button>
        <Button variant="ghost" onClick={() => setMode("new")}>Создать вручную</Button>
      </div>}
    </div>
    {list.status === "loading" && <LoadingState label="Загрузка списка инструкций"/>}
    {list.status === "error" && <ErrorState description={list.error} action={<Button onClick={retry}>Повторить</Button>}/>}
    {list.status === "success" && <>
      {list.data.items.length ? <EditionLinks items={list.data.items} equipmentId={equipmentId} revisionLink={item => `?${destination(item)}`}/>
        : <p className="text-sm text-muted">К операции пока не привязано документов.</p>}
      <Pager offset={offset} hasMore={list.data.has_more} onChange={setOffset}/>
    </>}
    {mayEdit && (mode === "new" || mode === "upload") && <InstructionForm key={mode} mode={mode}
      operationId={operationId} equipmentId={equipmentId} operations={operations} onSaved={saved} onClose={() => setMode(null)}/>}
    {mayEdit && mode === "generate" && <GenerateDraft operationId={operationId} operationTitle={operationTitle}
      equipmentId={equipmentId} onSaved={saved} onClose={() => setMode(null)}/>}
    {selected && validRevision && <Edition key={`${selected}:${revision}`} id={selected} revision={revision} refresh={refresh}
      operations={operations} operationId={operationId} equipmentId={equipmentId} mayEdit={mayEdit}
      mayEditWorkbook={mayEditWorkbook} onSaved={saved} revisionLink={item => `?${destination(item)}`}/>}
  </Card>;
}

function GenerateDraft({ operationId, operationTitle, equipmentId, onSaved, onClose }: {
  operationId: string; operationTitle: string; equipmentId: string;
  onSaved: (item: InstructionDetails) => void; onClose: () => void;
}) {
  const attempt = useRef<{ id: string; token: string } | null>(null);
  const active = useRef(false);
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refreshModel, setRefreshModel] = useState(0);
  const model = useApiQuery(technicalInstructions.generationModel, [refreshModel]);
  const selection = model.data?.selection;
  const token = model.data?.selection_token;
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function generate() {
    if (running.current || !model.data?.available || !token) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      if (attempt.current?.token !== token) attempt.current = { id: crypto.randomUUID(), token };
      const item = await technicalInstructions.generate(operationId, equipmentId, attempt.current.id, token);
      if (active.current) onSaved(item);
    } catch (failure) {
      if (active.current) setError(failure instanceof Error ? failure.message : "Не удалось подготовить черновик.");
    } finally {
      running.current = false;
      if (active.current) setBusy(false);
    }
  }

  return <Callout>
    <p>Модель подготовит черновик для операции «{operationTitle}» на выбранном оборудовании.
      Сверьте выдержки и дополните неизвестные требования перед утверждением.</p>
    {model.status === "loading" && <p role="status" className="mt-2 text-sm">Проверяем выбор модели…</p>}
    {model.status === "error" && <p role="alert" className="mt-2 text-sm">{model.error}</p>}
    {selection && <p className="mt-2 text-sm">Контекст получит {selection.provider === "ollama" ? "локальная Ollama" : "облачный AI Tunnel"}:
      {" "}{selection.model}.</p>}
    {model.data && !model.data.available && <p className="mt-2 text-sm">Выберите доступную модель в ИИ-помощнике
      или создайте черновик вручную.</p>}
    {busy && <p role="status" className="mt-2 text-sm">Модель готовит черновик…</p>}
    {error && <p role="alert" className="mt-2 text-sm text-rose-300">{error}</p>}
    <div className="mt-3 flex flex-wrap gap-2">
      <Button disabled={busy || !model.data?.available || !token} onClick={() => void generate()}>Сгенерировать черновик</Button>
      {(error || model.status === "error") && <Button disabled={busy} variant="ghost" onClick={() => {
        setError("");
        setRefreshModel(value => value + 1);
      }}>Обновить выбор модели</Button>}
      <Button disabled={busy} variant="ghost" onClick={onClose}>Закрыть</Button>
    </div>
  </Callout>;
}

function Edition({ id, revision, refresh, operations, operationId, equipmentId, mayEdit, mayEditWorkbook, onSaved, revisionLink }: {
  id: string; revision: number; refresh: number; operations: Operation[]; operationId: string; equipmentId: string;
  mayEdit: boolean; mayEditWorkbook: boolean; onSaved: (item: InstructionDetails) => void; revisionLink: (item: InstructionSummary) => string;
}) {
  const [retry, setRetry] = useState(0);
  const [mode, setMode] = useState<"edit" | "replace" | null>(null);
  const [xlsx, setXlsx] = useState(false);
  const [confirm, setConfirm] = useState<"approve" | "archive" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const query = useApiQuery(() => Promise.all([
    technicalInstructions.read(id, revision), technicalInstructions.history(id, 0),
  ]), [id, revision, refresh, retry], undefined, `instructions:revision:${id}:${revision}`);
  if (query.status === "loading") return <LoadingState label="Загрузка редакции инструкции"/>;
  if (query.status === "error") return <ErrorState description={query.error} action={<Button onClick={() => setRetry(n => n + 1)}>Повторить</Button>}/>;
  const [row, history] = query.data;
  const newest = history.items[0]?.revision;
  const current = newest === row.revision;
  const differentAsset = !!row.equipment_id && row.equipment_id !== equipmentId;
  const canEdit = mayEdit && !differentAsset;
  const canChangeXlsx = canEdit && mayEditWorkbook && current && row.status !== "archived" && row.operation_ids.includes(operationId);
  async function apply(action: "approve" | "archive") {
    if (busy || !newest) return;
    setBusy(true);
    setError("");
    try {
      const saved = action === "approve" ? await technicalInstructions.approve(row.document_id, row.revision)
        : await technicalInstructions.archive(row.document_id, row.revision, newest);
      setConfirm(null);
      onSaved(saved);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось изменить редакцию.");
    } finally {
      setBusy(false);
    }
  }
  return <section aria-label="Редакция инструкции" className="space-y-3 border-t border-line pt-4">
    <h4 className="font-semibold">{row.title}</h4>
    <p className="text-sm text-muted">{STATUS[row.status]} · редакция {row.edition_label || row.revision}
      {row.effective_from ? ` · с ${row.effective_from}` : ""}</p>
    {row.description && <p className="text-sm">{row.description}</p>}
    {differentAsset && <Callout tone="warning">Редакция привязана к другой единице оборудования. Откройте её оборудование для внесения изменений.</Callout>}
    <p className="text-sm text-muted">Связанные операции: {row.operation_ids.map(id => operations.find(item => item.id === id)?.label ?? id).join(", ")}</p>
    {row.original_name && <a className="text-sm text-accent hover:underline"
      href={technicalInstructions.original(row.document_id, row.revision)}>Скачать оригинал</a>}
    {row.extraction_error && <Callout tone="warning">{row.extraction_error}</Callout>}
    <InstructionContent parts={row.parts} warnings={row.warnings}/>
    <details>
      <summary className="cursor-pointer text-sm">История редакций</summary>
      <EditionLinks items={history.items} equipmentId={equipmentId} revisionLink={revisionLink}/>
    </details>
    {canEdit && !mode && !xlsx && <div className="flex flex-wrap gap-2">
      {current && <Button variant="secondary" onClick={() => setMode("edit")}>Новая редакция</Button>}
      {current && <Button variant="ghost" onClick={() => setMode("replace")}>Загрузить обновлённый файл</Button>}
      {current && row.status === "draft" && row.parts.length > 0 && !row.extraction_error &&
        <Button onClick={() => setConfirm("approve")}>Утвердить редакцию</Button>}
      {row.status !== "archived" && <Button variant="ghost" onClick={() => setConfirm("archive")}>Архивировать редакцию</Button>}
      {canChangeXlsx && <a className="inline-flex items-center text-sm font-medium text-accent hover:underline"
        href={technicalInstructions.xlsx(row.document_id, row.revision, operationId)}>Скачать XLSX для правки</a>}
      {canChangeXlsx && <Button variant="ghost" onClick={() => { setConfirm(null); setXlsx(true); }}>Загрузить правки XLSX</Button>}
    </div>}
    {canChangeXlsx && xlsx && <InstructionXlsxEdit initial={row} operationId={operationId} onSaved={onSaved} onClose={() => setXlsx(false)}/>}
    {canEdit && confirm && !mode && !xlsx && <Callout tone="warning">
      <p>{confirm === "approve" ? "Подтвердите, что сверили содержание, источник и применимость к операции. Документ станет доступен исполнителям."
        : "Редакция перестанет выдаваться для новых работ. История начатых нарядов не изменится."}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button disabled={busy} onClick={() => void apply(confirm)}>Подтвердить {confirm === "approve" ? "утверждение" : "архивацию"}</Button>
        <Button disabled={busy} variant="ghost" onClick={() => {setConfirm(null); setError("");}}>Отмена</Button>
      </div>
    </Callout>}
    {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
    {canEdit && mode && <InstructionForm key={mode} initial={row} mode={mode} operationId={operationId}
      equipmentId={equipmentId} operations={operations} onSaved={item => {setMode(null); onSaved(item);}} onClose={() => setMode(null)}/>}
  </section>;
}

function InstructionForm({ mode, initial, operationId, equipmentId, operations, onSaved, onClose }: {
  mode: Mode; initial?: InstructionDetails; operationId: string; equipmentId: string; operations: Operation[];
  onSaved: (result: InstructionDetails) => void; onClose: () => void;
}) {
  const [value, setValue] = useState<InstructionFormData>(() => ({
    title: initial?.title ?? null, document_type: initial?.document_type ?? "procedure",
    operation_ids: initial?.operation_ids ?? [operationId], equipment_id: initial ? initial.equipment_id : equipmentId,
    description: initial?.description ?? "", manufacturer: initial?.manufacturer ?? null, model: initial?.model ?? null,
    edition_label: initial?.edition_label ?? null, effective_from: initial?.effective_from ?? null, source_ref: initial?.source_ref ?? null,
  }));
  const [originalText] = useState(() => (initial?.parts ?? []).map((part, index, parts) =>
    `${part.section && part.section !== parts[index - 1]?.section ? `## ${part.section}\n` : ""}${part.text}`).join("\n\n"));
  const [content, setContent] = useState(originalText);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ data: string; file: File | null; id: string } | null>(null);
  const usesFile = mode === "upload" || mode === "replace";
  const set = (data: Partial<InstructionFormData>) => setValue(previous => ({ ...previous, ...data }));

  return <form className="space-y-4 rounded-lg border border-line p-4" onSubmit={async event => {
    event.preventDefault();
    if (busy) return;
    setError("");
    if (usesFile && !file) return setError("Выберите файл инструкции.");
    if (!value.operation_ids.length) return setError("Привяжите документ хотя бы к одной операции.");
    const key = JSON.stringify([value, content]);
    if (attempt.current?.data !== key || attempt.current.file !== file) {
      attempt.current = { data: key, file, id: crypto.randomUUID() };
    }
    setBusy(true);
    try {
      const id = attempt.current.id;
      const saved = file ? await technicalInstructions.upload(value, file, id, initial) : initial
        ? await technicalInstructions.revise(initial.document_id, initial.revision, value, originalText === content ? null : content, id)
        : await technicalInstructions.create(value, content, id);
      onSaved(saved);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось сохранить черновик.");
    } finally {
      setBusy(false);
    }
  }}>
    <fieldset disabled={busy} className="space-y-3">
      <legend className="font-semibold">{usesFile ? "Загрузка инструкции" : "Черновик инструкции"}</legend>
      {usesFile && <FormField label="Файл инструкции" hint="PDF, DOCX, TXT или XLSX, до 5 МиБ.">
        <Input type="file" aria-label="Файл инструкции" accept=".pdf,.docx,.txt,.xlsx" required
          onChange={e => setFile(e.target.files?.[0] ?? null)}/>
      </FormField>}
      <div className="grid gap-3 sm:grid-cols-2">
        <FormField label="Название инструкции" hint={usesFile ? "Если оставить пустым, предложим название из файла." : undefined}>
          <Input required={!usesFile} maxLength={240} value={value.title ?? ""} onChange={e => set({ title: e.target.value || null })}/>
        </FormField>
        <FormField label="Тип документа"><Select value={value.document_type}
          onChange={e => set({ document_type: e.target.value as InstructionFormData["document_type"] })}>
          <option value="procedure">Технологическая инструкция</option><option value="manual">Руководство</option>
          <option value="regulation">Регламент</option><option value="passport">Паспорт</option><option value="other">Другой документ</option>
        </Select></FormField>
      </div>
      {!usesFile && <FormField label="Текст инструкции"><Textarea required rows={7} maxLength={100000} value={content} onChange={e => setContent(e.target.value)}/></FormField>}
      <details>
        <summary className="cursor-pointer text-sm">Применимость и сведения об источнике</summary>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          <FormField label="Связанные операции"><select multiple className="w-full rounded-lg border border-line bg-canvas p-2 text-sm" value={value.operation_ids}
            onChange={e => set({ operation_ids: Array.from(e.target.selectedOptions, item => item.value) })}>
            {operations.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select></FormField>
          <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={!!value.equipment_id}
            onChange={e => set({ equipment_id: e.target.checked ? equipmentId : null })}/>Только для выбранной единицы оборудования</label>
          <FormField label="Описание"><Textarea maxLength={2000} value={value.description} onChange={e => set({ description: e.target.value })}/></FormField>
          <FormField label="Дата вступления в силу"><Input type="date" value={value.effective_from ?? ""} onChange={e => set({ effective_from: e.target.value || null })}/></FormField>
          {([["manufacturer", "Производитель"], ["model", "Модель"], ["edition_label", "Обозначение редакции"], ["source_ref", "Источник"]] as const).map(([field, label]) =>
            <FormField key={field} label={label}><Input maxLength={field === "source_ref" ? 2000 : field === "edition_label" ? 120 : 240}
              value={value[field] ?? ""} onChange={e => set({ [field]: e.target.value || null })}/></FormField>)}
        </div>
      </details>
    </fieldset>
    {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
    <div className="flex flex-wrap gap-2"><Button type="submit" disabled={busy}>{busy ? "Сохранение…" : "Сохранить черновик"}</Button>
      <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>Отмена</Button></div>
  </form>;
}
