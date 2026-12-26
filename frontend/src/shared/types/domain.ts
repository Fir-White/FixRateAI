export type Role = "director" | "chief_engineer" | "admin" | "dispatcher" | "engineer" | "executor";

export type DataOrigin = "customer" | "synthetic_demo" | null;

export interface SessionProfile {
  trainingSite?: boolean;
  workbookEditorOrigin?: string;
  userId: string;
  siteId?: string;
  name: string;
  email: string;
  role: Role;
  permissionProfile?: "mvp" | "pilot";
  permissions?: string[];
  siteName: string;
  timezone: string;
}

export type EquipmentState = "active" | "out_of_service" | "retired";

export interface Equipment {
  id: string;
  siteId: string;
  siteName: string;
  equipmentType: string;
  inventoryCode: string;
  name: string;
  location: string;
  commissionedOn: string | null;
  state: EquipmentState;
  revision: number;
  dataOrigin: DataOrigin;
  assetKind?: "equipment" | "zone" | null;
  inventoryStatus?: "provisional_from_schedule" | "verified" | null;
  sourceSheet?: string | null;
  sourceRow?: number | null;
  sourceAnalysisId?: string | null;
  importedAt?: string | null;
  nextDueDate: string | null;
  lastServiceAt: string | null;
  activeOperation: string | null;
}

export interface ServiceHistoryItem {
  id: string;
  equipmentId: string | null;
  performedAt: string;
  acceptedAt: string;
  operation: string;
  engineer: string;
  taskCode: string;
  runtimeHours: string | null;
}

export type TaskState =
  | "draft"
  | "assigned"
  | "in_progress"
  | "submitted"
  | "rework_required"
  | "accepted"
  | "cancelled";

export type MaintenanceType = "ТО1" | "ТО2" | "ТО2*" | "ТО3" | "ТОр";

export interface Assignee {
  executorId: string;
  name: string;
  qualifications: string[];
}

export interface MaintenanceTask {
  id: string;
  code: string;
  title: string;
  equipmentId: string | null;
  equipmentName: string;
  maintenanceRuleId?: string | null;
  operationCode: string;
  maintenanceType: MaintenanceType | null;
  state: TaskState;
  isOverdue: boolean;
  deadlineBreached: boolean;
  lateAcceptanceBlocked?: boolean;
  mandatoryDueDate: string | null;
  plannedPersonHours?: string | null;
  planningNote?: string | null;
  sourceDate?:string|null;
  scheduledStart: string | null;
  scheduledEnd: string | null;
  crewSize: number;
  assignees: Assignee[];
  activeExecutionId: string | null;
  revision: number;
  dataOrigin: DataOrigin;
  summary: string;
  instructions?:string|null;normHours?:string;normUnit?:string;durationMinutes?:number|null;overdueSince?:string|null;requiredActs?:string[];measurementRequirements?:import("./management").MeasurementRequirement[];
}

export interface CalendarOccurrence {
  id: string;
  occurrenceDate: string;
  sourceDate?:string|null;
  executionSlot?: number;
  scheduledStartAt?: string | null;
  scheduledEndAt?: string | null;
  equipmentId: string | null;
  equipmentName: string;
  maintenanceRuleId?: string | null;
  operationCode: string;
  operationTitle: string;
  maintenanceType: MaintenanceType | null;
  status: "draft" | "planned" | "fulfilled" | "cancelled";
  isOverdue: boolean;
  requiresInput: boolean;
  taskId: string | null;
}

export type AnswerKind = "boolean" | "number" | "text";

export interface AssignmentContext {
  taskId: string;
  expectedRevision: number;
  timezone: string;
  status: "ready" | "needs_input";
  code: string | null;
  explanation: string;
  crewSize: number;
  durationMinutes: number | null;
  durationBasis: string | null;
  rawNormValue: string | null;
  earliestAt: string | null;
  deadlineAt: string | null;
  defaultStartLocal?: string;
  defaultEndLocal?: string;
  requiredQualifications: string[];
  dataOrigin: DataOrigin;
  crewChoices: {id: string; name: string}[];
}

