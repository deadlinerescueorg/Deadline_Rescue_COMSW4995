"""``--provider`` and ``--api-key-env`` on the three evaluation CLIs.

Every request goes to a mock transport or a patched function, so nothing here
uses the network, and the fake keys must never appear in a written report.
"""

import io
import json
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, ClassVar
from unittest.mock import patch

import httpx2

from agent.llm import ChatCompletionsModel, Message, ModelReply
from agent.providers import GEMINI, OPENROUTER
from evaluation.agent.run import main as agent_main
from evaluation.scheduling.cases import evaluation_cases
from evaluation.scheduling.run import Attempt, Channel, openrouter_attempt
from evaluation.scheduling.run import main as scheduling_main
from evaluation.smoke.run import main as smoke_main

FAKE_KEY = "AIza-fake-key-value-never-recorded"
GEMINI_ENV = {
    "GEMINI_API_KEY_3": FAKE_KEY,
    "GEMINI_API_KEY": "",
    "OPENROUTER_API_KEY": "",
}


class EchoModel:
    """A scripted model that answers every call with a short text."""

    name = "scripted/echo"

    def complete(
        self, messages: Sequence[Message], tools: Sequence[Message]
    ) -> ModelReply:
        """Return a fixed answer."""
        del messages, tools
        return ModelReply("ok")


class SchedulingBaselineTests(unittest.TestCase):
    """The single-shot baseline over either provider."""

    def test_gemini_attempt_uses_its_url_and_key_header(self) -> None:
        """The attempt posts to the Gemini endpoint with a Bearer header."""
        case = evaluation_cases()[0]
        seen: list[httpx2.Request] = []
        output = {"status": "infeasible", "sessions": []}

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            return httpx2.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(output)}}],
                    "usage": {
                        "prompt_tokens": 9,
                        "completion_tokens": 2,
                        "total_tokens": 11,
                    },
                },
            )

        attempt = openrouter_attempt(
            case,
            model="gemini-3-flash-preview",
            api_key="k",
            provider=GEMINI,
            channel=Channel(httpx2.MockTransport(handler)),
        )
        self.assertEqual(attempt.status, "infeasible")
        self.assertEqual(attempt.usage, {"prompt_tokens": 9, "completion_tokens": 2})
        (request,) = seen
        self.assertEqual(str(request.url), GEMINI.url)
        self.assertEqual(request.headers["Authorization"], "Bearer k")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "gemini-3-flash-preview")
        self.assertEqual(body["response_format"], {"type": "json_object"})

    def test_cli_records_provider_and_never_the_key(self) -> None:
        """A gemini baseline report names the provider, not the variable value."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "out.json"
            with (
                patch.dict("os.environ", GEMINI_ENV),
                patch(
                    "evaluation.scheduling.run.openrouter_attempt",
                    return_value=Attempt("unresolved", model_calls=1),
                ) as model,
            ):
                code = scheduling_main(
                    (
                        "--split",
                        "development",
                        "--baseline-model",
                        "gemini-3-flash-preview",
                        "--provider",
                        "gemini",
                        "--api-key-env",
                        "GEMINI_API_KEY_3",
                        "--output",
                        str(path),
                    )
                )
            text = path.read_text()
        self.assertEqual(code, 0)
        report = json.loads(text)
        self.assertEqual(report["baseline"]["provider"], "gemini")
        self.assertEqual(model.call_args.kwargs["provider"], GEMINI)
        self.assertEqual(model.call_args.kwargs["api_key"], FAKE_KEY)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("GEMINI_API_KEY_3", text)

    def test_missing_key_names_the_variable_only(self) -> None:
        """The not-run reason names the env var but makes no request."""
        with (
            TemporaryDirectory() as folder,
            patch.dict("os.environ", {"GEMINI_API_KEY_4": ""}),
            patch("evaluation.scheduling.run.post_within_deadline") as post,
        ):
            path = Path(folder) / "out.json"
            scheduling_main(
                (
                    "--split",
                    "development",
                    "--baseline-model",
                    "m",
                    "--provider",
                    "gemini",
                    "--api-key-env",
                    "GEMINI_API_KEY_4",
                    "--output",
                    str(path),
                )
            )
            report = json.loads(path.read_text())
        post.assert_not_called()
        self.assertEqual(report["baseline"]["status"], "not_run")
        self.assertIn("GEMINI_API_KEY_4", report["baseline"]["reason"])

    def test_default_provider_report_is_unchanged(self) -> None:
        """Without flags the not-run baseline keeps its committed wording."""
        out = io.StringIO()
        with (
            patch.dict(
                "os.environ", {"OPENROUTER_API_KEY": "", "DEADLINE_AGENT_PROVIDER": ""}
            ),
            redirect_stdout(out),
        ):
            scheduling_main(("--split", "development"))
        self.assertEqual(
            json.loads(out.getvalue())["baseline"],
            {"status": "not_run", "reason": "OPENROUTER_API_KEY is unavailable."},
        )


class SmokeCliTests(unittest.TestCase):
    """The smoke check builds the right clients and records the provider."""

    FAKE: ClassVar[dict[str, Any]] = {
        "chosen_model": "m",
        "single_tool_call": [],
        "end_to_end_turn": {},
    }

    def run_main(
        self, argv: Sequence[str], env: dict[str, str]
    ) -> tuple[int, Any, str]:
        """Run ``main`` with a patched ``run``; return code, run mock, stderr."""
        err = io.StringIO()
        with (
            patch.dict("os.environ", env),
            patch("evaluation.smoke.run.run", return_value=self.FAKE) as runner,
            redirect_stdout(io.StringIO()),
            redirect_stderr(err),
        ):
            code = smoke_main(argv)
        return code, runner, err.getvalue()

    def test_gemini_with_a_numbered_key(self) -> None:
        """The chosen variable supplies the key and the default model is Gemini's."""
        code, runner, _ = self.run_main(
            ["--provider", "gemini", "--api-key-env", "GEMINI_API_KEY_3"], GEMINI_ENV
        )
        self.assertEqual(code, 0)
        (models,) = runner.call_args.args
        self.assertEqual([m.name for m in models], ["gemini-3-flash-preview"])
        self.assertIsInstance(models[0], ChatCompletionsModel)
        self.assertIs(models[0].provider, GEMINI)
        self.assertEqual(models[0]._api_key, FAKE_KEY)
        self.assertEqual(runner.call_args.kwargs["provider"], "gemini")

    def test_default_is_openrouter(self) -> None:
        """No flags keep the OpenRouter candidates and key variable."""
        code, runner, _ = self.run_main(
            [], {"OPENROUTER_API_KEY": "k", "DEADLINE_AGENT_PROVIDER": ""}
        )
        self.assertEqual(code, 0)
        (models,) = runner.call_args.args
        self.assertTrue(all(m.provider is OPENROUTER for m in models))
        self.assertEqual(runner.call_args.kwargs["provider"], "openrouter")

    def test_missing_key_names_the_variable_not_a_value(self) -> None:
        """A missing key exits 2 and says which variable to set."""
        code, runner, err = self.run_main(
            ["--provider", "gemini", "--api-key-env", "GEMINI_API_KEY_5"],
            {"GEMINI_API_KEY_5": ""},
        )
        self.assertEqual(code, 2)
        self.assertIn("GEMINI_API_KEY", err)
        self.assertIn("--api-key-env", err)
        runner.assert_not_called()

    def test_record_carries_the_provider_and_no_key(self) -> None:
        """The written record names the provider, never the key or its variable."""
        probe = {"model": "m", "ok": True}
        with (
            TemporaryDirectory() as folder,
            patch.dict("os.environ", GEMINI_ENV),
            patch("evaluation.smoke.run.single_tool_call", return_value=probe),
            patch("evaluation.smoke.run.end_to_end_turn", return_value=probe),
            redirect_stdout(io.StringIO()),
        ):
            path = Path(folder) / "record.json"
            code = smoke_main(
                [
                    "--provider",
                    "gemini",
                    "--api-key-env",
                    "GEMINI_API_KEY_3",
                    "--output",
                    str(path),
                ]
            )
            text = path.read_text()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["provider"], "gemini")
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("GEMINI_API_KEY", text)


