"""Three independent synthetic sources; no live model or operational database."""
from hashlib import sha256
from io import BytesIO
from itertools import permutations
import json
from uuid import uuid4

from openpyxl import Workbook
import pytest
from sqlalchemy import text

from tests.backend.test_document_analysis_api import BASE,MIME
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


@pytest.mark.parametrize("order",list(permutations(["price","spec","registry"])))
def test_material_evidence_converges_without_installation(registration,monkeypatch,order):
    from app.integration import document_worker as worker
    from app.document_analysis.gigachat import Claim,Reply
    _,engine,admin,ids=registration
    equipment=uuid4()
    with engine.begin() as conn:
        system=conn.scalar(text("SELECT code FROM engineering_systems WHERE site_id=:site AND system_id=:system"),ids)
        conn.execute(text("""INSERT INTO equipment(equipment_id,site_id,system_id,asset_code,name)
            VALUES (:id,:site,:system,'B-7','TEST ONLY')"""),dict(ids,id=equipment))
    class AI:
        reused_blocks=0
        def __init__(self,settings):self.settings=settings
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def interpret(self,anchors,**kwargs):
            from app.document_analysis.engineering import EngineeringDocument
            kinds={"F-01":"item_code","M":"modification","шт":"unit","240.50":"price",
                   "250.00":"price","RUB":"currency","B-7":"equipment"}
            return EngineeringDocument(entities=[dict(id="m"+k.split(":")[1],anchor=k,quote=v,kind=kinds[v],fields=[])
                for k,v in anchors.items() if v in kinds],relations=[],rules=[],ambiguities=[]),"a"*64
    monkeypatch.setattr(worker,"GigaChat",AI)
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    rows={"price":["F-01","M","шт","240.50","RUB"],"spec":["F-01","M","шт","B-7"],
          "registry":[system,"B-7","TEST ONLY"],"conflict":["F-01","M","шт","250.00","RUB"]}
    paths={}
    for name in (*order,"conflict"):
        book=Workbook()
        book.active.append(["Код системы","Инвентарный номер","Название"] if name=="registry" else
            ["Артикул","Модификация","Единица","Инвентарный номер" if name=="spec" else "Цена","Валюта"])
        book.active.append(rows[name])
        stream=BytesIO()
        book.save(stream)
        data=stream.getvalue()
        scope={sha256(data).hexdigest():{"technical":[f"1:{c}{i}" for c in "ABCDE" for i in (1,2)]}}
        monkeypatch.setenv("DOCUMENT_AI_RELEASES",json.dumps({str(ids["site"]):scope}))
        result=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                                files={"file":(name+".xlsx",data,MIME)})
        assert result.status_code==202
        paths[name]=BASE+"/"+result.json()["items"][0]["analysis_id"]+"/candidates"
        if name=="conflict":
            previous=admin.chief.get(paths["spec"]).json()["items"]
            pending,=[n["material"] for n in previous if n["kind"]=="item_code"]
            assert pending["state"]=="waiting" and pending["price"] is None
            with engine.begin() as conn:
                conn.execute(text("""UPDATE workbook_analysis_runs SET state='failed',error_code='TEST_FAILURE'
                    WHERE site_id=:site AND state='queued'"""),ids)
            previous=admin.chief.get(paths["spec"]).json()["items"]
            blocked,=[n["material"] for n in previous if n["kind"]=="item_code"]
            assert blocked["state"]=="waiting" and blocked["price"] is None
            with engine.begin() as conn:
                conn.execute(text("""UPDATE workbook_analysis_runs SET state='queued',error_code=NULL
                    WHERE site_id=:site AND error_code='TEST_FAILURE'"""),ids)
        assert worker.process(engine,worker.claim(engine,site_id=ids["site"]))
        if "spec" in paths:
            nodes=admin.chief.get(paths["spec"]).json()["items"]
            material,=[n["material"] for n in nodes if n["kind"]=="item_code"]
            if name=="conflict":
                assert material["state"]=="conflict" and material["price"] is None
            elif len(paths)<3:
                assert material["state"]=="waiting"
            else:
                assert material["state"]=="matched" and material["equipment_id"]==str(equipment)
                assert material["price"]=="240.50" and material["currency"]=="RUB"
                assert material["price_analysis_id"] in paths["price"]
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM equipment_components WHERE equipment_id=:id"),dict(id=equipment))
