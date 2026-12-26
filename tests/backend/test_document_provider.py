"""The transport is synthetic. Do not use real credentials or external requests."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest


@pytest.fixture
def settings(monkeypatch):
    from app.config import RuntimeSettings
    for key in ("DOCUMENT_AI_PROVIDER", "GIGACHAT_SCOPE", "GIGACHAT_MODEL", "GIGACHAT_BASE_URL",
                "GIGACHAT_CA_BUNDLE_FILE", "GIGACHAT_VERIFY_SSL_CERTS", "FIXRATE_LLM_LOCAL_ONLY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "fixture-only")
    return RuntimeSettings.from_environment().document_ai


@pytest.mark.parametrize("name,value", [
    ("GIGACHAT_VERIFY_SSL_CERTS", "false"), ("GIGACHAT_BASE_URL", "https://other.invalid/v1"),
    ("GIGACHAT_TIMEOUT", "nan"), ("DOCUMENT_AI_MAX_CONCURRENCY", "0"), ("GIGACHAT_MAX_RETRIES", "-1"),
])
def test_invalid_options_fail_closed(settings, monkeypatch, name, value):
    from app.config import RuntimeSettings
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        RuntimeSettings.from_environment()


def test_no_network_on_init_or_without_permission(settings):
    from app.document_analysis.gigachat import GigaChat, ProviderError
    assert "fixture-only" not in repr(settings)
    with GigaChat(settings, transport=httpx.MockTransport(lambda _: pytest.fail("external call"))) as client:
        with pytest.raises(ProviderError, match="forbidden"):
            client.analyze({"a": "Насос"}, allowed=False)
        cancelled = Event()
        cancelled.set()
        with pytest.raises(ProviderError, match="cancelled"):
            client.analyze({"a": "Насос"}, allowed=True, cancel=cancelled)


def test_header_model_routing_and_explicit_retry_after(settings,monkeypatch):
    from app.config import RuntimeSettings
    from app.document_analysis.gigachat import GigaChat
    monkeypatch.setenv("DOCUMENT_AI_COLUMN_MODEL","Test-Columns")
    settings=RuntimeSettings.from_environment().document_ai
    requests=[]
    waits=[]
    cancel=Event()
    monkeypatch.setattr(cancel,"wait",lambda t:waits.append(t))
    def send(request):
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":"test","expires_at":int(time.time()*1000)+600000})
        if request.url.path.endswith("models"):
            return httpx.Response(200,json={"data":[{"id":settings.model},{"id":"Test-Columns"}]})
        requests.append(json.loads(request.content)["model"])
        if len(requests)==1:
            return httpx.Response(429,headers={"Retry-After":"3"})
        return httpx.Response(200,json={"choices":[{"message":{"content":'{"cells":[{"anchor":"1:A1","kind":"operation"}],"edges":[]}'},
                                                    "finish_reason":"stop"}],"usage":{"total_tokens":120}})
    with GigaChat(settings,transport=httpx.MockTransport(send)) as client:
        client.analyze({"1:A1":"Что проверить"},context={"1:A2":"Inspect"},columns=True,allowed=True,cancel=cancel)
    assert waits==[3] and requests==["Test-Columns","Test-Columns"]


def test_local_only_with_whitespace(settings, monkeypatch):
    from app.config import RuntimeSettings
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY", " 1 ")
    from app.document_analysis.gigachat import GigaChat, ProviderError
    local = RuntimeSettings.from_environment().document_ai
    assert local.local_only
    with GigaChat(local, transport=httpx.MockTransport(lambda _: pytest.fail("network"))) as client:
        with pytest.raises(ProviderError, match="forbidden"):
            client.analyze({"a":"Насос"}, allowed=True)


def test_shared_budget_shrinks_second_generation(settings):
    from dataclasses import replace
    from app.document_analysis.gigachat import GigaChat, ProviderError, DocumentBudget
    limits = []
    def send(request):
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":"test","expires_at":int(time.time()*1000)+600000})
        if request.url.path.endswith("models"):
            return httpx.Response(200,json={"data":[{"id":settings.model}]})
        limits.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200,json={"choices":[{"message":{"content":'{"claims":[]}'},"finish_reason":"stop"}],
                                        "usage":{"total_tokens":2500}})
    options = replace(settings,max_tokens=6000)
    budget = DocumentBudget(options)
    with GigaChat(options,transport=httpx.MockTransport(send)) as client:
        for _ in range(2):
            client.analyze({"a":"Насос"},allowed=True,budget=budget)
        with pytest.raises(ProviderError,match="quota"):
            client.analyze({"a":"Насос"},allowed=True,budget=budget)
    assert len(limits)==2 and 128 <= limits[1] < limits[0]


@pytest.mark.parametrize("cancel_after_reserve,limit",[(False,1),(False,3),(True,3)])
def test_retry_cannot_exceed_document_generation_limit(settings,cancel_after_reserve,limit):
    from dataclasses import replace
    from app.document_analysis.gigachat import GigaChat, ProviderError
    calls = []
    def send(request):
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":"test","expires_at":int(time.time()*1000)+600000})
        if request.url.path.endswith("models"):
            return httpx.Response(200,json={"data":[{"id":settings.model}]})
        calls.append(request.url.path)
        return httpx.Response(503)
    from app.document_analysis.gigachat import DocumentBudget
    cancel=Event()
    options=replace(settings,max_requests=limit,retries=1)
    budget=DocumentBudget(options,before_send=lambda _:cancel.set() if cancel_after_reserve else None)
    with GigaChat(options, transport=httpx.MockTransport(send)) as client:
        with pytest.raises(ProviderError):
            client.analyze({"a":"Насос"},allowed=True,budget=budget,cancel=cancel)
    assert calls == ([] if cancel_after_reserve else ["/v1/chat/completions"])


def test_single_flight_token_and_schema(settings):
    from app.document_analysis.gigachat import GigaChat
    calls = []
    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/api/v2/oauth":
            assert request.url.host == "ngw.devices.sberbank.ru"
            assert request.headers["authorization"] == "Basic fixture-only"
            assert request.content == b"scope=GIGACHAT_API_PERS"
            return httpx.Response(200, json={"access_token":"test-access","expires_at":int(time.time()*1000)+600000})
        assert request.url.host == "api.giga.chat"
        assert request.headers["authorization"] == "Bearer test-access"
        if request.url.path == "/v1/models":
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        payload=json.loads(request.content)
        assert payload["response_format"]["type"]=="json_schema"
        assert payload["response_format"]["schema"]["type"]=="object"
        assert "tools" not in payload and "functions" not in payload
        content=json.dumps({"claims":[{"anchor":"a","quote":"Насос","kind":"equipment"}]})
        return httpx.Response(200,json={"choices":[{"message":{"content":content},"finish_reason":"stop"}],
                                        "usage":{"prompt_tokens":83,"completion_tokens":22,"total_tokens":105}})
    with GigaChat(settings,transport=httpx.MockTransport(respond)) as client:
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(lambda _: client.analyze({"a":"Насос"},allowed=True),range(5)))
        assert all(r.claims[0].kind=="equipment" and r.total_tokens==105 for r in results)
        assert calls.count("/api/v2/oauth")==1
        assert calls.count("/v1/chat/completions")==5


def test_mixed_evidence_keeps_only_unique_quotes_and_supported_edges(settings):
    from app.document_analysis.gigachat import GigaChat
    content=json.dumps(dict(claims=[
        dict(anchor="a",quote="Насос",kind="equipment"),
        dict(anchor="b",quote="Труба",kind="component"),
        dict(anchor="c",quote="ТО",kind="operation")],
        relations=[dict(source_anchor="b",source_quote="Труба",target_anchor="a",
                        target_quote="Насос",kind="part_of")]))
    responses=iter([
        httpx.Response(200,json={"access_token":"test-access","expires_at":int(time.time()*1000)+600000}),
        httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]}),
        httpx.Response(200,json={"choices":[{"message":{"content":content},"finish_reason":"stop"}],
                                 "usage":{"total_tokens":100}})])
    with GigaChat(settings,transport=httpx.MockTransport(lambda _:next(responses))) as client:
        result=client.analyze({"a":"Насос","b":"Кран","c":"ТО и ТО"},allowed=True)
    assert [c.anchor for c in result.claims]==["a"]
    assert not result.relations and result.rejected==3


@pytest.mark.parametrize("foreign",[None,"2:B3","1:A1"])
def test_dense_sheet_uses_only_exact_cell_refs(settings,foreign):
    from app.document_analysis.gigachat import GigaChat,ProviderError
    anchors={f"1:B{i}":f"Pump {i}" for i in range(1,81)}
    anchors["1:B2"]="  Pump\n001  "
    context={"1:A1":"Название"} if foreign=="1:A1" else None
    def send(request):
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":"test","expires_at":int(time.time()*1000)+600000})
        if request.url.path.endswith("models"):
            return httpx.Response(200,json={"data":[{"id":settings.model}]})
        payload=json.loads(request.content)
        assert json.loads(payload["messages"][1]["content"])==(dict(header=context,data=anchors) if context else anchors)
        assert set(payload["response_format"]["schema"]["$defs"]["CellRef"]["properties"]["anchor"]["enum"])==set(anchors)
        content=json.dumps(dict(cells=[dict(anchor="1:B2",kind="equipment"),
            dict(anchor=foreign or "1:B3",kind="system")],
            edges=[dict(source="1:B2",target="1:B3",kind="belongs_to")]))
        return httpx.Response(200,json={"choices":[{"message":{"content":content},"finish_reason":"stop"}],
                                       "usage":{"total_tokens":400}})
    with GigaChat(settings,transport=httpx.MockTransport(send)) as client:
        if foreign:
            with pytest.raises(ProviderError,match="invalid_response"):
                client.analyze(anchors,allowed=True,context=context)
        else:
            reply=client.analyze(anchors,allowed=True)
            assert reply.claims[0].quote==anchors["1:B2"]==reply.relations[0].source_quote
            assert reply.relations[0].target_quote==anchors["1:B3"]


@pytest.mark.parametrize("content",["{", '{"claims":[],"sql":"x"}',
    '{"claims":[{"anchor":"a","quote":"Насос","kind":"equipment"},{"anchor":"b","quote":"x","kind":"operation"}]}',
    '{"claims":[{"anchor":"b","quote":"Насос","kind":"equipment"}]}',
    '{"claims":[{"anchor":"a","quote":"Труба","kind":"equipment"}]}'])
def test_untrusted_output_never_becomes_a_fact(settings,content):
    from app.document_analysis.gigachat import GigaChat, ProviderError
    responses=iter([
        httpx.Response(200,json={"access_token":"test-access","expires_at":int(time.time()*1000)+600000}),
        httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]}),
        httpx.Response(200,json={"choices":[{"message":{"content":content},"finish_reason":"stop"}],
                                 "usage":{"total_tokens":100}})])
    with GigaChat(settings,transport=httpx.MockTransport(lambda _:next(responses))) as client:
        with pytest.raises(ProviderError,match="invalid_response"):
            client.analyze({"a":"Насос"},allowed=True)


@pytest.mark.parametrize("status,reason",[(403,"model_denied"),(429,"quota"),(503,"unavailable")])
def test_sanitized_status_and_retry_limit(settings,status,reason):
    from dataclasses import replace
    from app.document_analysis.gigachat import GigaChat, ProviderError
    calls=[]
    def send(request):
        calls.append(request.url.path)
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":"test-access","expires_at":int(time.time()*1000)+600000})
        return httpx.Response(status,text="fixture-only",headers={"Retry-After":"0"})
    with GigaChat(replace(settings,retries=1),transport=httpx.MockTransport(send)) as client:
        with pytest.raises(ProviderError) as failure:
            client.check()
        assert str(failure.value)==reason
        assert len(calls)==(2 if status==403 else 3)


def test_one_refresh_after_401_and_no_generation_on_check(settings):
    from app.document_analysis.gigachat import GigaChat
    calls=[]
    def send(request):
        calls.append(request.url.path)
        if request.url.path.endswith("oauth"):
            return httpx.Response(200,json={"access_token":f"token-{len(calls)}","expires_at":int(time.time()*1000)+600000})
        if len(calls)==2:
            return httpx.Response(401)
        assert request.headers["authorization"]=="Bearer token-3"
        return httpx.Response(200,json={"data":[{"id":settings.model}]})
    with GigaChat(settings,transport=httpx.MockTransport(send)) as client:
        client.check()
    assert calls==["/api/v2/oauth","/v1/models"]*2


def test_diagnostic_never_connects_without_explicit_flag(settings,monkeypatch,capsys):
    from app.document_analysis.gigachat import diagnose
    monkeypatch.setattr(httpx.Client,"send",lambda *_a,**_kw:pytest.fail("network"))
    assert diagnose([])==0
    out=capsys.readouterr().out
    assert "не проверялось" in out and "fixture-only" not in out
    monkeypatch.delenv("GIGACHAT_CREDENTIALS")
    assert diagnose(["--connect"])==1
    assert "не настроен" in capsys.readouterr().out
