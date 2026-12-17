from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pipeline.client import NvidiaNIM, RateLimiter
from pipeline.research import WikipediaLookup
from pipeline.settings import Settings


class FakeClock:
    def __init__(self) -> None:
        self.value = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += seconds


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


class RateLimiterTests(unittest.TestCase):
    def test_minute_request_limit_waits_and_cleans_window(self) -> None:
        clock = FakeClock()
        settings = Settings(max_requests_per_minute=2, max_tokens_per_minute=100_000)
        limiter = RateLimiter(settings, clock=clock.now, sleep=clock.sleep)
        limiter.record(10)
        clock.value += 1
        limiter.record(10)
        clock.value += 1
        decision = limiter.wait_for_slot()
        self.assertTrue(decision.allowed)
        self.assertEqual(len(clock.sleeps), 1)
        self.assertAlmostEqual(clock.sleeps[0], 58.05, places=2)

    def test_daily_limit_returns_not_allowed(self) -> None:
        clock = FakeClock()
        settings = Settings(max_requests_per_day=1)
        limiter = RateLimiter(settings, clock=clock.now, sleep=clock.sleep)
        limiter.record(10)
        decision = limiter.wait_for_slot()
        self.assertFalse(decision.allowed)
        self.assertIn("Päivän", decision.reason)


class WikipediaTests(unittest.TestCase):
    def test_lookup_filters_blacklist_and_duplicates(self) -> None:
        calls: list[str] = []

        def opener(request, timeout=20):
            calls.append(request.full_url)
            if "first" in request.full_url:
                titles = ["Redemption Song", "First Page", "First Page"]
            elif "second" in request.full_url:
                titles = ["First Page", "Second Page"]
            else:
                titles = []
            return FakeResponse({"query": {"search": [{"title": t} for t in titles]}})

        lookup = WikipediaLookup(opener=opener)
        results = lookup.lookup(["first", "second", "third"])
        self.assertEqual(
            [item["title"] for item in results], ["First Page", "Second Page"]
        )
        self.assertEqual(
            results[0]["url"], "https://en.wikipedia.org/wiki/First_Page"
        )
        self.assertEqual(len(calls), 3)


class _NimHandler(BaseHTTPRequestHandler):
    requests: list[dict] = []
    responses: list[tuple[int, dict, dict]] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "payload": payload,
            }
        )
        status, headers, body = type(self).responses.pop(0)
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format, *args) -> None:  # noqa: A002
        return None


class NvidiaClientTests(unittest.TestCase):
    def setUp(self) -> None:
        _NimHandler.requests = []
        _NimHandler.responses = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _NimHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def settings(self, **overrides):
        values = {
            "api_key": "test-secret",
            "base_url": self.base_url,
            "max_retries": 2,
            "request_timeout": 5,
        }
        values.update(overrides)
        return Settings(**values)

    def test_complete_sends_authorized_chat_request_and_reads_text(self) -> None:
        _NimHandler.responses = [
            (
                200,
                {},
                {
                    "choices": [{"message": {"content": "  Vastaus  "}}],
                    "usage": {"total_tokens": 42},
                },
            )
        ]
        client = NvidiaNIM(self.settings())
        result = client.complete("Systeemi", "Kysymys", max_tokens=123)
        self.assertEqual(result, "Vastaus")
        request = _NimHandler.requests[0]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["authorization"], "Bearer test-secret")
        self.assertEqual(request["payload"]["model"], self.settings().model)
        self.assertEqual(request["payload"]["max_tokens"], 123)
        self.assertEqual(request["payload"]["temperature"], 0.3)
        self.assertIs(request["payload"]["stream"], False)
        self.assertNotIn("thinking", request["payload"])
        self.assertEqual(
            request["payload"]["messages"],
            [
                {"role": "system", "content": "Systeemi"},
                {"role": "user", "content": "Kysymys"},
            ],
        )

    def test_429_is_retried_using_retry_after_header(self) -> None:
        _NimHandler.responses = [
            (429, {"Retry-After": "0"}, {"error": "slow down"}),
            (200, {}, {"choices": [{"message": {"content": "Toinen yritys"}}], "usage": {}}),
        ]
        sleeps: list[float] = []
        client = NvidiaNIM(self.settings(max_retries=2), sleep=sleeps.append)
        result = client.complete("S", "U")
        self.assertEqual(result, "Toinen yritys")
        self.assertEqual(sleeps, [0.0])
        self.assertEqual(len(_NimHandler.requests), 2)

    def test_missing_key_makes_no_request(self) -> None:
        client = NvidiaNIM(self.settings(api_key=""))
        self.assertIsNone(client.complete("S", "U"))
        self.assertEqual(_NimHandler.requests, [])
        self.assertIsNotNone(client.last_failure)
        self.assertEqual(client.last_failure.kind, "missing_key")

    def test_quota_error_is_recorded_for_provider_fallback(self) -> None:
        _NimHandler.responses = [
            (402, {}, {"error": {"message": "Insufficient Balance"}}),
        ]
        client = NvidiaNIM(self.settings(max_retries=1))
        self.assertIsNone(client.complete("S", "U"))
        self.assertIsNotNone(client.last_failure)
        self.assertEqual(client.last_failure.kind, "quota")
        self.assertEqual(client.last_failure.status, 402)

    def test_google_daily_quota_error_is_not_retried_as_a_minute_limit(self) -> None:
        _NimHandler.responses = [
            (
                429,
                {},
                [
                    {
                        "error": {
                            "code": 429,
                            "message": "Quota exceeded for metric: generate_content_free_tier_requests",
                            "status": "RESOURCE_EXHAUSTED",
                            "details": [
                                {
                                    "violations": [
                                        {
                                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
                                        }
                                    ]
                                },
                                {"retryDelay": "42s"},
                            ],
                        }
                    }
                ],
            )
        ]
        client = NvidiaNIM(self.settings(max_retries=3))
        self.assertIsNone(client.complete("S", "U"))
        self.assertEqual(len(_NimHandler.requests), 1)
        self.assertIsNotNone(client.last_failure)
        self.assertEqual(client.last_failure.kind, "daily_quota")
        self.assertEqual(client.last_failure.retry_after, 42.0)

    def test_minute_429_is_classified_as_rate_limit(self) -> None:
        _NimHandler.responses = [
            (429, {}, {"error": {"message": "Too many requests per minute"}}),
        ]
        client = NvidiaNIM(self.settings(max_retries=1))
        self.assertIsNone(client.complete("S", "U"))
        self.assertEqual(client.last_failure.kind, "rate_limit")

    def test_deepseek_requests_disable_thinking_mode(self) -> None:
        captured: dict = {}

        def opener(request, timeout=0):
            captured["url"] = request.full_url
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse(
                {
                    "choices": [{"message": {"content": "Vastaus"}}],
                    "usage": {"total_tokens": 12},
                }
            )

        client = NvidiaNIM(
            Settings(api_key="test-secret", base_url="https://api.deepseek.com"),
            opener=opener,
        )
        self.assertEqual(client.complete("S", "U"), "Vastaus")
        self.assertEqual(captured["url"], "https://api.deepseek.com/chat/completions")
        self.assertEqual(captured["payload"]["model"], "deepseek-flash")
        self.assertEqual(captured["payload"]["thinking"], {"type": "disabled"})


if __name__ == "__main__":
    unittest.main()
