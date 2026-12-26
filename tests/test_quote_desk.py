import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from app.quotes import QuoteConflict, QuoteDesk


class QuoteDeskTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "quotes.db"
        self.book = QuoteDesk(self.path)

    def query(self, statement):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(statement).fetchall()

    def test_tiers_and_rounding(self):
        for units, total, tier in (
            (9, "179.55", "standard"),
            (10, "189.52", "team"),
            (50, "897.75", "scale"),
        ):
            with self.subTest(units=units):
                draft = self.book.draft(str(units), "ACME", "OPS", units)["draft"]
                self.assertEqual(draft["total_usd"], total)
                self.assertEqual(draft["policy"]["source"], f"demo-2026.1/OPS/{tier}")
        self.assertEqual(self.query("SELECT * FROM sandbox_crm"), [])

    def test_unknown_terms_and_bad_quantities(self):
        for sku, units in (("BAD", 1), ("OPS", False), ("OPS", 0), ("OPS", 100_001)):
            with self.assertRaises(ValueError):
                self.book.draft("Q", "ACME", sku, units)
        self.assertEqual(self.query("SELECT * FROM quotes"), [])

    def test_retries_after_price_change_keep_approved_snapshot(self):
        row = self.book.draft("Q", "ACME", "OPS", 10)
        self.query("UPDATE quote_terms SET price='30.00' WHERE sku='OPS'")
        reopened = QuoteDesk(self.path)
        self.assertEqual(reopened.draft("Q", "ACME", "OPS", 10), row)
        with self.assertRaises(QuoteConflict):
            reopened.draft("Q", "ACME", "OPS", 11)
        reopened.decide("Q", row["digest"], "approved")
        self.assertEqual(self.query("SELECT total_usd FROM sandbox_crm"), [("189.52",)])

    def test_receipt_must_match_current_snapshot_inside_transaction(self):
        row = self.book.draft("Q", "ACME", "OPS", 10)
        self.query("UPDATE quotes SET draft=replace(draft, '189.52', '191.52')")
        for decision in ("approved", "rejected"):
            with self.assertRaises(QuoteConflict):
                self.book.decide("Q", row["digest"], decision)
        self.assertEqual(self.book.get("Q")["status"], "pending_approval")
        self.assertEqual(self.query("SELECT * FROM sandbox_crm"), [])

    def test_wrong_digest_and_reject(self):
        row = self.book.draft("Q", "ACME", "OPS", 1)
        with self.assertRaises(QuoteConflict):
            self.book.decide("Q", "0" * 64, "approved")
        self.assertEqual(self.book.get("Q")["status"], "pending_approval")
        result = self.book.decide("Q", row["digest"], "rejected")
        self.assertEqual(self.book.decide("Q", row["digest"], "rejected"), result)
        with self.assertRaises(QuoteConflict):
            self.book.decide("Q", row["digest"], "approved")
        self.assertEqual(self.query("SELECT * FROM sandbox_crm"), [])

    def test_digest_is_bound_to_the_request(self):
        first = self.book.draft("Q1", "ACME", "OPS", 10)
        self.book.draft("Q2", "ACME", "OPS", 10)
        with self.assertRaises(QuoteConflict):
            self.book.decide("Q2", first["digest"], "approved")

    def test_concurrent_approvals(self):
        row = self.book.draft("Q", "ACME", "PRO", 1)
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(self.book.decide, "Q", row["digest"], "approved") for _ in range(12)
            ]
            results = [f.result() for f in futures]
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.query("SELECT request_id FROM sandbox_crm"), [("Q",)])

    def test_crm_failure_rolls_back_decision(self):
        row = self.book.draft("Q", "ACME", "OPS", 1)
        self.query(
            "CREATE TRIGGER down BEFORE INSERT ON sandbox_crm "
            "BEGIN SELECT RAISE(ABORT,'unavailable'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.decide("Q", row["digest"], "approved")
        self.assertEqual(self.book.get("Q"), row)
        self.query("DROP TRIGGER down")
        self.assertEqual(self.book.decide("Q", row["digest"], "approved")["crm_ref"], "Q")