class AgentEvaluationCliTests(unittest.TestCase):
    """``python -m evaluation.agent --model`` over either provider."""

    REPORT: ClassVar[dict[str, Any]] = {
        "mode": "real_model",
        "model": "gemini-3-flash-preview",
        "summary": {},
        "scenarios": [],
    }

    def test_provider_and_key_variable_reach_the_factory(self) -> None:
        """The flags select the provider and key variable; the report names it."""
        with (
            TemporaryDirectory() as folder,
            patch(
                "evaluation.agent.run._model_from_env", return_value=EchoModel()
            ) as factory,
            patch("evaluation.agent.run.run_suite", return_value=dict(self.REPORT)),
            patch("builtins.print"),
        ):
            path = Path(folder) / "report.json"
            code = agent_main(
                [
                    "--model",
                    "--provider",
                    "gemini",
                    "--api-key-env",
                    "GEMINI_API_KEY_3",
                    "--output",
                    str(path),
                ]
            )
            report = json.loads(path.read_text())
        self.assertEqual(code, 0)
        self.assertEqual(
            factory.call_args.kwargs,
            {"provider": "gemini", "api_key_env": "GEMINI_API_KEY_3"},
        )
        self.assertEqual(report["provider"], "gemini")
        self.assertNotIn("GEMINI_API_KEY_3", json.dumps(report))

    def test_flags_require_model(self) -> None:
        """Provider flags without --model are a usage error."""
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            agent_main(["--provider", "gemini"])
        self.assertEqual(caught.exception.code, 2)

    def test_unconfigured_error_names_variables_only(self) -> None:
        """A missing key is a usage error that names the variable."""
        err = io.StringIO()
        with (
            patch("evaluation.agent.run._model_from_env", return_value=None),
            redirect_stderr(err),
            self.assertRaises(SystemExit),
        ):
            agent_main(
                ["--model", "--provider", "gemini", "--api-key-env", "GEMINI_API_KEY_2"]
            )
        self.assertIn("GEMINI_API_KEY_2", err.getvalue())


if __name__ == "__main__":
    unittest.main()
