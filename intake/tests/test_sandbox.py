"""Tests for :mod:`intake.sandbox`, the killable child-process runner."""

import math
import multiprocessing
import os
import sys
import threading
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar
from unittest.mock import MagicMock, patch

from intake import sandbox
from intake.sandbox import Budget, bounded, child

if sys.platform != "win32":
    import resource


class BoomError(ValueError):
    """A student-safe error type used by these tests."""


BUDGET = Budget(5, BoomError, "timed out", "failed")
T = TypeVar("T")


class ConcurrencyLimitTests(unittest.TestCase):
    """At most ``slot_limit()`` children run at once; extra calls fail fast."""

    def test_limit_scales_with_cpus_within_floor_and_ceiling(self) -> None:
        """The slot count follows cpu_count but is clamped to [MIN, MAX]."""
        for cpus, expected in [
            (None, sandbox.MIN_SLOTS),
            (1, sandbox.MIN_SLOTS),
            (4, 4),
            (10_000, sandbox.MAX_SLOTS),
        ]:
            with (
                self.subTest(cpus=cpus),
                patch.object(os, "cpu_count", return_value=cpus),
            ):
                self.assertEqual(sandbox.slot_limit(), expected)

    def test_call_is_refused_without_blocking_when_no_slot_is_free(self) -> None:
        """A full semaphore raises the busy error and starts no child."""
        slots = threading.BoundedSemaphore(1)
        self.assertTrue(slots.acquire(blocking=False))
        with (
            patch.object(sandbox, "_SLOTS", slots),
            patch.object(sandbox, "_CONTEXT") as context,
            self.assertRaisesRegex(BoomError, f"^{sandbox.UNAVAILABLE}$"),
        ):
            bounded(math.sqrt, 9.0, BUDGET)
        context.Process.assert_not_called()

    def test_slot_is_released_after_success_error_and_timeout(self) -> None:
        """Every outcome frees the slot, so a one-slot limit never wedges."""
        slots = threading.BoundedSemaphore(1)
        short = Budget(0.5, BoomError, "timed out", "failed")
        with patch.object(sandbox, "_SLOTS", slots):
            self.assertEqual(bounded(math.sqrt, 9.0, BUDGET), 3.0)
            with self.assertRaises(BoomError):
                bounded(math.sqrt, -1.0, BUDGET)
            with self.assertRaises(BoomError):
                bounded(time.sleep, 30, short)
            self.assertTrue(slots.acquire(blocking=False))
            slots.release()

    def test_slot_is_released_when_the_child_cannot_start(self) -> None:
        """A start failure (out of processes) still frees the slot."""
        slots = threading.BoundedSemaphore(1)
        with (
            patch.object(sandbox, "_SLOTS", slots),
            patch.object(sandbox, "_CONTEXT") as context,
        ):
            context.Pipe.return_value = (MagicMock(), MagicMock())
            context.Process.return_value.start.side_effect = OSError("no pids")
            with self.assertRaisesRegex(BoomError, "busy"):
                bounded(math.sqrt, 9.0, BUDGET)
        self.assertTrue(slots.acquire(blocking=False))

    def test_parallel_caller_beyond_the_limit_is_refused(self) -> None:
        """While one call holds the only slot, a second is refused at once."""
        entered, proceed = threading.Event(), threading.Event()
        receiver = MagicMock()

        def poll(_seconds: float) -> bool:
            entered.set()  # The first call now holds its slot, mid-flight.
            return proceed.wait(5)

        receiver.poll.side_effect = poll
        receiver.recv.return_value = ("ok", 1)
        outcome: list[int] = []
        with (
            patch.object(sandbox, "_SLOTS", threading.BoundedSemaphore(1)),
            patch.object(sandbox, "_CONTEXT") as context,
        ):
            context.Pipe.return_value = (receiver, MagicMock())
            context.Process.return_value.is_alive.return_value = False
            holder = threading.Thread(
                target=lambda: outcome.append(bounded(abs, 1, BUDGET))
            )
            holder.start()
            self.assertTrue(entered.wait(5))
            with self.assertRaisesRegex(BoomError, "busy"):
                bounded(abs, 2, BUDGET)
            proceed.set()
            holder.join(5)
            self.assertEqual(outcome, [1])
            self.assertEqual(bounded(abs, 3, BUDGET), 1)  # Slot was freed.


