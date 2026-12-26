import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from app.store import Conflict, RunStore

REQUEST = {"query": "Send a brief", "context": "", "roi": None}
PROPOSAL = {
    **REQUEST,
    "plan": ["action"],
    "route": "action",
    "cursor": 1,
    "artifacts": {"action": {"summary": "Brief", "executed": False}},
    "answer": "Brief",
}


def pending(store):
    lease = store.create("A", REQUEST, "demo", None)
    store.checkpoint(lease, PROPOSAL, {"node": "action"}, "pending_approval")
    return store.get("A")["digest"]


def test_abandoned_lease_allows_one_replacement_and_fences_late_results(tmp_path):
    now = 0
    store = RunStore(tmp_path / "runs.db", clock=lambda: now)
    first = store.create("A", REQUEST, "demo", None)
    assert store.create("A", REQUEST, "demo", None) is None
    assert store.get("A")["status"] == "running"
    with pytest.raises(Conflict):
        store.resume("A", "demo", None)
    now += store.lease_seconds + 1
    start = Barrier(2, timeout=10)

    def recover():
        start.wait()
        try:
            return store.resume("A", "demo", None)
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        leases = [lease for lease in pool.map(lambda _: recover(), range(2)) if lease]
    assert len(leases) == 1 and leases[0].state == REQUEST
    with pytest.raises(Conflict, match="no longer owns"):
        store.checkpoint(first, {}, {"node": "supervisor"}, "failed")
    store.checkpoint(leases[0], PROPOSAL, {"node": "action"}, "pending_approval")
    assert [step["node"] for step in store.get("A")["trace"]] == ["resume", "action"]


def test_opposite_reviews_have_one_winner(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    digest = pending(store)
    start = Barrier(2, timeout=10)

    def review(decision):
        start.wait()
        try:
            return store.decide("A", decision, digest)["status"]
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(pool.map(review, ["approved", "rejected"]))
    completed = store.get("A")
    assert decisions.count(None) == 1 and completed["status"] in decisions
    assert [step["node"] for step in completed["trace"]] == ["action", "review"]


def test_review_transaction_rolls_back_and_can_be_retried(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    digest = pending(store)
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("""
            CREATE TRIGGER fail_once BEFORE INSERT ON run_reviews
            BEGIN SELECT RAISE(ABORT, 'forced review failure'); END
        """)
        with pytest.raises(sqlite3.IntegrityError, match="forced review failure"):
            store.decide("A", "approved", digest)
        snapshot = store.get("A")
        assert snapshot["status"] == "pending_approval" and snapshot["approved_at"] is None
        assert len(snapshot["trace"]) == 1
        db.execute("DROP TRIGGER fail_once")
    assert store.decide("A", "approved", digest)["status"] == "approved"


def test_stale_digest_does_not_approve_a_changed_draft(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    digest = pending(store)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("UPDATE runs SET answer='Updated proposal' WHERE id='A'")
    with pytest.raises(Conflict, match="exact proposal"):
        store.decide("A", "approved", digest)


def test_preexisting_runs_remain_reviewable_without_reconstructing_a_trace(tmp_path):
    path = tmp_path / "runs.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE runs (
                id TEXT PRIMARY KEY, query TEXT, route TEXT, answer TEXT, requires_approval INTEGER,
                status TEXT, created_at TEXT, approved_at TEXT
            )
        """)
        db.execute(
            "INSERT INTO runs VALUES ('A','Send','action','Old plan',1,'pending_approval','then',NULL)"
        )
    store = RunStore(path)
    old = store.get("A")
    assert old["answer"] == "Old plan" and old["mode"] == "legacy"
    assert old["trace"] == [] and old["plan"] == []
    assert store.decide("A", "rejected", old["digest"])["status"] == "rejected"
