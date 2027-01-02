"""Shared auth and demo-mode helpers for protected API routes."""

from __future__ import annotations

import os
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth import get_auth0_user
from app.settings import get_settings

optional_bearer = HTTPBearer(auto_error=False)


def demo_mode_enabled() -> bool:
    return os.getenv("DEMO_MODE", "false").strip().lower() in {"1", "true", "yes", "on"}


def require_write_access(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_bearer),
) -> dict:
    """
    Gate write/control routes and reads that return health or location data.

    - DEMO_MODE=true (explicit opt-in): allow unauthenticated local/demo use.
    - DEMO_MODE=false (default): require a valid Auth0 bearer token when Auth0 is configured;
      otherwise reject (misconfigured production).
    """
    if demo_mode_enabled():
        return {"mode": "demo"}

    settings = get_settings()
    if not settings.auth0_domain or not settings.auth0_audience:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DEMO_MODE is false but AUTH0_DOMAIN/AUTH0_AUDIENCE are not set",
        )
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return get_auth0_user(credentials)


def require_own_user_id(
    user_id: str,
    claims: dict = Depends(require_write_access),
) -> dict:
    """Raw watch data is readable only by the account whose Auth0 subject is the user_id."""
    if not demo_mode_enabled() and claims.get("sub") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only read your own watch events",
        )
    return claims
