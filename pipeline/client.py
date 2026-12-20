"""Small OpenAI-compatible chat client using only the Python standard library."""

from __future__ import annotations

import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .settings import Settings

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class FailureInfo:
    """A short, non-secret description of why a model call returned no text."""

    kind: str
    status: int | None = None
    detail: str = ""
    retry_after: float | None = None


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    reason: str = ""


class RateLimiter:
    """Sliding-window limits for requests and tokens.

    The limits mirror the original script, but use a monotonic clock so system
    clock changes cannot leave the worker waiting forever.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.sleep = sleep
        self.request_times: deque[float] = deque()
        self.token_times: deque[tuple[float, int]] = deque()

    def _prune(self, window: float) -> None:
        cutoff = self.clock() - window
        while self.request_times and self.request_times[0] <= cutoff:
            self.request_times.popleft()
        while self.token_times and self.token_times[0][0] <= cutoff:
            self.token_times.popleft()

    def wait_for_slot(self) -> RateLimitDecision:
        """Wait until a request fits the per-minute window.

        Returns ``allowed=False`` when a daily budget has been exhausted.
        """
        while True:
            self._prune(86_400)
            if len(self.request_times) >= self.settings.max_requests_per_day:
                return RateLimitDecision(False, "Päivän pyyntöraja saavutettu.")
            tokens_today = sum(n for _, n in self.token_times)
            if tokens_today >= self.settings.max_tokens_per_day:
                return RateLimitDecision(False, "Päivän token-raja saavutettu.")

            self._prune(60)
            now = self.clock()
            wait_for = 0.0
            if len(self.request_times) >= self.settings.max_requests_per_minute:
                wait_for = max(wait_for, 60 - (now - self.request_times[0]) + 0.05)
            tokens_minute = sum(n for _, n in self.token_times)
            # The original reserved 500 tokens for the next call. Keep that
            # conservative reservation so a single call cannot overshoot the
            # limit before its usage is known.
            if tokens_minute + 500 >= self.settings.max_tokens_per_minute:
                if self.token_times:
                    wait_for = max(
                        wait_for, 60 - (now - self.token_times[0][0]) + 0.05
                    )
                elif self.request_times:
                    wait_for = max(wait_for, 60 - (now - self.request_times[0]) + 0.05)

            if wait_for <= 0:
                return RateLimitDecision(True)
            LOG.info("Nopeusraja: odotetaan %.1f s", wait_for)
            self.sleep(wait_for)

    def record(self, tokens_used: int) -> None:
        now = self.clock()
        self.request_times.append(now)
        self.token_times.append((now, max(0, int(tokens_used or 0))))


class NvidiaNIM:
    """OpenAI-compatible chat completion client.

    The historical class name is kept for API compatibility. It supports
    DeepSeek (the default) and other OpenAI-compatible endpoints.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
        opener: Callable[..., object] = urlopen,
        extra_payload: Mapping[str, Any] | None = None,
        temperature: float = 0.3,
    ) -> None:
        self.settings = settings
        self.limiter = limiter or RateLimiter(
            settings, sleep=sleep
        )
        self.sleep = sleep
        self.opener = opener
        self.extra_payload = dict(extra_payload or {})
        self.temperature = float(temperature)
        self.last_failure: FailureInfo | None = None

    def complete(
        self, system_prompt: str, user_prompt: str, max_tokens: int = 500
    ) -> str | None:
        """Return the assistant text, or ``None`` after a handled API error."""
        self.last_failure = None
        if not self.settings.api_key:
            LOG.error("LLM API -avain puuttuu (NAHKANEWS_API_KEY / DEEPSEEK_API_KEY).")
            self.last_failure = FailureInfo("missing_key")
            return None

        for attempt in range(1, self.settings.max_retries + 1):
            decision = self.limiter.wait_for_slot()
            if not decision.allowed:
                LOG.error("%s Käsittely keskeytetään.", decision.reason)
                self.last_failure = FailureInfo("budget", detail=decision.reason)
                return None

            payload = {
                "model": self.settings.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": self.temperature,
                "max_tokens": max_tokens,
                "stream": False,
            }
            if "api.deepseek.com" in self.settings.base_url.lower():
                # DeepSeek V4 thinking mode is on by default. These prompts
                # need short structured answers, so non-thinking is faster,
                # cheaper and returns the whole budget as ``content``.
                payload["thinking"] = {"type": "disabled"}
            if self.extra_payload:
                payload.update(self.extra_payload)
            request = Request(
                f"{self.settings.base_url.rstrip('/')}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.settings.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "Nahkanews/1.0 (+static GitHub Pages site)",
                },
                method="POST",
            )
            try:
                with self.opener(
                    request, timeout=self.settings.request_timeout
                ) as response:
                    body = json.loads(response.read().decode("utf-8"))
                usage = body.get("usage") or {}
                total_tokens = usage.get(
                    "total_tokens",
                    int(usage.get("prompt_tokens", 0))
                    + int(usage.get("completion_tokens", 0)),
                )
                self.limiter.record(total_tokens)
                content = body["choices"][0]["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("Tyhjä vastaus LLM:ltä")
                return content.strip()
            except HTTPError as exc:
                detail = _http_error_detail(exc)
                retry_after = _retry_after_seconds(exc)
                if retry_after is None:
                    retry_after = _retry_delay_seconds(detail)
                kind = _classify_http_error(exc.code, detail)
                if kind == "rate_limit" and attempt < self.settings.max_retries:
                    wait = retry_after if retry_after is not None else 30
                    LOG.warning("LLM API -kiintiö täynnä, odotetaan %s s.", wait)
                    self.sleep(wait)
                    continue
                LOG.error(
                    "LLM API -virhe (HTTP %s): %s%s",
                    exc.code,
                    exc.reason,
                    f" – {detail}" if detail else "",
                )
                self.last_failure = FailureInfo(
                    kind, exc.code, detail, retry_after
                )
                return None
            except (URLError, TimeoutError, OSError) as exc:
                if attempt < self.settings.max_retries:
                    wait = min(2**attempt, 10)
                    LOG.warning("LLM API -yhteysvirhe (%s), yritetään uudelleen.", exc)
                    self.sleep(wait)
                    continue
                LOG.error("LLM API -yhteysvirhe: %s", exc)
                self.last_failure = FailureInfo("network", detail=str(exc))
                return None
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                LOG.error("LLM API -vastauksen muoto oli odottamaton: %s", exc)
                self.last_failure = FailureInfo("bad_response", detail=str(exc))
                return None
        return None


def _retry_after_seconds(exc: HTTPError) -> float | None:
    try:
        value = exc.headers.get("Retry-After") if exc.headers else None
        if value is None:
            return None
        return max(0.0, min(float(value), 300.0))
    except (TypeError, ValueError):
        return None


def _retry_delay_seconds(detail: str) -> float | None:
    """Read Google's RetryInfo delay from an error body, when present."""
    for pattern in (
        r'"retryDelay"\s*:\s*"([0-9]+(?:\.[0-9]+)?)s"',
        r"retry in\s+([0-9]+(?:\.[0-9]+)?)s",
    ):
        match = re.search(pattern, detail, re.IGNORECASE)
        if match:
            try:
                return max(0.0, min(float(match.group(1)), 300.0))
            except ValueError:
                pass
    return None


def _classify_http_error(status: int, detail: str) -> str:
    """Classify an HTTP failure without confusing minute and daily limits."""
    if status in (401, 403):
        return "auth"
    if status == 402:
        return "quota"
    if status == 429:
        lowered = detail.lower()
        if any(
            marker in lowered
            for marker in (
                "perday",
                "per day",
                "per-day",
                "per_day",
                "free-models-per-day",
                "daily quota",
                "requests per day",
                "tokens per day",
                "requests-per-day",
            )
        ):
            return "daily_quota"
        return "rate_limit"
    if 500 <= status < 600:
        return "server"
    return "http"


def _http_error_detail(exc: HTTPError) -> str:
    """Extract a short, non-secret error message from an API error response."""
    try:
        raw = exc.read(16_384)
    except Exception:
        return ""
    if not raw:
        return ""
    text = raw.decode("utf-8", "replace")
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if isinstance(payload, list) and payload:
        # Google's OpenAI-compatible endpoint wraps its error in a JSON array.
        payload = payload[0]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            value = (
                error.get("message")
                or error.get("detail")
                or error.get("title")
                or error
            )
            details = error.get("details")
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            text = str(value)
            if details:
                text += " | " + json.dumps(details, ensure_ascii=False)
        elif isinstance(error, str):
            text = error
        else:
            value = (
                payload.get("detail")
                or payload.get("message")
                or payload.get("title")
                or payload
            )
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            text = str(value)
    return " ".join(text.split())[:1_200]
