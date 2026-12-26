"""Convert untrusted semantic suggestions into evidence-backed review nodes."""
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json

from app.document_analysis.extract import Document
from app.document_analysis.gigachat import Claim
from app.workbook_cells import CELL


_UNITS={
    "labor":{"чел.-ч":("person_minute",60),"чел.-мин":("person_minute",1)},
    "duration":{"мин":("minute",1),"ч":("minute",60)},
    "periodicity":{"сут.":("day",1),"нед.":("week",1),"мес.":("month",1),"год":("year",1)},
}


def _measurement(kind,literal):
    parts=literal.split()
    if len(parts)!=2 or parts[1] not in _UNITS[kind]:
        return None
    raw=parts[0].replace(",",".")
    if (len(raw)>16 or not raw.isascii() or raw.count(".")>1
            or not all(part.isdecimal() for part in raw.split("."))):
        return None
    unit,multiplier=_UNITS[kind][parts[1]]
    amount=Decimal(raw)*multiplier
    if amount<=0 or amount!=amount.to_integral_value():
        return None
    return dict(amount=str(int(amount)),unit=unit)


def bind_material_rows(document, nodes):
    """Only complete, literal fields on a single unmerged row form a lookup key."""
    rows={}
    for node in nodes:
        kind=node["kind"]
        if kind not in {"item_code","modification","unit","price","currency","equipment"}:
            continue
        evidence=node["evidence"]
        sheet,address=evidence["sheet"],evidence["address"]
        row=CELL.fullmatch(address)[2]
        page=document.sheets[sheet]
        if page.cells[address].text!=node["value"] or page.merges:
            continue
        rows.setdefault((sheet,row),{}).setdefault(kind,[]).append(node)
    for fields in rows.values():
        if any(len(group)!=1 for group in fields.values()) or not {"item_code","modification","unit"}<=fields.keys():
            continue
        values={kind:group[0]["value"] for kind,group in fields.items()}
        refs={kind:group[0]["id"] for kind,group in fields.items()}
        addresses={group[0]["evidence"]["address"] for group in fields.values()}
        if len(addresses)!=len(fields) or any(v!=v.strip() or len(v)>128 for v in values.values()):
            continue
        material={k:values[k] for k in ("item_code","modification","unit")}
        material["key"]=sha256(json.dumps(material,sort_keys=True).encode()).hexdigest()
        material["refs"]=refs
        if "equipment" in values:
            material["asset_code"]=values["equipment"]
        if "price" in values and values.get("currency")=="RUB":
            raw=values["price"].replace(",",".")
            try:
                if raw.isascii() and all(c in "0123456789." for c in raw):
                    number=Decimal(raw)
                    if 0<=number<10**12 and number.as_tuple().exponent>=-2:
                        material.update(price=f"{number:.2f}",currency="RUB")
            except InvalidOperation:
                pass
        fields["item_code"][0]["material"]=material


def build_ir(document: Document, anchors: dict[str, tuple[str,str]], claims: list[Claim]) -> list[dict]:
    result = {}
    for claim in claims:
        if claim.anchor not in anchors:
            raise ValueError("Неизвестный источник утверждения")
        sheet, address = anchors[claim.anchor]
        page = document.sheets.get(sheet)
        cell = page.cells.get(address) if page else None
        if cell is None or not claim.quote.strip():
            raise ValueError("Нет исходной ячейки")
        offset = cell.text.find(claim.quote)
        if offset < 0 or cell.text.find(claim.quote,offset+1) >= 0:
            raise ValueError("Цитата отсутствует или неоднозначна")
        evidence = document.evidence(sheet,address,claim.quote,offset,offset+len(claim.quote))
        payload = dict(kind=claim.kind, value=claim.quote, status="review", evidence=asdict(evidence))
        identifier = sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        result[identifier] = dict(id=identifier,**payload)
        if claim.kind in _UNITS:
            result[identifier]["measurement"]=_measurement(claim.kind,claim.quote) if cell.text==claim.quote else None
    return [result[key] for key in sorted(result)]
