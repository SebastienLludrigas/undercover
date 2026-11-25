"""A stand-in for AgentCore Memory, as `AgentCoreMemoryStore` uses it: each put is
one event, the namespace being the actor and the session, and a search finds the
memories under the namespace path it searches."""

from collections.abc import Iterable
from datetime import UTC, datetime

from langgraph.store.base import BaseStore, Op, PutOp, Result, SearchItem, SearchOp

MOMENT = datetime(2026, 11, 10, tzinfo=UTC)


class StandInMemory(BaseStore):
    """Keeps each event put in it, and finds the memories it was given, each a
    namespace and a text, as AgentCore's strategies would have kept them. With an
    error, every call raises it, as a memory that can't be reached would."""

    def __init__(
        self,
        memories: Iterable[tuple[str, str]] = (),
        error: Exception | None = None,
    ):
        self.memories = list(memories)
        self.error = error
        self.events = []
        self.searches = []
        self.built = []

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        if self.error:
            raise self.error
        results: list[Result] = []
        for op in ops:
            if isinstance(op, PutOp):
                results.append(self.put_event(op))
            elif isinstance(op, SearchOp):
                results.append(self.find(op))
        return results

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        return self.batch(ops)

    def put_event(self, op: PutOp) -> None:
        actor, session = op.namespace
        assert op.value is not None
        self.events.append((actor, session, op.value["message"]))

    def find(self, op: SearchOp) -> list[SearchItem]:
        self.searches.append((op.namespace_prefix, op.query, op.limit))
        path = "/" + "/".join(op.namespace_prefix) + "/"
        found = [(n, t) for n, t in self.memories if n.startswith(path)]
        return [
            SearchItem(
                namespace=op.namespace_prefix,
                key=f"mem-{i}",
                value={"content": text, "namespaces": [namespace]},
                created_at=MOMENT,
                updated_at=MOMENT,
            )
            for i, (namespace, text) in enumerate(found[: op.limit])
        ]
