"""Persist each graph transition without holding a database lock during model calls."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

# Keep the original runs table readable. New tables extend it without rewriting old rows.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, query TEXT NOT NULL, route TEXT NOT NULL, answer TEXT NOT NULL,
    requires_approval INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
    approved_at TEXT
);
CREATE TABLE IF NOT EXISTS progress (
    run_id TEXT PRIMARY KEY REFERENCES runs(id), request_digest TEXT NOT NULL,
    mode TEXT NOT NULL, model TEXT, state TEXT NOT NULL,
    lease TEXT, expires REAL, error TEXT, digest TEXT
);
CREATE TABLE IF NOT EXISTS step_log (
    seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
    occurred_at TEXT NOT NULL, event TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS step_history ON step_log(run_id, seq);
CREATE TABLE IF NOT EXISTS run_reviews (
    run_id TEXT PRIMARY KEY REFERENCES runs(id), digest TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    decided_at TEXT NOT NULL, channel TEXT NOT NULL
);
"""


class MissingRun(LookupError):
    pass


class Conflict(Exception):
    """The requested transition conflicts with the durable run state."""


@dataclass(frozen=True)
class Lease:
    run_id: str
    owner: str
    state: dict


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _digest(value) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _proposal(run_id: str, mode: str, state: dict) -> str:
    return _digest(
        [
            run_id,
            mode,
            state["query"],
            state.get("context", ""),
            state["answer"],
            state["artifacts"],
            state["plan"],
        ]
    )


