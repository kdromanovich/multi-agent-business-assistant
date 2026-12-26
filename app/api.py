import sqlite3

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.quote_api import quote_router
from app.quotes import QuoteDesk
from app.schemas import AgentRequest, AgentResponse, ApprovalResponse, ReviewRequest, ReviewView
from app.security import require_api_key, require_reviewer
from app.store import Conflict, MissingRun, RunStore
from app.workflow import ConfigurationError, Workflow


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title=settings.app_name, version="0.2.0")
    app.dependency_overrides[get_settings] = lambda: settings
    store = RunStore(settings.database_path)
    workflow = Workflow(store, settings)
    app.include_router(quote_router(QuoteDesk(settings.database_path)))
    author = [Depends(require_api_key)]
    reviewer = [Depends(require_reviewer)]

    @app.exception_handler(MissingRun)
    async def missing(_request, _error):
        return JSONResponse(status_code=404, content={"detail": "Run not found"})

    @app.exception_handler(Conflict)
    async def conflict(_request, error):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(ConfigurationError)
    async def bad_configuration(_request, error):
        return JSONResponse(status_code=503, content={"detail": str(error)})

    @app.exception_handler(sqlite3.Error)
    async def unavailable(_request, _error):
        return JSONResponse(status_code=503, content={"detail": "Run database unavailable"})

    @app.get("/health")
    def health(response: Response):
        error = settings.configuration_error
        if error:
            response.status_code = 503
        return {
            "status": "misconfigured" if error else "ok",
            "demo_mode": settings.demo_mode,
            "reviewer_enabled": settings.reviewer_enabled,
            "error": error,
        }

    def outcome(row: dict, response: Response) -> dict:
        if row["status"] == "failed":
            response.status_code = 503
        elif row["status"] == "running":
            response.status_code = 202
        return row

    @app.post("/v1/agent/run", response_model=AgentResponse, dependencies=author)
    def run_agent(payload: AgentRequest, response: Response):
        return outcome(workflow.start(payload), response)

    @app.get("/v1/agent/runs/{run_id}", dependencies=author)
    def get_run(run_id: str):
        return store.get(run_id)

    @app.post("/v1/agent/runs/{run_id}/resume", response_model=AgentResponse, dependencies=author)
    def resume(run_id: str, response: Response):
        return outcome(workflow.resume(run_id), response)

    @app.get("/v1/agent/runs/{run_id}/review", response_model=ReviewView, dependencies=reviewer)
    def review(run_id: str):
        return store.get(run_id)

    @app.post(
        "/v1/agent/runs/{run_id}/decision", response_model=AgentResponse, dependencies=reviewer
    )
    def decide(run_id: str, payload: ReviewRequest):
        return store.decide(run_id, payload.decision, payload.digest)

    @app.post(
        "/v1/agent/runs/{run_id}/approve", response_model=ApprovalResponse, dependencies=author
    )
    def approve_run(run_id: str):
        """Backwards-compatible demo for an action with no supporting specialist."""
        if not settings.demo_mode or settings.reviewer_key:
            raise HTTPException(403, "Use the separate reviewer endpoint")
        return store.decide(run_id, "approved", None, legacy_demo=True)

    return app
