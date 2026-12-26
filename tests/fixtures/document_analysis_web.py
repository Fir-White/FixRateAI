"""Synthetic documents and an in-process, network-free GigaChat HTTP transport."""
from hashlib import sha256
from io import BytesIO
import json
import os
from time import time

import httpx
from openpyxl import Workbook
from sqlalchemy import text


def prepare(engine, root):
    from app.integration.demo import demo_id
    with engine.connect() as conn:
        code,asset,name=conn.execute(text("""SELECT s.code,e.asset_code,e.name FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE e.equipment_id=:id"""),
            {"id":demo_id("planning-equipment")}).one()
    policy={}
    paths=[]
    for title,headers,values in (
        ("spec",["Артикул","Модификация","Единица","Инвентарный номер"],["F-01","M","шт",asset]),
        ("price",["Артикул","Модификация","Единица","Цена","Валюта"],["F-01","M","шт","240.50","RUB"]),
        ("registry",["Код системы","Инвентарный номер","Название","Происхождение"],[code,asset,name,"synthetic_demo"]),
    ):
        book=Workbook()
        book.active.append(headers)
        book.active.append(values)
        stream=BytesIO()
        book.save(stream)
        data=stream.getvalue()
        path=root/(title+".xlsx")
        path.write_bytes(data)
        paths.append(str(path))
        policy[sha256(data).hexdigest()]={"technical":[f"1:{c}{i}" for c in "ABCDE" for i in (1,2)]}
    return json.dumps(paths),json.dumps({str(demo_id("site")):policy})


def install_mock():
    from dataclasses import replace
    from types import SimpleNamespace
    from app.integration import document_worker
    from app.document_analysis.gigachat import GigaChat
    if not os.environ["DATABASE_URL"].endswith("/fixrate_test_browser"):
        raise RuntimeError("Only the disposable browser database is supported")
    def reply(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200,json=dict(access_token="fixture",expires_at=int(time()+3600)*1000))
        if request.url.path.endswith("/models"):
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        body=json.loads(request.content)
        anchors=json.loads(body["messages"][1]["content"])
        kinds={"F-01":"item_code","M":"modification","шт":"unit","DEMO-PIPELINE":"equipment",
               "240.50":"price","RUB":"currency"}
        entities=[dict(id=k.split(":")[1],anchor=k,quote=v,kind=kinds[v],fields=[]) for k,v in anchors.items() if v in kinds]
        content=json.dumps(dict(entities=entities,relations=[],rules=[],ambiguities=[]))
        return httpx.Response(200,json=dict(usage=dict(total_tokens=100),choices=[
            dict(finish_reason="stop",message=dict(content=content))]))
    document_worker.GigaChat=lambda settings:GigaChat(settings,transport=httpx.MockTransport(reply))
    os.environ.update(GIGACHAT_CREDENTIALS="fixture-only",GIGACHAT_MODEL="GigaChat-2-Max",
                      DOCUMENT_AI_PROVIDER="gigachat",DOCUMENT_AI_RELEASES=os.environ["FIXRATE_DI_TEST_RELEASES"])
    # Only the injected in-memory transport can consume these test settings.
    settings=document_worker.RuntimeSettings.from_environment().document_ai
    document_worker.RuntimeSettings=SimpleNamespace(from_environment=lambda:SimpleNamespace(
        document_ai=replace(settings,local_only=False)))
    from app.integration import document_analyses
    document_analyses.RuntimeSettings=document_worker.RuntimeSettings


def verify_database(engine):
    from app.integration.demo import demo_id
    with engine.connect() as conn:
        row=conn.execute(text("""
            SELECT count(*) AS runs,count(DISTINCT r.source_sha256) AS unique_sources,
                count(*) FILTER (WHERE r.manifest->>'provider'='gigachat'
                    AND r.manifest->>'external_requests'='1' AND r.external_consent) AS generations,
                (SELECT count(*) FROM source_workbook_equipment l WHERE l.site_id=:site
                    AND l.equipment_id=:asset AND l.row_number=2) AS links,
                (SELECT count(*) FROM audit_events a WHERE a.site_id=:site
                    AND a.action='link_document_evidence' AND a.after_snapshot->'evidence'->>'address'='B2'
                    AND a.after_snapshot->>'equipment_id'=CAST(:asset AS text)) AS audited,
                (SELECT count(*) FROM document_decisions d WHERE d.site_id=:site
                    AND d.equipment_id=:asset) AS confirmations
            FROM workbook_analysis_runs r WHERE r.site_id=:site
        """),dict(site=demo_id("site"),asset=demo_id("planning-equipment"))).mappings().one()
    expected=dict(runs=6,unique_sources=3,generations=3,links=1,audited=1,confirmations=2)
    if dict(row)!=expected:
        raise AssertionError(f"DI PostgreSQL evidence mismatch: {dict(row)}")
    return dict(row)