class RunStore:
    lease_seconds = 90

    def __init__(self, path: str | Path, *, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def create(self, run_id: str, state: dict, mode: str, model: str | None) -> Lease | None:
        fingerprint = _digest([state, mode, model])
        owner = str(uuid4())
        with self._connect(write=True) as db:
            prior = db.execute(
                "SELECT p.request_digest FROM runs r LEFT JOIN progress p ON r.id=p.run_id "
                "WHERE r.id=?",
                (run_id,),
            ).fetchone()
            if prior:
                if prior["request_digest"] != fingerprint:
                    raise Conflict("Request ID already used for different inputs or configuration")
                return None
            db.execute(
                "INSERT INTO runs (id,query,route,answer,requires_approval,status,created_at) "
                "VALUES (?,?,'unrouted','',0,'running',?)",
                (run_id, state["query"], _now()),
            )
            db.execute(
                "INSERT INTO progress (run_id,request_digest,mode,model,state,lease,expires) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    run_id,
                    fingerprint,
                    mode,
                    model,
                    json.dumps(state),
                    owner,
                    self.clock() + self.lease_seconds,
                ),
            )
        return Lease(run_id, owner, state)

    def resume(self, run_id: str, mode: str, model: str | None) -> Lease:
        with self._connect(write=True) as db:
            current = db.execute(
                "SELECT r.status,p.* FROM runs r LEFT JOIN progress p ON r.id=p.run_id WHERE r.id=?",
                (run_id,),
            ).fetchone()
            if current is None:
                raise MissingRun(run_id)
            if (current["mode"], current["model"]) != (mode, model):
                raise Conflict("No compatible checkpoint for this mode and model")
            interrupted = current["status"] == "running" and current["expires"] <= self.clock()
            if current["status"] != "failed" and not interrupted:
                raise Conflict("Only failed runs or expired leases can resume")
            owner = str(uuid4())
            db.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
            db.execute(
                "UPDATE progress SET lease=?, expires=?, error=NULL WHERE run_id=?",
                (owner, self.clock() + self.lease_seconds, run_id),
            )
            self._log(
                db, run_id, {"node": "resume", "status": "expired" if interrupted else "retry"}
            )
            return Lease(run_id, owner, json.loads(current["state"]))

    @staticmethod
    def _log(db, run_id, event):
        db.execute(
            "INSERT INTO step_log (run_id,occurred_at,event) VALUES (?,?,?)",
            (run_id, _now(), json.dumps(event, allow_nan=False)),
        )

    def checkpoint(self, lease: Lease, state: dict, event: dict, status: str) -> None:
        with self._connect(write=True) as db:
            # Any replacement worker fences out a late result from an earlier lease.
            row = db.execute(
                "SELECT mode FROM progress WHERE run_id=? AND lease=?",
                (lease.run_id, lease.owner),
            ).fetchone()
            if row is None:
                raise Conflict("This worker no longer owns the run")
            owner = lease.owner if status == "running" else None
            expires = self.clock() + self.lease_seconds if owner else None
            pending = status == "pending_approval"
            digest = _proposal(lease.run_id, row["mode"], state) if pending else None
            db.execute(
                "UPDATE progress SET state=?,lease=?,expires=?,error=?,digest=? WHERE run_id=?",
                (
                    json.dumps(state, allow_nan=False),
                    owner,
                    expires,
                    event.get("error"),
                    digest,
                    lease.run_id,
                ),
            )
            db.execute(
                "UPDATE runs SET route=?,answer=?,requires_approval=?,status=? WHERE id=?",
                (
                    state.get("route", "unrouted"),
                    state.get("answer", ""),
                    int(pending),
                    status,
                    lease.run_id,
                ),
            )
            self._log(db, lease.run_id, event)

    @staticmethod
    def _read(db, run_id: str) -> dict:
        row = db.execute(
            "SELECT r.*,p.mode,p.model,p.state,p.digest,p.error,v.decided_at,v.channel "
            "FROM runs r LEFT JOIN progress p ON p.run_id=r.id "
            "LEFT JOIN run_reviews v ON v.run_id=r.id WHERE r.id=?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise MissingRun(run_id)
        result = dict(row)
        state = json.loads(result.pop("state") or "{}")
        result.update(
            run_id=run_id,
            requires_approval=result["status"] == "pending_approval",
            mode=result["mode"] or "legacy",
            context=state.get("context", ""),
            plan=state.get("plan", []),
            artifacts=state.get("artifacts", {}),
            trace=[
                {"occurred_at": when, **json.loads(event)}
                for when, event in db.execute(
                    "SELECT occurred_at,event FROM step_log WHERE run_id=? ORDER BY seq",
                    (run_id,),
                )
            ],
        )
        if result["mode"] == "legacy" and row["requires_approval"]:
            result["digest"] = _proposal(run_id, "legacy", result)
        return result

    def get(self, run_id: str) -> dict:
        with self._connect() as db:
            return self._read(db, run_id)

    def decide(self, run_id: str, decision: str, digest: str | None, *, legacy_demo=False) -> dict:
        if decision not in ("approved", "rejected"):
            raise ValueError("An explicit decision is required")
        with self._connect(write=True) as db:
            run = self._read(db, run_id)
            if legacy_demo:
                if run["mode"] not in ("legacy", "demo") or run["plan"] not in ([], ["action"]):
                    raise Conflict("Use the reviewer endpoint for a compound action")
                digest = run["digest"]
            if (
                not digest
                or digest != run["digest"]
                or digest != _proposal(run_id, run["mode"], run)
            ):
                raise Conflict("Review this exact proposal before deciding")
            if run["status"] == decision:
                return run
            if run["status"] != "pending_approval":
                raise Conflict("Run is not awaiting a decision")
            timestamp = _now()
            db.execute(
                "UPDATE runs SET status=?, approved_at=? WHERE id=? AND status='pending_approval'",
                (decision, timestamp if decision == "approved" else None, run_id),
            )
            db.execute(
                "INSERT INTO run_reviews (run_id,digest,decision,decided_at,channel) VALUES (?,?,?,?,?)",
                (
                    run_id,
                    digest,
                    decision,
                    timestamp,
                    "demo-key" if legacy_demo else "reviewer-key",
                ),
            )
            self._log(db, run_id, {"node": "review", "status": decision, "executed": False})
            return self._read(db, run_id)
