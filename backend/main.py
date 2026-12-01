"""The UnderCover backend: the API, with the dashboard's build beside it, as an app
for a web server and as `handler` for AWS Lambda."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mangum import Mangum
from sqlalchemy import inspect

from backend import (
    agent_openapi,
    claims,
    configuration,
    conversations,
    copilot_turns,
    dashboard,
    evaluations,
    payouts,
    proposals,
    recipes,
    results,
    rounds,
    runs,
    settings,
    sign_offs,
    usage,
    verdicts,
    versions,
    workflow,
)
from backend.db import engine
from backend.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Seed the database on startup when it has no claims table yet."""
    if not inspect(engine()).has_table("claims"):
        seed(engine())
    yield


app = FastAPI(
    title="UnderCover",
    lifespan=lifespan,
    exception_handlers={404: dashboard.not_found},
)
app.include_router(agent_openapi.router)
app.include_router(claims.router)
app.include_router(configuration.router)
app.include_router(conversations.router)
app.include_router(copilot_turns.router)
app.include_router(evaluations.router)
app.include_router(payouts.router)
app.include_router(proposals.router)
app.include_router(recipes.router)
app.include_router(results.router)
app.include_router(rounds.router)
app.include_router(runs.router)
app.include_router(settings.router)
app.include_router(sign_offs.router)
app.include_router(usage.router)
app.include_router(verdicts.router)
app.include_router(versions.router)
app.include_router(workflow.router)


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


handler = Mangum(app, lifespan="off")
"""The app on AWS Lambda, which never seeds: the database is seeded beforehand."""
