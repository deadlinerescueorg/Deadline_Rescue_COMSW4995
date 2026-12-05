"""Run CPU-heavy parsing of untrusted uploads in a killable child process.

Small hostile files can make third-party parsers spin for minutes: a 3.7 KB
PDF whose compressed content stream inflates to megabytes of text operators,
or an ``.ics`` rule such as ``FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30`` that never
matches, so the recurrence library walks every day up to the year 9999. Size
caps catch the obvious cases cheaply, but only a wall-clock limit bounds the
rest. Python threads cannot be stopped, so :func:`bounded` runs the work in a
separate process and kills it when the budget is spent.

Children come from a ``forkserver`` (``spawn`` where unavailable), never a
plain ``fork`` of the multi-threaded web server. The parsing modules are
preloaded into the fork server, so each call costs a fork rather than a fresh
interpreter. Each child may grow its address space by a fixed amount past its
starting size (where the platform supports ``RLIMIT_AS``), so a file that
inflates to tens of megabytes fails on its own instead of adding up across
many concurrent uploads. The wall-clock budget is measured from the child
reporting that it is ready, so a heavily loaded host that is slow to start a
child does not time out an honest file; start-up has its own, longer bound.
The cap is measured from the starting size because
that varies: a fork-server child re-imports the parent's ``__main__``, which
under a heavy entry point (OR-Tools, NumPy) is already hundreds of MiB.
"""

import logging
import multiprocessing
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, cast

if sys.platform != "win32":  # Windows has no resource module.
    import resource

if TYPE_CHECKING:  # ForkServerContext does not exist on Windows.
    from multiprocessing.context import ForkServerContext, SpawnContext

Arg = TypeVar("Arg")
Result = TypeVar("Result")

_CONTEXT: "ForkServerContext | SpawnContext"
if "forkserver" in multiprocessing.get_all_start_methods():
    _CONTEXT = multiprocessing.get_context("forkserver")
    _CONTEXT.set_forkserver_preload(["intake.calendars", "intake.documents"])
else:  # Windows has no fork server.
    _CONTEXT = multiprocessing.get_context("spawn")
LOG = logging.getLogger(__name__)


class ParserError(Exception):
    """Log-safe stand-in for a parser error: carries only its type name.

    The real exception may echo file contents in its message or frames, so it
    is never logged; this never-raised copy has no traceback.
    """


# Seconds to wait for a killed child to exit before giving up on it.
_REAP_SECONDS = 5
# Address space each child may add past its starting size. Parsing a typical
# PDF adds well under 60 MB, so this leaves ample room for honest files.
MEMORY_LIMIT_BYTES = 256 << 20
# Shown when the operating system refuses to start a child (out of processes
# or memory); the upload itself may be fine.
UNAVAILABLE = "The server is busy. Retry in a moment."
# Children allowed at once. Each may burn 15 s of CPU and 256 MiB, so with
# about 40 request workers an unbounded fan-out would exhaust the host. The
# limit follows the CPU count, floored so a one-core host still parses one
# file while another waits, and capped so a large host does not let many
# 256 MiB children pile up.
MIN_SLOTS = 2
MAX_SLOTS = 8


def slot_limit() -> int:
    """Return how many children may run at once: ``cpu_count`` clamped to 2-8."""
    return max(MIN_SLOTS, min(MAX_SLOTS, os.cpu_count() or 1))


_SLOTS = threading.BoundedSemaphore(slot_limit())

# First message of every child that got as far as starting the work. The
# budget's clock starts when the parent reads it, so a host too busy to start
# a child quickly does not eat the time the parser needs.
READY: tuple[str, str] = ("ready", "")
# Longest the parent waits for READY. Start-up never touches the uploaded
# file, so a hostile file cannot stretch it; only a starved host can. Past it
# the student is told the server is busy and may retry.
STARTUP_SECONDS = 30.0


def address_space() -> int:
    """Return this process's current virtual memory size in bytes.

    Reads ``/proc/self/statm`` (Linux). Elsewhere it returns 0, which is safe:
    macOS does not enforce ``RLIMIT_AS`` and Windows skips the cap.
    """
    try:
        pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return 0
    return pages * resource.getpagesize()


def limit_memory(headroom: int) -> None:
    """Let this process grow its address space by ``headroom`` bytes at most.

    Allocations past the cap raise :class:`MemoryError`. The cap never exceeds
    an existing hard limit. Windows has no ``resource`` module, so the cap is
    skipped there and only the time limit applies.
    """
    if sys.platform == "win32":
        return
    limit = address_space() + headroom
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))


