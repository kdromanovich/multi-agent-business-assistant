"""Authenticated sandbox endpoints for the quote review workflow."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.quotes import QuoteConflict, QuoteDesk
from app.security import require_api_key, require_quote_reviewer


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    customer_ref: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    sku: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    units: int = Field(ge=1, le=100_000)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approved", "rejected"]


def quote_router(desk: QuoteDesk) -> APIRouter:
    router = APIRouter(prefix="/v1/quotes", tags=["Sandbox quotes"])

    @router.post("", dependencies=[Depends(require_api_key)])
    def draft(payload: Order):
        try:
            return desk.draft(**payload.model_dump())
        except QuoteConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/{request_id}/review", dependencies=[Depends(require_quote_reviewer)])
    @router.get("/{request_id}", dependencies=[Depends(require_api_key)])
    def read(request_id: str):
        try:
            return desk.get(request_id)
        except KeyError as exc:
            raise HTTPException(404, "Quote not found") from exc

    @router.post("/{request_id}/decision", dependencies=[Depends(require_quote_reviewer)])
    def decide(request_id: str, payload: Review):
        try:
            return desk.decide(request_id, payload.digest, payload.decision)
        except KeyError as exc:
            raise HTTPException(404, "Quote not found") from exc
        except QuoteConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    return router
