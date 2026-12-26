"""Read-only, bounded semantic interpretation of one verified source version."""
from threading import Event
from itertools import groupby
import re
from hashlib import sha256
import json
from time import monotonic

from app.document_analysis.ir import build_ir
from app.document_analysis.extract import _coord
from app.document_analysis.gigachat import Claim, Reply, ProviderError


_TERMS = re.compile(r"(?iu)\b(насос|вентилятор|компрессор|двигатель|помещение|маршрут|"
                    r"клапан|подшипник|фильтр|регламент|периодичность|трудозатраты|"
                    r"смена|стоимость|операция)\b")
_KINDS = {"насос":"equipment","вентилятор":"equipment","компрессор":"equipment",
          "двигатель":"equipment","помещение":"location","маршрут":"route",
          "клапан":"component","подшипник":"component","фильтр":"component",
          "регламент":"norm","периодичность":"periodicity","трудозатраты":"labor",
          "смена":"shift","стоимость":"price","операция":"operation"}


class AnalysisLimit(Exception):
    """Explicit resource limit; source bytes remain intact for retry."""


def analyze_local(document):
    """Keyword mentions and verified table columns are review candidates, not autowrites."""
    from .structure import compact

    all_cells = []
    for sheet_name, sheet in document.sheets.items():
        if sheet.state != "visible":
            continue
        for address, cell in sheet.cells.items():
            if not cell.text or cell.formula is not None or cell.source_type == "e":
                continue
            try:
                document.evidence(sheet_name, address, cell.text, 0, len(cell.text))
            except ValueError:
                continue
            all_cells.append((sheet_name, address, cell.text))
    _, mapped_nodes = compact(document, all_cells)

    class Local:
        def analyze(self, anchors, **_):
            claims=[]
            for anchor,value in anchors.items():
                for match in _TERMS.finditer(value):
                    quote=match.group()
                    # An ambiguous substring cannot identify a unique span.
                    if value.find(quote)!=value.rfind(quote):
                        continue
                    claims.append(Claim(anchor=anchor,quote=quote,kind=_KINDS[quote.casefold()]))
                    if len(claims)>500:
                        break
                if len(claims)>500:
                    break
            # A full candidate response must never be silently truncated.
            if len(claims)>500:
                raise ProviderError("invalid_response")
            return Reply(claims=claims,total_tokens=1)
    # This provider performs no external call; allowed=True applies only to it.
    try:
        output=analyze_document(document,Local(),budget=None,allowed=True,max_cells=100,deadline=monotonic()+20)
    except ProviderError as error:
        raise AnalysisLimit("Слишком много кандидатов в одной ячейке") from error
    if mapped_nodes:
        by_id = {node["id"]: node for node in output["nodes"]}
        for node in mapped_nodes:
            by_id.setdefault(node["id"], node)
        output["nodes"] = [by_id[k] for k in sorted(by_id)]
        output["mapped"] = len(mapped_nodes)
    return dict(output,provider="local",coverage="partial")


def _technical_cell(sheet, address, cell):
    x,y=_coord(address)
    if (sheet.state!="visible" or sheet.rows.get(y,{}).get("hidden") or
            any(hidden and first<=x<=last for first,last,hidden,_ in sheet.columns)):
        return False
    value=cell.text
    return (len(value)<=512 and not re.search(
        r"@|://|www\.|(?:\d[\s().+-]*){10}|парол|секрет|телефон|паспорт|снилс|password|token|bearer|api[_ -]?key",
        value,re.I))


def _regions(cells,max_cells,max_bytes):
    """Group already released cells. Context is not an additional evidence target."""
    headings={"наименование работ","периодичность","трудозатраты","код системы",
              "инвентарный номер","вид то","серийный номер","артикул","единица измерения"}
    current,header,context=[],[],[]
    size=0
    previous=None
    for (sheet,row),items in groupby(cells,key=lambda item:(item[0],_coord(item[1])[1])):
        line=list(items)
        labels={value.strip().casefold() for _,_,value in line}
        is_header=len(labels & headings)>=2
        if (previous and previous[0]!=sheet) or (header and (is_header or previous!=(sheet,row-1))):
            if current:
                yield current,context
            current,header,context,size=[],[],[],0
        previous=(sheet,row)
        length=sum(len(value.encode()) for _,_,value in line)
        if current and (len(context)+len(current)+len(line)>max_cells or size+length>max_bytes):
            yield current,context
            current,context,size=[],[],0
            extra=sum(len(value.encode()) for _,_,value in header)
            if len(header)+len(line)<=max_cells and length+extra<=max_bytes:
                context,size=header,extra
        if is_header and len(line)<=max_cells and length<=max_bytes:
            header=line
        for item in line:
            encoded=len(item[2].encode())
            if current and (len(current)+len(context)>=max_cells or size+encoded>max_bytes):
                yield current,context
                current,context,size=[],[],0
            current.append(item)
            size+=encoded
    if current:
        yield current,context


