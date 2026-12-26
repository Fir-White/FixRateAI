import { useState } from "react";
import { maintenanceApi, type TaskBundle } from "@/shared/api/maintenance";
import { readQueries } from "@/shared/api/readQueries";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { useApiQueryCache } from "@/shared/lib/ApiQueryProvider";
import type { MaintenanceTask } from "@/shared/types/domain";
import { Button } from "@/shared/ui/Button";
import { Callout } from "@/shared/ui/Callout";
import { Card, CardHeader } from "@/shared/ui/Card";
import { FieldCaption, Input, Select, Textarea } from "@/shared/ui/Form";
import { Modal } from "@/shared/ui/Modal";

function toLocalInput(iso: string | null | undefined, timezone: string): string {
  if (!iso) {
    const now = new Date(Date.now() + 3600_000);
    now.setMinutes(0, 0, 0);
    return new Intl.DateTimeFormat("sv-SE", {
      timeZone: timezone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .format(now)
      .replace(" ", "T");
  }
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "";
  return new Intl.DateTimeFormat("sv-SE", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  })
    .format(new Date(ts))
    .replace(" ", "T");
}

function durationBetween(start: string | null, end: string | null): number {
  if (!start || !end) return 60;
  const diff = Math.round((Date.parse(end) - Date.parse(start)) / 60000);
  return Number.isFinite(diff) && diff >= 5 && diff <= 1440 ? diff : 60;
}

function formatDurationHuman(minutes: number): string {
  if (minutes < 60) return `${minutes} мин`;
  const h = Math.floor(minutes / 60);
  const rem = minutes % 60;
  return rem ? `${h} ч ${rem} мин` : `${h} ч`;
}

export function DirectAssignPanel({
  task,
  timezone,
  onClose,
  onAssigned,
}: {
  task: MaintenanceTask;
  timezone: string;
  onClose: () => void;
  onAssigned: (bundle: TaskBundle) => void;
}) {
  const cache = useApiQueryCache();
  const workforce = useApiQuery(readQueries.workforce.load, [], undefined, readQueries.workforce.key);
  const executors = (workforce.data?.staff ?? []).filter(
    person => person.is_active && person.role === "executor",
  );

  const [executorId, setExecutorId] = useState<string>(task.assignees[0]?.executorId ?? "");
  const [startLocal, setStartLocal] = useState<string>(() => toLocalInput(task.scheduledStart, timezone));
  const [duration, setDuration] = useState<number>(() => durationBetween(task.scheduledStart, task.scheduledEnd));
  const [dueDate, setDueDate] = useState<string>(() => task.mandatoryDueDate ?? startLocal.slice(0, 10));
  const [reason, setReason] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const activeExecutor = executorId || executors[0]?.user_id || "";

  return (
    <Card className="border-accent/40">
      <CardHeader
        title={task.assignees.length ? "Сменить исполнителя или время" : "Назначить исполнителя"}
        action={
          <Button variant="ghost" size="sm" disabled={busy} onClick={onClose}>
            Закрыть
          </Button>
        }
      />
      <form
        className="space-y-4 p-5"
        onSubmit={async event => {
          event.preventDefault();
          if (!activeExecutor || !startLocal) return;
          setBusy(true);
          setError("");
          try {
            const updated = await maintenanceApi.directAssignTask(task.id, {
              expected_revision: task.revision,
              executor_id: activeExecutor,
              planned_start_local: startLocal,
              duration_minutes: Number(duration) || 60,
              due_date: dueDate || null,
              reason: reason.trim() || null,
            });
            cache?.clear();
            onAssigned(updated);
          } catch (failure) {
            setError(failure instanceof Error ? failure.message : "Не удалось сохранить назначение.");
          } finally {
            setBusy(false);
          }
        }}
      >
        {error && (
          <div role="alert">
            <Callout tone="danger">{error}</Callout>
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <FieldCaption>Исполнитель</FieldCaption>
            <Select
              aria-label="Исполнитель наряда"
              value={activeExecutor}
              disabled={busy || workforce.status === "loading"}
              onChange={e => setExecutorId(e.target.value)}
            >
              {executors.length === 0 && <option value="">Нет активных исполнителей</option>}
              {executors.map(person => (
                <option key={person.user_id} value={person.user_id}>
                  {person.full_name}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1 text-sm">
            <FieldCaption>Плановое начало ({timezone})</FieldCaption>
            <Input
              aria-label="Плановое начало"
              type="datetime-local"
              required
              disabled={busy}
              value={startLocal}
              onChange={e => {
                setStartLocal(e.target.value);
                if (e.target.value && (!dueDate || dueDate < e.target.value.slice(0, 10))) {
                  setDueDate(e.target.value.slice(0, 10));
                }
              }}
            />
          </label>

          <div className="space-y-1 text-sm">
            <FieldCaption>Длительность ({formatDurationHuman(duration)})</FieldCaption>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                aria-label="Длительность, минут"
                type="number"
                min={5}
                max={1440}
                step={5}
                disabled={busy}
                className="w-28"
                value={String(duration)}
                onChange={e => setDuration(Math.max(5, Math.min(1440, Number(e.target.value) || 5)))}
              />
              {[30, 60, 120, 180].map(preset => (
                <button
                  key={preset}
                  type="button"
                  disabled={busy}
                  onClick={() => setDuration(preset)}
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                    duration === preset
                      ? "border-accent bg-accent/12 text-accent"
                      : "border-line text-muted hover:border-line-strong hover:text-ink"
                  }`}
                >
                  {formatDurationHuman(preset)}
                </button>
              ))}
            </div>
          </div>

          <label className="space-y-1 text-sm">
            <FieldCaption>Обязательный срок</FieldCaption>
            <Input
              aria-label="Обязательный срок"
              type="date"
              required
              disabled={busy}
              value={dueDate}
              onChange={e => setDueDate(e.target.value)}
            />
          </label>
        </div>

        <label className="block space-y-1 text-sm">
          <FieldCaption>Комментарий к назначению (необязательно)</FieldCaption>
          <Input
            aria-label="Комментарий к назначению"
            placeholder="Например: перераспределение нагрузки по смене"
            disabled={busy}
            value={reason}
            onChange={e => setReason(e.target.value)}
          />
        </label>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button type="submit" disabled={busy || !activeExecutor || !startLocal}>
            {busy ? "Сохраняем…" : "Сохранить назначение"}
          </Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>
            Отмена
          </Button>
        </div>
      </form>
    </Card>
  );
}

export function CreateDirectOrderModal({
  open,
  timezone,
  onClose,
  onCreated,
}: {
  open: boolean;
  timezone: string;
  onClose: () => void;
  onCreated: (bundle: TaskBundle) => void;
}) {
  const cache = useApiQueryCache();
  const workforce = useApiQuery(
    () => (open ? readQueries.workforce.load() : Promise.resolve(null)),
    [open],
  );
  const registry = useApiQuery(
    () => (open ? readQueries.registry.load() : Promise.resolve(null)),
    [open],
  );

  const executors = (workforce.data?.staff ?? []).filter(
    person => person.is_active && person.role === "executor",
  );
  const equipmentList = (registry.data?.registry.items ?? []).filter(item => item.status === "active");

  const defaultStart = toLocalInput(null, timezone);
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<"ТО1" | "ТО2" | "ТО3">("ТО1");
  const [equipmentId, setEquipmentId] = useState("");
  const [executorId, setExecutorId] = useState("");
  const [startLocal, setStartLocal] = useState(defaultStart);
  const [duration, setDuration] = useState(60);
  const [dueDate, setDueDate] = useState(defaultStart.slice(0, 10));
  const [instructions, setInstructions] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  return (
    <Modal open={open} size="wide" title="Новый наряд ТО" onClose={busy ? () => {} : onClose}>
      <form
        className="space-y-4"
        onSubmit={async event => {
          event.preventDefault();
          if (!title.trim() || !startLocal || !dueDate) return;
          setBusy(true);
          setError("");
          try {
            const created = await maintenanceApi.createDirectTask({
              title: title.trim(),
              maintenance_type: kind,
              equipment_id: equipmentId || null,
              executor_id: executorId || null,
              planned_start_local: startLocal,
              duration_minutes: duration,
              due_date: dueDate,
              instructions: instructions.trim() || null,
            });
            cache?.clear();
            onCreated(created);
          } catch (failure) {
            setError(failure instanceof Error ? failure.message : "Не удалось создать наряд.");
          } finally {
            setBusy(false);
          }
        }}
      >
        {error && (
          <div role="alert">
            <Callout tone="danger">{error}</Callout>
          </div>
        )}

        <label className="block space-y-1 text-sm">
          <FieldCaption>Что нужно выполнить</FieldCaption>
          <Input
            aria-label="Что нужно выполнить"
            required
            maxLength={256}
            disabled={busy}
            placeholder="Например: Внеочередной осмотр вводного автомата и замер нагрева"
            value={title}
            onChange={e => setTitle(e.target.value)}
          />
        </label>

        <div className="grid gap-4 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <FieldCaption>Оборудование</FieldCaption>
            <Select
              aria-label="Оборудование наряда"
              value={equipmentId}
              disabled={busy}
              onChange={e => setEquipmentId(e.target.value)}
            >
              <option value="">Общеобъектовая работа (без карточки)</option>
              {equipmentList.map(item => (
                <option key={item.equipment_id} value={item.equipment_id}>
                  {item.asset_code} · {item.name}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1 text-sm">
            <FieldCaption>Вид ТО</FieldCaption>
            <Select
              aria-label="Вид ТО"
              value={kind}
              disabled={busy}
              onChange={e => setKind(e.target.value as "ТО1" | "ТО2" | "ТО3")}
            >
              <option value="ТО1">ТО1 — осмотр и контроль</option>
              <option value="ТО2">ТО2 — проверка и измерения</option>
              <option value="ТО3">ТО3 — регламентное обслуживание</option>
            </Select>
          </label>

          <label className="space-y-1 text-sm">
            <FieldCaption>Исполнитель</FieldCaption>
            <Select
              aria-label="Исполнитель"
              value={executorId}
              disabled={busy}
              onChange={e => setExecutorId(e.target.value)}
            >
              <option value="">Оставить без исполнителя (назначить позже)</option>
              {executors.map(person => (
                <option key={person.user_id} value={person.user_id}>
                  {person.full_name}
                </option>
              ))}
            </Select>
          </label>

          <label className="space-y-1 text-sm">
            <FieldCaption>Плановое начало ({timezone})</FieldCaption>
            <Input
              aria-label="Плановое начало"
              type="datetime-local"
              required
              disabled={busy}
              value={startLocal}
              onChange={e => {
                setStartLocal(e.target.value);
                if (e.target.value && (!dueDate || dueDate < e.target.value.slice(0, 10))) {
                  setDueDate(e.target.value.slice(0, 10));
                }
              }}
            />
          </label>

          <div className="space-y-1 text-sm">
            <FieldCaption>Длительность ({formatDurationHuman(duration)})</FieldCaption>
            <div className="flex flex-wrap items-center gap-1.5">
              {[30, 60, 120, 240].map(preset => (
                <button
                  key={preset}
                  type="button"
                  disabled={busy}
                  onClick={() => setDuration(preset)}
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                    duration === preset
                      ? "border-accent bg-accent/12 text-accent"
                      : "border-line text-muted hover:border-line-strong hover:text-ink"
                  }`}
                >
                  {formatDurationHuman(preset)}
                </button>
              ))}
            </div>
          </div>

          <label className="space-y-1 text-sm">
            <FieldCaption>Обязательный срок</FieldCaption>
            <Input
              aria-label="Обязательный срок"
              type="date"
              required
              disabled={busy}
              value={dueDate}
              onChange={e => setDueDate(e.target.value)}
            />
          </label>
        </div>

        <label className="block space-y-1 text-sm">
          <FieldCaption>Инструкция или примечание для исполнителя</FieldCaption>
          <Textarea
            aria-label="Инструкция для исполнителя"
            rows={3}
            disabled={busy}
            placeholder="Укажите узлы осмотра, меры безопасности или особые указания"
            value={instructions}
            onChange={e => setInstructions(e.target.value)}
          />
        </label>

        <div className="flex flex-wrap justify-end gap-2 pt-2">
          <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>
            Отмена
          </Button>
          <Button type="submit" disabled={busy || !title.trim() || !startLocal || !dueDate}>
            {busy ? "Создаём…" : executorId ? "Создать и назначить" : "Создать наряд"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
