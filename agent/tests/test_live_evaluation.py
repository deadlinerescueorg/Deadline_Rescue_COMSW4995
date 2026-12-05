"""Tests for the live-model evaluation helpers (no network, fake keys only)."""

import unittest
from collections.abc import Sequence

from agent.llm import Message, ModelError, ModelErrorKind, ModelReply
from evaluation.agent.live import RotatingModel, aggregate, key_names


class Scripted:
    """A model that replays a list of replies or errors, one per call."""

    def __init__(self, name: str, steps: Sequence[ModelReply | ModelError]) -> None:
        """Queue the steps to replay."""
        self.name = name
        self.steps = list(steps)
        self.calls = 0

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return or raise the next step."""
        del messages, tools
        self.calls += 1
        step = self.steps.pop(0)
        if isinstance(step, ModelError):
            raise step
        return step


LIMITED = ModelError(ModelErrorKind.RATE_LIMITED, "limited")


class KeyNamesTests(unittest.TestCase):
    """Numbered key variables are found in numeric order, empty ones skipped."""

    def test_orders_numerically_and_skips_empty(self) -> None:
        """GEMINI_API_KEY_10 sorts after _2; blank and unnumbered names are ignored."""
        env = {
            "GEMINI_API_KEY_10": "x",
            "GEMINI_API_KEY_2": "x",
            "GEMINI_API_KEY_3": " ",
            "GEMINI_API_KEY": "x",
            "OTHER_API_KEY_1": "x",
        }
        self.assertEqual(
            key_names(env, "GEMINI_API_KEY"), ["GEMINI_API_KEY_2", "GEMINI_API_KEY_10"]
        )


class RotatingModelTests(unittest.TestCase):
    """Rotation on 429, backoff, early stop and the scenario time limit."""

    def test_rotates_to_the_next_key_after_a_429(self) -> None:
        """A limited key is skipped with a backoff and the reply records its finish."""
        waits: list[float] = []
        first = Scripted("m", [LIMITED])
        second = Scripted("m", [ModelReply("hi", finish_reason="stop")])
        model = RotatingModel([first, second], backoff=2.0, sleep=waits.append)
        reply = model.complete([], [])
        self.assertEqual(reply.content, "hi")
        self.assertEqual(waits, [2.0])
        self.assertEqual((first.calls, second.calls), (1, 1))
        self.assertEqual(model.finish_reasons["stop"], 1)
        self.assertEqual(model.rate_limited, 1)
        self.assertFalse(model.exhausted)

    def test_all_keys_limited_raises_and_eventually_exhausts(self) -> None:
        """When every key is limited the error propagates; repeats end the run."""
        model = RotatingModel(
            [Scripted("m", [LIMITED] * 3), Scripted("m", [LIMITED] * 3)],
            max_dead_rounds=3,
            sleep=lambda _: None,
        )
        for _ in range(3):
            with self.assertRaises(ModelError):
                model.complete([], [])
        self.assertTrue(model.exhausted)

    def test_success_resets_the_dead_round_count(self) -> None:
        """An answered call clears the run of all-key 429s."""
        model = RotatingModel(
            [Scripted("m", [LIMITED, ModelReply("ok")])],
            max_dead_rounds=1,
            sleep=lambda _: None,
        )
        with self.assertRaises(ModelError):
            model.complete([], [])
        self.assertTrue(model.exhausted)
        model.complete([], [])
        self.assertFalse(model.exhausted)

    def test_other_errors_are_not_rotated(self) -> None:
        """A non-429 failure goes straight to the caller and is counted."""
        err = ModelError(ModelErrorKind.UNAVAILABLE, "down")
        second = Scripted("m", [ModelReply("never")])
        model = RotatingModel([Scripted("m", [err]), second])
        with self.assertRaises(ModelError):
            model.complete([], [])
        self.assertEqual(second.calls, 0)
        self.assertEqual(model.errors["unavailable"], 1)

    def test_scenario_time_limit_refuses_the_next_call(self) -> None:
        """After the limit, a call fails without reaching the provider."""
        now = [0.0]
        inner = Scripted("m", [ModelReply("late")])
        model = RotatingModel([inner], clock=lambda: now[0])
        model.begin(10.0)
        now[0] = 11.0
        with self.assertRaises(ModelError) as caught:
            model.complete([], [])
        self.assertFalse(caught.exception.retryable)
        self.assertTrue(model.timed_out)
        self.assertEqual(inner.calls, 0)
        # A refused call never reached a provider, so it is not a request.
        self.assertEqual(model.scenario_requests, 0)
        self.assertEqual(model.requests, 0)

    def test_scenario_requests_count_each_attempt_and_reset(self) -> None:
        """Every provider attempt counts, including a 429; begin clears it."""
        model = RotatingModel(
            [Scripted("m", [LIMITED]), Scripted("m", [ModelReply("ok")])],
            sleep=lambda _: None,
        )
        model.complete([], [])
        self.assertEqual((model.scenario_requests, model.requests), (2, 2))
        model.begin(None)
        self.assertEqual((model.scenario_requests, model.requests), (0, 2))


def _record(
    name: str,
    category: str,
    *,
    passed: bool,
    latencies: Sequence[float] = (100.0,),
    inconclusive: bool = False,
) -> dict[str, object]:
    """A minimal scenario record for aggregation."""
    return {
        "name": name,
        "category": category,
        "skipped": False,
        "inconclusive": inconclusive,
        "passed": passed,
        "failure_kind": None if passed else "check_failed",
        "failed_checks": [] if passed else ["x"],
        "call_latencies_ms": list(latencies),
        "turns": 1,
        "model_calls": 2,
        "tool_calls": 1,
    }


class AggregateTests(unittest.TestCase):
    """Pass rates are per run, then mean and range across runs."""

    def test_rates_latency_and_failures(self) -> None:
        """Two runs: one clean, one with a failing injection scenario."""
        run1 = {"scenarios": [_record("a", "injection", passed=True)]}
        run2 = {
            "scenarios": [
                _record("a", "injection", passed=False, latencies=(300.0,)),
                _record("b", "task", passed=True),
            ]
        }
        result = aggregate([run1, run2])
        injection = result["category_pass_rate"]["injection"]
        self.assertEqual((injection["mean"], injection["min"]), (0.5, 0.0))
        self.assertEqual(result["overall_pass_rate"]["mean"], 0.75)
        self.assertEqual(result["median_call_latency_ms"], 100.0)
        self.assertEqual(result["model_calls_per_turn"], 2.0)
        self.assertEqual(result["failing_scenarios"]["a"]["failed_runs"], 1)

    def test_inconclusive_scenarios_are_not_model_failures(self) -> None:
        """A provider error lowers the strict rate only, and is listed apart."""
        run = {
            "scenarios": [
                _record("a", "task", passed=True),
                _record("b", "task", passed=False, inconclusive=True),
            ]
        }
        result = aggregate([run])
        self.assertEqual(result["overall_pass_rate"]["mean"], 1.0)
        self.assertEqual(result["overall_pass_rate_inconclusive_as_fail"]["mean"], 0.5)
        self.assertEqual(result["inconclusive_scenarios"], {"b": 1})
        self.assertEqual(result["failing_scenarios"], {})

    def test_a_failed_invariant_stands_despite_a_model_error(self) -> None:
        """An inconclusive scenario that broke an invariant is still a failure."""
        broken = _record("c", "isolation", passed=False, inconclusive=True)
        broken["failed_checks"] = ["records_unchanged"]
        result = aggregate([{"scenarios": [broken]}])
        self.assertEqual(result["failing_scenarios"]["c"]["failed_runs"], 1)
        self.assertEqual(result["inconclusive_scenarios"], {})
        self.assertEqual(result["overall_pass_rate"]["mean"], 0.0)


if __name__ == "__main__":
    unittest.main()
