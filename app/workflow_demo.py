"""Drive the real FastAPI endpoints in-process, with a scripted reviewer and one injected failure."""

import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings

RUN = "/v1/agent/run"
CASE = {
    "request_id": "pilot",
    "query": "Review approval policy, summarize the document, calculate ROI and send a brief.",
    "context": "Pilot scope: keep manual review for uncertain matches.",
    "roi": {"revenue_gain": 1000, "cost_saving": 500, "implementation_cost": 500},
}


def trace(events):
    for event in events:
        elapsed = f"{event['duration_ms']:.3f} ms" if "duration_ms" in event else ""
        print(
            f"  {event['node']:<11} {event['status']:<9} {event.get('tool', ''):<17} {elapsed}".rstrip()
        )


def main():
    # Ensure this synthetic demo cannot send traces through ambient LangSmith settings.
    os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    from app.api import create_app

    with TemporaryDirectory() as folder:
        settings = Settings(
            _env_file=None,
            api_key=token_urlsafe(),
            reviewer_key=token_urlsafe(),
            demo_mode=True,
            openai_api_key="",
            database_path=str(Path(folder) / "runs.db"),
        )
        submitter = {"x-api-key": settings.api_key}
        reviewer = {"x-review-key": settings.reviewer_key}
        url = f"{RUN}s/pilot"
        print("Synthetic pilot | demo mode | scripted reviewer | no delivery")
        print(CASE["query"])
        print("One period:", CASE["roi"])
        with TestClient(create_app(settings)) as api:
            print("\n1. Inject a failure in the action planner.")
            with patch("app.graph.build_action_plan", side_effect=RuntimeError("injected")):
                failed = api.post(RUN, headers=submitter, json=CASE)
            if failed.status_code != 503 or failed.json().get("status") != "failed":
                raise RuntimeError("Expected the planner to fail")
            previous = failed.json()["trace"]
            trace(previous)
            print(f"  HTTP {failed.status_code} | saved:", ", ".join(failed.json()["artifacts"]))

        print("\n2. Reopen SQLite with a fresh application and resume.")
        with TestClient(create_app(settings)) as api:
            row = api.post(url + "/resume", headers=submitter).raise_for_status().json()
            trace(row["trace"][len(previous) :])
            print(row["status"])
            print(row["answer"])

            print("\n3. The submitter cannot approve. The reviewer inspects the exact draft.")
            proposal = api.get(url + "/review", headers=reviewer).raise_for_status().json()
            body = {"decision": "approved", "digest": proposal["digest"]}
            denied = api.post(url + "/decision", headers=submitter, json=body)
            print("  submitter: HTTP", denied.status_code)
            approved = (
                api.post(url + "/decision", headers=reviewer, json=body).raise_for_status().json()
            )
            replay = (
                api.post(url + "/decision", headers=reviewer, json=body).raise_for_status().json()
            )
            decisions = [item for item in replay["trace"] if item["node"] == "review"]
            print(
                f"  {approved['status']} twice | review events: {len(decisions)} | executed: {replay['artifacts']['action']['executed']}"
            )
            if denied.status_code != 401 or approved != replay or len(decisions) != 1:
                raise RuntimeError("Review invariant failed")

            print("\n4. Missing ROI fields stop the proposal. Document numbers are not inputs.")
            missing = {
                **CASE,
                "request_id": "incomplete",
                "context": "Fiscal year 2026.",
                "roi": None,
            }
            row = api.post(RUN, headers=submitter, json=missing).raise_for_status().json()
            print(f"  {row['status']} | {row['artifacts']['data']['summary']}")

            print("\n5. A higher cost changes the draft. The reviewer rejects it.")
            expensive = {
                **CASE,
                "request_id": "high-cost",
                "roi": {**CASE["roi"], "implementation_cost": 2000},
            }
            row = api.post(RUN, headers=submitter, json=expensive).raise_for_status().json()
            print(" ", row["artifacts"]["data"]["summary"])
            print(" ", row["artifacts"]["action"]["recommendation"])
            expensive_url = f"{RUN}s/high-cost"
            inspected = (
                api.get(expensive_url + "/review", headers=reviewer).raise_for_status().json()
            )
            reject = {"decision": "rejected", "digest": inspected["digest"]}
            result = (
                api.post(expensive_url + "/decision", headers=reviewer, json=reject)
                .raise_for_status()
                .json()
            )
            print(f"  {result['status']} | executed: {result['artifacts']['action']['executed']}")


if __name__ == "__main__":
    main()