def slow_context(delay: float, work: float, final: tuple[str, object]) -> MagicMock:
    """Fake process context for a child that is slow to start.

    The child reports ready after ``delay`` seconds (a busy host forking and
    importing), then answers ``final`` after ``work`` more seconds.
    """
    receiver, own = multiprocessing.Pipe(duplex=False)

    def run() -> None:
        try:
            time.sleep(delay)
            own.send(sandbox.READY)
            time.sleep(work)
            own.send(final)
        except OSError:  # The parent gave up and closed its end.
            pass

    context = MagicMock()
    context.Pipe.return_value = (receiver, MagicMock())
    process = context.Process.return_value
    process.start.side_effect = lambda: threading.Thread(
        target=run, daemon=True
    ).start()
    process.is_alive.return_value = False
    return context


class SlowStartTests(unittest.TestCase):
    """The time budget runs from the child being ready, not from its launch."""

    def run_slow(
        self, delay: float, work: float, seconds: float, final: tuple[str, object]
    ) -> object:
        """Call :func:`bounded` against a fake child that starts after ``delay``."""
        budget = Budget(seconds, BoomError, "timed out", "failed")
        with patch.object(sandbox, "_CONTEXT", slow_context(delay, work, final)):
            return bounded(abs, 1, budget)

    def test_a_slow_start_does_not_spend_the_work_budget(self) -> None:
        """Start-up taking twice the budget still leaves the child its budget."""
        self.assertEqual(self.run_slow(1.0, 0.1, 0.5, ("ok", 3.0)), 3.0)

    def test_work_that_overruns_after_the_child_is_ready_times_out(self) -> None:
        """The budget still bounds the parsing itself."""
        with self.assertRaisesRegex(BoomError, "^timed out$"):
            self.run_slow(0.1, 3.0, 0.3, ("ok", 3.0))

    def test_a_child_that_never_gets_ready_reports_a_busy_server(self) -> None:
        """Start-up is bounded too, and the student is asked to retry."""
        with (
            patch.object(sandbox, "STARTUP_SECONDS", 0.3),
            self.assertRaisesRegex(BoomError, f"^{sandbox.UNAVAILABLE}$"),
        ):
            self.run_slow(3.0, 0.0, 5.0, ("ok", 3.0))

    def test_errors_after_a_slow_start_keep_their_message(self) -> None:
        """A safe error from a late child is still the student's message."""
        with self.assertRaisesRegex(BoomError, "^shown$"):
            self.run_slow(0.5, 0.0, 0.2, ("error", "shown"))

    def test_the_startup_allowance_is_generous_but_bounded(self) -> None:
        """Start-up may take far longer than parsing, but never forever."""
        self.assertGreaterEqual(sandbox.STARTUP_SECONDS, 30)
        self.assertLessEqual(sandbox.STARTUP_SECONDS, 120)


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

    @unittest.skipUnless(sys.platform == "linux", "RLIMIT_AS is enforced on Linux")
    def test_cap_is_headroom_over_the_child_start_size(self) -> None:
        """A child that starts large (heavy imports) still gets its full cap.

        A forkserver child re-imports the parent's ``__main__``; under a heavy
        entry point (the agent evaluation imports OR-Tools) it starts at
        hundreds of MiB, so an absolute cap left no room to parse anything.
        16 MiB is far below any Python process's starting size, so only a
        cap measured from the start size lets the child allocate 4 MiB.
        """
        budget = Budget(5, BoomError, "timed out", "failed", memory_bytes=16 << 20)
        self.assertEqual(bounded(allocate, 4 << 20, budget), 4 << 20)

    @unittest.skipUnless(
        "forkserver" in multiprocessing.get_all_start_methods(), "POSIX"
    )
    def test_denied_forkserver_can_use_an_isolated_spawn_child(self) -> None:
        """A host denying forkserver sockets still parses in a bounded child."""
        with patch.object(
            sandbox._CONTEXT.Process, "start", side_effect=PermissionError
        ):
            self.assertEqual(bounded(math.sqrt, 9.0, BUDGET), 3.0)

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


