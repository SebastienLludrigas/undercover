"""The claim agent's own API: an OpenAPI document of its eight operations, from
which the AgentCore Gateway makes its tools."""

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.openapi.utils import get_openapi
from fastapi.routing import iter_route_contexts

from backend.auth import agent_or_handler

CLAIM_AGENT_OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "list_sections",
    "read_section",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}

router = APIRouter(prefix="/api/agent")


@router.get(
    "/openapi.json",
    operation_id="get_agent_api",
    dependencies=[Depends(agent_or_handler)],
)
def get_agent_api(request: Request) -> dict[str, Any]:
    """Describe the claim agent's eight operations, without their security."""
    app = request.app
    routes = [
        route
        for route in iter_route_contexts(app.routes)
        if getattr(route, "operation_id", None) in CLAIM_AGENT_OPERATIONS
    ]
    document = get_openapi(
        title=f"{app.title} claim agent", version=app.version, routes=routes
    )
    del document["components"]["securitySchemes"]
    for item in document["paths"].values():
        for operation in item.values():
            del operation["security"]
    return document
