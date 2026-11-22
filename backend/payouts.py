"""The payout operation: UnderCover's payout rules applied under a policy."""

from fastapi import APIRouter, Depends

from backend.auth import agent_key
from backend.claims import find_policy
from backend.db import DB, setting
from backend.models import PayoutRequest
from backend.payout_rules import Payout, work_out_payout

router = APIRouter(prefix="/api", dependencies=[Depends(agent_key)])


@router.post("/policies/{policy_id}/payout", operation_id="calculate_payout")
def calculate_payout(policy_id: str, body: PayoutRequest, db: DB) -> Payout:
    """Work out the payout on an approved claim under a policy, recording nothing."""
    return work_out_payout(
        find_policy(db, policy_id),
        setting(db, "plans"),
        setting(db, "payout_approval_limit"),
        body,
    )
