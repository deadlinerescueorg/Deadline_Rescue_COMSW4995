"""Tests for the fixed provider allowlist and how a provider is selected."""

import argparse
import unittest
from dataclasses import replace
from urllib.parse import urlsplit

from agent.providers import (
    DEFAULT_PROVIDER,
    GEMINI,
    OPENROUTER,
    PROVIDERS,
    UnknownProviderError,
    add_provider_arguments,
    api_key_for,
    provider_named,
    selected_provider,
)


class AllowlistTests(unittest.TestCase):
    """Base URLs live in code; nothing reaches them from env or input."""

    def test_exactly_the_two_supported_providers(self) -> None:
        """OpenRouter stays the default and Gemini is the only addition."""
        self.assertEqual(set(PROVIDERS), {"openrouter", "gemini"})
        self.assertEqual(DEFAULT_PROVIDER, "openrouter")
        self.assertIs(PROVIDERS["openrouter"], OPENROUTER)
        self.assertIs(PROVIDERS["gemini"], GEMINI)

    def test_urls_are_the_verified_https_endpoints(self) -> None:
        """The chat-completions URLs are exact and use TLS on known hosts."""
        self.assertEqual(
            OPENROUTER.url, "https://openrouter.ai/api/v1/chat/completions"
        )
        self.assertEqual(
            GEMINI.url,
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        for provider in PROVIDERS.values():
            parts = urlsplit(provider.url)
            self.assertEqual(parts.scheme, "https")
            self.assertIn(
                parts.hostname, {"openrouter.ai", "generativelanguage.googleapis.com"}
            )

    def test_credentials_and_defaults(self) -> None:
        """Each provider names its key variable; only Gemini has a default model."""
        self.assertEqual(OPENROUTER.key_env, "OPENROUTER_API_KEY")
        self.assertEqual(GEMINI.key_env, "GEMINI_API_KEY")
        self.assertIsNone(OPENROUTER.default_model)
        self.assertEqual(GEMINI.default_model, "gemini-3-flash-preview")

    def test_headers_carry_only_the_bearer_key(self) -> None:
        """Both providers authenticate with ``Authorization: Bearer``."""
        for provider in PROVIDERS.values():
            self.assertEqual(
                provider.request_headers("secret"), {"Authorization": "Bearer secret"}
            )

    def test_extra_body_fields_never_override_the_request(self) -> None:
        """Provider extras fill gaps but cannot replace the caller's fields."""
        custom = replace(
            OPENROUTER, extra_body={"temperature": 1, "reasoning_effort": "low"}
        )
        payload = custom.request_body({"model": "m", "temperature": 0})
        self.assertEqual(payload["model"], "m")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["reasoning_effort"], "low")
        self.assertEqual(OPENROUTER.request_body({"model": "m"}), {"model": "m"})

    def test_lookup_rejects_unknown_names(self) -> None:
        """A name outside the allowlist is an error, never a URL."""
        self.assertIs(provider_named("Gemini"), GEMINI)
        for bad in ("", "https://evil.example/v1", "openai", "../gemini"):
            with self.subTest(name=bad), self.assertRaises(UnknownProviderError):
                provider_named(bad)


class SelectionTests(unittest.TestCase):
    """Provider choice: explicit argument, then the environment, then OpenRouter."""

    def test_default_is_openrouter(self) -> None:
        """No setting means the unchanged OpenRouter behaviour."""
        self.assertIs(selected_provider({}), OPENROUTER)
        self.assertIs(selected_provider({"DEADLINE_AGENT_PROVIDER": " "}), OPENROUTER)

    def test_env_and_override(self) -> None:
        """``DEADLINE_AGENT_PROVIDER`` selects, and an explicit name wins."""
        env = {"DEADLINE_AGENT_PROVIDER": "gemini"}
        self.assertIs(selected_provider(env), GEMINI)
        self.assertIs(selected_provider(env, "openrouter"), OPENROUTER)

    def test_unknown_env_value_is_an_error(self) -> None:
        """A typo fails loudly instead of silently using another provider."""
        with self.assertRaises(UnknownProviderError):
            selected_provider({"DEADLINE_AGENT_PROVIDER": "claude"})

    def test_api_key_lookup(self) -> None:
        """The key comes from the provider's variable or an overriding name."""
        env = {"GEMINI_API_KEY": " one ", "GEMINI_API_KEY_3": "three"}
        self.assertEqual(api_key_for(GEMINI, env), "one")
        self.assertEqual(api_key_for(GEMINI, env, "GEMINI_API_KEY_3"), "three")
        self.assertEqual(api_key_for(GEMINI, env, "GEMINI_API_KEY_9"), "")
        self.assertEqual(api_key_for(OPENROUTER, env), "")


class ArgumentTests(unittest.TestCase):
    """The shared ``--provider`` and ``--api-key-env`` flags."""

    def parse(self, *argv: str) -> argparse.Namespace:
        """Parse ``argv`` with only the shared flags."""
        parser = argparse.ArgumentParser()
        add_provider_arguments(parser)
        return parser.parse_args(argv)

    def test_defaults_and_choices(self) -> None:
        """Both flags are optional and the provider is limited to the allowlist."""
        args = self.parse()
        self.assertEqual((args.provider, args.api_key_env), (None, None))
        args = self.parse("--provider", "gemini", "--api-key-env", "GEMINI_API_KEY_3")
        self.assertEqual(
            (args.provider, args.api_key_env), ("gemini", "GEMINI_API_KEY_3")
        )
        with self.assertRaises(SystemExit):
            self.parse("--provider", "https://evil.example")

    def test_key_variable_must_be_a_plain_name(self) -> None:
        """A value, a URL or a path is refused so a key is never echoed."""
        for bad in ("sk-abc def", "AIza=secret", "a/b", "", "1KEY"):
            with self.subTest(value=bad), self.assertRaises(SystemExit):
                self.parse("--api-key-env", bad)


if __name__ == "__main__":
    unittest.main()