def permitted_relation(kind,types):
    permitted={
        "belongs_to":{("equipment","system"),("point","route")},
        "installed_in":{("component","equipment")},
        "priced_at":{("resource","price"),("component","price"),("operation","price")},
        "located_at":{("equipment","location"),("point","location"),("system","location")},
        "part_of":{("component","equipment"),("equipment","system"),("point","route"),("operation","norm")},
        "requires":{(a,b) for a in ("operation","norm","route") for b in ("resource","labor","duration","component")},
        "serviced_by":{(a,b) for a in ("equipment","system","component") for b in ("operation","norm","route")},
    }
    return kind=="references" or types in permitted.get(kind,())


def analyze_document(document, provider, *, budget, allowed=False, cancel=None, max_cells=200, max_bytes=24000,
                     deadline=None, release=None, progress=None):
    if allowed is not True:
        raise ValueError("Нет разрешения на внешнюю обработку документа")
    if not 1 <= max_cells <= 500 or not 1024 <= max_bytes <= 100000:
        raise ValueError("Недопустимый размер блока")
    cancel = cancel or Event()
    blocks, current, size, issues = [], [], 0, []
    sheet_ids={name:i for i,name in enumerate(document.sheets,1)}
    for sheet_name, sheet in document.sheets.items():
        for address, cell in sheet.cells.items():
            if deadline is not None and monotonic() >= deadline:
                raise AnalysisLimit("Обработка превысила допустимое время")
            if not cell.text or cell.formula is not None or cell.source_type == "e":
                continue
            if release is not None and (f"{sheet_ids[sheet_name]}:{address}" not in release or
                                        not _technical_cell(sheet,address,cell)):
                continue
            try:
                document.evidence(sheet_name,address,cell.text,0,len(cell.text))
            except ValueError:
                continue
            encoded = len(cell.text.encode("utf-8"))
            if encoded > max_bytes:
                issues.append(dict(code="CELL_TOO_LARGE",sheet=sheet_name,address=address))
                continue
            if release is None and current and (len(current)>=max_cells or size+encoded>max_bytes):
                blocks.append(current)
                current,size=[],0
            current.append((sheet_name,address,cell.text))
            size+=encoded
    contexts={}
    expanded=[]
    tables={}
    if release is not None:
        from .structure import compact,table_samples,expand_columns
        current,expanded=compact(document,current)
        for title,items in groupby(current,key=lambda x:x[0]):
            lines=list(items)
            table=table_samples(document,lines)
            if table and sum(map(len,table))<=max_cells and sum(
                    len(v.encode()) for part in table for _,_,v in part)<=max_bytes:
                header,examples=table
                blocks.append(header)
                tables[header[0][:2]]=lines
                contexts[header[0][:2]]={f"{sheet_ids[s]}:{a}":v for s,a,v in examples}
                continue
            for group,header in _regions(lines,max_cells,max_bytes):
                blocks.append(group)
                if header:
                    contexts[group[0][:2]]={f"{sheet_ids[s]}:{a}":value for s,a,value in header}
    elif current:
        blocks.append(current)
    nodes, relations = {}, {}
    finished = 0
    skipped = 0
    total=len(blocks)
    def report():
        if progress:
            progress(dict(finished=finished,total=total,skipped=skipped,
                          reused=getattr(provider,"reused_blocks",0),mapped=len(expanded)))
    report()
    while blocks:
        if deadline is not None and monotonic() >= deadline:
            if finished and release is not None:
                issues.append("ANALYSIS_LIMIT")
                break
            raise AnalysisLimit("Обработка превысила допустимое время")
        block = blocks.pop(0)
        if cancel.is_set():
            raise ValueError("Обработка отменена")
        anchors = {str(i):value for i,(_,_,value) in enumerate(block)}
        locations = {str(i):(sheet,address) for i,(sheet,address,_) in enumerate(block)}
        if release is not None:
            locations={f"{sheet_ids[s]}:{a}":(s,a) for s,a,_ in block}
            anchors={key:document.sheets[s].cells[a].text for key,(s,a) in locations.items()}
        try:
            context=contexts.get(block[0][:2])
            table=tables.get(block[0][:2])
            template=getattr(provider,"template",None) if table else None
            cached=None
            if template:
                # The key binds the entire allowed rectangle and its typed layout, not row values.
                layout=[(a,document.sheets[s].cells[a].source_type,
                         document.sheets[s].cells[a].number_format) for s,a,_ in table]
                identity=["column-map-v1",provider.settings.column_model or provider.settings.model,
                          anchors,layout,document.date_system,sorted(release)]
                key=sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
                cached=template(key)
            if cached:
                reply=Reply(total_tokens=1,claims=[Claim(anchor=a,quote=anchors[a],kind=k)
                            for a,k in cached.items() if a in anchors])
                provider.reused_blocks+=1
            else:
                reply = provider.analyze(anchors,allowed=True,budget=budget,cancel=cancel,
                                         **({"columns":True} if table else {}),
                                         **({"context":context} if context else {}))
        except ProviderError as error:
            if str(error)=="outcome_unknown":
                raise
            if release is not None and str(error) in ("invalid_response","output_limit") and (blocks or finished):
                # Quarantine this paid block, never resubmit it or hide it from the denominator.
                issues.append("EXTERNAL_BLOCK_FAILED")
                if str(error)=="output_limit":
                    issues.append("EXTERNAL_OUTPUT_LIMIT")
                skipped+=1
                report()
                continue
            if release is not None or str(error)!="invalid_response" or len(block)<=1:
                if finished and release is not None and str(error)!="cancelled":
                    issues.append("EXTERNAL_BLOCK_FAILED")
                    if str(error) in ("quota","unavailable","unsupported","authorization","model_denied"):
                        issues.append("EXTERNAL_BLOCK_"+str(error).upper())
                    blocks.insert(0,block)
                    break
                raise
            middle=len(block)//2
            blocks[0:0]=[block[:middle],block[middle:]]
            continue
        if cancel.is_set():
            raise ValueError("Обработка отменена")
        if table:
            inferred=expand_columns(document,table,locations,reply)
            if not inferred:
                issues.append("COLUMN_MAP_UNVERIFIED")
                skipped+=1
            else:
                if template and not cached:
                    template(key,{claim.anchor:claim.kind for claim in reply.claims})
                expanded.extend(inferred)
                finished+=1
            report()
            continue
        if reply.rejected:
            issues.append(dict(code="UNVERIFIED_EVIDENCE",count=reply.rejected))
        block_nodes=build_ir(document,locations,reply.claims)
        for node in block_nodes:
            nodes[node["id"]]=node
        by_evidence={}
        for node in block_nodes:
            evidence=node["evidence"]
            key=(evidence["sheet"],evidence["address"],evidence["text"])
            by_evidence.setdefault(key,[]).append(node["id"])
        for relation in reply.relations:
            source=locations.get(relation.source_anchor)
            target=locations.get(relation.target_anchor)
            left=by_evidence.get((*source,relation.source_quote),[]) if source else []
            right=by_evidence.get((*target,relation.target_quote),[]) if target else []
            if len(left)!=1 or len(right)!=1 or left==right:
                if release is not None:
                    issues.append("AMBIGUOUS_RELATION")
                    continue
                raise ValueError("Связь не подтверждена двумя уникальными свидетельствами")
            types=(nodes[left[0]]["kind"],nodes[right[0]]["kind"])
            if not permitted_relation(relation.kind,types):
                issues.append("RELATION_TYPE_CONFLICT")
                continue
            payload=dict(source_id=left[0],target_id=right[0],kind=relation.kind,status="review")
            key=sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            relations[key]=dict(id=key,**payload)
        finished += 1
        report()
    for node in expanded:
        nodes[node["id"]]=node
    return dict(nodes=[nodes[key] for key in sorted(nodes)],relations=[relations[key] for key in sorted(relations)],issues=issues,
                blocks_total=finished+skipped+len(blocks),blocks_finished=finished,mapped=len(expanded))
