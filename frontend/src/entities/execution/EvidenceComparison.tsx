import type { ChecklistItem, EvidencePhoto } from "@/shared/types/domain";
import { pairEvidence, photoPolicyLabel } from "@/shared/lib/evidence";
import { EvidenceGallery, EvidencePhotoView } from "./EvidenceGallery";
import { viewLabel } from "@/shared/lib/presentation";
import { Icon } from "@/shared/ui/Icon";
export function EvidenceComparison({photos,checklist}:{photos:EvidencePhoto[];checklist:ChecklistItem[]}) {
  const {pairs,other}=pairEvidence(photos);
  if(!photos.length) return <div className="evidence-empty"><Icon name="camera" size={27}/><strong>Нет фотографий для сравнения</strong><p>Фото к этой попытке не приложены. Выполнение нельзя подтвердить по отсутствующим изображениям.</p></div>;
  return <div className="evidence-comparison"><p className="evidence-guidance">Сопоставлены только одинаковые пункты чек-листа и ракурсы. Наличие фотографий само по себе не подтверждает выполнение операции.</p>
  {pairs.map(pair=>{
    const item=checklist.find(i=>i.id===pair.checklistItemId);
    const policy=item?.photoPolicy??null;
    const ruleText=policy
      ? `${photoPolicyLabel(policy)}${policy.view_key?` · Ракурс по регламенту: ${policy.view_key}`:""}${policy.view_note?` · ${policy.view_note}`:""}`
      : item?.photoRequired ? "По прежнему правилу: фото до и после с одного ракурса" : null;
    return <section key={pair.key} className="evidence-pair"><header><h3>{item?.text || `Пункт ${pair.checklistItemId}`}</h3><span>Ракурс · {viewLabel(pair.viewKey)}</span></header>{ruleText&&<p className="text-xs text-muted [overflow-wrap:anywhere]">{ruleText}</p>}{item?.visualVerifiability==="not_verifiable"&&<p className="evidence-limitation">Эта операция не проверяется по фотографии. Нужны показания или другое подтверждение.</p>}<div className="evidence-pair-grid">{(["before","after"] as const).map(phase=>{
      const minimum=policy?policy[phase]:null;
      const phaseCount=minimum===null?`${pair[phase].length} фото`:minimum>0?`${pair[phase].length} из ${minimum} фото`:`${pair[phase].length} фото · не требуется`;
      return <div key={phase}><div className="evidence-phase-label">{phase==="before"?"01 / До выполнения":"02 / После выполнения"}<span>{phaseCount}</span></div>{pair[phase].length ? pair[phase].map(photo=><EvidencePhotoView key={photo.id} photo={photo} label={phase==="before"?"До выполнения":"После выполнения"}/>) : <div className="evidence-missing"><Icon name="camera" size={23}/><strong>{minimum===0?`Фото ${phase==="before"?"до":"после"} не требуется`:`Нет фото ${phase==="before"?"до":"после"}`}</strong><p>{minimum===0?"По сохранённой норме регламента снимки этой фазы не обязательны.":minimum&&minimum>0?`По сохранённой норме требуется минимум ${minimum} фото.`:`Пара неполная. Для сравнения нужно дополнительное изображение.`}</p></div>}</div>;
    })}</div></section>;
  })}
  {other.length>0&&<section className="evidence-other"><h3>Замечания и приложения</h3><EvidenceGallery photos={other}/></section>}</div>;
}
