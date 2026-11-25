"""Serve the context layer on the laptop: `uv run -m context` serves it at
http://127.0.0.1:8006/mcp."""

import uvicorn

from context.server import build_server

if __name__ == "__main__":
    uvicorn.run(build_server().streamable_http_app(), host="127.0.0.1", port=8006)
