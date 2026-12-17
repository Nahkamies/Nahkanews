"""API-key pool for the news summariser.

Each provider is a normal OpenAI-compatible chat-completions endpoint. The
pool works through the configured providers in order and keeps using the
first one that answered. A provider that runs out of credit, has an invalid
key or otherwise fails is skipped for the rest of the current process, so the
remaining groups are handled by the next provider.

The pool intentionally keeps no state between workflow runs. An exhausted
provider may be retried once on the next hourly run; if its credit has been
topped up or its quota has reset, it works again without manual state cleanup.
"""

from __future__ import annotations

import logging
import os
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

    Provider IDs: ``deepseek``, ``cloudflare``, ``gemini``, ``zai``, ``groq``.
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
                "nvidia/nemotron-3-ultra-550b-a55b:free",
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
    """Use one provider until it fails, then fall through to the next one."""

    def __init__(
        self,
        settings: Settings,
        providers: Sequence[ProviderSpec],
        *,
        client_factory: Callable[[Settings], object] | None = None,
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
        self._active = 0
        self._reported_exhausted = False

    def describe(self) -> str:
        return " → ".join(spec.name for spec in self.providers)

    def complete(
        self, system_prompt: str, user_prompt: str, max_tokens: int = 500
    ) -> str | None:
        while self._active < len(self._clients):
            spec = self.providers[self._active]
            client = self._clients[self._active]
            text = client.complete(
                system_prompt, user_prompt, max_tokens=max_tokens
            )
            if text is not None:
                return text
            failure = getattr(client, "last_failure", None)
            reason = failure.kind if failure is not None else "tuntematon virhe"
            LOG.warning(
                "LLM-pooli: %s ei vastannut käyttökelpoisesti (%s). "
                "Siirrytään seuraavaan API-avaimeen.",
                spec.name,
                reason,
            )
            self._active += 1
        if not self._reported_exhausted:
            LOG.error(
                "LLM-pooli: kaikki API-avaimet ovat käytössä loppuun tai "
                "epäonnistuivat."
            )
            self._reported_exhausted = True
        return None
