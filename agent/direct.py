"""The direct route to the claim agent's tools, without the Gateway: the app's
operations through api.py with the agent's key. Each tool shows by its own name."""

from dataclasses import dataclass
from typing import Any

from agent import api
from agent.api import Benefit, Document, Line


@dataclass
class Direct:
    """The direct route, with the context layer's address."""

    context_url: str

    def name(self, tool: str) -> str:
        """The name a tool shows by on this route: its own."""
        return tool

    def get_claim(self, claim_id: str) -> Any:
        """Get one claim in full."""
        return api.get_claim(claim_id)

    def get_policy(self, policy_id: str) -> Any:
        """Get one policy."""
        return api.get_policy(policy_id)

    def get_claim_history(self, customer_id: str) -> Any:
        """Get a customer's earlier claims."""
        return api.get_claim_history(customer_id)

    def list_sections(self, document: Document) -> Any:
        """List a document's sections."""
        return api.list_sections(document)

    def read_section(self, document: Document, number: int) -> Any:
        """Read one section of a document."""
        return api.read_section(document, number)

    def calculate_payout(
        self, policy_id: str, benefit: Benefit, lines: list[Line], paid_by_others: float
    ) -> Any:
        """Work out a payout with UnderCover's payout rules."""
        return api.calculate_payout(policy_id, benefit, lines, paid_by_others)

    def record_decision(self, claim_id: str, decision: dict[str, Any]) -> Any:
        """Record the decision on a claim."""
        return api.record_decision(claim_id, decision)

    def pay_claim(self, claim_id: str, amount: float) -> Any:
        """Pay the approved payout on a claim."""
        return api.pay_claim(claim_id, amount)
