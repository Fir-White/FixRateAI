"""Limit document upload streams before the multipart parser buffers them."""
from starlette.responses import JSONResponse


class _TooLarge(Exception):
    pass


class DocumentRequestLimit:
    def __init__(self, app, *, limit=21*1024*1024):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        base = "/api/v1/maintenance/document-analyses"
        if (scope["type"] != "http" or scope["method"] != "POST"
                or not (scope["path"] == base or scope["path"].startswith(base+"/"))):
            return await self.app(scope,receive,send)
        received, started, exceeded = 0, False, False
        async def bounded():
            nonlocal received, exceeded
            message = await receive()
            received += len(message.get("body",b""))
            if received > self.limit:
                exceeded = True
                raise _TooLarge
            return message
        async def forward(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                if exceeded:
                    message = {"type":"http.response.start","status":413,
                               "headers":[(b"content-type",b"application/json")]}
            elif message["type"] == "http.response.body" and exceeded:
                message = {"type":"http.response.body","body":b'{"detail":"Request too large"}'}
            await send(message)
        try:
            return await self.app(scope,bounded,forward)
        except _TooLarge:
            if started:
                raise
            return await JSONResponse({"detail":"Размер пакета превышает допустимый предел."},status_code=413)(scope,receive,send)
