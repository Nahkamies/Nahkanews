"""Model queue for the news summariser, with daily-quota-aware failover.

All Google chat models are separate slots under the same Gemini API key. Each
slot has its own per-minute and per-day limits from the Google AI Studio rate
limit table. Per-minute/token limits and temporary server errors mean waiting:
the same model is retried. A different model or provider is only tried after
the current slot's daily quota is known to be exhausted.

The daily request counters are persisted so that hourly workflow runs do not
keep retrying a model whose quota was already used up earlier that day.
Google's daily quotas reset at midnight Pacific time.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from .client import FailureInfo, NvidiaNIM
from .settings import Settings

LOG = logging.getLogger(__name__)

try:
    _PACIFIC = ZoneInfo("America/Los_Angeles")
except Exception:  # pragma: no cover - only relevant on a host without tzdata
    _PACIFIC = None


def _pacific_today() -> str:
    if _PACIFIC is not None:
        return datetime.now(_PACIFIC).date().isoformat()
    # A conservative fallback for hosts without the IANA timezone database.
    return datetime.utcnow().date().isoformat()


@dataclass(frozen=True)
class _GoogleModel:
    id: str
    name: str
    requests_per_minute: int
    tokens_per_minute: int
    requests_per_day: int


# Only text chat models that are suitable for the summarisation pipeline are
# listed here. Image, TTS, live, transcribe, embedding and other models are
# deliberately excluded.
GOOGLE_CHAT_MODELS = (
    _GoogleModel("gemma-4-31b-it", "Google Gemma 4 31B IT", 30, 16_000, 14_400),
    _GoogleModel(
        "gemma-4-26b-a4b-it", "Google Gemma 4 26B A4B IT", 30, 16_000, 14_400
    ),
    _GoogleModel("gemini-3.6-flash", "Google Gemini 3.6 Flash", 5, 250_000, 20),
    _GoogleModel(
        "gemini-3-flash-preview", "Google Gemini 3 Flash Preview", 5, 250_000, 20
    ),
    _GoogleModel(
        "gemini-3.5-flash-lite", "Google Gemini 3.5 Flash Lite", 15, 250_000, 500
    ),
    _GoogleModel(
        "gemini-3.1-flash-lite", "Google Gemini 3.1 Flash Lite", 15, 250_000, 500
    ),
)

GOOGLE_MODEL_IDS = tuple(model.id for model in GOOGLE_CHAT_MODELS)
GOOGLE_GROUP_ALIASES = {"gemini", "google"}
# Stay below the published per-minute limits so clock skew or a slightly
# different provider-side window cannot push us into a 429. Daily counters
# still use the full published RPD values.
GOOGLE_RATE_LIMIT_FACTOR = 0.8

# Google first, then OpenRouter, then the other providers and only then the
# paid DeepSeek account. Cloudflare and Groq are skipped automatically when
# their credentials are not configured.
DEFAULT_PROVIDER_ORDER = (
    *GOOGLE_MODEL_IDS,
    "openrouter",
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
    requests_per_day: int | None = None
    request_timeout: float | None = None


def _env(env: Mapping[str, str], name: str, default: str = "") -> str:
    return (env.get(name) or default).strip()


def provider_specs_from_env(env: Mapping[str, str] | None = None) -> list[ProviderSpec]:
    """Return the configured models/providers in priority order.

    Google chat-model IDs are the model IDs in ``GOOGLE_CHAT_MODELS``. The
    aliases ``gemini`` and ``google`` still work in ``NAHKANEWS_PROVIDER_ORDER``
    and expand to the six Google slots. Only configured credentials are loaded.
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
        gemini_base = _env(
            source,
            "GEMINI_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta/openai",
        )
        for model in GOOGLE_CHAT_MODELS:
            specs[model.id] = ProviderSpec(
                id=model.id,
                name=model.name,
                base_url=gemini_base,
                model=model.id,
                api_key=gemini_key,
                requests_per_minute=max(
                    1, int(model.requests_per_minute * GOOGLE_RATE_LIMIT_FACTOR)
                ),
                tokens_per_minute=max(
                    1, int(model.tokens_per_minute * GOOGLE_RATE_LIMIT_FACTOR)
                ),
                requests_per_day=model.requests_per_day,
                request_timeout=180.0,
                # Gemma 4's minimal thinking level turns thinking off; for the
                # Gemini 3 models it is the lowest thinking setting. Without
                # this, short answer budgets can be consumed by reasoning and
                # return an empty content field.
                request_options={"reasoning_effort": "minimal"},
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
            base_url=_env(source, "ZAI_BASE_URL", "https://api.z.ai/api/paas/v4"),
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
            base_url=_env(source, "GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
            model=_env(source, "GROQ_MODEL", "openai/gpt-oss-120b"),
            api_key=groq_key,
            requests_per_minute=8,
            tokens_per_minute=6_000,
        )

    requested: list[str] = []
    for part in _env(source, "NAHKANEWS_PROVIDER_ORDER").split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name in GOOGLE_GROUP_ALIASES:
            requested.extend(GOOGLE_MODEL_IDS)
        else:
            requested.append(name)

    order: list[str] = []
    for name in requested + list(DEFAULT_PROVIDER_ORDER) + list(specs):
        if name in specs and name not in order:
            order.append(name)
    return [specs[name] for name in order]


def _provider_settings(settings: Settings, spec: ProviderSpec) -> Settings:
    updates: dict[str, Any] = {
        "api_key": spec.api_key,
        "base_url": spec.base_url,
        "model": spec.model,
        "max_requests_per_minute": spec.requests_per_minute,
        "max_tokens_per_minute": spec.tokens_per_minute,
        "max_retries": 1,
    }
    if spec.requests_per_day is not None:
        updates["max_requests_per_day"] = spec.requests_per_day
    if spec.request_timeout is not None:
        updates["request_timeout"] = spec.request_timeout
    return replace(settings, **updates)


class DailyQuotaStore:
    """Persist request counts per model for the current Pacific calendar day."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        today: Callable[[], str] | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self._today = today or _pacific_today
        self._day = self._today()
        self._counts: dict[str, int] = {}
        self._exhausted: set[str] = set()
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            LOG.warning("LLM-käyttölaskurin lukeminen epäonnistui: %s", exc)
            return
        if not isinstance(data, dict) or data.get("date") != self._day:
            return
        raw_counts = data.get("counts", {})
        if isinstance(raw_counts, dict):
            for name, value in raw_counts.items():
                try:
                    count = int(value)
                except (TypeError, ValueError):
                    continue
                if count > 0:
                    self._counts[str(name)] = count
        raw_exhausted = data.get("exhausted", [])
        if isinstance(raw_exhausted, list):
            self._exhausted = {str(name) for name in raw_exhausted}

    def _save(self) -> None:
        if self.path is None:
            return
        payload = {
            "date": self._day,
            "counts": dict(sorted(self._counts.items())),
            "exhausted": sorted(self._exhausted),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError as exc:
            LOG.warning("LLM-käyttölaskurin tallentaminen epäonnistui: %s", exc)

    def refresh(self) -> None:
        current_day = self._today()
        if current_day != self._day:
            self._day = current_day
            self._counts.clear()
            self._exhausted.clear()
            self._save()

    def count(self, provider_id: str) -> int:
        self.refresh()
        return self._counts.get(provider_id, 0)

    def is_exhausted(self, provider_id: str) -> bool:
        self.refresh()
        return provider_id in self._exhausted

    def record_attempt(self, provider_id: str) -> None:
        self.refresh()
        self._counts[provider_id] = self._counts.get(provider_id, 0) + 1
        self._save()

    def mark_exhausted(self, provider_id: str) -> None:
        self.refresh()
        self._exhausted.add(provider_id)
        self._save()


class ProviderPool:
    """Queue of models/providers that only advances after a daily quota is full.

    Temporary errors and per-minute rate limits are retried on the *same* slot
    with a delay. The next slot is used only when the current slot's daily
    quota is known to be exhausted (by local counters or an explicit API
    response). This prevents a momentary 503 or RPM limit from silently moving
    the work to a paid provider.
    """

    TRANSIENT_FAILURES = {"rate_limit", "server", "network", "bad_response"}

    def __init__(
        self,
        settings: Settings,
        providers: Sequence[ProviderSpec],
        *,
        client_factory: Callable[[Settings], object] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        quota_store: DailyQuotaStore | None = None,
        max_transient_attempts: int = 4,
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
        self._sleep = sleep
        self._quota = quota_store or DailyQuotaStore()
        self._max_transient_attempts = max(1, int(max_transient_attempts))
        self._reported_daily_exhausted = False
        self._announced_full: set[str] = set()

    def describe(self) -> str:
        return " → ".join(spec.name for spec in self.providers)

    def _is_daily_full(self, spec: ProviderSpec) -> bool:
        if self._quota.is_exhausted(spec.id):
            return True
        limit = spec.requests_per_day
        return limit is not None and self._quota.count(spec.id) >= limit

    @staticmethod
    def _retry_wait(failure: FailureInfo, attempt: int) -> float:
        if failure.retry_after is not None:
            return max(0.5, min(float(failure.retry_after), 300.0))
        if failure.kind == "rate_limit":
            return 60.0
        if failure.kind == "server":
            return float(20 * attempt)
        if failure.kind == "network":
            return float(15 * attempt)
        return float(5 * attempt)

    def complete(
        self, system_prompt: str, user_prompt: str, max_tokens: int = 500
    ) -> str | None:
        index = 0
        transient_attempts = 0
        while index < len(self.providers):
            spec = self.providers[index]
            if self._is_daily_full(spec):
                if spec.id not in self._announced_full:
                    self._announced_full.add(spec.id)
                    LOG.warning(
                        "LLM-pooli: %s päiväkiintiö on täynnä. "
                        "Siirrytään seuraavaan malliin/palveluun.",
                        spec.name,
                    )
                index += 1
                transient_attempts = 0
                continue

            client = self._clients[index]
            self._quota.record_attempt(spec.id)
            text = client.complete(
                system_prompt, user_prompt, max_tokens=max_tokens
            )
            if text is not None:
                self._reported_daily_exhausted = False
                return text

            failure = getattr(client, "last_failure", None)
            reason = failure.kind if failure is not None else "tuntematon virhe"
            if reason in ("daily_quota", "budget"):
                self._quota.mark_exhausted(spec.id)
                self._announced_full.add(spec.id)
                LOG.warning(
                    "LLM-pooli: %s ilmoitti päiväkiintiön täyttyneen. "
                    "Siirrytään seuraavaan malliin/palveluun.",
                    spec.name,
                )
                index += 1
                transient_attempts = 0
                continue

            if reason not in self.TRANSIENT_FAILURES:
                LOG.error(
                    "LLM-pooli: %s epäonnistui (%s). Tämä ei ole "
                    "päiväkiintiö, joten toiseen API:in ei siirrytä; "
                    "tiivistelmä jää odottamaan seuraavaa ajoa.",
                    spec.name,
                    reason,
                )
                return None

            transient_attempts += 1
            if transient_attempts >= self._max_transient_attempts:
                LOG.error(
                    "LLM-pooli: %s epäonnistui tilapäisesti (%s) %d yrityksellä. "
                    "Tiivistelmä jää odottamaan eikä toiseen API:in siirrytä.",
                    spec.name,
                    reason,
                    transient_attempts,
                )
                return None

            wait = self._retry_wait(failure, transient_attempts)
            LOG.warning(
                "LLM-pooli: %s tilapäinen virhe (%s). Yritetään samaa mallia "
                "uudelleen %.0f s kuluttua (%d/%d).",
                spec.name,
                reason,
                wait,
                transient_attempts,
                self._max_transient_attempts,
            )
            self._sleep(wait)

        if not self._reported_daily_exhausted:
            LOG.error(
                "LLM-pooli: kaikkien mallien ja palveluiden päiväkiintiöt "
                "ovat täynnä. Tiivistämistä ei jatketa tänään."
            )
            self._reported_daily_exhausted = True
        return None
