"""The dashboard's build, served beside the API: a GET or HEAD outside /api/ that
no route answers gets a file of the build, or its index.html, so the dashboard's
own routes work on a page reload."""

from fastapi import Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from backend.db import ROOT

DIST = ROOT / "dashboard" / "dist"
"""Where `npm run build` writes the dashboard."""


async def not_found(request: Request, error: HTTPException) -> Response:
    """Answer a 404 with the build's file at the request's path, or its index.html,
    for a page of the dashboard when there is a build, and as FastAPI does for
    anything else, in JSON."""
    path = request.url.path
    page = request.method in ("GET", "HEAD") and not path.startswith("/api/")
    if not page or not DIST.is_dir():
        return await http_exception_handler(request, error)
    found = (DIST / path.lstrip("/")).resolve()
    if found.is_file() and found.is_relative_to(DIST.resolve()):
        return FileResponse(found)
    return FileResponse(DIST / "index.html")