def child(
    conn: Connection,
    func: Callable[[Arg], Result],
    arg: Arg,
    safe: type[Exception],
    memory_bytes: int | None = None,
) -> None:
    """Child-process entry point: send ``func(arg)`` or its error to ``conn``.

    Exceptions of type ``safe`` carry student-facing messages and are sent as
    is. Anything else (including library errors that may echo file contents,
    and :class:`MemoryError` past the ``memory_bytes`` cap) is reported only
    as a failure flag. Tests call this in-process without a cap.
    """
    try:
        if memory_bytes is not None:
            limit_memory(memory_bytes)
        # Start-up (fork, imports, the memory cap) is over: the parent's
        # wall-clock budget for the work itself begins now.
        conn.send(READY)
        conn.send(("ok", func(arg)))
    except safe as exc:
        conn.send(("error", str(exc)))
    except Exception as exc:
        # Parser internals can echo file contents in their message or in the
        # frames' locals, so neither the message nor a traceback is logged:
        # only the exception type, which is enough to spot a parser bug.
        LOG.warning(
            "Parsing failed in the sandbox child",
            exc_info=ParserError(type(exc).__name__),
        )
        conn.send(("failed", ""))
    finally:
        conn.close()


@dataclass(frozen=True)
class Budget:
    """Limits and student-facing messages for one :func:`bounded` call.

    Attributes:
        seconds: Wall-clock budget for the work, counted from the moment the
            child reports it is ready. Start-up before that is bounded
            separately by :data:`STARTUP_SECONDS`.
        error: Exception type whose message may be shown to the student; the
            child's errors of this type are re-raised with the same message.
        timeout: Message used when the budget is exceeded.
        failure: Message used when the child fails unexpectedly, including
            running out of its memory cap.
        memory_bytes: Address space the child may add past its starting size.
    """

    seconds: float
    error: type[Exception]
    timeout: str
    failure: str
    memory_bytes: int = MEMORY_LIMIT_BYTES


def bounded(func: Callable[[Arg], Result], arg: Arg, budget: Budget) -> Result:
    """Return ``func(arg)`` computed in a child process within ``budget``.

    Args:
        func: A module-level (picklable) function.
        arg: Its picklable argument.
        budget: Time limit, safe exception type and messages.

    Raises:
        Exception: An instance of ``budget.error`` on any error, timeout or
            crash of the child, or with :data:`UNAVAILABLE` when no child
            process can be started or :data:`MAX_SLOTS`-limited concurrency
            (see :func:`slot_limit`) is already in use.
    """
    # Never queue: a blocked request thread is itself a resource leak, so a
    # full house fails fast and the student retries.
    if not _SLOTS.acquire(blocking=False):
        raise budget.error(UNAVAILABLE)
    try:
        return _run_child(func, arg, budget)
    finally:
        _SLOTS.release()


def _receive(
    receiver: Connection, seconds: float, budget: Budget, expired: str
) -> tuple[str, object]:
    """Read the child's next message, waiting at most ``seconds`` for it.

    Raises:
        Exception: ``budget.error(expired)`` when nothing arrives in time, or
            ``budget.error(budget.failure)`` when the child died silently.
    """
    if not receiver.poll(seconds):
        raise budget.error(expired)
    try:
        message: tuple[str, object] = receiver.recv()
    except EOFError as exc:  # The child died without reporting.
        raise budget.error(budget.failure) from exc
    return message


def _run_child(func: Callable[[Arg], Result], arg: Arg, budget: Budget) -> Result:
    """Start the child, wait up to the budget and return its result.

    The caller holds a concurrency slot; see :func:`bounded` for the errors.
    """
    receiver, sender = _CONTEXT.Pipe(duplex=False)
    args = (sender, func, arg, budget.error, budget.memory_bytes)
    process = _CONTEXT.Process(target=child, args=args, daemon=True)
    try:
        try:
            process.start()
        except PermissionError:
            # A restricted host can allow subprocesses while denying the
            # local socket used by forkserver. Spawn keeps the same isolated
            # parser, memory budget, timeout and concurrency slot.
            if _CONTEXT.get_start_method() != "forkserver":
                raise
            process = multiprocessing.get_context("spawn").Process(
                target=child, args=args, daemon=True
            )
            process.start()
    # Out of processes raises OSError; a dead fork server raises EOFError.
    except (OSError, EOFError) as exc:
        receiver.close()
        raise budget.error(UNAVAILABLE) from exc
    finally:
        sender.close()
    try:
        status, value = _receive(receiver, STARTUP_SECONDS, budget, UNAVAILABLE)
        if (status, value) == READY:
            status, value = _receive(receiver, budget.seconds, budget, budget.timeout)
    finally:
        receiver.close()
        if process.is_alive():
            process.kill()
        process.join(_REAP_SECONDS)
    if status == "ok":
        return cast("Result", value)
    raise budget.error(value if status == "error" else budget.failure)
