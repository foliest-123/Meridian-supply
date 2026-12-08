import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
import uvicorn
from pydantic import AnyUrl

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.routing import Route

from desk.constants import MCP_HTTP_HOST, MCP_HTTP_PORT, MCP_HTTP_PATH, MCP_READ_TOKEN_ENV, \
                            MCP_WRITE_TOKEN_ENV, MCP_TOOL_OUTPUT_SCHEMA, MERIDIAN_WRITE_TOOLS, \
                            MERIDIAN_SERVER_INSTRUCTIONS, MERIDIAN_DELAY_APOLOGY_PROMPT, \
                            RAG_DEFAULT_INDEX_FOLDER_PARTS
from desk.errors import ConfigError
from desk.mcp.http_auth import ScopedBearerAuth
from desk.mcp.meridian_operations import MeridianOperations


def create_server(operations):
    server = Server("meridian-ops", instructions=MERIDIAN_SERVER_INSTRUCTIONS)

    @server.list_tools()
    async def list_tools():
        tools = []

        for definition in operations.tools:
            read_only = definition["name"] not in MERIDIAN_WRITE_TOOLS

            tool = types.Tool(
                name=definition["name"],
                description=definition["description"],
                inputSchema=definition["parameters"],
                outputSchema=MCP_TOOL_OUTPUT_SCHEMA,
                annotations=types.ToolAnnotations(
                    readOnlyHint=read_only,
                    destructiveHint=False,
                    idempotentHint=read_only,
                    openWorldHint=False
                )
            )

            tools.append(tool)

        return tools

    @server.call_tool()
    async def call_tool(name, arguments):
        try:
            envelope, resources = await asyncio.to_thread(operations.execute, name, arguments)

        except Exception as error:
            envelope = {
                "ok": False,
                "data": None,
                "error": {
                    "code": "execution_error",
                    "message": str(error)
                },
                "summary": str(error)
            }

            resources = []

        content = [
            types.TextContent(
                type="text",
                text=json.dumps(envelope, ensure_ascii=False)
            )
        ]

        for resource in resources:
            resource_content = types.TextResourceContents(
                uri=AnyUrl(resource["uri"]),
                mimeType=resource["mimeType"],
                text=resource["text"]
            )

            content.append(
                types.EmbeddedResource(type="resource",resource=resource_content))

        return types.CallToolResult(
            content=content,
            structuredContent=envelope,
            isError=not envelope["ok"]
        )

    @server.list_resources()
    async def list_resources():
        resources = []

        for resource in operations.list_policies():
            resources.append(
                types.Resource(
                    uri=AnyUrl(resource["uri"]),
                    name=resource["name"],
                    description=resource["description"],
                    mimeType=resource["mimeType"]
                )
            )

        return resources

    @server.read_resource()
    async def read_resource(uri):
        text = await asyncio.to_thread(
            operations.read_policy,
            str(uri)
        )

        return [
            ReadResourceContents(
                content=text,
                mime_type="text/markdown"
            )
        ]

    @server.list_prompts()
    async def list_prompts():
        return [
            types.Prompt(
                name="delay-apology",
                description="Gather evidence and prepare a draft-only delay apology",
                arguments=[
                    types.PromptArgument(
                        name="customer",
                        description="Customer name",
                        required=True
                    ),
                    types.PromptArgument(
                        name="order_context",
                        description="Known order IDs or scope",
                        required=False
                    )
                ]
            )
        ]

    @server.get_prompt()
    async def get_prompt(name, arguments):
        if name != "delay-apology":
            raise ValueError("Unknown prompt: " + name)

        arguments = arguments or {}
        customer = arguments.get("customer", "").strip()

        if customer == "":
            raise ValueError("customer is required")

        order_context = arguments.get(
            "order_context",
            "not supplied"
        )

        text = MERIDIAN_DELAY_APOLOGY_PROMPT.format(customer=customer, 
                                                    order_context=order_context)

        return types.GetPromptResult(
            description="Evidence-based, draft-only delay apology",
            messages=[
                types.PromptMessage(role="user", 
                                    content=types.TextContent(type="text", text=text))])

    return server


class HTTPTransport:
    def __init__(self, manager):
        self.manager = manager

    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)


def create_http_app(server, read_token, write_token):
    if not read_token or not write_token or read_token == write_token:
        raise ConfigError("Configure distinct " + MCP_READ_TOKEN_ENV + 
                          " and " + MCP_WRITE_TOKEN_ENV + " values")

    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    transport = HTTPTransport(manager)

    routes = [Route(MCP_HTTP_PATH, transport, methods=["GET", "POST", "DELETE"]),
              Route(MCP_HTTP_PATH + "/",transport,methods=["GET", "POST", "DELETE"])]

    app = Starlette(routes=routes, lifespan=lifespan)

    return ScopedBearerAuth(app, read_token, write_token)


async def run_stdio(server):
    async with stdio_server() as streams:
        await server.run(streams[0], streams[1], 
                         server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(prog="meridian-ops")

    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default=MCP_HTTP_HOST)
    parser.add_argument("--port", type=int, default=MCP_HTTP_PORT)
    parser.add_argument("--data-root", default=".")
    parser.add_argument("--index", help="Index path, absolute or relative to data root")
    parser.add_argument("--rerank", action="store_true")

    arguments = parser.parse_args()

    data_root = Path(arguments.data_root).resolve()

    index_folder = data_root.joinpath(*RAG_DEFAULT_INDEX_FOLDER_PARTS)

    if arguments.index is not None:
        index_folder = data_root / arguments.index

    operations = MeridianOperations(data_root, index_folder, rerank=arguments.rerank)
    server = create_server(operations)

    if arguments.transport == "stdio":
        asyncio.run(run_stdio(server))

    else:
        read_token = os.environ.get(MCP_READ_TOKEN_ENV, "")
        write_token = os.environ.get(MCP_WRITE_TOKEN_ENV, "")

        app = create_http_app(server, read_token, write_token)

        uvicorn.run(app, host=arguments.host, port=arguments.port)


if __name__ == "__main__":
    main()