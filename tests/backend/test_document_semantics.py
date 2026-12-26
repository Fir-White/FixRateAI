"""The AI is a read-only interpreter; evidence is verified locally."""
from hashlib import sha256

import pytest

from app.document_analysis.extract import extract
from app.document_analysis.gigachat import Claim, Reply
from tests.backend.test_document_extraction import source


def test_unfamiliar_table_uses_bounded_header_map_without_copying_samples():
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.semantics import analyze_document
    book=Workbook()
    book.active.append(["Что проверить","Как часто"])
    for i in range(80):
        book.active.append([f"Check {i}","1/год"])
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    calls=[]
    class Provider:
        def analyze(self,anchors,**kw):
            calls.append((anchors,kw))
            return Reply(total_tokens=10,claims=[Claim(anchor=k,quote=v,kind=kind)
                         for (k,v),kind in zip(anchors.items(),["operation","periodicity"])])
    result=analyze_document(doc,Provider(),allowed=True,budget=None,
                            release={f"1:{c}{i}" for c in "AB" for i in range(1,82)})
    assert len(calls)==1 and calls[0][1].get("columns") and len(calls[0][0])==2
    assert len(result["nodes"])==160 and result["mapped"]==160
    assert any(n["value"]=="Check 56" and n["evidence"]["address"]=="A58" for n in result["nodes"])


def test_mixed_headers_reset_rules_and_invalid_time_stays_unmapped():
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.semantics import analyze_document
    book=Workbook()
    s=book.active
    s.append(["Наименование работ","Периодичность"])
    for n in range(16):
        s.append([f"Проверка {n}","1/год"])
    s.append(["Дата начала","Начало","Конец на след. день","Фонд ТО, ч"])
    s.append(["15.12.2026","20:00","08:00",12])
    s.append(["16.12.2026","24:00","08:00",12])
    s.append(["Наименование работ","Периодичность","Наименование операции"])
    s.append(["Осмотр","1/год"])
    s.append(["Наименование операции","Периодичность"])
    s.append(["Гарантия"])
    s.append(["Устройство","Срок"])
    s.append(["Насос","1/год"])
    s.append(["Наименование операции","Периодичность"])
    s.append(["Устройство","Срок 2027"])
    s.append(["Насос","1/год"])
    output=BytesIO()
    book.save(output)
    data=output.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    seen=set()
    class Provider:
        def analyze(self,anchors,**kw):
            seen.update(anchors)
            return Reply(claims=[],total_tokens=1)
    r=analyze_document(doc,Provider(),budget=None,allowed=True,release={f"1:{a}" for a in doc.sheets["Sheet"].cells})
    assert r["mapped"]==37 and {"1:B20","1:D19","1:D20","1:A22","1:B22"}<=seen
    assert {"1:A26","1:B26"}<=seen
    assert {"1:A29","1:B29"}<=seen
    assert {n["evidence"]["address"] for n in r["nodes"] if n["kind"]=="shift"}=={"A19","B19","C19","A20","C20"}


def test_structural_map_expands_only_current_released_cells():
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.semantics import analyze_document
    book=Workbook()
    sheet=book.active
    sheet.append(["Наименование операции","Периодичность","Сотрудник"])
    for n in range(100):
        sheet.append([f"Inspect {n}","1/мес","private"])
    sheet["B15"]="=1+1"
    sheet["B27"]="уточнить"
    release={f"1:{col}{i}" for col in "AB" for i in range(1,102)}-{"1:A16"}
    calls=[]
    class Provider:
        def analyze(self,anchors,**kwargs):
            calls.append(anchors)
            return Reply(claims=[],total_tokens=10)
    def analyze():
        stream=BytesIO()
        book.save(stream)
        data=stream.getvalue()
        doc=extract(data,expected_sha256=sha256(data).hexdigest())
        return analyze_document(doc,Provider(),budget=None,allowed=True,release=release)
    result=analyze()
    assert len(calls)==1 and len(calls[0])<12 and "1:B27" in calls[0]
    assert "1:A16" not in calls[0] and "1:B15" not in calls[0]
    # A15 and A27 lack a literal frequency; keep both for semantic review.
    assert {"1:A15","1:A27"}<=calls[0].keys()
    assert result["mapped"]==195
    sheet["A50"]="Updated"
    revised=analyze()
    assert calls[0]==calls[1]
    node,=[n for n in revised["nodes"] if n["evidence"]["address"]=="A50"]
    assert node["value"]=="Updated" and node["status"]=="review"
    assert not any(n["evidence"]["address"] in ("A16","B15","B27") for n in revised["nodes"])
    sheet["B1"]="Неизвестно"
    assert analyze()["mapped"]==0


