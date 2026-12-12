import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from app.quote_api import quote_router
from app.quotes import QuoteDesk


class QuoteApiTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = FastAPI()
        app.include_router(quote_router(QuoteDesk(Path(folder.name) / "api.db")))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.order = dict(request_id="Q", customer_ref="TEST", sku="OPS", units=10)
        self.headers = {"x-api-key": get_settings().api_key}

    def test_auth_and_input(self):
        self.assertEqual(self.client.post("/v1/quotes", json=self.order).status_code, 401)
        self.client.headers.update(self.headers)
        self.assertEqual(self.client.get("/v1/quotes/Q").status_code, 404)
        for invalid in ({"units": True}, {"units": 2.5}, {"price": "1"}, {"sku": "XXX"}):
            result = self.client.post("/v1/quotes", json={**self.order, **invalid})
            self.assertEqual(result.status_code, 422)

    def test_review_and_retries(self):
        self.client.headers.update(self.headers)
        row = self.client.post("/v1/quotes", json=self.order).json()
        self.assertIsNone(row["crm_ref"])
        url = "/v1/quotes/Q/decision"
        invalid = dict(digest="0" * 64, decision="approved")
        self.assertEqual(self.client.post(url, json=invalid).status_code, 409)
        review = dict(digest=row["digest"], decision="approved")
        accepted = self.client.post(url, json=review).json()
        self.assertEqual(accepted["crm_ref"], "Q")
        self.assertEqual(self.client.post(url, json=review).json(), accepted)
        self.assertEqual(self.client.get("/v1/quotes/Q").json(), accepted)
        review["decision"] = "rejected"
        self.assertEqual(self.client.post(url, json=review).status_code, 409)