export interface WorkerSelection {
  executorId: string;
  name: string;
  status: "selected" | "available" | "excluded";
  reasons: string[];
  explanation: string;
  loadMinutes: number | null;
  earliestStart: string | null;
}

export interface CrewSelection {
  recommendationMode?: "automatic" | "manual";
  context: AssignmentContext;
  status: "ok" | "needs_input" | "unavailable" | "manual_review";
  code: string | null;
  explanation: string;
  startAt: string | null;
  endAt: string | null;
  crewId: string | null;
  crewName: string | null;
  planningPersonMinutes: number | null;
  selectedWorkers: WorkerSelection[];
  workers: WorkerSelection[];
  crews: {id: string; name: string; available: boolean; explanation: string}[];
  command: CrewAssignmentCommand | null;
}

export interface CrewAssignmentCommand {
  schema_version: "maintenance-0.1";
  expected_revision: number;
  executor_ids: string[];
  start_at: string;
  end_at: string;
  reason: string;
}

export interface CalendarPreviewOccurrence extends CalendarOccurrence {
  bindingId?: string;
  explanation: string;
  earliestDate: string;
  mandatoryDueDate: string;
  deadlinePassed: boolean;
  crewSize: number;
  rawNormValue: string | null;
  normUnit: "unconfirmed" | "person_hour" | "elapsed_hour";
  planningDurationMinutes: number | null;
  requiredPersonHours: string | null;
  dataOrigin: DataOrigin;
  isAssumption: boolean;
}

export interface CalendarBindingDiagnostic {
  bindingId: string;
  equipmentName: string;
  operationCode: string;
  operationTitle: string;
  dataOrigin: DataOrigin;
  status: "ok" | "needs_input" | "manual_review" | "skipped";
  code: string | null;
  explanation: string;
  warnings: string[];
  isAssumption: boolean;
  occurrencesCount: number;
  totalPersonHours: string | null;
  totalPlanningPersonMinutes: number | null;
  nextDueDate: string | null;
}

export interface CalendarPreview {
  generationToken?: string;
  year: number;
  month: number;
  timezone: string;
  calculatedAt: string;
  items: CalendarPreviewOccurrence[];
  diagnostics: CalendarBindingDiagnostic[];
}

export interface PlanningRun {
  runId: string; year: number; month: number; timezone: string; calculatedAt: string;
  replayed: boolean; createdCount: number; existingCount: number;
  items: {occurrenceId: string; taskId: string; equipmentName: string; operationTitle: string;
    created: boolean; state: string; plannedDate: string; mandatoryDueDate: string;
    comparison: ComparisonRun | null; assignment: CrewSelection | null}[];
  warnings: {occurrenceId: string; code: string; explanation: string; comparisonRunId?: string}[];
  diagnostics: CalendarBindingDiagnostic[];
}

export type VisualVerifiability = "visible" | "partial" | "not_verifiable";

export interface PhotoPolicy {
  before: number;
  after: number;
  view_key?: string | null;
  view_note?: string | null;
}

export type PhotoPhase = "before" | "after";
export type PhotoRequirement = { checklist_item_id: string; ready: boolean } & (
  | { mode: "legacy" | "unconfigured" | "none" }
  | { mode: "minimums"; counts: Record<PhotoPhase, number>; minimums: Record<PhotoPhase, number>;
      view_key: string | null; phase_conflicts: PhotoPhase[]; item_conflict?: boolean }
);

export interface PhotoReadiness {
  revision: number;
  execution_id: string | null;
  photo_requirements: PhotoRequirement[];
  photo_issues: string[];
}

export interface ChecklistItem {
  id: string;
  text: string;
  answerKind: AnswerKind;
  unit: string | null;
  required: boolean;
  visualVerifiability: VisualVerifiability;
  photoRequired: boolean;
  photoPolicy?: PhotoPolicy | null;
  answer: string | null;
}

