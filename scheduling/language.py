"""The language a request wants its server-written text in (English or Spanish).

The UI sends ``X-Chat-Language`` on every ``/api`` request: ``"en"``,
``"es"``, or, when the student chose "Match my browser", the browser's tag
such as ``"es-MX"`` or ``"en-US"``. Everything the server writes for the
student (plan explanations, what-if summaries, the weekly recap, pace
suggestions and error details) is rendered in that language.

This module is the shared core every package uses (``scheduling``, ``intake``
and ``agent``), so it imports nothing from them:

* :func:`explicit_language` reads one tag;
* :func:`header_language` picks the language from ``X-Chat-Language``, then
  ``Accept-Language``, else English;
* :func:`request_language` (and the :data:`RequestLanguage` alias) is the
  FastAPI dependency endpoints declare to receive it;
* :class:`Catalog` holds one area's English and Spanish templates;
* :class:`LocalizedHTTPException` is an ``HTTPException`` whose English ``detail`` is
  re-rendered in the request's language by the handler that
  :func:`install_localized_errors` registers on an app, which also words
  request-validation (422) problems in that language.

English text is never changed by any of this: English is the default and the
catalogs' English templates are the original wording, byte for byte.
"""

import re
from collections.abc import Mapping
from typing import Annotated, Final

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .catalog import Catalog, Lang
from .texts_validation import localize_problem

# ``Catalog`` and ``Lang`` live in ``scheduling.catalog`` (to avoid an import
# cycle) and are re-exported here, where every other module imports them from.
__all__ = [
    "ACCEPT_LANGUAGE",
    "DEFAULT",
    "LANGUAGE_HEADER",
    "Catalog",
    "Lang",
    "LocalizedHTTPException",
    "RequestLanguage",
    "explicit_language",
    "header_language",
    "install_localized_errors",
    "language_of",
    "localized_error_handler",
    "request_language",
    "validation_error_handler",
]

DEFAULT: Final[Lang] = "en"
# Request header the UI sends with the student's chosen (or browser) language.
LANGUAGE_HEADER: Final = "X-Chat-Language"
# The browser's own preference, used only when the UI sent no choice.
ACCEPT_LANGUAGE: Final = "Accept-Language"


def explicit_language(tag: str | None) -> Lang | None:
    """Read a language tag such as ``"es-MX"``; None if absent or ``"auto"``.

    Only the first tag's primary subtag counts, so an ``Accept-Language``
    list such as ``"es-MX,es;q=0.9,en;q=0.8"`` reads as Spanish. Any
    recognised tag that is not Spanish (``"fr"``, ``"en-GB"``) selects
    English, the only other catalog.
    """
    primary = re.split(r"[-_;,\s]", (tag or "").strip().lower(), maxsplit=1)[0]
    if not primary or primary in {"auto", "*"}:
        return None
    return "es" if primary == "es" else "en"


def header_language(chosen: str | None, accepted: str | None = None) -> Lang:
    """Pick the language from ``X-Chat-Language``, then ``Accept-Language``.

    Absent, empty or ``"auto"`` values fall through to the next source, and
    English is the answer when neither names a language.
    """
    return explicit_language(chosen) or explicit_language(accepted) or DEFAULT


def request_language(
    x_chat_language: Annotated[str | None, Header()] = None,
    accept_language: Annotated[str | None, Header()] = None,
) -> Lang:
    """FastAPI dependency: the language this request's text should be in."""
    return header_language(x_chat_language, accept_language)


# Endpoints declare ``lang: RequestLanguage`` to receive the language.
RequestLanguage = Annotated[Lang, Depends(request_language)]


def language_of(request: Request) -> Lang:
    """Read the language from a raw request (for exception handlers)."""
    return header_language(
        request.headers.get(LANGUAGE_HEADER), request.headers.get(ACCEPT_LANGUAGE)
    )


class LocalizedHTTPException(HTTPException):
    """An HTTP error whose detail is written from a catalog template.

    ``detail`` is the English text, so code and tests that read it, and every
    English response, see exactly the original message. The handler that
    :func:`install_localized_errors` registers re-renders it in the request's
    language when that is not English.
    """

    def __init__(
        self,
        status_code: int,
        catalog: Catalog,
        key: str,
        headers: Mapping[str, str] | None = None,
        **fields: object,
    ) -> None:
        """Build the error with its English detail and remember how to redo it."""
        super().__init__(
            status_code,
            catalog.text("en", key, **fields),
            dict(headers) if headers is not None else None,
        )
        self.catalog = catalog
        self.key = key
        self.fields: dict[str, object] = dict(fields)

    def render(self, lang: Lang) -> str:
        """Return the detail in ``lang``."""
        return self.catalog.text(lang, self.key, **self.fields)


async def localized_error_handler(request: Request, exc: Exception) -> Response:
    """Answer a :class:`LocalizedHTTPException` in the request's language.

    The response is otherwise exactly FastAPI's own ``HTTPException`` answer
    (status, headers and ``{"detail": ...}`` body). Any other exception is
    passed to that default handler unchanged.
    """
    if isinstance(exc, LocalizedHTTPException):
        exc = HTTPException(
            exc.status_code, exc.render(language_of(request)), exc.headers
        )
    if not isinstance(exc, HTTPException):
        # Registered only for LocalizedHTTPException, so this is never reached; the
        # check keeps the handler's type honest.
        raise exc
    return await http_exception_handler(request, exc)


async def validation_error_handler(request: Request, exc: Exception) -> Response:
    """Answer a 422 with each problem's message in the request's language.

    English requests get FastAPI's own response untouched. Spanish ones get
    the same body with only each problem's ``msg`` rewritten (see
    :mod:`scheduling.texts_validation`).
    """
    if not isinstance(exc, RequestValidationError):
        raise exc
    lang = language_of(request)
    if lang == "en":
        return await request_validation_exception_handler(request, exc)
    problems = [localize_problem(lang, problem) for problem in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(problems)})


def install_localized_errors(app: FastAPI) -> None:
    """Register the localized error handlers on ``app``.

    Each FastAPI app (including mounted ones) handles its own exceptions, so
    every app that can raise a :class:`LocalizedHTTPException` or a 422
    installs this.
    """
    app.add_exception_handler(LocalizedHTTPException, localized_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
