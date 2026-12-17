"""API-key pool for the news summariser.

Each provider is a normal OpenAI-compatible chat-completions endpoint. The
pool works through the configured providers in order and keeps using the
first one that answered. A provider that runs out of credit, has an invalid
key or hits a rate limit is skipped for the rest of the current process.
Temporary failures get a short cooldown instead, so they can recover later
in the same run. Remaining groups are handled by the next provider.

The pool intentionally keeps no state between workflow runs. An exhausted
provider may be retried once on the next hourly run; if its credit has been
topped up or its quota has reset, it works again without manual state cleanup.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Sequence

from .client import NvidiaNIM
from .settings import Settings

LOG = logging.getLogger(__name__)

DEFAULT_PROVIDER_ORDER = (
    "openrouter",
    "gemini",
    "zai",
    "cloudflare",
    "groq",
    "deepseek",
)


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    base_url: str
    model: str
    api_key: str = field(repr=False)
    requests_per_minute: int = 12
    tokens_per_minute: int = 12_000
    request_options: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False
    )


def _env(env: Mapping[str, str], name: str, default: str = "") -> str:
    return (env.get(name) or default).strip()


def provider_specs_from_env(env: Mapping[str, str] | None = None) -> list[ProviderSpec]:
    """Return the configured providers in priority order.

    Provider IDs: ``openrouter``, ``gemini``, ``zai``, ``cloudflare``,
    ``groq``, ``deepseek``.
    Only providers whose credentials are present are returned. An optional
    ``NAHKANEWS_PROVIDER_ORDER`` (comma-separated IDs) changes the priority;
    all configured providers are still included after the named ones.
    """
    source = os.environ if env is None else env
    specs: dict[str, ProviderSpec] = {}

    deepseek_key = _env(source, "DEEPSEEK_API_KEY")
    if deepseek_key:
        specs["deepseek"] = ProviderSpec(
            id="deepseek",
            name="DeepSeek",
            base_url=_env(source, "DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            model=_env(source, "DEEPSEEK_MODEL", "deepseek-flash"),
            api_key=deepseek_key,
        )

    cloudflare_token = _env(source, "CLOUDFLARE_API_TOKEN")
    cloudflare_account = _env(source, "CLOUDFLARE_ACCOUNT_ID")
    if cloudflare_token and cloudflare_account:
        specs["cloudflare"] = ProviderSpec(
            id="cloudflare",
            name="Cloudflare Workers AI",
            base_url=(
                "https://api.cloudflare.com/client/v4/accounts/"
                f"{cloudflare_account}/ai/v1"
            ),
            model=_env(source, "CLOUDFLARE_MODEL", "@cf/google/gemma-4-26b-a4b-it"),
            api_key=cloudflare_token,
            requests_per_minute=30,
        )
    elif cloudflare_token:
        LOG.warning(
            "LLM-pooli: CLOUDFLARE_API_TOKEN on asetettu, mutta "
            "CLOUDFLARE_ACCOUNT_ID puuttuu. Cloudflare ohitetaan."
        )

    gemini_key = _env(source, "GEMINI_API_KEY") or _env(source, "GOOGLE_API_KEY")
    if gemini_key:
        specs["gemini"] = ProviderSpec(
            id="gemini",
            name="Google Gemini",
            base_url=_env(
                source,
                "GEMINI_BASE_URL",
                "https://generativelanguage.googleapis.com/v1beta/openai",
            ),
            model=_env(source, "GEMINI_MODEL", "gemini-3.5-flash-lite"),
            api_key=gemini_key,
            requests_per_minute=12,
        )

    openrouter_key = _env(source, "OPENROUTER_API_KEY")
    if openrouter_key:
        specs["openrouter"] = ProviderSpec(
            id="openrouter",
            name="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            model=_env(
                source,
                "OPENROUTER_MODEL",
                "nvidia/nemotron-3.5-super-vl:free",
            ),
            api_key=openrouter_key,
            requests_per_minute=15,
            request_options={"reasoning": {"enabled": False}},
        )

    zai_key = _env(source, "ZAI_API_KEY") or _env(source, "Z_AI_API_KEY")
    if zai_key:
        specs["zai"] = ProviderSpec(
            id="zai",
            name="Z.AI",
            base_url=_env(
                source, "ZAI_BASE_URL", "https://api.z.ai/api/paas/v4"
            ),
            model=_env(source, "ZAI_MODEL", "glm-4.7-flash"),
            api_key=zai_key,
            requests_per_minute=8,
            request_options={"thinking": {"type": "disabled"}},
        )

    groq_key = _env(source, "GROQ_API_KEY")
    if groq_key:
        specs["groq"] = ProviderSpec(
            id="groq",
            name="Groq",
            base_url=_env(
                source, "GROQ_BASE_URL", "https://api.groq.com/openai/v1"
            ),
            model=_env(source, "GROQ_MODEL", "openai/gpt-oss-120b"),
            api_key=groq_key,
            requests_per_minute=8,
            tokens_per_minute=6_000,
        )

    requested = [
        part.strip().lower()
        for part in _env(source, "NAHKANEWS_PROVIDER_ORDER").split(",")
        if part.strip()
    ]
    order = requested + [name for name in DEFAULT_PROVIDER_ORDER if name not in requested]
    order += [name for name in specs if name not in order]
    return [specs[name] for name in order if name in specs]


def _provider_settings(settings: Settings, spec: ProviderSpec) -> Settings:
    return replace(
        settings,
        api_key=spec.api_key,
        base_url=spec.base_url,
        model=spec.model,
        max_requests_per_minute=spec.requests_per_minute,
        max_tokens_per_minute=spec.tokens_per_minute,
        max_retries=1,
    )


class ProviderPool:
    """Use the first available provider, with failover and soft cooldowns."""

    HARD_FAILURES = {"quota", "auth", "rate_limit", "missing_key", "budget"}
    SOFT_COOLDOWNS = {
        "server": 60.0,
        "network": 300.0,
        "bad_response": 120.0,
        "http": 300.0,
    }

    def __init__(
        self,
        settings: Settings,
        providers: Sequence[ProviderSpec],
        *,
        client_factory: Callable[[Settings], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.providers = tuple(providers)
        if client_factory is None:
            self._clients = [
                NvidiaNIM(
                    _provider_settings(settings, spec),
                    extra_payload=spec.request_options,
                )
                for spec in self.providers
            ]
        else:
            self._clients = [
                client_factory(_provider_settings(settings, spec))
                for spec in self.providers
            ]
        self._clock = clock
        self._hard_disabled: set[int] = set()
        self._cooldown_until: dict[int, float] = {}
        self._reported_exhausted = False

    def describe(self) -> str:
        return " → ".join(spec.name for spec in self.providers)

    def complete(
        self, system_prompt: str, user_prompt: str, max_tokens: int = 500
    ) -> str | None:
        now = self._clock()
        for index, (spec, client) in enumerate(zip(self.providers, self._clients)):
            if index in self._hard_disabled:
                continue
            if self._cooldown_until.get(index, 0.0) > now:
                continue
            text = client.complete(
                system_prompt, user_prompt, max_tokens=max_tokens
            )
            if text is not None:
                self._reported_exhausted = False
                return text
            failure = getattr(client, "last_failure", None)
            reason = failure.kind if failure is not None else "tuntematon virhe"
            if reason in self.HARD_FAILURES:
                self._hard_disabled.add(index)
                LOG.warning(
                    "LLM-pooli: %s ei ole käytettävissä (%s). "
                    "Siirrytään seuraavaan API-avaimeen.",
                    spec.name,
                    reason,
                )
            else:
                cooldown = self.SOFT_COOLDOWNS.get(reason, 120.0)
                self._cooldown_until[index] = now + cooldown
                LOG.warning(
                    "LLM-pooli: %s epäonnistui väliaikaisesti (%s). "
                    "Siirrytään seuraavaan API-avaimeen, yritetään uudelleen "
                    "%s sekunnin kuluttua.",
                    spec.name,
                    reason,
                    int(cooldown),
                )
        if not self._reported_exhausted:
            LOG.error(
                "LLM-pooli: kaikki API-avaimet ovat käytössä loppuun tai "
                "epäonnistuivat."
            )
            self._reported_exhausted = True
        return None