export interface EvidencePhoto {
  id: string;
  phase: "before" | "after" | "issue" | "other";
  url?: string;
  viewKey: string;
  label: string;
  capturedAt: string | null;
  uploadedAt: string;
  checklistItemId: string;
  equipmentId?: string | null;
  status: "uploaded" | "processing" | "rejected";
}

export interface ExecutionReport {
  id: string;
  taskId: string;
  attemptNumber: number;
  state: "draft" | "submitted";
  narrative: string;
  checklist: ChecklistItem[];
  photos: EvidencePhoto[];
  submittedAt: string | null;
  actual?:{started_at?:string;performed_at?:string;person_hours?:string};
  readings?:Reading[];acts?:Act[];
}

export type ForecastStatus = "ok" | "needs_input" | "unavailable" | "failed";

export interface ForecastResult {
  resultId: string;
  method: "algorithmic" | "ai";
  methodVersion: string;
  modelRef: string | null;
  status: ForecastStatus;
  recommendedDate: string | null;
  mandatoryDueDate: string | null;
  sourceDate?:string|null;
  overdue: boolean;
  uncertaintyKind: "deterministic" | "tree_dispersion" | "unknown";
  uncertaintyNote: string;
  explanation: string;
  warnings: string[];
  errorCode: string | null;
  elapsedMs: number;
}

export interface OrchestrationDecision {
  orchestrationId: string;
  status: "selected" | "fallback" | "needs_input" | "manual_review";
  selectedDate: string | null;
  policyVersion: string;
  reasons: string[];
}

export interface ComparisonRun {
  runId: string;
  snapshotId: string;
  snapshotHash: string;
  asOf: string;
  horizonEnd: string;
  earliestDate: string | null;
  mandatoryDueDate: string | null;
  sourceDate?:string|null;
  equipmentId: string | null;
  equipmentName: string;
  maintenanceRuleId?: string | null;
  operationTitle: string;
  dataOrigin: DataOrigin;
  createdAt: string;
  algorithmic: ForecastResult;
  ai: ForecastResult;
  decision: OrchestrationDecision;
}

export type PhotoReviewStatus =
  | "completed"
  | "uncertain"
  | "not_verifiable"
  | "unavailable"
  | "failed";

export type PhotoVerdict =
  | "visible_change"
  | "no_visible_change"
  | "uncertain"
  | "not_verifiable";

export interface VisualAssessment {
  subject_matches_task: "yes" | "no" | "uncertain";
  same_subject: "yes" | "no" | "uncertain";
  comparable: "yes" | "no" | "uncertain";
  before_description: string;
  after_description: string;
  visible_changes: string[];
  concerns: string[];
  recommended_actions: string[];
  cannot_confirm: string[];
  conclusion: "visible_improvement" | "no_clear_improvement" | "insufficient_evidence";
  summary: string;
  visible_readings?:{phase?:string;label?:string;value?:string|null;unit?:string|null;readable?:boolean}[];
  evidence_class?:"approved"|"manual_review"|"rejected";
}

export interface PhotoReviewItem {
  id: string;
  label: string;
  verdict: PhotoVerdict;
  note: string;
  beforePhotoId?: string | null;
  afterPhotoId?: string | null;
  assessment?: VisualAssessment | null;
}

export interface PhotoReview {
  classification?:"approved"|"manual_review"|"rejected";
  readingComparison?:{parameter_code:string;phase:string;value:string;unit:string;observed:string|null;status:string}[];
  id: string;
  executionId: string;
  status: PhotoReviewStatus;
  modelRef: string | null;
  promptSetVersion: string;
  errorCode?: string | null;
  elapsedMs?: number | null;
  createdAt: string;
  items: PhotoReviewItem[];
  limitations: string[];
}

export interface EngineerDecision {
  id: string;
  taskId: string;
  executionId: string;
  verdict: "accepted" | "rejected";
  reason: string;
  decidedAt: string;
  decidedBy: string;
}

export interface Reading {equipment_id:string;parameter_code:string;value:string;unit:string;measured_at:string;phase:"before"|"after";}
export interface ActualExecution {started_at:string;performed_at:string;person_hours:string;}
export interface Act {id:string;kind:string;verified:boolean;url:string;}