def test_external_regions_keep_rows_and_repeat_only_released_header_context():
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.semantics import analyze_document
    book=Workbook()
    sheet=book.active
    sheet.append(["Наименование работ","Периодичность","Сотрудник"])
    for i in range(4):
        sheet.append([f"Test {i}","ежемесячно","private"])
    sheet.append(["Наименование работ","Трудозатраты","Сотрудник"])
    sheet.append(["Inspect","1 ч","private"])
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    release={f"1:{col}{i}" for col in "AB" for i in range(1,8)}
    calls=[]
    class Provider:
        def analyze(self,anchors,**kwargs):
            calls.append((set(anchors),set(kwargs.get("context",{}))))
            return Reply(claims=[],total_tokens=10)
    analyze_document(doc,Provider(),budget=object(),allowed=True,max_cells=5,release=release)
    assert calls==[
        ({"1:A1","1:B1","1:A2","1:B2"},set()),
        ({"1:A3","1:B3"},{"1:A1","1:B1"}),
        ({"1:A4","1:B4"},{"1:A1","1:B1"}),
        ({"1:A5","1:B5"},{"1:A1","1:B1"}),
        ({"1:A6","1:B6","1:A7","1:B7"},set())]


def test_sparse_preamble_does_not_cost_separate_requests():
    from app.document_analysis.semantics import _regions
    cells=[("Sheet","A1","Schedule"),("Sheet","H3","Month"),
           ("Sheet","A4","Наименование работ"),("Sheet","B4","Периодичность"),
           ("Sheet","A5","Test"),("Sheet","B5","Week")]
    assert list(_regions(cells,10,1024))==[(cells,[])]


def test_semantic_blocks_have_shared_budget_and_exact_provenance():
    from app.document_analysis.semantics import analyze_document
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    calls=[]
    class Provider:
        def analyze(self, anchors, *, allowed, budget, cancel):
            calls.append((anchors,budget))
            claims=[Claim(anchor=key,quote="Насос",kind="equipment")
                    for key,value in anchors.items() if "Насос" in value]
            return Reply(claims=claims,total_tokens=20)
    output=analyze_document(doc,Provider(),budget=object(),allowed=True,max_cells=1)
    assert len(calls)>=2 and all(call[1] is calls[0][1] for call in calls)
    assert output["nodes"][0]["status"]=="review"
    assert output["nodes"][0]["evidence"]["address"]=="B2"
    assert output["nodes"][0]["evidence"]["sha256"]==doc.sha256
    assert not any("1+1" in str(call[0]) for call in calls)


def test_semantic_analysis_requires_explicit_permission_before_provider():
    from app.document_analysis.semantics import analyze_document
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    class Provider:
        def analyze(self,*args,**kwargs):
            pytest.fail("provider must not be called")
    with pytest.raises(ValueError,match="разреш"):
        analyze_document(doc,Provider(),budget=object(),allowed=False)


def test_late_cancellation_discards_last_semantic_result():
    from threading import Event
    from app.document_analysis.semantics import analyze_document
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    cancel=Event()
    class Provider:
        def analyze(self,anchors,**kwargs):
            cancel.set()
            return Reply(claims=[],total_tokens=20)
    with pytest.raises(ValueError,match="отмен"):
        analyze_document(doc,Provider(),budget=object(),allowed=True,cancel=cancel)


