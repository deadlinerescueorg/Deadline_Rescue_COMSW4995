"""The shared language core: header parsing, catalogs and localized errors.

Includes the parity check over every catalog in the app: each English key has
a Spanish key, and both use exactly the same ``{placeholders}``.
"""

import asyncio
import string
import unittest

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from agent.messages import CATALOG as AGENT_MESSAGES
from agent.texts_errors import AGENT_ERRORS
from agent.texts_extension import EXTENSION
from intake.texts_errors import INTAKE_ERRORS
from scheduling.language import (
    Catalog,
    LocalizedHTTPException,
    explicit_language,
    header_language,
    install_localized_errors,
    localized_error_handler,
    request_language,
)
from scheduling.texts_calendar import CALENDAR
from scheduling.texts_errors import SCHEDULING_ERRORS
from scheduling.texts_explain import EXPLAIN
from scheduling.texts_pace import PACE
from scheduling.texts_recap import RECAP
from scheduling.texts_validation import VALIDATION
from scheduling.texts_whatif import WHAT_IF

CATALOGS = {
    "agent messages": AGENT_MESSAGES,
    "agent errors": AGENT_ERRORS,
    "intake errors": INTAKE_ERRORS,
    "scheduling errors": SCHEDULING_ERRORS,
    "explanations": EXPLAIN,
    "pace": PACE,
    "recap": RECAP,
    "what-if": WHAT_IF,
    "calendar": CALENDAR,
    "validation": VALIDATION,
    "extension email": EXTENSION,
}
SAMPLE = Catalog(
    {"due": "Due {when}.", "plain": "Nothing to fill."},
    {"due": "Vence {when}.", "plain": "Nada que llenar."},
)


def fields(template: str) -> set[str]:
    """Return the ``{field}`` names a format template uses."""
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


class HeaderTests(unittest.TestCase):
    """Which language a request asks for."""

    def test_explicit_tags(self) -> None:
        """Spanish tags read as Spanish, other tags as English, none as None."""
        for tag in ("es", "es-MX", "ES_ar", " es ", "es-419,en;q=0.5"):
            self.assertEqual(explicit_language(tag), "es", tag)
        for tag in ("en", "en-US", "fr", "pt-BR"):
            self.assertEqual(explicit_language(tag), "en", tag)
        self.assertIsNone(explicit_language(None))
        for blank in ("", "auto", "*", "  "):
            self.assertIsNone(explicit_language(blank), blank)

    def test_choice_then_browser_then_english(self) -> None:
        """``X-Chat-Language`` wins, ``Accept-Language`` is next, else English."""
        self.assertEqual(header_language("es", "en-US"), "es")
        self.assertEqual(header_language("en", "es-MX"), "en")
        self.assertEqual(header_language(None, "es-MX,es;q=0.9"), "es")
        self.assertEqual(header_language("auto", "es"), "es")
        self.assertEqual(header_language(None, None), "en")
        self.assertEqual(header_language(None), "en")
        self.assertEqual(request_language(), "en")
        self.assertEqual(request_language("es-MX"), "es")


class CatalogTests(unittest.TestCase):
    """Templates, parity and Spanish punctuation."""

    def test_every_catalog_has_both_languages_with_the_same_fields(self) -> None:
        """Same keys in both languages, and the same placeholders per key."""
        for name, catalog in CATALOGS.items():
            with self.subTest(catalog=name):
                self.assertEqual(set(catalog.en), set(catalog.es))
                for key, english in catalog.en.items():
                    self.assertEqual(fields(english), fields(catalog.es[key]), key)
                    self.assertTrue(catalog.es[key].strip(), key)

    def test_text_fills_fields_in_either_language(self) -> None:
        """English is the default for anything but Spanish."""
        self.assertEqual(SAMPLE.text("en", "due", when="Fri"), "Due Fri.")
        self.assertEqual(SAMPLE.text("es", "due", when="vie"), "Vence vie.")

    def test_spanish_text_is_not_rewritten(self) -> None:
        """Filled-in fields (even a title ending in ``p. m.``) pass through."""
        self.assertEqual(
            SAMPLE.text("es", "due", when="Clase 3 p. m."), "Vence Clase 3 p. m.."
        )


class LocalizedHTTPExceptionTests(unittest.TestCase):
    """Errors keep English ``detail`` and answer in the request's language."""

    def setUp(self) -> None:
        """A tiny app with one catalog error and one plain error."""
        app = FastAPI()
        install_localized_errors(app)

        @app.get("/localized")
        def localized() -> None:
            raise LocalizedHTTPException(
                409, SAMPLE, "due", headers={"Retry-After": "3"}, when="Fri"
            )

        @app.get("/plain")
        def plain() -> None:
            raise HTTPException(404, "Plain English.")

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_detail_is_english_and_render_gives_spanish(self) -> None:
        """Code that reads ``detail`` sees the original English."""
        error = LocalizedHTTPException(409, SAMPLE, "due", when="Fri")
        self.assertEqual(error.detail, "Due Fri.")
        self.assertEqual(error.render("es"), "Vence Fri.")
        self.assertIsNone(error.headers)

    def test_responses_follow_the_headers(self) -> None:
        """Spanish on request; English otherwise; headers and status kept."""
        spanish = self.client.get("/localized", headers={"X-Chat-Language": "es"})
        self.assertEqual(spanish.status_code, 409)
        self.assertEqual(spanish.json(), {"detail": "Vence Fri."})
        self.assertEqual(spanish.headers["Retry-After"], "3")
        browser = self.client.get("/localized", headers={"Accept-Language": "es-MX"})
        self.assertEqual(browser.json(), {"detail": "Vence Fri."})
        for headers in ({"X-Chat-Language": "en-US"}, {}):
            english = self.client.get("/localized", headers=headers)
            self.assertEqual(english.json(), {"detail": "Due Fri."})
        plain = self.client.get("/plain", headers={"X-Chat-Language": "es"})
        self.assertEqual(plain.json(), {"detail": "Plain English."})

    def test_handler_refuses_anything_but_http_errors(self) -> None:
        """The handler re-raises an exception it was not registered for."""
        scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
        with self.assertRaises(ValueError):
            asyncio.run(localized_error_handler(Request(scope), ValueError("boom")))


if __name__ == "__main__":
    unittest.main()
