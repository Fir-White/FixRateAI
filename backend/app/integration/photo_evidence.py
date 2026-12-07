"""Evidence labels describe photo suitability, never final acceptance."""
from collections import defaultdict
from decimal import Decimal,InvalidOperation

from app.config import ROOT
from app.storage import safe_storage_path

PHOTO_PHASES = ("before", "after")


def photo_policy_field(metadata, *, field="photo_policy"):
    policy = metadata.get("photo_policy")
    return {field: policy} if policy is not None else {}

def classify_evidence(result,manual_evidence_required=False):
    visible=[i for i in result.item_results if i.verdict!='not_verifiable']
    if result.status in ('failed','unavailable') or not visible:return 'manual_review'
    if any(i.visual_assessment and i.visual_assessment.evidence_class=='rejected' for i in visible):return 'rejected'
    if any(not i.visual_assessment and ('Переснимите' in i.observation or 'Нельзя сопоставить' in i.observation) for i in visible):return 'rejected'
    if manual_evidence_required:return 'manual_review'
    if all(i.visual_assessment and i.visual_assessment.evidence_class=='approved' and all(getattr(i.visual_assessment,k)=='yes' for k in ('subject_matches_task','same_subject','comparable')) for i in visible):return 'approved'
    return 'manual_review'

def compare_readings(protocol,result):
    observations=[r for item in result.item_results if item.visual_assessment for r in item.visual_assessment.visible_readings]
    compared=[]
    for reading in protocol:
        matches=[r for r in observations if r.get('phase')==reading['phase'] and r.get('parameter_code',r.get('label'))==reading['parameter_code'] and r.get('unit')==reading['unit'] and r.get('readable') is True]
        status='unreadable';observed=None
        if len(matches)==1:
            try:
                value=Decimal(str(matches[0].get('value')))
                if value.is_finite():status='match' if value==Decimal(reading['value']) else 'mismatch';observed=str(value)
            except (InvalidOperation,ValueError):pass
        compared.append(dict(**reading,observed=observed,status=status))
    return compared


def has_photo_pair(photos):
    """Only a same-item, same-equipment, same-view before/after pair is eligible."""
    keys={(p.checklist_item_id,p.equipment_id,p.view_key,p.stage) for p in photos
          if p.checklist_item_id and p.equipment_id and p.view_key and p.stage in ('before','after')}
    return any((item,equipment,view,'after') in keys for item,equipment,view,stage in keys if stage=='before')


def evidence_path(storage_root, storage_key):
    if storage_key == "database/demo/demo-photo.png":
        return ROOT / "data/demo/demo-photo.png"
    return safe_storage_path(storage_root, storage_key)


def file_available(storage_root, storage_key):
    try:
        return evidence_path(storage_root, storage_key).is_file()
    except (OSError, ValueError):
        return False


def photo_requirements(checklist, photos, order_equipment_ids):
    """Check only available files from the current attempt, without relying on CV."""
    equipment_ids = {str(identity) for identity in order_equipment_ids}
    items = {item["id"]: item for item in checklist}
    pairs = defaultdict(set)
    phase_by_sha = defaultdict(set)
    slots_by_sha = defaultdict(set)
    uploads_per_slot_sha = defaultdict(int)
    errors = []
    quantitative = any(
        item.get("photoPolicy") is not None and any(item["photoPolicy"][phase] for phase in PHOTO_PHASES)
        for item in checklist
    )

    for photo in photos:
        if photo.stage not in PHOTO_PHASES:
            continue
        equipment = str(photo.equipment_id)
        if equipment not in equipment_ids:
            if equipment_ids and not errors:
                errors.append("Фотография относится к другому оборудованию")
            continue
        item_id = str(photo.checklist_item_id)
        view = (photo.view_key or "").strip()
        if not view or item_id not in items:
            continue
        pairs[item_id, equipment, view].add(photo.stage)
        if not quantitative:
            continue
        sha = (photo.sha256 or "").strip()
        if not sha:
            continue
        phase_by_sha[sha].add(photo.stage)
        policy = items[item_id].get("photoPolicy")
        if policy and policy[photo.stage] > 0 and (not policy.get("view_key") or policy["view_key"] == view):
            slot = (item_id, photo.stage)
            slots_by_sha[sha].add(slot)
            uploads_per_slot_sha[slot, sha] += 1

    paired_items = {item_id for (item_id, _, _), phases in pairs.items() if set(PHOTO_PHASES) <= phases}
    counts = defaultdict(int)
    phase_conflicts = defaultdict(set)
    item_conflicts = set()
    duplicate_phases = defaultdict(set)
    for sha, slots in slots_by_sha.items():
        if len(phase_by_sha[sha]) > 1:
            for item_id, _ in slots:
                phase_conflicts[item_id].update(phase_by_sha[sha])
        elif len(slots) > 1:
            item_conflicts.update(item_id for item_id, _ in slots)
        else:
            slot = next(iter(slots))
            counts[slot] += 1
            if uploads_per_slot_sha[slot, sha] > 1:
                duplicate_phases[slot[0]].add(slot[1])

    results = []
    for index, item in enumerate(checklist, 1):
        item_id = item["id"]
        policy = item.get("photoPolicy")
        if policy is None:
            required = item.get("photoRequired", False)
            ready = not required or item_id in paired_items
            result = dict(mode="legacy" if required else "unconfigured", ready=ready)
            if not ready:
                errors.append(f"Пункт {index} — фото до и после с одного ракурса")
        elif not any(policy[phase] for phase in PHOTO_PHASES):
            result = dict(mode="none", ready=True)
        else:
            minimums = {phase: policy[phase] for phase in PHOTO_PHASES}
            actual = {phase: counts[item_id, phase] for phase in PHOTO_PHASES}
            view = policy.get("view_key")
            deficits = [f"«{label}» {actual[phase]}/{minimums[phase]}"
                        for phase, label in zip(PHOTO_PHASES, ("до", "после")) if actual[phase] < minimums[phase]]
            conflicts = [phase for phase in PHOTO_PHASES if phase in phase_conflicts[item_id]]
            duplicates = [phase for phase in PHOTO_PHASES if phase in duplicate_phases[item_id]]
            result = dict(mode="minimums", ready=not deficits, counts=actual, minimums=minimums,
                          view_key=view, phase_conflicts=conflicts, item_conflict=item_id in item_conflicts,
                          duplicate_phases=duplicates)
            if deficits:
                explanation = f"Пункт {index} — не хватает уникальных фото: {', '.join(deficits)}"
                if view:
                    explanation += f" (ракурс «{view}»)"
                if conflicts:
                    explanation += ". Переснимите фото «до» и «после»: одинаковый файл отмечен обеими фазами"
                if item_id in item_conflicts:
                    explanation += ". Один и тот же файл отмечен в разных пунктах; нужны отдельные кадры"
                if duplicates and any(actual[phase] < minimums[phase] for phase in duplicates):
                    explanation += ". Повторяющийся файл засчитан один раз; добавьте отдельный снимок"
                errors.append(explanation)
        results.append(dict(checklist_item_id=item_id, **result))
    return results, errors


def validate_submission_evidence(checklist_snapshot, answers, photo_errors):
    from fastapi import HTTPException

    for item in checklist_snapshot:
        answer = answers.get(item["id"])
        if item["required"] and (not answer or (item["answerKind"] == "boolean" and answer != "done")):
            raise HTTPException(422, "Заполните все обязательные пункты чек-листа")
    if photo_errors:
        raise HTTPException(422, photo_errors[0])
