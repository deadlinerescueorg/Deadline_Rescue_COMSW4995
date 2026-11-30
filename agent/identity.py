"""Map an authenticated identity to the workspace owner used by every route.

By default a workspace is the anonymous browser cookie issued by
``intake.api.workspace``. A deployment behind an authenticating reverse proxy
can set ``DEADLINE_IDENTITY_HEADER`` (for example ``X-Forwarded-User``) and
``DEADLINE_IDENTITY_SECRET``. The owner is then an HMAC of the identity, so:

* the same student reaches the same intake data, plan versions, approvals,
  exports and agent memory from any device;
* the raw identity (often an email address) is never stored as the owner;
* the owner has the same 43-character shape as a cookie workspace, so the
  existing storage and checks need no changes.

The header must be set by the proxy and stripped from client requests;
otherwise a client could claim any identity. Misconfiguration fails closed:
a configured header without a strong secret answers 503, and a missing or
invalid header answers 401.
"""

import base64
import hashlib
import hmac
import os
from typing import Annotated

from fastapi import Cookie, FastAPI, HTTPException, Request, Response

from intake.api import workspace

MIN_SECRET_LENGTH = 32
MAX_IDENTITY_LENGTH = 256


def owner_for(identity: str, secret: str) -> str:
    """Derive a stable, keyed, cookie-shaped owner ID for one identity."""
    digest = hmac.new(secret.encode(), identity.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def resolve_owner(
    request: Request,
    response: Response,
    dr_workspace: Annotated[str | None, Cookie()] = None,
) -> str:
    """Return the owner from the trusted identity header, or the cookie workspace."""
    header = os.getenv("DEADLINE_IDENTITY_HEADER", "").strip()
    if not header:
        return workspace(response, dr_workspace)
    secret = os.getenv("DEADLINE_IDENTITY_SECRET", "")
    if len(secret) < MIN_SECRET_LENGTH:
        raise HTTPException(503, "Sign-in is misconfigured on this server.")
    identity = request.headers.get(header, "").strip()
    if not identity or len(identity) > MAX_IDENTITY_LENGTH:
        raise HTTPException(401, "Sign in to use Deadline Rescue.")
    return owner_for(identity, secret)


def install(*apps: FastAPI) -> None:
    """Resolve the shared ``workspace`` dependency through identity in each app.

    Mounted apps keep their own dependency overrides, so the agent, scheduling
    and intake apps each need the override for their routes.
    """
    for target in apps:
        target.dependency_overrides[workspace] = resolve_owner
