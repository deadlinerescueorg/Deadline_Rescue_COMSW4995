"""Tests for the required-status-check versus workflow-job consistency check."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from scripts import check_required_checks as checks

WORKFLOW = """\
name: CI
on:
  pull_request:
  push:
jobs:
  lint:
    name: Lint
  test:
    name: Tests (Python ${{ matrix.python }}, ${{ matrix.os }})
    strategy:
      matrix:
        python: ["3.11", "3.12"]
        os: [linux]
  build: {}
"""

NIGHTLY = """\
on: schedule
jobs:
  nightly:
    name: Nightly
"""


def ruleset(*contexts: str) -> str:
    """Return a ruleset JSON document requiring the given check names."""
    return json.dumps(
        {
            "rules": [
                {"type": "deletion"},
                {
                    "type": "required_status_checks",
                    "parameters": {
                        "required_status_checks": [{"context": c} for c in contexts]
                    },
                },
            ]
        }
    )


class RequiredChecksTests(unittest.TestCase):
    """Ruleset parsing, job-name expansion and the CLI result."""

    def setUp(self) -> None:
        """Point the script at a temporary .github folder."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.rulesets = root / "rulesets"
        self.workflows = root / "workflows"
        self.rulesets.mkdir()
        self.workflows.mkdir()
        (self.workflows / "ci.yml").write_text(WORKFLOW)
        (self.workflows / "nightly.yaml").write_text(NIGHTLY)
        for name, value in (("RULESETS", self.rulesets), ("WORKFLOWS", self.workflows)):
            patcher = patch.object(checks, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_matrix_names_expand_and_only_pull_request_workflows_count(self) -> None:
        """Every matrix combination is produced; schedule-only jobs are not."""
        self.assertEqual(
            checks.pull_request_checks(),
            {
                "Lint",
                "Tests (Python 3.11, linux)",
                "Tests (Python 3.12, linux)",
                "build",
            },
        )

    def test_triggers_accept_every_on_form(self) -> None:
        """A string, a list, a mapping and PyYAML's boolean ``on`` key all work."""
        self.assertEqual(checks.triggers({"on": "push"}), {"push"})
        self.assertEqual(
            checks.triggers({"on": ["push", "pull_request"]}), {"push", "pull_request"}
        )
        self.assertEqual(
            checks.triggers({True: {"pull_request": None}}), {"pull_request"}
        )
        self.assertEqual(checks.triggers({}), set())

    def test_required_checks_name_their_ruleset(self) -> None:
        """Only required_status_checks rules contribute names."""
        (self.rulesets / "main.json").write_text(ruleset("Lint", "build"))
        self.assertEqual(
            checks.required_checks(), {"Lint": "main.json", "build": "main.json"}
        )

    def test_main_passes_when_every_check_is_produced(self) -> None:
        """No output and exit 0 when the ruleset matches the workflows."""
        (self.rulesets / "main.json").write_text(
            ruleset("Lint", "Tests (Python 3.12, linux)")
        )
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(checks.main(), 0)
        self.assertEqual(err.getvalue(), "")

    def test_main_reports_checks_no_job_produces(self) -> None:
        """A renamed job or a dropped matrix value fails with the ruleset name."""
        (self.rulesets / "main.json").write_text(
            ruleset("Lint", "Tests (Python 3.10, linux)", "Nightly")
        )
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(checks.main(), 1)
        report = err.getvalue()
        self.assertIn("main.json: required check 'Nightly'", report)
        self.assertIn("'Tests (Python 3.10, linux)'", report)
        self.assertNotIn("'Lint'", report)


class RepositoryTests(unittest.TestCase):
    """The repository's own rulesets and workflows agree."""

    def test_repository_is_consistent(self) -> None:
        """Every required check in .github/rulesets is produced on pull requests."""
        with redirect_stderr(io.StringIO()):
            self.assertEqual(checks.main(), 0)
