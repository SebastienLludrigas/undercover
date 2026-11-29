"""Telling the app, every minute while some work goes on, that the agent is still
at it, so the app doesn't count the work as stopped."""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx

logger = logging.getLogger("uvicorn.error")

INTERVAL = 60.0
"""Seconds between two words to the app."""


@contextmanager
def beating(tell: Callable[[], object]) -> Iterator[None]:
    """Call `tell` every INTERVAL on a daemon thread while the block runs, and stop
    when it ends. A call that fails is a warning, and the work goes on."""
    done = threading.Event()

    def beat() -> None:
        while not done.wait(INTERVAL):
            try:
                tell()
            except httpx.HTTPError as error:
                logger.warning("The app didn't hear the agent is at work: %s", error)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
