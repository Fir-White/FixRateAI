import { Link } from "react-router-dom";

export interface ScheduleProvenance {
  isProvisional: boolean;
  sheet: string | null;
  row: number | null;
  analysisId: string | null;
  importedAt: string | null;
}

export function extractScheduleProvenance(input: {
  inventoryStatus?: string | null;
  sourceSheet?: string | null;
  sourceRow?: number | null;
  sourceAnalysisId?: string | null;
  importedAt?: string | null;
  properties?: Record<string, unknown> | null;
  created_at?: string | null;
}): ScheduleProvenance {
  const props = input.properties ?? {};
  const status = input.inventoryStatus ?? (typeof props.inventory_status === "string" ? props.inventory_status : null);
  const sheet = input.sourceSheet ?? (typeof props.source_sheet === "string" ? props.source_sheet : null);
  const rawRow = input.sourceRow ?? props.source_row;
  const row = typeof rawRow === "number" && Number.isFinite(rawRow)
    ? rawRow
    : typeof rawRow === "string" && /^\d+$/.test(rawRow)
    ? Number(rawRow)
    : null;
  const analysisId = input.sourceAnalysisId ?? (typeof props.analysis_id === "string" ? props.analysis_id : null);
  const importedAt = input.importedAt ?? input.created_at ?? (typeof props.imported_at === "string" ? props.imported_at : null);
  return {
    isProvisional: status === "provisional_from_schedule",
    sheet: sheet?.trim() || null,
    row,
    analysisId: analysisId?.trim() || null,
    importedAt: importedAt?.trim() || null,
  };
}

export function formatProvenanceDate(iso: string | null): string | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 10);
  return parsed.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function scheduleAnalysisUrl(provenance: ScheduleProvenance): string | null {
  if (!provenance.analysisId) return null;
  const params = new URLSearchParams({ analysis: provenance.analysisId, tab: "excel" });
  if (provenance.row) params.set("excelRow", String(provenance.row));
  if (provenance.sheet) params.set("excelSheet", provenance.sheet);
  return `/documents?${params.toString()}`;
}

export function formatSourceLocation(provenance: ScheduleProvenance): string {
  const parts: string[] = [];
  if (provenance.sheet) parts.push(`лист «${provenance.sheet}»`);
  if (provenance.row) parts.push(`строка ${provenance.row}`);
  const date = formatProvenanceDate(provenance.importedAt);
  if (date) parts.push(`от ${date}`);
  return parts.join(" · ");
}

export function ProvisionalBadge({ compact = false }: { compact?: boolean }) {
  return (
    <span
      className="inline-flex items-center rounded-full border border-amber-400/35 bg-amber-400/10 px-2.5 py-0.5 text-[11px] font-medium text-amber-300"
      title="Карточка создана автоматически из Excel-графика ТО и не подтверждена в инвентарном паспорте"
    >
      {compact ? "Из графика ТО" : "Предварительно из графика ТО"}
    </span>
  );
}

export function ProvisionalOriginNotice({
  provenance,
  compact = false,
}: {
  provenance: ScheduleProvenance;
  compact?: boolean;
}) {
  if (!provenance.isProvisional) return null;
  const locationText = formatSourceLocation(provenance);
  const href = scheduleAnalysisUrl(provenance);
  return (
    <div className={`rounded-xl border border-amber-400/30 bg-amber-400/[0.06] ${compact ? "px-3.5 py-2.5 text-xs" : "px-4 py-3 text-sm"}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <p className="font-medium text-amber-200">
            Предварительно из графика ТО
            {locationText ? ` · ${locationText}` : ""}
          </p>
          <p className="text-xs text-muted">
            Карточка создана автоматически из строки графика ТО (временный код). Это не подтверждённый инвентарный учёт — при необходимости сверьте инв. № в паспорте.
          </p>
        </div>
        {href && (
          <Link
            to={href}
            className="shrink-0 text-xs font-medium text-accent hover:underline"
          >
            Открыть анализ графика →
          </Link>
        )}
      </div>
    </div>
  );
}
