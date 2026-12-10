"""Verify exact informational links without generating operations from marks."""
from collections import defaultdict
from hashlib import sha256
import json
import re
from time import monotonic

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import text

from app.catalog_excel import check_workbook_deadline
from app.schemas.portfolio import WorkbookEvidenceClaim, WorkbookEvidenceFact
from app.schemas.workbook_preparation import PreparationManualMapping
from .workbook_preparation_source import inspect_mark_evidence
from .workbooks import read_version, require_editor


def frozen_evidence(claims, facts, roots):
    key = lambda item: (item.book_id, item.version, item.sheet, item.address)
    regulations = {row.occurrence_id: row for row in roots if row.source_kind == "regulation"}
    try:
        parsed_claims = [WorkbookEvidenceClaim.model_validate(row) for row in claims]
        parsed_facts = [WorkbookEvidenceFact.model_validate(row) for row in facts]
        by_address = {key(fact): fact for fact in parsed_facts}
        if (len(by_address) == len(parsed_facts) == len(parsed_claims)
                and len({key(claim) for claim in parsed_claims}) == len(parsed_claims)
                and all(claim.requirement_id in regulations and key(claim) in by_address
                        and claim == WorkbookEvidenceClaim.model_validate(
                            by_address[key(claim)].model_dump(include=set(WorkbookEvidenceClaim.model_fields)))
                        and by_address[key(claim)].normative_source_date == regulations[claim.requirement_id].source_date
                        and by_address[key(claim)].normative_execution_slot == regulations[claim.requirement_id].execution_slot
                        for claim in parsed_claims)):
            return {key(fact): raw for fact, raw in zip(parsed_facts, facts)}
    except ValidationError:
        pass
    raise HTTPException(422, 'Сохранённые ссылки Excel не соответствуют составу и подтверждённым отметкам')


def verify_frozen_evidence(v, *, claims, facts, roots, source):
    frozen_evidence(claims, facts, roots)
    if not claims and not facts:
        return
    verified = verify_evidence(v, [WorkbookEvidenceClaim.model_validate(row) for row in claims],
                               source, {str(root.occurrence_id) for root in roots})
    def comparable(rows):
        return {(fact.book_id, fact.version, fact.sheet, fact.address):
            fact.model_dump(mode="json", exclude={"confirmed_by"})
            for fact in (WorkbookEvidenceFact.model_validate(row) for row in rows)}
    if comparable(verified) != comparable(facts):
        raise HTTPException(409, 'Сохранённые отметки Excel изменились. Повторите сверку.')


def verify_evidence(v, claims, source, root_ids):
    require_editor(v)
    deadline=monotonic()+10
    requirements={row['requirement_id']:row for row in source['requirements'] if row['source_kind']=='regulation'
                  and row['requirement_id'] in root_ids}
    rule_by_binding={str(row['binding']['binding_id']):row for row in source['facts'].get('bindings',[])}
    grouped=defaultdict(list)
    selectors=[]
    for claim in claims:
        col,row=re.fullmatch(r'([A-Z]+)(\d+)',claim.address).groups()
        if len(col)==3 and col>'XFD' or int(row)>1_048_576:
            raise HTTPException(422,'Адрес отметки вне границ XLSX.')
        selectors.append(dict(book=claim.book_id,version=claim.version,sheet=claim.sheet,row=int(row),revision=claim.link_revision))
        grouped[claim.book_id,claim.version].append((claim,int(row)))
    rows=v.session.execute(text("""SELECT l.* FROM jsonb_to_recordset(CAST(:selectors AS jsonb))
        AS q(book uuid,version int,sheet text,row int,revision int) JOIN source_workbook_row_links l
        ON (l.site_id,l.book_id,l.version,l.sheet,l.source_row,l.revision)=(:site,q.book,q.version,q.sheet,q.row,q.revision)
        WHERE NOT EXISTS (SELECT 1 FROM source_workbook_row_links n WHERE
           (n.site_id,n.book_id,n.version,n.sheet,n.source_row,n.supersedes_revision)=
           (l.site_id,l.book_id,l.version,l.sheet,l.source_row,l.revision))
    """),dict(site=v.principal.site_id,selectors=json.dumps(jsonable_encoder(selectors)))).mappings()
    links={(row['book_id'],row['version'],row['sheet'],row['source_row'],row['revision']):row for row in rows}

    evidence=[]
    for (book_id,version),group in sorted(grouped.items()):
        book=read_version(v,book_id,version,include_content=True)
        if book['document_type']!='maintenance_schedule':
            raise HTTPException(409,'Выбранная книга больше не является исходным графиком.')
        payload=bytes(book['content'])
        checksum=sha256(payload).hexdigest()
        by_sheet=defaultdict(dict)
        for claim,row in group:
            link=links.get((book_id,version,claim.sheet,row,claim.link_revision))
            if not link or claim.source_sha256!=checksum or checksum!=book['sha256'] or checksum!=link['source_sha256']:
                raise HTTPException(409,'Версия книги или связь строки изменилась. Повторите сверку.')
            requirement=requirements.get(str(claim.requirement_id))
            if not requirement:
                raise HTTPException(422,'Выберите новое регламентное обязательство из полного состава черновика.')
            binding=rule_by_binding[requirement['binding_id']]
            if (str(link['binding_id'])!=requirement['binding_id']
                or str(link['maintenance_rule_id'])!=requirement['rule_id']
                or str(link['regulation_edition_id'])!=requirement['regulation_id']
                or str(link['equipment_id']) not in requirement['equipment_ids']
                or str(link['operation_template_id'])!=str(binding['operation']['operation_template_id'])
                or link['binding_revision']!=binding['binding']['revision']):
                raise HTTPException(409,'Связь строки и обязательство относятся к разным привязкам или редакциям.')
            manual=link['provenance'].get('manual')
            by_sheet[claim.sheet,json.dumps(manual,sort_keys=True)][
                link['header_row'],row,link['address'],claim.address]=claim
        for (sheet,manual_json),requested in by_sheet.items():
            try:
                check_workbook_deadline(deadline)
                raw=json.loads(manual_json)
                mapping=PreparationManualMapping.model_validate(raw) if raw is not None else None
                facts=inspect_mark_evidence(payload,sheet=sheet,manual=mapping,coordinates=requested,deadline=deadline)
                check_workbook_deadline(deadline)
            except ValueError as error:
                raise HTTPException(422,str(error)) from None
            for key,claim in requested.items():
                fact=facts.get(key)
                if fact is None:
                    raise HTTPException(422,f'{claim.address}: нужна видимая однозначная текстовая отметка ТО1–ТО3.')
                requirement=requirements[str(claim.requirement_id)]
                parameters=rule_by_binding[requirement['binding_id']]['rule']['schedule_parameters']
                slot=dict(normative_execution_slot=requirement.get('execution_slot',1)) if parameters.get('executions_per_day',1)>1 else {}
                evidence.append(dict(claim.model_dump(),book_name=book['filename'],anchor_address=key[2],
                                      confirmed_by=v.principal.user_id,normative_title=requirement['title'],
                                      normative_source_date=requirement['source_date'],normative_due_date=requirement['due_date'],**slot,**fact))
    return jsonable_encoder(sorted(evidence,key=lambda item:(item['book_id'],item['version'],item['sheet'],item['address'])))
