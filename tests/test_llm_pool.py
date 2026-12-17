from __future__ import annotations

import unittest

from pipeline.client import FailureInfo
from pipeline.llm_pool import ProviderPool, ProviderSpec, provider_specs_from_env
from pipeline.settings import Settings


class ScriptedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.last_failure = None

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500):
        self.calls += 1
        outcome = (
            self.responses.pop(0)
            if self.responses
            else FailureInfo("exhausted")
        )
        if isinstance(outcome, str):
            self.last_failure = None
            return outcome
        self.last_failure = outcome
        return None


class ProviderDiscoveryTests(unittest.TestCase):
    def test_no_credentials_means_no_providers(self) -> None:
        self.assertEqual(provider_specs_from_env({}), [])

    def test_provider_defaults_and_order_follow_the_documented_priority(self) -> None:
        env = {
            "DEEPSEEK_API_KEY": "deepseek-test",
            "CLOUDFLARE_API_TOKEN": "cloudflare-test",
            "CLOUDFLARE_ACCOUNT_ID": "account-test",
            "GEMINI_API_KEY": "gemini-test",
            "OPENROUTER_API_KEY": "openrouter-test",
            "ZAI_API_KEY": "zai-test",
            "GROQ_API_KEY": "groq-test",
        }
        providers = provider_specs_from_env(env)
        self.assertEqual(
            [provider.id for provider in providers],
            ["openrouter", "gemini", "zai", "cloudflare", "groq", "deepseek"],
        )
        self.assertEqual(providers[0].id, "openrouter")
        self.assertEqual(providers[0].model, "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(providers[0].request_options, {"reasoning": {"enabled": False}})
        self.assertEqual(providers[2].request_options, {"thinking": {"type": "disabled"}})
        self.assertEqual(providers[1].model, "gemini-3.5-flash-lite")
        self.assertEqual(providers[2].model, "glm-4.7-flash")
        self.assertEqual(providers[3].model, "@cf/google/gemma-4-26b-a4b-it")
        self.assertIn("/accounts/account-test/ai/v1", providers[3].base_url)
        self.assertEqual(providers[4].model, "openai/gpt-oss-120b")
        self.assertEqual(providers[5].model, "deepseek-flash")
        self.assertNotIn("deepseek-test", repr(providers[5]))
        self.assertNotIn("openrouter-test", repr(providers[0]))

    def test_missing_credentials_skip_a_provider(self) -> None:
        providers = provider_specs_from_env(
            {"DEEPSEEK_API_KEY": "test", "GEMINI_API_KEY": "test"}
        )
        self.assertEqual([provider.id for provider in providers], ["gemini", "deepseek"])
        self.assertEqual(
            [provider.id for provider in provider_specs_from_env({"CLOUDFLARE_API_TOKEN": "test"})],
            [],
        )

    def test_order_can_be_overridden_and_model_can_be_changed(self) -> None:
        providers = provider_specs_from_env(
            {
                "DEEPSEEK_API_KEY": "test",
                "GEMINI_API_KEY": "test",
                "NAHKANEWS_PROVIDER_ORDER": "gemini, deepseek",
                "DEEPSEEK_MODEL": "deepseek-v4-pro",
            }
        )
        self.assertEqual([provider.id for provider in providers], ["gemini", "deepseek"])
        self.assertEqual(providers[1].model, "deepseek-v4-pro")

    def test_google_alias_and_zai_alias_are_supported(self) -> None:
        providers = provider_specs_from_env(
            {"GOOGLE_API_KEY": "test", "Z_AI_API_KEY": "test"}
        )
        self.assertEqual([provider.id for provider in providers], ["gemini", "zai"])

    def test_openrouter_can_be_configured_with_a_model_override(self) -> None:
        providers = provider_specs_from_env(
            {
                "OPENROUTER_API_KEY": "test",
                "OPENROUTER_MODEL": "nvidia/nemotron-3.5-super-vl:free",
            }
        )
        self.assertEqual(providers[0].id, "openrouter")
        self.assertEqual(providers[0].model, "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(providers[0].request_options, {"reasoning": {"enabled": False}})


class ProviderPoolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.specs = [
            ProviderSpec("one", "Provider One", "https://one.example/v1", "model-one", "key-one"),
            ProviderSpec("two", "Provider Two", "https://two.example/v1", "model-two", "key-two"),
            ProviderSpec("three", "Provider Three", "https://three.example/v1", "model-three", "key-three"),
        ]
        self.clients = {
            "model-one": ScriptedClient([FailureInfo("quota", 402, "Insufficient Balance")]),
            "model-two": ScriptedClient(["Vastaus yksi", "Vastaus kaksi", FailureInfo("rate_limit", 429)]),
            "model-three": ScriptedClient(["Vastaus kolme"]),
        }
        self.client_settings = []

        def factory(settings):
            self.client_settings.append(settings)
            return self.clients[settings.model]

        self.pool = ProviderPool(Settings(), self.specs, client_factory=factory)

    def test_falls_back_after_quota_and_stays_on_working_provider(self) -> None:
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus yksi")
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus kaksi")
        self.assertEqual(self.clients["model-one"].calls, 1)
        self.assertEqual(self.clients["model-two"].calls, 2)
        self.assertEqual(self.clients["model-three"].calls, 0)
        self.assertIn("Provider One → Provider Two → Provider Three", self.pool.describe())

    def test_continues_to_the_next_provider_after_a_later_failure(self) -> None:
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus yksi")
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus kaksi")
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus kolme")
        self.assertEqual(self.clients["model-one"].calls, 1)
        self.assertEqual(self.clients["model-two"].calls, 3)
        self.assertEqual(self.clients["model-three"].calls, 1)

    def test_when_all_providers_are_exhausted_it_returns_none_without_retrying(self) -> None:
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus yksi")
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus kaksi")
        self.assertEqual(self.pool.complete("S", "U"), "Vastaus kolme")
        self.assertIsNone(self.pool.complete("S", "U"))
        before = {name: client.calls for name, client in self.clients.items()}
        self.assertIsNone(self.pool.complete("S", "U"))
        self.assertEqual(
            {name: client.calls for name, client in self.clients.items()},
            before,
        )

    def test_each_provider_gets_its_own_key_model_and_rate_limits(self) -> None:
        self.pool.complete("S", "U")
        self.assertEqual(len(self.client_settings), 3)
        first, second, third = self.client_settings
        self.assertEqual(first.api_key, "key-one")
        self.assertEqual(first.model, "model-one")
        self.assertEqual(second.api_key, "key-two")
        self.assertEqual(third.base_url, "https://three.example/v1")
        self.assertTrue(all(settings.max_retries == 1 for settings in self.client_settings))
        self.assertEqual(
            [settings.max_requests_per_minute for settings in self.client_settings],
            [12, 12, 12],
        )

    def test_new_pool_tries_the_primary_again_on_the_next_workflow_run(self) -> None:
        self.pool.complete("S", "U")
        fresh_clients = {
            "model-one": ScriptedClient(["Toipunut"]),
            "model-two": ScriptedClient(["Varalla"]),
            "model-three": ScriptedClient(["Kolmas"]),
        }
        fresh = ProviderPool(
            Settings(), self.specs, client_factory=lambda settings: fresh_clients[settings.model]
        )
        self.assertEqual(fresh.complete("S", "U"), "Toipunut")

    def test_default_client_receives_the_request_options(self) -> None:
        spec = ProviderSpec(
            "openrouter",
            "OpenRouter",
            "https://openrouter.ai/api/v1",
            "some/free-model",
            "test-key",
            request_options={"reasoning": {"enabled": False}},
        )
        pool = ProviderPool(Settings(), [spec])
        self.assertEqual(
            pool._clients[0].extra_payload,
            {"reasoning": {"enabled": False}},
        )

    def test_temporary_failure_cools_down_then_retries_before_the_backup(self) -> None:
        class Clock:
            value = 1000.0

            def now(self):
                return self.value

        clock = Clock()
        clients = {
            "model-one": ScriptedClient(
                [FailureInfo("server", 503), "Vastaus ykköseltä"]
            ),
            "model-two": ScriptedClient(["Vastaus kakkoselta", "Vastaus kakkoselta"]),
        }
        pool = ProviderPool(
            Settings(),
            self.specs[:2],
            client_factory=lambda settings: clients[settings.model],
            clock=clock.now,
        )
        self.assertEqual(pool.complete("S", "U"), "Vastaus kakkoselta")
        self.assertEqual(clients["model-one"].calls, 1)
        self.assertEqual(pool.complete("S", "U"), "Vastaus kakkoselta")
        self.assertEqual(clients["model-one"].calls, 1)
        clock.value += 61
        self.assertEqual(pool.complete("S", "U"), "Vastaus ykköseltä")
        self.assertEqual(clients["model-one"].calls, 2)
        self.assertEqual(clients["model-two"].calls, 2)


if __name__ == "__main__":
    unittest.main()
