from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pipeline.client import FailureInfo
from pipeline.llm_pool import (
    GOOGLE_MODEL_IDS,
    DailyQuotaStore,
    ProviderPool,
    ProviderSpec,
    _provider_settings,
    provider_specs_from_env,
)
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

    def test_only_google_chat_models_are_loaded(self) -> None:
        providers = provider_specs_from_env({"GEMINI_API_KEY": "gemini-test"})
        self.assertEqual([provider.id for provider in providers], list(GOOGLE_MODEL_IDS))
        self.assertEqual(len(providers), 6)
        self.assertEqual(
            [provider.id for provider in providers],
            [
                "gemma-4-31b-it",
                "gemma-4-26b-a4b-it",
                "gemini-3.6-flash",
                "gemini-3-flash-preview",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
            ],
        )

    def test_google_slots_have_their_own_limits_and_minimal_thinking(self) -> None:
        providers = {
            provider.id: provider
            for provider in provider_specs_from_env({"GEMINI_API_KEY": "test"})
        }
        self.assertEqual(providers["gemma-4-31b-it"].requests_per_minute, 24)
        self.assertEqual(providers["gemma-4-31b-it"].tokens_per_minute, 12_800)
        self.assertEqual(providers["gemma-4-26b-a4b-it"].requests_per_minute, 24)
        self.assertEqual(providers["gemma-4-31b-it"].requests_per_day, 14_400)
        self.assertEqual(providers["gemma-4-26b-a4b-it"].requests_per_day, 14_400)
        self.assertEqual(providers["gemini-3.6-flash"].requests_per_day, 20)
        self.assertEqual(providers["gemini-3.6-flash"].requests_per_minute, 4)
        self.assertEqual(providers["gemini-3.6-flash"].tokens_per_minute, 200_000)
        self.assertEqual(providers["gemini-3-flash-preview"].requests_per_day, 20)
        self.assertEqual(providers["gemini-3.5-flash-lite"].requests_per_day, 500)
        self.assertEqual(providers["gemini-3.5-flash-lite"].requests_per_minute, 12)
        self.assertEqual(providers["gemini-3.5-flash-lite"].tokens_per_minute, 200_000)
        self.assertEqual(providers["gemini-3.1-flash-lite"].requests_per_day, 500)
        for provider in providers.values():
            self.assertEqual(provider.request_options, {"reasoning_effort": "minimal"})
            self.assertEqual(provider.request_timeout, 180.0)
            self.assertEqual(provider.model, provider.id)
            self.assertNotIn("test", repr(provider))
        flash_settings = _provider_settings(Settings(), providers["gemini-3.6-flash"])
        self.assertEqual(flash_settings.max_requests_per_day, 20)
        self.assertEqual(flash_settings.request_timeout, 180.0)
        self.assertEqual(flash_settings.max_retries, 1)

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
            [
                *GOOGLE_MODEL_IDS,
                "openrouter",
                "zai",
                "cloudflare",
                "groq",
                "deepseek",
            ],
        )
        by_id = {provider.id: provider for provider in providers}
        self.assertEqual(
            by_id["openrouter"].model, "nvidia/nemotron-3.5-super-vl:free"
        )
        self.assertEqual(
            by_id["openrouter"].request_options, {"reasoning": {"enabled": False}}
        )
        self.assertEqual(by_id["zai"].request_options, {"thinking": {"type": "disabled"}})
        self.assertEqual(
            by_id["cloudflare"].model, "@cf/google/gemma-4-26b-a4b-it"
        )
        self.assertIn("/accounts/account-test/ai/v1", by_id["cloudflare"].base_url)
        self.assertEqual(by_id["groq"].model, "openai/gpt-oss-120b")
        self.assertEqual(by_id["deepseek"].model, "deepseek-flash")
        self.assertNotIn("deepseek-test", repr(by_id["deepseek"]))
        self.assertNotIn("openrouter-test", repr(by_id["openrouter"]))

    def test_missing_credentials_skip_a_provider(self) -> None:
        providers = provider_specs_from_env(
            {"DEEPSEEK_API_KEY": "test", "GEMINI_API_KEY": "test"}
        )
        self.assertEqual(
            [provider.id for provider in providers],
            [*GOOGLE_MODEL_IDS, "deepseek"],
        )
        self.assertEqual(
            [provider.id for provider in provider_specs_from_env({"CLOUDFLARE_API_TOKEN": "test"})],
            [],
        )

    def test_old_gemini_alias_expands_to_the_google_queue(self) -> None:
        providers = provider_specs_from_env(
            {
                "DEEPSEEK_API_KEY": "test",
                "GEMINI_API_KEY": "test",
                "NAHKANEWS_PROVIDER_ORDER": "gemini, deepseek",
                "DEEPSEEK_MODEL": "deepseek-v4-pro",
            }
        )
        self.assertEqual(
            [provider.id for provider in providers],
            [*GOOGLE_MODEL_IDS, "deepseek"],
        )
        self.assertEqual(providers[-1].model, "deepseek-v4-pro")

    def test_order_override_can_put_openrouter_before_google(self) -> None:
        providers = provider_specs_from_env(
            {
                "DEEPSEEK_API_KEY": "test",
                "GEMINI_API_KEY": "test",
                "OPENROUTER_API_KEY": "test",
                "NAHKANEWS_PROVIDER_ORDER": "openrouter,gemma-4-26b-a4b-it,gemma-4-31b-it",
            }
        )
        self.assertEqual(
            [provider.id for provider in providers[:3]],
            ["openrouter", "gemma-4-26b-a4b-it", "gemma-4-31b-it"],
        )

    def test_google_alias_and_zai_alias_are_supported(self) -> None:
        providers = provider_specs_from_env(
            {"GOOGLE_API_KEY": "test", "Z_AI_API_KEY": "test"}
        )
        self.assertEqual(
            [provider.id for provider in providers],
            [*GOOGLE_MODEL_IDS, "zai"],
        )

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
        self.sleeps: list[float] = []
        self.client_settings = []

    def make_pool(self, responses, specs=None, **kwargs):
        active_specs = specs or self.specs
        self.clients = {
            spec.model: ScriptedClient(responses.get(spec.model, []))
            for spec in active_specs
        }

        def factory(settings):
            self.client_settings.append(settings)
            return self.clients[settings.model]

        return ProviderPool(
            Settings(),
            active_specs,
            client_factory=factory,
            sleep=self.sleeps.append,
            **kwargs,
        )

    def test_daily_quota_advances_to_next_model_and_stays_there(self) -> None:
        pool = self.make_pool(
            {
                "model-one": [FailureInfo("daily_quota", 429, "quotaId PerDay")],
                "model-two": ["Vastaus yksi", "Vastaus kaksi"],
                "model-three": ["Kolmas"],
            }
        )
        self.assertEqual(pool.complete("S", "U"), "Vastaus yksi")
        self.assertEqual(pool.complete("S", "U"), "Vastaus kaksi")
        self.assertEqual(self.clients["model-one"].calls, 1)
        self.assertEqual(self.clients["model-two"].calls, 2)
        self.assertEqual(self.clients["model-three"].calls, 0)
        self.assertEqual(self.sleeps, [])
        self.assertIn("Provider One → Provider Two → Provider Three", pool.describe())

    def test_rate_limit_waits_and_retries_same_model_without_switching(self) -> None:
        pool = self.make_pool(
            {
                "model-one": [
                    FailureInfo("rate_limit", 429, "requests per minute", retry_after=7.5),
                    "Vastaus",
                ],
                "model-two": ["Varalla"],
            }
        )
        self.assertEqual(pool.complete("S", "U"), "Vastaus")
        self.assertEqual(self.sleeps, [7.5])
        self.assertEqual(self.clients["model-one"].calls, 2)
        self.assertEqual(self.clients["model-two"].calls, 0)

    def test_server_errors_retry_the_same_model_with_backoff(self) -> None:
        pool = self.make_pool(
            {
                "model-one": [
                    FailureInfo("server", 503),
                    FailureInfo("server", 503),
                    "Vastaus",
                ],
                "model-two": ["Varalla"],
            }
        )
        self.assertEqual(pool.complete("S", "U"), "Vastaus")
        self.assertEqual(self.sleeps, [20.0, 40.0])
        self.assertEqual(self.clients["model-one"].calls, 3)
        self.assertEqual(self.clients["model-two"].calls, 0)

    def test_gives_up_without_switching_after_transient_attempts(self) -> None:
        pool = self.make_pool(
            {
                "model-one": [FailureInfo("network") for _ in range(5)],
                "model-two": ["Varalla"],
            },
            max_transient_attempts=3,
        )
        self.assertIsNone(pool.complete("S", "U"))
        self.assertEqual(self.clients["model-one"].calls, 3)
        self.assertEqual(self.clients["model-two"].calls, 0)
        self.assertEqual(self.sleeps, [15.0, 30.0])

    def test_auth_failure_does_not_silently_switch_to_a_cheaper_next_api(self) -> None:
        pool = self.make_pool(
            {
                "model-one": [FailureInfo("auth", 401)],
                "model-two": ["Ei saa käyttää"],
            }
        )
        self.assertIsNone(pool.complete("S", "U"))
        self.assertEqual(self.clients["model-one"].calls, 1)
        self.assertEqual(self.clients["model-two"].calls, 0)
        self.assertEqual(self.sleeps, [])

    def test_local_daily_counter_advances_after_requests_per_day_is_used(self) -> None:
        specs = [
            ProviderSpec("one", "Provider One", "https://one.example/v1", "model-one", "key-one", requests_per_day=2),
            ProviderSpec("two", "Provider Two", "https://two.example/v1", "model-two", "key-two"),
        ]
        pool = self.make_pool(
            {"model-one": ["A", "B"], "model-two": ["C"]}, specs=specs
        )
        self.assertEqual(pool.complete("S", "U"), "A")
        self.assertEqual(pool.complete("S", "U"), "B")
        self.assertEqual(pool.complete("S", "U"), "C")
        self.assertEqual(self.clients["model-one"].calls, 2)
        self.assertEqual(self.clients["model-two"].calls, 1)
        self.assertEqual(self.sleeps, [])

    def test_daily_counter_persists_across_pools_and_resets_on_new_pacific_day(self) -> None:
        day = ["2026-12-17"]
        specs = [
            ProviderSpec("one", "Provider One", "https://one.example/v1", "model-one", "key-one", requests_per_day=1),
            ProviderSpec("two", "Provider Two", "https://two.example/v1", "model-two", "key-two"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state" / "llm_daily_quota.json"
            first = self.make_pool(
                {"model-one": ["Ensimmäinen"], "model-two": ["Vara"]},
                specs=specs,
                quota_store=DailyQuotaStore(path, today=lambda: day[0]),
            )
            self.assertEqual(first.complete("S", "U"), "Ensimmäinen")
            self.assertEqual(self.clients["model-one"].calls, 1)

            second = self.make_pool(
                {"model-one": ["Toinen yritys"], "model-two": ["Varalla"]},
                specs=specs,
                quota_store=DailyQuotaStore(path, today=lambda: day[0]),
            )
            self.assertEqual(second.complete("S", "U"), "Varalla")
            self.assertEqual(self.clients["model-one"].calls, 0)
            self.assertEqual(self.clients["model-two"].calls, 1)

            day[0] = "2026-12-18"
            third = self.make_pool(
                {"model-one": ["Uusi päivä"], "model-two": ["Varalla"]},
                specs=specs,
                quota_store=DailyQuotaStore(path, today=lambda: day[0]),
            )
            self.assertEqual(third.complete("S", "U"), "Uusi päivä")
            self.assertEqual(self.clients["model-one"].calls, 1)

    def test_each_provider_gets_its_own_key_model_and_rate_limits(self) -> None:
        pool = self.make_pool(
            {"model-one": ["A"], "model-two": ["B"], "model-three": ["C"]}
        )
        self.assertEqual(pool.complete("S", "U"), "A")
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

    def test_new_pool_without_persistent_store_tries_primary_again(self) -> None:
        first = self.make_pool(
            {
                "model-one": [FailureInfo("daily_quota", 429)],
                "model-two": ["Vastaus"],
                "model-three": [],
            }
        )
        self.assertEqual(first.complete("S", "U"), "Vastaus")
        fresh = self.make_pool(
            {
                "model-one": ["Toipunut"],
                "model-two": ["Varalla"],
                "model-three": ["Kolmas"],
            }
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


if __name__ == "__main__":
    unittest.main()
