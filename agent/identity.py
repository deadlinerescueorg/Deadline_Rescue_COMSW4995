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
a configured header without a strong secret answers 503, and a missing,
duplicated or invalid header answers 401. The intake and scheduling apps served
on their own refuse requests while the header is configured, because only
``agent.api:app`` installs this resolver.

The secret is a permanent pseudonymization key: changing it gives every
student a new, empty workspace, so treat rotation as a data migration.
"""

import base64
import hashlib
import hmac
import os
from typing import Annotated

from fastapi import Cookie, FastAPI, HTTPException, Request, Response

from intake.api import workspace

IDENTITY_HEADER = "DEADLINE_IDENTITY_HEADER"
MIN_SECRET_LENGTH = 32
MAX_IDENTITY_LENGTH = 256


def owner_for(identity: str, secret: str) -> str:
    """Derive a stable, keyed, cookie-shaped owner ID for one identity.

    Surrounding whitespace in the secret is ignored so a trailing newline in an
    env file cannot silently produce a different key on another host.
    """
    key = secret.strip().encode()
    digest = hmac.new(key, identity.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _unauthorized() -> HTTPException:
    """A 401 with the challenge header RFC 7235 requires."""
    return HTTPException(
        401,
        "Sign in to use Deadline Rescue.",
        headers={"WWW-Authenticate": 'Bearer realm="deadline-rescue"'},
    )


def resolve_owner(
    request: Request,
    response: Response,
    dr_workspace: Annotated[str | None, Cookie()] = None,
) -> str:
    """Return the owner from the trusted identity header, or the cookie workspace.

    Exactly one header value is accepted. A second copy (for example a client's
    header that a proxy appended to instead of replacing) or a comma-merged
    value is rejected rather than resolved to either identity.
    """
    header = os.getenv(IDENTITY_HEADER, "").strip()
    if not header:
        return workspace(response, dr_workspace)
    secret = os.getenv("DEADLINE_IDENTITY_SECRET", "").strip()
    if len(secret) < MIN_SECRET_LENGTH:
        raise HTTPException(503, "Sign-in is misconfigured on this server.")
    values = request.headers.getlist(header)
    if len(values) != 1:
        raise _unauthorized()
    identity = values[0].strip()
    if not identity or "," in identity or len(identity) > MAX_IDENTITY_LENGTH:
        raise _unauthorized()
    return owner_for(identity, secret)


def install(*apps: FastAPI) -> None:
    """Resolve the shared ``workspace`` dependency through identity in each app.

    Mounted apps keep their own dependency overrides, so the agent, scheduling
    and intake apps each need the override for their routes.
    """
    for target in apps:
        target.dependency_overrides[workspace] = resolve_owner
