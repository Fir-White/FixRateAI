"""Bound multipart traffic before Starlette can spool it to disk."""
import asyncio


def test_request_stream_is_limited_before_parser_and_other_paths_untouched():
    from app.document_analysis.request_limit import DocumentRequestLimit
    async def exercise(path,lengths):
        received, events, consumed = [], [], 0
        async def app(scope, receive, send):
            nonlocal consumed
            while True:
                message = await receive()
                consumed += len(message.get("body",b""))
                if not message.get("more_body",False): break
            await send({"type":"http.response.start","status":200,"headers":[]})
            await send({"type":"http.response.body","body":b"ok"})
        async def receive():
            size = lengths.pop(0)
            return {"type":"http.request","body":b"x"*size,"more_body":bool(lengths)}
        async def send(event):events.append(event)
        await DocumentRequestLimit(app,limit=10)(
            {"type":"http","method":"POST","path":path,"headers":[]},receive,send)
        return events[0]["status"], consumed
    assert asyncio.run(exercise("/api/v1/maintenance/document-analyses",[6,6])) == (413,6)
    assert asyncio.run(exercise("/api/v1/maintenance/document-analyses",[4,6])) == (200,10)
    assert asyncio.run(exercise("/other",[6,6])) == (200,12)
    for path in ("/api/v1/maintenance/document-analyses/existing",
                 "/api/v1/maintenance/document-analyses/123/cancel",
                 "/api/v1/maintenance/document-analyses/123/retry"):
        assert asyncio.run(exercise(path,[6,6])) == (413,6)


def test_real_multipart_parser_returns_413_for_oversized_stream():
    import httpx
    from fastapi import FastAPI, File, UploadFile
    from app.document_analysis.request_limit import DocumentRequestLimit
    application = FastAPI()
    @application.post("/api/v1/maintenance/document-analyses")
    async def upload(file: UploadFile = File(...)):
        return {"size":len(await file.read())}
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=DocumentRequestLimit(application,limit=512)),base_url="http://test") as client:
            response = await client.post("/api/v1/maintenance/document-analyses",
                                         files={"file":("data.xlsx",b"x"*1024)})
            assert response.status_code == 413, response.text
    asyncio.run(exercise())
