from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

Route = Literal["research", "document", "data", "action"]


class ROIInput(BaseModel):
    """Amounts in one currency for one agreed period."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    revenue_gain: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    cost_saving: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    implementation_cost: Decimal = Field(gt=0, max_digits=12, decimal_places=2)

    @field_serializer("*", when_used="json")
    def serialize_amount(self, value: Decimal) -> str:
        return format(value, ".2f")

    @field_validator("*", mode="before")
    @classmethod
    def check_amount(cls, value):
        if isinstance(value, bool):
            raise ValueError("Provide a numeric amount")
        return value


class AgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    query: str = Field(min_length=2, max_length=6000)
    context: str = Field(default="", max_length=20000)
    roi: ROIInput | None = None
    required_articles: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("required_articles")
    @classmethod
    def article_ids(cls, values):
        import re

        if len(set(values)) != len(values) or any(
            not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value) for value in values
        ):
            raise ValueError("Use distinct lowercase article IDs")
        return values


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ApprovalResponse(BaseModel):
    run_id: str
    status: str


class AgentResponse(ApprovalResponse):
    route: Route | Literal["unrouted"]
    answer: str
    requires_approval: bool
    mode: str
    model: str | None = None
    channel: str | None = None
    plan: list[Route]
    artifacts: dict
    trace: list[dict]
    digest: str | None = None
    error: str | None = None
    approved_at: str | None = None
    decided_at: str | None = None


class ReviewView(AgentResponse):
    query: str
    context: str
