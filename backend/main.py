"""The UnderCover backend."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import inspect

from backend import claims, documents, evaluations, payouts, runs, usage, workflow
from backend.db import engine
from backend.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Seed the database on startup when it has no claims table yet."""
    if not inspect(engine()).has_table("claims"):
        seed(engine())
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)
app.include_router(claims.router)
app.include_router(documents.router)
app.include_router(evaluations.router)
app.include_router(payouts.router)
app.include_router(runs.router)
app.include_router(usage.router)
app.include_router(workflow.router)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}
