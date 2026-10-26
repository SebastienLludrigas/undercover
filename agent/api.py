"""The agent's only way to the claims and its instructions: the backend's API."""

from typing import Any

import httpx

BACKEND_URL = "http://localhost:8000"


def client() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def get(path: str) -> httpx.Response:
    """Send a GET request to the backend."""
    with client() as http:
        return http.get(path)


def post(path: str, body: dict[str, Any]) -> httpx.Response:
    """Send a POST request with a JSON body to the backend."""
    with client() as http:
        return http.post(path, json=body)


def put(path: str, body: dict[str, Any]) -> httpx.Response:
    """Send a PUT request with a JSON body to the backend."""
    with client() as http:
        return http.put(path, json=body)
