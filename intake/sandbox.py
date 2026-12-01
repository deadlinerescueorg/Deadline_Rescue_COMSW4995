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
interpreter.
"""

import multiprocessing
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, TypeVar, cast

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
# Seconds to wait for a killed child to exit before giving up on it.
_REAP_SECONDS = 5


def child(
    conn: Connection, func: Callable[[Arg], Result], arg: Arg, safe: type[Exception]
) -> None:
    """Child-process entry point: send ``func(arg)`` or its error to ``conn``.

    Exceptions of type ``safe`` carry student-facing messages and are sent as
    is. Anything else (including library errors that may echo file contents)
    is reported only as a failure flag.
    """
    try:
        conn.send(("ok", func(arg)))
    except safe as exc:
        conn.send(("error", str(exc)))
    except Exception:  # Parser internals: never echo their messages.
        conn.send(("failed", ""))
    finally:
        conn.close()


@dataclass(frozen=True)
class Budget:
    """Limits and student-facing messages for one :func:`bounded` call.

    Attributes:
        seconds: Wall-clock budget, including process start-up.
        error: Exception type whose message may be shown to the student; the
            child's errors of this type are re-raised with the same message.
        timeout: Message used when the budget is exceeded.
        failure: Message used when the child fails unexpectedly.
    """

    seconds: float
    error: type[Exception]
    timeout: str
    failure: str


def bounded(func: Callable[[Arg], Result], arg: Arg, budget: Budget) -> Result:
    """Return ``func(arg)`` computed in a child process within ``budget``.

    Args:
        func: A module-level (picklable) function.
        arg: Its picklable argument.
        budget: Time limit, safe exception type and messages.

    Raises:
        Exception: An instance of ``budget.error`` on any error, timeout or
            crash of the child.
    """
    receiver, sender = _CONTEXT.Pipe(duplex=False)
    process = _CONTEXT.Process(
        target=child, args=(sender, func, arg, budget.error), daemon=True
    )
    try:
        process.start()
        sender.close()
        if not receiver.poll(budget.seconds):
            raise budget.error(budget.timeout)
        try:
            status, value = receiver.recv()
        except EOFError as exc:  # The child died without reporting.
            raise budget.error(budget.failure) from exc
    finally:
        receiver.close()
        if process.is_alive():
            process.kill()
        process.join(_REAP_SECONDS)
    if status == "ok":
        return cast("Result", value)
    raise budget.error(value if status == "error" else budget.failure)
