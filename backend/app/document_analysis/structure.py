"""Compile literal headers into review-only column rules, never cache workbook facts."""
from collections import defaultdict
from functools import lru_cache
import re

from .extract import _coord
from .gigachat import Claim
from .ir import build_ir


_HEADERS = {
    "наименование операции":"operation", "наименование работ":"operation",
    "периодичность":"periodicity", "вид то":"norm", "время на опер. ч":"duration",
    "трудозатраты":"labor", "дата начала":"date", "начало":"start",
    "конец на след. день":"end", "фонд то, ч":"fund",
}
_PATTERNS = {
    "operation":r"(?=.*[A-Za-zА-Яа-яЁё]).{2,512}",
    "periodicity":r"\d+/\s*(?:сутки|мес|год|нед|кв|квар)",
    "duration":r"\d+(?:[.,]\d+)?",
    "labor":r"\d+(?:[.,]\d+)?\s*чел\.-(?:ч|мин)",
    "norm":r"ТО[1-9]\d?",
    "mark":r"(?:день(?:\s+ночь)?|ночь|ТО[1-9]\d?)",
    "date":r"\d{5}|\d{2}\.\d{2}\.\d{4}",
    "start":r"(?:[01]\d|2[0-3]):[0-5]\d",
    "end":r"(?:[01]\d|2[0-3]):[0-5]\d",
}


@lru_cache(maxsize=128)
def _compile(columns):
    # Only allowlisted roles and column indices enter this process-wide cache.
    roles={role for _,role in columns}
    if len(roles)!=len(columns):
        return ()
    if {"date","start","end","fund"}<=roles:
        return tuple((x,k) for x,k in columns if k in ("date","start","end"))
    if "operation" in roles and roles & {"periodicity","duration","labor"}:
        return tuple((x,k) for x,k in columns if k in ("operation","periodicity","duration","labor","norm"))
    return ()


def compact(document,cells):
    """Keep headers, examples and exceptions for AI. Expand only verified literals locally."""
    released={(s,a) for s,a,_ in cells}
    mapped={}
    keep=set()
    for title,sheet in document.sheets.items():
        rows=defaultdict(dict)
        formulas=set()
        for address,cell in sheet.cells.items():
            if cell.formula is not None:
                formulas.add(_coord(address))
            if cell.text.strip():
                col,row=_coord(address)
                rows[row][col]=(address,cell.text)
        merged=set(sheet.merges.values())
        rules={}
        previous=0
        samples=set()
        for row,line in sorted(rows.items()):
            if row!=previous+1:
                rules={}
            previous=row
            headers=[(x,_HEADERS[v.strip().casefold()]) for x,(_,v) in line.items()
                     if v.strip().casefold() in _HEADERS]
            if headers:
                rules=dict(_compile(tuple(sorted(headers)))) if all(
                    (title,line[x][0]) in released for x,_ in headers) else {}
                samples=set()
                header=row
                continue
            if not rules:
                continue
            if row==header+1 and "operation" in rules.values():
                days=sorted((x,v.strip()) for x,(a,v) in line.items()
                            if x>max(rules) and (title,a) in released and v.strip().isdigit())
                if 28<=len(days)<=31 and all(x==days[0][0]+i and v==str(i+1)
                                              for i,(x,v) in enumerate(days)):
                    rules.update({x:"mark" for x,_ in days})
                    continue
            # Section captions and lone text are not operations.
            if not any(k!="operation" and x in line and re.fullmatch(_PATTERNS[k],line[x][1].strip(),re.I)
                       and (title,line[x][0]) in released for x,k in rules.items()):
                # A caption or new unrecognised heading ends a table. A merged calendar
                # section label may continue a verified day axis, never a new header row.
                caption=("mark" in rules.values() and len(line)==1 and next(iter(line.values()))[0] in merged)
                exception=any(x in rules and (title,a) in released and v.strip().casefold() in
                              {"уточнить","нет данных","не указано"} for x,(a,v) in line.items())
                formula=any(k!="operation" and (x,row) in formulas for x,k in rules.items())
                if not caption and not exception and not formula and (len(line)==1 or all(re.search(r"[a-zа-я]",v,re.I) for _,v in line.values())):
                    rules={}
                continue
            for x,(address,value) in line.items():
                kind=rules.get(x)
                if not kind or (title,address) not in released or address in merged:
                    continue
                if not re.fullmatch(_PATTERNS[kind],value.strip(),re.I):
                    continue
                category="shift" if kind in ("date","start","end") else kind
                sample=(kind,value.strip() if kind in ("mark","norm","periodicity") else "")
                if sample not in samples:
                    keep.add((title,address))
                    samples.add(sample)
                mapped[title,address]=(category,value,header)
    if len(mapped)<32:
        return cells,[]
    nodes=[]
    for (title,address),(kind,value,header) in mapped.items():
        node,=build_ir(document,{"cell":(title,address)},[Claim(anchor="cell",kind=kind,quote=value)])
        node["column_rule"]=dict(header_row=header,version=1)
        nodes.append(node)
    return [item for item in cells if item[:2] not in mapped or item[:2] in keep],nodes


def table_samples(document,cells):
    """Accept only one fully released, contiguous rectangular operation table."""
    if len(cells)<64 or len({s for s,_,_ in cells})!=1:
        return None
    sheet=document.sheets[cells[0][0]]
    if sheet.merges or len(cells)!=sum(bool(c.text) for c in sheet.cells.values()):
        return None
    rows=defaultdict(list)
    for item in cells:
        col,row=_coord(item[1])
        rows[row].append((col,item))
    indices=sorted(rows)
    if len(indices)<16 or indices[-1]-indices[0]+1!=len(indices):
        return None
    matrix=[sorted(rows[i]) for i in indices]
    columns=[x for x,_ in matrix[0]]
    if not 2<=len(columns)<=8 or any([x for x,_ in line]!=columns for line in matrix):
        return None
    header=[item for _,item in matrix[0]]
    if len({v.strip().casefold() for _,_,v in header})!=len(header) or any(
            not re.search("[а-яА-Яa-zA-Z]",v) for _,_,v in header):
        return None
    # Never sample a registry or mixed price list as an operation schedule.
    if not any(all(re.fullmatch(_PATTERNS["periodicity"],line[i][1][2].strip(),re.I)
                   for line in matrix[1:]) for i in range(len(columns))):
        return None
    examples=[item for line in (matrix[1],matrix[len(matrix)//2],matrix[-1]) for _,item in line]
    return header,examples


def expand_columns(document,cells,locations,reply):
    """No model-authored expressions. A partial or inconsistent map is not applied."""
    if reply.rejected or reply.relations or len(reply.claims)!=len(locations):
        return []
    rules={}
    for claim in reply.claims:
        if claim.anchor not in locations or claim.kind not in ("operation","periodicity","labor","duration","norm"):
            return []
        title,address=locations[claim.anchor]
        if claim.quote!=document.sheets[title].cells[address].text:
            return []
        x,header=_coord(address)
        rules[x]=claim.kind
    if len(set(rules.values()))!=len(locations) or not {"operation","periodicity"}<=set(rules.values()):
        return []
    nodes=[]
    for title,address,value in cells:
        x,row=_coord(address)
        if row==header:
            continue
        kind=rules[x]
        if not re.fullmatch(_PATTERNS[kind],value.strip(),re.I):
            return []
        node,=build_ir(document,{"cell":(title,address)},[Claim(anchor="cell",quote=value,kind=kind)])
        node["column_rule"]=dict(header_row=header,version=1,provider="gigachat")
        nodes.append(node)
    return nodes
