from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, Header, HTTPException

from app.config import Settings, get_settings

Config = Annotated[Settings, Depends(get_settings)]


def _check(supplied: str | None, expected: str) -> None:
    if (
        not supplied
        or not expected.strip()
        or not compare_digest(supplied.encode(), expected.encode())
    ):
        raise HTTPException(status_code=401, detail="Invalid role key")


async def require_api_key(settings: Config, x_api_key: str | None = Header(default=None)) -> None:
    _check(x_api_key, settings.api_key)


async def require_reviewer(
    settings: Config, x_review_key: str | None = Header(default=None)
) -> None:
    if not settings.reviewer_enabled:
        raise HTTPException(status_code=503, detail="Configure a separate REVIEWER_KEY")
    _check(x_review_key, settings.reviewer_key)


async def require_quote_reviewer(
    settings: Config,
    x_api_key: str | None = Header(default=None),
    x_review_key: str | None = Header(default=None),
) -> None:
    # Preserve the original single-key quote sandbox only in unconfigured demo mode.
    if settings.demo_mode and not settings.reviewer_key:
        _check(x_api_key, settings.api_key)
    else:
        await require_reviewer(settings, x_review_key)
