"""Bridge LangGraph updates to an application-level SQLite checkpoint."""

import logging
import sqlite3
from time import perf_counter_ns
from uuid import uuid4

from langgraph.graph import END

from app.config import Settings
from app.graph import agent_graph, next_node
from app.schemas import AgentRequest
from app.store import Conflict, Lease, RunStore

log = logging.getLogger(__name__)


class ConfigurationError(Exception):
    pass


class Workflow:
    def __init__(self, store: RunStore, settings: Settings):
        self.store = store
        self.settings = settings

    def _execution(self) -> tuple[str, str | None]:
        if self.settings.configuration_error:
            raise ConfigurationError(self.settings.configuration_error)
        return self.settings.mode, None if self.settings.demo_mode else self.settings.openai_model

    def start(self, payload: AgentRequest) -> dict:
        run_id = payload.request_id or str(uuid4())
        state = payload.model_dump(mode="json", exclude={"request_id"})
        # Keep the fingerprint of requests recorded before article constraints.
        if not payload.required_articles:
            state.pop("required_articles")
        lease = self.store.create(run_id, state, *self._execution())
        if lease:
            self._drive(lease)
        return self.store.get(run_id)

    def resume(self, run_id: str) -> dict:
        lease = self.store.resume(run_id, *self._execution())
        self._drive(lease)
        return self.store.get(run_id)

    def _drive(self, lease: Lease) -> None:
        state = lease.state
        started = perf_counter_ns()
        try:
            updates = agent_graph.stream(
                state, context=self.settings, stream_mode="updates", version="v1"
            )
            for update in updates:
                # This graph schedules exactly one specialist per transition.
                ((node, delta),) = update.items()
                if node != next_node(state):
                    raise RuntimeError("Unexpected graph transition")
                new_state = {**state, **delta}
                event = new_state.pop("event")
                status = "running"
                if new_state.get("needs_input"):
                    status = "needs_input"
                elif next_node(new_state) == END:
                    status = "pending_approval" if new_state["requires_approval"] else "completed"
                self.store.checkpoint(lease, new_state, event, status)
                state = new_state
                started = perf_counter_ns()
        except (Conflict, sqlite3.Error):
            raise
        except Exception as exc:
            # No exception body, input, secret or upstream response is copied into the trace.
            node = next_node(state)
            log.warning("Run %s failed at %s (%s)", lease.run_id, node, type(exc).__name__)
            event = {
                "node": node,
                "status": "failed",
                "error": "step_failed",
                "duration_ms": round((perf_counter_ns() - started) / 1e6, 3),
            }
            self.store.checkpoint(lease, state, event, "failed")
