"""Run sandboxed parsing in-process for tests that are not about the sandbox.

Every real :func:`intake.sandbox.bounded` call starts a child process, about a
tenth of a second each. API-level tests that only need a parsed calendar or PDF
call :func:`use_inline_sandbox` instead; the sandbox itself, hostile files and
the time limits keep real child processes in ``test_sandbox.py``,
``test_calendars.py`` and ``test_pdf.py``.
"""

import unittest
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import patch

from intake.sandbox import Budget

Arg = TypeVar("Arg")
Result = TypeVar("Result")


def inline_bounded(func: Callable[[Arg], Result], arg: Arg, budget: Budget) -> Result:
    """Return ``func(arg)`` computed in this process; ``budget`` is unused."""
    del budget
    return func(arg)


def use_inline_sandbox(test: unittest.TestCase) -> None:
    """Make ``test``'s calendar and PDF parsing run in-process until cleanup."""
    for module in ("intake.calendars", "intake.documents"):
        patcher = patch(f"{module}.bounded", inline_bounded)
        patcher.start()
        test.addCleanup(patcher.stop)
