import hmac
import json

from starlette.responses import JSONResponse

from desk.constants import MCP_MAX_REQUEST_BYTES, MCP_READ_SCOPE, MCP_WRITE_SCOPE, \
                           MERIDIAN_WRITE_TOOLS


class ScopedBearerAuth:
    def __init__(self, app, read_token, write_token):
        self.app = app
        self.read_token = read_token
        self.write_token = write_token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        authorization = headers.get(
            b"authorization", b""
        ).decode("latin-1")

        token = ""

        if authorization.startswith("Bearer "):
            token = authorization[7:]

        token_bytes = token.encode()
        write_token_bytes = self.write_token.encode()
        read_token_bytes = self.read_token.encode()

        scopes = []

        if hmac.compare_digest(token_bytes, write_token_bytes):
            scopes = [MCP_READ_SCOPE, MCP_WRITE_SCOPE]

        elif hmac.compare_digest(token_bytes, read_token_bytes):
            scopes = [MCP_READ_SCOPE]

        if not scopes:
            response = JSONResponse(
                {"error": "A valid bearer token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"}
            )

            await response(scope, receive, send)
            return

        origin = headers.get(b"origin")

        if origin is not None:
            from urllib.parse import urlparse

            host = headers.get(b"host", b"").decode("latin-1")
            origin_host = urlparse(
                origin.decode("latin-1")
            ).netloc

            if origin_host != host:
                response = JSONResponse(
                    {"error": "Origin is not allowed"},
                    status_code=403
                )

                await response(scope, receive, send)
                return

        if scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        body = b""

        while True:
            message = await receive()

            if message["type"] == "http.disconnect":
                return

            body = body + message.get("body", b"")

            if len(body) > MCP_MAX_REQUEST_BYTES:
                response = JSONResponse(
                    {"error": "Request is too large"},
                    status_code=413
                )

                await response(scope, receive, send)
                return

            if not message.get("more_body", False):
                break

        try:
            payload = json.loads(body)
        except ValueError:
            payload = None

        if isinstance(payload, list):
            response = JSONResponse(
                {"error": "JSON-RPC batches are not accepted"},
                status_code=400
            )

            await response(scope, receive, send)
            return

        if isinstance(payload, dict):
            is_tool_call = payload.get("method") == "tools/call"

            if is_tool_call:
                params = payload.get("params")

                if isinstance(params, dict):
                    tool_name = params.get("name")
                    is_write_tool = tool_name in MERIDIAN_WRITE_TOOLS

                    if is_write_tool and MCP_WRITE_SCOPE not in scopes:
                        response = JSONResponse(
                            {
                                "error": (
                                    "This tool requires " + MCP_WRITE_SCOPE
                                )
                            },
                            status_code=403,
                            headers={
                                "WWW-Authenticate": (
                                    'Bearer error="insufficient_scope", '
                                    'scope="' + MCP_WRITE_SCOPE + '"'
                                )
                            }
                        )

                        await response(scope, receive, send)
                        return

        consumed = False

        async def replay_receive():
            nonlocal consumed

            if not consumed:
                consumed = True

                return {
                    "type": "http.request",
                    "body": body,
                    "more_body": False
                }

            return await receive()

        await self.app(scope, replay_receive, send)