from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from famfin.web.errors import unexpected_error_response

LOCAL_HOST_NAMES = ("127.0.0.1", "localhost")
HTTP_DEFAULT_PORT = 80
BAD_REQUEST = 400

# Written in docs/SPEC.md S7: no inline script or style, nothing from other origins.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def allowed_hosts(port: int) -> frozenset[str]:
    hosts = {f"{name}:{port}" for name in LOCAL_HOST_NAMES}
    if port == HTTP_DEFAULT_PORT:
        hosts.update(LOCAL_HOST_NAMES)
    return frozenset(hosts)


# Starlette's TrustedHostMiddleware ignores the port, so the exact host:port is checked here.
# It also owns unexpected errors, so they carry the security headers and are logged by type
# name only instead of re-raised into the server's traceback logger (docs/SPEC.md S5).
class LocalOnlyMiddleware:
    def __init__(self, app: ASGIApp, port: int) -> None:
        self._app = app
        self._hosts = allowed_hosts(port)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                response_headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    response_headers[name] = value
            await send(message)

        if not self._host_allowed(scope):
            response = PlainTextResponse("Invalid host header", status_code=BAD_REQUEST)
            await response(scope, receive, send_with_headers)
            return
        try:
            await self._app(scope, receive, send_with_headers)
        except Exception as exc:
            error_response = unexpected_error_response(exc)
            if not started:
                await error_response(scope, receive, send_with_headers)

    def _host_allowed(self, scope: Scope) -> bool:
        hosts = [value for name, value in scope["headers"] if name == b"host"]
        return len(hosts) == 1 and hosts[0].decode("latin-1").lower() in self._hosts