def allocate(size: int) -> int:
    """Allocate ``size`` bytes and report the length (picklable for children)."""
    return len(bytearray(size))


def explode(message: str) -> None:
    """Raise the safe error type (module level so it can be pickled)."""
    raise BoomError(message)


class ChildTests(unittest.TestCase):
    """The child entry point, run in-process so coverage can trace it."""

    def receive(self, func: Callable[[T], object], arg: T) -> object:
        """Run :func:`child` in this process and return what it sent."""
        receiver, sender = multiprocessing.Pipe(duplex=False)
        child(sender, func, arg, BoomError)
        # The child says it is ready before it starts the work, so the parent
        # can start its clock then (see ``bounded``).
        self.assertEqual(receiver.recv(), sandbox.READY)
        message: object = receiver.recv()
        return message

    def test_messages(self) -> None:
        """Results, safe errors and other failures are tagged distinctly."""
        self.assertEqual(self.receive(math.sqrt, 4.0), ("ok", 2.0))
        self.assertEqual(self.receive(explode, "shown"), ("error", "shown"))
        self.assertEqual(self.receive(math.sqrt, -1.0), ("failed", ""))

    def test_failure_log_never_carries_the_message_or_traceback(self) -> None:
        """A parser error that echoes file text is logged by type only."""

        def leak(secret: str) -> object:
            raise KeyError(f"page text: {secret}")

        with self.assertLogs("intake.sandbox", "WARNING") as logs:
            self.assertEqual(self.receive(leak, "SECRET-PHRASE"), ("failed", ""))
        (record,) = logs.records
        assert record.exc_info is not None
        self.assertIsNone(record.exc_info[2])
        self.assertNotIn("SECRET-PHRASE", record.getMessage())
        self.assertNotIn("SECRET-PHRASE", logs.output[0])
        self.assertIn("KeyError", logs.output[0])

    def test_child_applies_the_memory_cap_first(self) -> None:
        """With a cap, the child limits itself before running the work."""
        with patch.object(sandbox, "limit_memory") as limit:
            receiver, sender = multiprocessing.Pipe(duplex=False)
            child(sender, math.sqrt, 4.0, BoomError, 1 << 20)
            self.assertEqual(receiver.recv(), sandbox.READY)
            self.assertEqual(receiver.recv(), ("ok", 2.0))
        limit.assert_called_once_with(1 << 20)

    @unittest.skipIf(sys.platform == "win32", "Windows has no resource module")
    def test_limit_memory_respects_the_hard_limit(self) -> None:
        """The soft cap never exceeds an existing hard limit."""
        infinity = resource.RLIM_INFINITY
        for hard, expected in ((infinity, 1 << 30), (1 << 20, 1 << 20)):
            with (
                self.subTest(hard=hard),
                patch.object(sandbox, "address_space", return_value=0),
                patch.object(resource, "getrlimit", return_value=(infinity, hard)),
                patch.object(resource, "setrlimit") as setrlimit,
            ):
                sandbox.limit_memory(1 << 30)
                setrlimit.assert_called_once_with(resource.RLIMIT_AS, (expected, hard))

    @unittest.skipIf(sys.platform == "win32", "Windows has no resource module")
    def test_limit_is_measured_from_the_current_size(self) -> None:
        """The cap is the current address space plus the headroom."""
        infinity = resource.RLIM_INFINITY
        with (
            patch.object(sandbox, "address_space", return_value=500 << 20),
            patch.object(resource, "getrlimit", return_value=(infinity, infinity)),
            patch.object(resource, "setrlimit") as setrlimit,
        ):
            sandbox.limit_memory(256 << 20)
        setrlimit.assert_called_once_with(resource.RLIMIT_AS, (756 << 20, infinity))

    def test_address_space_is_zero_without_proc(self) -> None:
        """Without ``/proc`` (macOS) the starting size counts as zero."""
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            self.assertEqual(sandbox.address_space(), 0)
        if sys.platform == "linux":
            self.assertGreater(sandbox.address_space(), 0)

    def test_safe_errors_cross_the_process_boundary(self) -> None:
        """A safe error raised in the child keeps its message."""
        with self.assertRaisesRegex(BoomError, "^shown$"):
            bounded(explode, "shown", BUDGET)


if __name__ == "__main__":
    unittest.main()
