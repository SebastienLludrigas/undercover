"""The UnderCover backend."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from backend import claims, documents, runs, workflow
from backend.db import DB, db_path, setting
from backend.seed import seed

INSTRUCTIONS = Path(__file__).parent / "instructions.md"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Seed the database on startup when its file is missing."""
    if not db_path().exists():
        seed(db_path())
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)
app.include_router(claims.router)
app.include_router(documents.router)
app.include_router(runs.router)
app.include_router(workflow.router)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions(db: DB) -> dict[str, str]:
    """Get the agent's instructions, followed by the policy wording."""
    instructions = INSTRUCTIONS.read_text(encoding="utf-8")
    return {"instructions": f"{instructions}\n{setting(db, 'policy_wording')}"}
