"""Tests for :mod:`intake.sandbox`, the killable child-process runner."""

import math
import multiprocessing
import os
import time
import unittest
from collections.abc import Callable
from typing import TypeVar

from intake.sandbox import Budget, bounded, child


class BoomError(ValueError):
    """A student-safe error type used by these tests."""


BUDGET = Budget(5, BoomError, "timed out", "failed")
T = TypeVar("T")


class BoundedTests(unittest.TestCase):
    """End-to-end behaviour through a real child process."""

    def test_returns_the_child_result(self) -> None:
        """A successful call returns the child's value."""
        self.assertEqual(bounded(math.sqrt, 9.0, BUDGET), 3.0)

    def test_kills_a_child_that_overruns(self) -> None:
        """A call exceeding the budget raises promptly with the timeout text."""
        began = time.perf_counter()
        with self.assertRaisesRegex(BoomError, "^timed out$"):
            bounded(time.sleep, 30, Budget(0.5, BoomError, "timed out", "failed"))
        self.assertLess(time.perf_counter() - began, 5)

    def test_unexpected_errors_are_not_echoed(self) -> None:
        """Library errors become the generic failure message."""
        with self.assertRaisesRegex(BoomError, "^failed$"):
            bounded(math.sqrt, -1.0, BUDGET)

    def test_child_that_dies_silently(self) -> None:
        """A child exiting without a result reports the failure message."""
        with self.assertRaisesRegex(BoomError, "^failed$"):
            bounded(os._exit, 3, BUDGET)


def explode(message: str) -> None:
    """Raise the safe error type (module level so it can be pickled)."""
    raise BoomError(message)


class ChildTests(unittest.TestCase):
    """The child entry point, run in-process so coverage can trace it."""

    def receive(self, func: Callable[[T], object], arg: T) -> object:
        """Run :func:`child` in this process and return what it sent."""
        receiver, sender = multiprocessing.Pipe(duplex=False)
        child(sender, func, arg, BoomError)
        message: object = receiver.recv()
        return message

    def test_messages(self) -> None:
        """Results, safe errors and other failures are tagged distinctly."""
        self.assertEqual(self.receive(math.sqrt, 4.0), ("ok", 2.0))
        self.assertEqual(self.receive(explode, "shown"), ("error", "shown"))
        self.assertEqual(self.receive(math.sqrt, -1.0), ("failed", ""))

    def test_safe_errors_cross_the_process_boundary(self) -> None:
        """A safe error raised in the child keeps its message."""
        with self.assertRaisesRegex(BoomError, "^shown$"):
            bounded(explode, "shown", BUDGET)


if __name__ == "__main__":
    unittest.main()