def test_local_mode_finds_explicit_labels_without_network_or_autowrites():
    from app.document_analysis.semantics import analyze_local
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    result=analyze_local(doc)
    equipment=[node for node in result["nodes"] if node["kind"]=="equipment"]
    assert any(node["value"]=="Насос" and node["evidence"]["address"]=="B2" for node in equipment)
    assert all(node["status"]=="review" and not node.get("automatic_effect") for node in result["nodes"])
    assert result["provider"]=="local" and result["coverage"]=="partial"


def test_large_invalid_provider_block_is_split_without_dropping_cells():
    from app.document_analysis.semantics import analyze_document
    from app.document_analysis.gigachat import ProviderError
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    observed=[]
    class Provider:
        def analyze(self,anchors,**kwargs):
            if len(anchors)>1:raise ProviderError("invalid_response")
            observed.extend(anchors.values())
            return Reply(claims=[],total_tokens=10)
    result=analyze_document(doc,Provider(),budget=object(),allowed=True)
    assert "Насос\nП-1" in observed and "2,50" in observed
    assert result["blocks_finished"]==result["blocks_total"]==len(observed)


def test_relations_require_two_existing_evidence_backed_candidates():
    from app.document_analysis.semantics import analyze_document
    from app.document_analysis.gigachat import Relation
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    class Provider:
        def analyze(self,anchors,**kwargs):
            by_value={v:k for k,v in anchors.items()}
            return Reply(claims=[Claim(anchor=by_value["Насос\nП-1"],quote="Насос",kind="equipment"),
                                 Claim(anchor=by_value["2,50"],quote="2,50",kind="price")],
                         relations=[Relation(source_anchor=by_value["Насос\nП-1"],source_quote="Насос",
                           target_anchor=by_value["2,50"],target_quote="2,50",kind="references")],total_tokens=30)
    result=analyze_document(doc,Provider(),budget=object(),allowed=True)
    assert len(result["relations"])==1
    relation=result["relations"][0]
    assert relation["status"]=="review"
    assert {relation["source_id"],relation["target_id"]}=={node["id"] for node in result["nodes"]}


def test_overall_local_time_limit_is_explicit(monkeypatch):
    from app.document_analysis import semantics
    data=source()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    values=iter([0,100])
    monkeypatch.setattr(semantics,"monotonic",lambda:next(values,100))
    with pytest.raises(semantics.AnalysisLimit):
        semantics.analyze_local(doc)


@pytest.mark.parametrize("bad_block",[1,2])
def test_paid_invalid_block_is_not_resent_or_reported_as_finished(bad_block):
    from io import BytesIO
    from openpyxl import Workbook
    from app.document_analysis.gigachat import ProviderError
    from app.document_analysis.semantics import analyze_document
    book=Workbook()
    book.active.append(["A","B","C","D"])
    buffer=BytesIO()
    book.save(buffer)
    doc=extract(buffer.getvalue(),expected_sha256=sha256(buffer.getvalue()).hexdigest())
    calls=[]
    class AI:
        def analyze(self,anchors,**_):
            calls.append(tuple(anchors))
            if len(calls)==bad_block:
                raise ProviderError("invalid_response")
            key=next(iter(anchors))
            return Reply(claims=[Claim(anchor=key,quote=anchors[key],kind="equipment")],total_tokens=25)
    result=analyze_document(doc,AI(),budget=object(),allowed=True,max_cells=2,
                            release={"1:A1","1:B1","1:C1","1:D1"})
    assert calls==[("1:A1","1:B1"),("1:C1","1:D1")]
    assert result["blocks_total"]==2 and result["blocks_finished"]==1
    assert result["nodes"][0]["value"]==("C" if bad_block==1 else "A")
    assert result["issues"]==["EXTERNAL_BLOCK_FAILED"]
