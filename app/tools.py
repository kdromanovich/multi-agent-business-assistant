from __future__ import annotations

import math
import re
from decimal import Decimal, ROUND_HALF_UP

from app.schemas import ROIInput

DEMO_KNOWLEDGE = {
    "automation": (
        "Prioritize repetitive, rule-based work with measurable handoffs and stable inputs."
    ),
    "rag": (
        "RAG combines retrieval from a knowledge source with generation grounded in "
        "retrieved context."
    ),
    "approval": (
        "Human approval should sit before high-impact external actions such as sending, "
        "paying or deleting."
    ),
}

_TERMS = {
    "automation": {
        "automation",
        "automate",
        "automating",
        "repetitive",
        "автоматизация",
        "автоматизации",
    },
    "rag": {"rag", "retrieval", "grounding", "поиск"},
    "approval": {"approval", "approve", "approvals", "согласование", "согласования", "одобрение"},
}


def search_demo_knowledge(query: str) -> str:
    tokens = set(re.findall(r"\w+", query.casefold()))
    matches = [f"{key}: {value}" for key, value in DEMO_KNOWLEDGE.items() if tokens & _TERMS[key]]
    return "\n".join(matches)


def calculate_roi(
    revenue_gain: float | Decimal,
    cost_saving: float | Decimal,
    implementation_cost: float | Decimal,
) -> dict[str, float]:
    values = ROIInput(
        revenue_gain=revenue_gain, cost_saving=cost_saving, implementation_cost=implementation_cost
    )
    benefit = values.revenue_gain + values.cost_saving
    net = benefit - values.implementation_cost
    roi = (net * 100 / values.implementation_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "benefit": float(benefit),
        "implementation_cost": float(values.implementation_cost),
        "net_gain": float(net),
        "roi_percent": float(roi),
    }


def extract_numbers(text: str) -> list[float]:
    values = re.findall(r"-?\d+(?:[.,]\d+)?", text)
    return [number for value in values if math.isfinite(number := float(value.replace(",", ".")))]


def build_action_plan(query: str) -> list[str]:
    """Reviewer checklist for the explicit action verbs. No permission is granted here."""
    terms = query.casefold()
    checks = []
    for pattern, check in (
        (
            r"\b(?:send|publish|отправ\w*|опубли\w*)\b",
            "Confirm the audience and remove private details before sharing.",
        ),
        (
            r"\b(?:pay|transfer|оплат\w*)\b",
            "Check the payee, currency, amount and any previous transaction.",
        ),
        (
            r"\b(?:delete|удал\w*)\b",
            "Confirm the exact records and a recovery path before removal.",
        ),
        (
            r"\b(?:create\s+task|создай\s+зада\w*)\b",
            "Check for an existing task and confirm the owner and due date.",
        ),
    ):
        if re.search(pattern, terms):
            checks.append(check)
    if not checks:
        checks.append("Confirm the requested change and the person responsible for it.")
    checks.append("Request human approval for this version of the draft.")
    return checks
