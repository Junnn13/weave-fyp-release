"""Bound the real ASGI body, including chunked requests, before form parsing."""
from starlette.responses import JSONResponse
from urllib.parse import urlsplit

from app.document_limits import MAX_DOCUMENT_REQUEST_BYTES
MAX_REQUEST_BYTES = MAX_DOCUMENT_REQUEST_BYTES
MAX_TASK_REQUEST_BYTES = 6 * 1024 * 1024


class LocalRequestBoundary:
    def __init__(self, app): self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        host = headers.get(b"host", b"").decode("latin1").lower()
        try: hostname = urlsplit("http://" + host).hostname
        except ValueError: hostname = None
        if hostname not in {"localhost", "127.0.0.1", "::1"}:
            return await JSONResponse({"detail":"Invalid host"}, status_code=400)(scope, receive, send)
        origin = headers.get(b"origin", b"").decode("latin1")
        allowed = {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1", "[::1]") for port in (3000, 8000)}
        if origin and origin not in allowed:
            return await JSONResponse({"detail":"Only the local development interface is permitted"}, status_code=403)(scope, receive, send)
        if scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        limit = MAX_REQUEST_BYTES if scope["path"] == "/api/documents" else (4096 if scope["path"].startswith("/api/auth/") else MAX_TASK_REQUEST_BYTES)
        try:
            if int(headers.get(b"content-length", b"0")) > limit: raise OverflowError()
        except ValueError:
            return await JSONResponse({"detail":"Invalid request length"}, status_code=400)(scope, receive, send)
        except OverflowError:
            return await JSONResponse({"detail":"Request exceeds the allowed size"}, status_code=413)(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request": return
            size += len(message.get("body", b""))
            if size > limit:
                return await JSONResponse({"detail":"Request exceeds the allowed size"}, status_code=413)(scope, receive, send)
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False): break
        delivered = False
        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type":"http.request", "body":b"".join(chunks), "more_body":False}
            return await receive()
        await self.app(scope, bounded_receive, send)
