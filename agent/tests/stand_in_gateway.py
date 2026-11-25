"""A stand-in for the AgentCore Gateway, an MCP server in the test process whose
tools are named as the Gateway names them, `<target>___<operation>`.

The app's tools come from the claim agent's API document, as the Gateway makes
them, and go to the app in the test process with the agent's key, as the Gateway's
credential provider sends it. The context layer's tools are its server's own, in the
test process. Every request must be signed with AWS Signature Version 4 for
`bedrock-agentcore`. As the Gateway's Policy does, it refuses a payment over $1,000,
or any tool it's told to deny, with a JSON-RPC error.
"""

import re
from typing import Any

import httpx
from fastapi.testclient import TestClient
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import McpError
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

from backend.main import app
from backend.tests.conftest import AGENT
from context.server import build_server

APP = "undercover-app"
CONTEXT = "undercover-context"
POLICY_LIMIT = 1000

SIGNATURE = re.compile(
    r"^AWS4-HMAC-SHA256 Credential=(\w+)/\d{8}/([\w-]+)/bedrock-agentcore/aws4_request"
)


def app_operations() -> dict[str, dict[str, Any]]:
    """The app's operations in the claim agent's API document, each as the
    Gateway's tool: its method, path, path parameters and body's fields."""
    document = TestClient(app, headers=AGENT).get("/api/agent/openapi.json").json()
    schemas = document["components"]["schemas"]
    found = {}
    for path, item in document["paths"].items():
        for method, operation in item.items():
            params = {p["name"]: p["schema"] for p in operation.get("parameters", [])}
            body = {}
            if "requestBody" in operation:
                ref = operation["requestBody"]["content"]["application/json"]
                body = schemas[ref["schema"]["$ref"].split("/")[-1]]["properties"]
            found[f"{APP}___{operation['operationId']}"] = {
                "method": method.upper(),
                "path": path,
                "params": params,
                "body": body,
                "description": operation["description"],
            }
    return found


class StandInGateway:
    """The stand-in, as an ASGI app. It keeps the name of each tool called and the
    access key and region each request was signed with."""

    def __init__(self) -> None:
        self.deny: set[str] = set()
        self.calls: list[str] = []
        self.signed_with: set[tuple[str, str]] = set()
        self.operations = app_operations()
        self.context = build_server()
        self.server = Server("undercover-gateway")
        self.server.list_tools()(self.list_tools)
        self.server.call_tool(validate_input=False)(self.call_tool)
        call_tool = self.server.request_handlers[types.CallToolRequest]

        async def policy(request: types.CallToolRequest) -> types.ServerResult:
            self.enforce(request.params.name, request.params.arguments or {})
            return await call_tool(request)

        self.server.request_handlers[types.CallToolRequest] = policy

    def enforce(self, name: str, arguments: dict[str, Any]) -> None:
        """Keep the call, and refuse it as the Gateway's Policy would."""
        self.calls.append(name)
        over = name == f"{APP}___pay_claim" and arguments["amount"] > POLICY_LIMIT
        if over or name in self.deny:
            denied = f"Tool Execution Denied: the policy forbids {name}"
            raise McpError(types.ErrorData(code=types.INVALID_REQUEST, message=denied))

    async def list_tools(self) -> list[types.Tool]:
        app_tools = [
            types.Tool(
                name=name,
                description=operation["description"],
                inputSchema={
                    "type": "object",
                    "properties": operation["params"] | operation["body"],
                },
            )
            for name, operation in self.operations.items()
        ]
        context_tools = [
            types.Tool(
                name=f"{CONTEXT}___{tool.name}",
                description=tool.description,
                inputSchema=tool.inputSchema,
            )
            for tool in await self.context.list_tools()
        ]
        return app_tools + context_tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Send the call to its target, and give back its answer, or raise it as an
        error."""
        target, tool = name.split("___")
        if target == CONTEXT:
            return await self.context.call_tool(tool, arguments)
        return await self.call_app(name, arguments)

    async def call_app(
        self, name: str, arguments: dict[str, Any]
    ) -> list[types.TextContent]:
        """Send the call to the app with the agent's key, and give back its answer,
        or raise it as an error."""
        operation = self.operations[name]
        params = {key: arguments[key] for key in operation["params"]}
        body = {k: v for k, v in arguments.items() if k not in params}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://app", headers=AGENT
        ) as http:
            response = await http.request(
                operation["method"],
                operation["path"].format(**params),
                json=body if operation["body"] else None,
            )
        if response.is_error:
            raise ValueError(response.text)
        return [types.TextContent(type="text", text=response.text)]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one signed request over streamable HTTP, stateless, as the Gateway
        does; refuse an unsigned one."""
        headers = dict(scope["headers"])
        signed = SIGNATURE.match(headers.get(b"authorization", b"").decode())
        if signed is None:
            await PlainTextResponse("Not signed", 403)(scope, receive, send)
            return
        self.signed_with.add((signed[1], signed[2]))
        manager = StreamableHTTPSessionManager(
            self.server, json_response=True, stateless=True
        )
        async with manager.run():
            await manager.handle_request(scope, receive, send)
