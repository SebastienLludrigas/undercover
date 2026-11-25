"""The Gateway route to the claim agent's tools: each operation is the AgentCore
Gateway's MCP tool `<target>___<operation>`, over streamable HTTP, and every request
is signed with AWS Signature Version 4 for `bedrock-agentcore`, with the AWS CLI's
credentials and region. Each tool shows by the Gateway's name."""

import json
from collections.abc import Generator
from dataclasses import dataclass
from functools import cache
from typing import Any

import boto3
import httpx
from botocore.auth import SigV4Auth as BotocoreSigV4Auth
from botocore.awsrequest import AWSRequest

from agent import mcp_client
from agent.api import Benefit, Line

APP = "undercover-app"
"""The Gateway's target for the app."""

APP_OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}

CONTEXT = "undercover-context"
"""The Gateway's target for the context layer."""

CONTEXT_TOOLS = {
    "lookup_term",
    "describe_fields",
    "get_plan",
    "get_claim_rules",
    "search_reference_data",
    "search_documents",
    "read_section",
}

SIGNED_HEADERS = ("Authorization", "X-Amz-Date", "X-Amz-Security-Token")


class SigV4Auth(httpx.Auth):
    """Sign each request with AWS Signature Version 4 for `bedrock-agentcore`, as
    boto3 signs its own calls."""

    requires_request_body = True

    def __init__(self, session: boto3.Session) -> None:
        self.credentials = session.get_credentials()
        self.region = session.region_name

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response]:
        headers = {
            "Host": request.url.netloc.decode(),
            "Content-Type": request.headers.get("content-type", ""),
        }
        signed = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers=headers,
        )
        credentials = self.credentials.get_frozen_credentials()
        BotocoreSigV4Auth(credentials, "bedrock-agentcore", self.region).add_auth(
            signed
        )
        for name in SIGNED_HEADERS:
            if name in signed.headers:
                request.headers[name] = signed.headers[name]
        yield request


@cache
def signing() -> SigV4Auth:
    """Sign with the AWS CLI's credentials and region, read once per process."""
    return SigV4Auth(boto3.Session())


@dataclass
class Gateway:
    """The Gateway route, with the Gateway's address."""

    url: str

    def name(self, tool: str) -> str:
        """The name a tool shows by on this route: the Gateway's, for the tools it
        serves."""
        if tool in APP_OPERATIONS:
            return f"{APP}___{tool}"
        if tool in CONTEXT_TOOLS:
            return f"{CONTEXT}___{tool}"
        return tool

    def call(self, tool: str, args: dict[str, Any]) -> str:
        """Call a tool as the Gateway's tool, and return its answer."""
        return mcp_client.call(self.url, signing(), self.name(tool), args)

    def app(self, operation: str, **args: Any) -> Any:
        """Call one of the app's operations as the Gateway's tool, and return the
        app's JSON."""
        return json.loads(self.call(operation, args))

    def context(self, tool: str, args: dict[str, Any]) -> str:
        """Call one of the context layer's tools as the Gateway's tool, and return
        its answer."""
        return self.call(tool, args)

    def get_claim(self, claim_id: str) -> Any:
        """Get one claim in full."""
        return self.app("get_claim", claim_id=claim_id)

    def get_policy(self, policy_id: str) -> Any:
        """Get one policy."""
        return self.app("get_policy", policy_id=policy_id)

    def get_claim_history(self, customer_id: str) -> Any:
        """Get a customer's earlier claims."""
        return self.app("get_claim_history", customer_id=customer_id)

    def calculate_payout(
        self, claim_id: str, benefit: Benefit, lines: list[Line], paid_by_others: float
    ) -> Any:
        """Work out a claim's payout with UnderCover's payout rules."""
        return self.app(
            "calculate_payout",
            claim_id=claim_id,
            benefit=benefit,
            lines=[line.model_dump() for line in lines],
            paid_by_others=paid_by_others,
        )

    def record_decision(self, claim_id: str, decision: dict[str, Any]) -> Any:
        """Record the decision on a claim."""
        return self.app("record_decision", claim_id=claim_id, **decision)

    def pay_claim(self, claim_id: str, amount: float) -> Any:
        """Pay the approved payout on a claim."""
        return self.app("pay_claim", claim_id=claim_id, amount=amount)
