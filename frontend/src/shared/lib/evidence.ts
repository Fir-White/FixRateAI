import type { ChecklistItem, EvidencePhoto, PhotoPolicy } from "@/shared/types/domain";
export interface EvidencePair {
  key: string;
  checklistItemId: string;
  viewKey: string;
  before: EvidencePhoto[];
  after: EvidencePhoto[];
}
/** Pair only by a real checklist item AND camera view; preserve every attachment. */
export function pairEvidence(photos: EvidencePhoto[]): { pairs: EvidencePair[]; other: EvidencePhoto[] } {
  const grouped = new Map<string, EvidencePair>();
  const other: EvidencePhoto[] = [];
  for (const photo of photos) {
    if (photo.phase !== "before" && photo.phase !== "after") { other.push(photo); continue; }
    const key = JSON.stringify([photo.checklistItemId, photo.viewKey]);
    let pair = grouped.get(key);
    if (!pair) { pair = { key, checklistItemId: photo.checklistItemId, viewKey: photo.viewKey, before: [], after: [] }; grouped.set(key, pair); }
    pair[photo.phase].push(photo);
  }
  return { pairs: [...grouped.values()], other };
}

/** The report snapshot requires one same-view before/after pair per photoRequired item. */
export function photoRequirementProgress(checklist: ChecklistItem[], photos: EvidencePhoto[],
  local: readonly { itemId: string; phase: "before" | "after"; viewKey: string }[] = []) {
  const views = new Map<string, Map<string, number>>();
  const cover = (itemId: string, viewKey: string, phase: string) => {
    if (phase !== "before" && phase !== "after") return;
    let item = views.get(itemId);
    if (!item) views.set(itemId, item = new Map());
    item.set(viewKey, (item.get(viewKey) ?? 0) | (phase === "before" ? 1 : 2));
  };
  for (const photo of photos) cover(photo.checklistItemId,photo.viewKey,photo.phase);
  for (const photo of local) cover(photo.itemId,photo.viewKey,photo.phase);
  const items = checklist.filter(item => item.photoPolicy == null && item.photoRequired).map(item => {
    let coverage = 0;
    for (const phase of views.get(item.id)?.values() ?? []) {
      coverage = phase === 3 ? 2 : 1;
      if (coverage === 2) break;
    }
    return { item, coverage, complete: coverage === 2 };
  });
  return { items, minimum: items.length * 2, covered: items.reduce((sum, item) => sum + item.coverage, 0), ready: items.every(item => item.complete) };
}

export function photoPolicyLabel(policy: PhotoPolicy) {
  if (!policy.before && !policy.after) return "Фото не требуются";
  return `Минимум фото: до — ${policy.before}, после — ${policy.after}`;
}
