"""Tests for :mod:`intake.sandbox`, the killable child-process runner."""

import math
import multiprocessing
import os
import sys
import time
import unittest
from collections.abc import Callable
from typing import TypeVar
from unittest.mock import patch

from intake import sandbox
from intake.sandbox import Budget, bounded, child

if sys.platform != "win32":
    import resource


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

    @unittest.skipUnless(sys.platform == "linux", "RLIMIT_AS is enforced on Linux")
    def test_memory_hungry_child_fails_cleanly(self) -> None:
        """A child allocating past its address-space cap reports a failure."""
        budget = Budget(5, BoomError, "timed out", "failed", memory_bytes=128 << 20)
        with self.assertRaisesRegex(BoomError, "^failed$"):
            bounded(bytearray, 512 << 20, budget)
        # The same budget still runs ordinary work.
        self.assertEqual(bounded(math.sqrt, 9.0, budget), 3.0)

    def test_child_start_failure_is_a_safe_error(self) -> None:
        """Running out of processes shows a retry message, not a server error."""
        # A dead fork server surfaces as EOFError rather than OSError.
        for failure in (OSError("EAGAIN"), EOFError()):
            with (
                self.subTest(type(failure).__name__),
                patch.object(sandbox._CONTEXT.Process, "start", side_effect=failure),
                self.assertRaisesRegex(BoomError, "busy"),
            ):
                bounded(math.sqrt, 9.0, BUDGET)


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

    def test_child_applies_the_memory_cap_first(self) -> None:
        """With a cap, the child limits itself before running the work."""
        with patch.object(sandbox, "limit_memory") as limit:
            receiver, sender = multiprocessing.Pipe(duplex=False)
            child(sender, math.sqrt, 4.0, BoomError, 1 << 20)
            self.assertEqual(receiver.recv(), ("ok", 2.0))
        limit.assert_called_once_with(1 << 20)

    @unittest.skipIf(sys.platform == "win32", "Windows has no resource module")
    def test_limit_memory_respects_the_hard_limit(self) -> None:
        """The soft cap never exceeds an existing hard limit."""
        infinity = resource.RLIM_INFINITY
        for hard, expected in ((infinity, 1 << 30), (1 << 20, 1 << 20)):
            with (
                self.subTest(hard=hard),
                patch.object(resource, "getrlimit", return_value=(infinity, hard)),
                patch.object(resource, "setrlimit") as setrlimit,
            ):
                sandbox.limit_memory(1 << 30)
                setrlimit.assert_called_once_with(resource.RLIMIT_AS, (expected, hard))

    def test_safe_errors_cross_the_process_boundary(self) -> None:
        """A safe error raised in the child keeps its message."""
        with self.assertRaisesRegex(BoomError, "^shown$"):
            bounded(explode, "shown", BUDGET)


if __name__ == "__main__":
    unittest.main()
