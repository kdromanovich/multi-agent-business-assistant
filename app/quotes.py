"""A local quote desk. Pricing and approvals never depend on a model response."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

# Synthetic, versioned terms. The minimum quantity chooses one tier per order.
_PRICE_BOOK = (
    ("OPS", 1, "19.95", "0", "demo-2026.1/OPS/standard"),
    ("OPS", 10, "19.95", "5", "demo-2026.1/OPS/team"),
    ("OPS", 50, "19.95", "10", "demo-2026.1/OPS/scale"),
    ("PRO", 1, "49.00", "0", "demo-2026.1/PRO/standard"),
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS quote_terms (
    sku TEXT NOT NULL, min_units INTEGER NOT NULL, price TEXT NOT NULL,
    discount_pct TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY (sku, min_units)
);
CREATE TABLE IF NOT EXISTS quotes (
    request_id TEXT PRIMARY KEY, draft TEXT NOT NULL, digest TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'pending_approval'
        CHECK (status IN ('pending_approval','approved','rejected')),
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS sandbox_crm (
    request_id TEXT PRIMARY KEY REFERENCES quotes(request_id),
    customer_ref TEXT NOT NULL, total_usd TEXT NOT NULL, digest TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class QuoteConflict(Exception):
    """The requested change contradicts an existing snapshot or final decision."""


def _review_digest(request_id: str, snapshot: str) -> str:
    return hashlib.sha256(f"{request_id}|{snapshot}".encode()).hexdigest()


def _prepare(order: dict, policy: sqlite3.Row) -> dict:
    subtotal = Decimal(policy["price"]) * order["units"]
    rate = Decimal(policy["discount_pct"])
    # Apply the discount to the whole line and round it once to a cent.
    discount = (subtotal * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    total = subtotal - discount
    return {
        "order": order,
        "policy": dict(policy),
        "subtotal_usd": str(subtotal),
        "discount_usd": str(discount),
        "total_usd": str(total),
        "proposal": (
            f"{order['customer_ref']} | {order['units']} × {order['sku']} "
            f"at USD {policy['price']} | {rate}% discount | USD {total} before tax "
            f"[{policy['source']}]"
        ),
    }


class QuoteDesk:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)
            db.executemany("INSERT OR IGNORE INTO quote_terms VALUES (?,?,?,?,?)", _PRICE_BOOK)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _read(db: sqlite3.Connection, request_id: str) -> dict | None:
        row = db.execute(
            """SELECT q.*, c.request_id AS crm_ref
               FROM quotes q LEFT JOIN sandbox_crm c USING (request_id)
               WHERE q.request_id = ?""",
            (request_id,),
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["draft"] = json.loads(result["draft"])
        return result

    def get(self, request_id: str) -> dict:
        with closing(self._connect()) as db:
            record = self._read(db, request_id)
            if not record:
                raise KeyError(request_id)
            return record

    def draft(self, request_id: str, customer_ref: str, sku: str, units: int) -> dict:
        for ref in (request_id, customer_ref, sku):
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ref):
                raise ValueError("Use 1 to 64 letters, digits, underscores or hyphens")
        if type(units) is not int or not 1 <= units <= 100_000:
            raise ValueError("Units must be an integer from 1 to 100000")
        order = {"customer_ref": customer_ref, "sku": sku, "units": units}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._read(db, request_id)
            if existing:
                if existing["draft"]["order"] != order:
                    raise QuoteConflict("Request ID already used for another order")
                return existing
            policy = db.execute(
                """SELECT source, min_units, price, discount_pct FROM quote_terms
                   WHERE sku = ? AND min_units <= ? ORDER BY min_units DESC LIMIT 1""",
                (sku, units),
            ).fetchone()
            if not policy:
                raise ValueError("No applicable pricing rule for this SKU")
            snapshot = json.dumps(_prepare(order, policy), sort_keys=True)
            digest = _review_digest(request_id, snapshot)
            db.execute(
                "INSERT INTO quotes(request_id,draft,digest) VALUES (?,?,?)",
                (request_id, snapshot, digest),
            )
            return self._read(db, request_id)

    def decide(self, request_id: str, digest: str, decision: str) -> dict:
        if decision not in ("approved", "rejected"):
            raise ValueError("Explicit approval or rejection required")
        with closing(self._connect()) as db, db:
            # Serialize local writers. The decision and CRM entry commit together.
            db.execute("BEGIN IMMEDIATE")
            quote = self._read(db, request_id)
            if not quote:
                raise KeyError(request_id)
            current = json.dumps(quote["draft"], sort_keys=True)
            if digest != quote["digest"] or digest != _review_digest(request_id, current):
                raise QuoteConflict("Review the exact draft before deciding")
            if quote["status"] == decision:
                return quote
            if quote["status"] != "pending_approval":
                raise QuoteConflict("A final decision already exists")
            db.execute(
                "UPDATE quotes SET status=?, decided_at=CURRENT_TIMESTAMP WHERE request_id=?",
                (decision, request_id),
            )
            if decision == "approved":
                draft = quote["draft"]
                db.execute(
                    "INSERT INTO sandbox_crm(request_id,customer_ref,total_usd,digest) "
                    "VALUES (?,?,?,?)",
                    (request_id, draft["order"]["customer_ref"], draft["total_usd"], digest),
                )
            return self._read(db, request_id)
