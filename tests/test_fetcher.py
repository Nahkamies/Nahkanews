from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from pipeline.fetcher import (
    FeedSource,
    FetcherError,
    FetchSettings,
    NewsFetcher,
    load_feed_sources,
    load_processed_urls,
    make_filename,
    published_in_helsinki,
)
from pipeline.processor import (
    NewsProcessor,
    SOURCE_LABELS,
    display_source,
    parse_article_file,
)
from pipeline.settings import Settings
from tests.test_processor import FakeLLM, FakeSearch

ROOT = Path(__file__).resolve().parents[1]
LONG_TEXT = ("Tämä on riittävän pitkä uutisartikkelin leipäteksti. " * 12).strip()


def rss_xml(items: list[tuple[str, str, str]]) -> bytes:
    """items: (title, link, RFC-822 pubDate)."""
    entries = "".join(
        f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
        f"<guid>{escape(link)}</guid><pubDate>{escape(pub_date)}</pubDate></item>"
        for title, link, pub_date in items
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f"<rss version=\"2.0\"><channel><title>Testi</title>{entries}</channel></rss>"
    ).encode("utf-8")


class FakeResponse:
    def __init__(self, content: bytes = b"", status_code: int = 200) -> None:
        self.content = content
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, routes: dict[str, FakeResponse | Exception]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, timeout: float | None = None) -> FakeResponse:
        self.calls.append(url)
        result = self.routes.get(url)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise RuntimeError(f"Ei testivastausta: {url}")
        return result


def article_extractor(text_by_url: dict[str, str], title_by_url: dict[str, str] | None = None):
    titles = title_by_url or {}

    def extract(_html: bytes, url: str, _rss_title: str) -> tuple[str, str]:
        return titles.get(url, f"Otsikko: {url}"), text_by_url.get(url, "")

    return extract


class FeedConfigTests(unittest.TestCase):
    def test_repository_feed_list_contains_original_high_fi_feeds(self) -> None:
        sources = load_feed_sources(ROOT / "uutiset" / "lahteet.json")
        self.assertEqual(len(sources), 10)
        self.assertEqual(sources[0].name, "highfipolitiikka")
        self.assertEqual(sources[0].rss_url, "https://high.fi/politiikka/rss")
        names = {source.name for source in sources}
        self.assertIn("highfikotimaa", names)
        self.assertIn("highfipohjoissavo", names)
        for source in sources:
            self.assertIsInstance(source, FeedSource)

    def test_high_fi_source_names_map_to_readable_categories(self) -> None:
        expected = {
            "highfipolitiikka": "Politiikka",
            "highfilifestyle": "Lifestyle",
            "highfiviihde": "Viihde",
            "highfitiede": "Tiede",
            "highfiulkomaat": "Ulkomaat",
            "highfikotimaa": "Kotimaa",
            "highfiukraina": "Ukraina",
            "highfietelasavo": "Etelä-Savo",
            "highfikeskisuomi": "Keski-Suomi",
            "highfipohjoissavo": "Pohjois-Savo",
        }
        for name, label in expected.items():
            self.assertEqual(display_source(name), label)
        self.assertIn("politiikka", SOURCE_LABELS)

    def test_invalid_feed_file_is_a_configuration_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lahteet.json"
            path.write_text(
                json.dumps([{"nimi": "testi", "rss": "javascript:alert(1)"}]),
                encoding="utf-8",
            )
            with self.assertRaises(FetcherError):
                load_feed_sources(path)
            path.write_text("ei jsonia", encoding="utf-8")
            with self.assertRaises(FetcherError):
                load_feed_sources(path)
            with self.assertRaises(FetcherError):
                load_feed_sources(Path(directory) / "puuttuu.json")

    def test_documented_wrapper_object_is_also_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lahteet.json"
            path.write_text(
                json.dumps(
                    {"lahteet": [{"nimi": "oma", "rss": "https://example.fi/rss"}]}
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                load_feed_sources(path),
                [FeedSource(name="oma", rss_url="https://example.fi/rss")],
            )


class FetchFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.articles = self.root / "uutiset"
        self.articles.mkdir()
        self.feeds_path = self.articles / "lahteet.json"
        self.url_state = self.root / "state" / "processed_urls.txt"
        self.processed_state = self.root / "state" / "processed.json"
        self.feeds_path.write_text(
            json.dumps(
                [
                    {"nimi": "highfipolitiikka", "rss": "https://rss.test/politiikka"},
                    {"nimi": "highfitiede", "rss": "https://rss.test/tiede"},
                ]
            ),
            encoding="utf-8",
        )
        self.settings = FetchSettings(
            feeds_file=self.feeds_path,
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            max_new_articles=2,
            max_entries_per_feed=5,
            request_timeout=5,
            delay_seconds=0,
        )
        self.now = lambda: datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_routes(self):
        self.session = FakeSession(
            {
                "https://rss.test/politiikka": FakeResponse(
                    rss_xml(
                        [
                            ("P1", "https://news.test/p1", "Wed, 16 Dec 2026 18:25:00 GMT"),
                            ("P2", "https://news.test/p2", "Wed, 16 Dec 2026 17:00:00 GMT"),
                            ("P3", "https://news.test/p3", "Wed, 16 Dec 2026 16:00:00 GMT"),
                        ]
                    )
                ),
                "https://rss.test/tiede": FakeResponse(
                    rss_xml(
                        [
                            ("T1", "https://news.test/t1", "Wed, 16 Dec 2026 18:30:00 GMT"),
                            ("T2", "https://news.test/t2", "Wed, 16 Dec 2026 15:00:00 GMT"),
                        ]
                    )
                ),
                "https://news.test/p1": FakeResponse(b"<html>p1</html>"),
                "https://news.test/p2": FakeResponse(b"<html>p2</html>"),
                "https://news.test/p3": FakeResponse(b"<html>p3</html>"),
                "https://news.test/t1": FakeResponse(b"<html>t1</html>"),
                "https://news.test/t2": FakeResponse(b"<html>t2</html>"),
            }
        )
        self.texts = {
            "https://news.test/p1": LONG_TEXT + " POLITIIKKA YKSI",
            "https://news.test/p2": LONG_TEXT + " POLITIIKKA KAKSI",
            "https://news.test/p3": LONG_TEXT + " POLITIIKKA KOLME",
            "https://news.test/t1": LONG_TEXT + " TIEDE YKSI",
            "https://news.test/t2": LONG_TEXT + " TIEDE KAKSI",
        }
        self.extractor = article_extractor(self.texts)

    def test_round_robin_fetch_saves_txt_and_remembers_urls(self) -> None:
        self.make_routes()
        fetcher = NewsFetcher(
            self.settings,
            session=self.session,
            extractor=self.extractor,
            now=self.now,
            sleep=lambda _seconds: None,
        )
        report = fetcher.run()

        self.assertEqual(report.saved, 2)
        self.assertEqual(report.attempted, 2)
        self.assertEqual(report.feed_errors, 0)
        self.assertEqual(
            self.session.calls,
            [
                "https://rss.test/politiikka",
                "https://rss.test/tiede",
                "https://news.test/p1",
                "https://news.test/t1",
            ],
        )
        self.assertEqual(load_processed_urls(self.url_state), {
            "https://news.test/p1",
            "https://news.test/t1",
        })
        saved_files = sorted(self.articles.glob("*.txt"))
        self.assertEqual(len(saved_files), 2)
        self.assertEqual(
            {path.name.split("_2026-")[0] for path in saved_files},
            {"highfipolitiikka", "highfitiede"},
        )

        politics = next(
            path for path in saved_files if path.name.startswith("highfipolitiikka_")
        )
        article = parse_article_file(politics)
        self.assertEqual(article.source, "highfipolitiikka")
        self.assertEqual(article.date, "2026-12-16")
        self.assertEqual(article.time, "20:25")  # 18:25 UTC → Helsinki (UTC+2)
        self.assertEqual(article.url, "https://news.test/p1")
        self.assertEqual(article.title, "Otsikko: https://news.test/p1")
        self.assertEqual(article.text, self.texts["https://news.test/p1"])
        self.assertIn("Lähde: highfipolitiikka\n", politics.read_text(encoding="utf-8"))
        self.assertIn("Päivä: 2026-12-16\n", politics.read_text(encoding="utf-8"))

        # The next run skips the remembered URLs and picks the next round.
        # Pending files count against the budget unless the summariser has
        # marked them done; here the larger budget leaves room for two more.
        second = NewsFetcher(
            FetchSettings(
                feeds_file=self.settings.feeds_file,
                articles_dir=self.settings.articles_dir,
                url_state_file=self.url_state,
                processed_state_file=self.processed_state,
                max_new_articles=4,
                max_entries_per_feed=5,
                delay_seconds=0,
            ),
            session=self.session,
            extractor=self.extractor,
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        self.assertEqual(second.saved, 2)
        self.assertEqual(second.attempted, 2)
        self.assertEqual(second.skipped_processed, 2)
        self.assertEqual(second.pending_at_start, 2)
        self.assertEqual(len(load_processed_urls(self.url_state)), 4)
        saved_names = [path.name for path in self.articles.glob("*.txt")]
        self.assertEqual(len(saved_names), 4)
        self.assertIn(
            make_filename("highfitiede", "2026-12-16", self.texts["https://news.test/t2"]),
            saved_names,
        )

    def test_short_paywalled_and_failed_pages_are_retried_not_remembered(self) -> None:
        self.feeds_path.write_text(
            json.dumps(
                [{"nimi": "highfikotimaa", "rss": "https://rss.test/kotimaa"}]
            ),
            encoding="utf-8",
        )
        settings = FetchSettings(
            feeds_file=self.feeds_path,
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            max_new_articles=1,
            max_entries_per_feed=10,
            delay_seconds=0,
        )
        responses = {
            "https://rss.test/kotimaa": FakeResponse(
                rss_xml(
                    [
                        ("Lyhyt", "https://news.test/short", "Wed, 16 Dec 2026 10:00:00 GMT"),
                        ("Maksumuuri", "https://news.test/paywall", "Wed, 16 Dec 2026 10:01:00 GMT"),
                        ("Virhe", "https://news.test/error", "Wed, 16 Dec 2026 10:02:00 GMT"),
                        ("Hyvä 1", "https://news.test/good1", "Wed, 16 Dec 2026 10:03:00 GMT"),
                        ("Hyvä 2", "https://news.test/good2", "Wed, 16 Dec 2026 10:04:00 GMT"),
                    ]
                )
            ),
            "https://news.test/short": FakeResponse(b"short"),
            "https://news.test/paywall": FakeResponse(b"paywall"),
            "https://news.test/error": FakeResponse(b"", status_code=500),
            "https://news.test/good1": FakeResponse(b"good1"),
            "https://news.test/good2": FakeResponse(b"good2"),
        }
        texts = {
            "https://news.test/short": "Liian lyhyt teksti.",
            "https://news.test/paywall": LONG_TEXT + " Tämä artikkeli on vain tilaajille.",
            "https://news.test/good1": LONG_TEXT + " HYVÄ YKSI",
            "https://news.test/good2": LONG_TEXT + " HYVÄ KAKSI",
        }
        session = FakeSession(responses)
        fetcher = NewsFetcher(
            settings,
            session=session,
            extractor=article_extractor(texts),
            now=self.now,
            sleep=lambda _seconds: None,
        )
        report = fetcher.run()
        self.assertEqual(report.saved, 1)
        self.assertEqual(report.rejected, 2)
        self.assertEqual(report.failed, 1)
        self.assertEqual(report.attempted, 4)
        self.assertEqual(
            load_processed_urls(self.url_state), {"https://news.test/good1"}
        )
        self.assertEqual(
            [path.name for path in self.articles.glob("*.txt")],
            [make_filename("highfikotimaa", "2026-12-16", texts["https://news.test/good1"])],
        )

        second_session = FakeSession(responses)
        retry_settings = FetchSettings(
            feeds_file=self.feeds_path,
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            max_new_articles=2,
            max_entries_per_feed=10,
            delay_seconds=0,
        )
        second = NewsFetcher(
            retry_settings,
            session=second_session,
            extractor=article_extractor(texts),
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        # short/paywall/error are retried; good1 is skipped; good2 is next save.
        self.assertEqual(second.saved, 1)
        self.assertEqual(second.attempted, 4)
        self.assertEqual(second.skipped_processed, 1)
        self.assertEqual(second.pending_at_start, 1)
        self.assertEqual(
            load_processed_urls(self.url_state),
            {"https://news.test/good1", "https://news.test/good2"},
        )

    def test_feed_error_does_not_stop_other_feeds(self) -> None:
        routes = {
            "https://rss.test/politiikka": ConnectionError("RSS ei vastaa"),
            "https://rss.test/tiede": FakeResponse(
                rss_xml(
                    [("T1", "https://news.test/t1", "Wed, 16 Dec 2026 18:30:00 GMT")]
                )
            ),
            "https://news.test/t1": FakeResponse(b"<html>t1</html>"),
        }
        session = FakeSession(routes)
        report = NewsFetcher(
            self.settings,
            session=session,
            extractor=article_extractor({"https://news.test/t1": LONG_TEXT}),
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        self.assertEqual(report.feeds, 2)
        self.assertEqual(report.feeds_ok, 1)
        self.assertEqual(report.feed_errors, 1)
        self.assertEqual(report.saved, 1)
        self.assertEqual(len(list(self.articles.glob("*.txt"))), 1)

    def test_fetched_file_flows_into_summary_pipeline_with_category_label(self) -> None:
        routes = {
            "https://rss.test/politiikka": FakeResponse(
                rss_xml(
                    [("P1", "https://news.test/p1", "Wed, 16 Dec 2026 18:25:00 GMT")]
                )
            ),
            "https://news.test/p1": FakeResponse(b"<html>p1</html>"),
        }
        # Use only the politics feed, and make it available under that name in
        # the existing two-feed test list by replacing it temporarily.
        self.feeds_path.write_text(
            json.dumps(
                [{"nimi": "highfipolitiikka", "rss": "https://rss.test/politiikka"}]
            ),
            encoding="utf-8",
        )
        fetch_settings = FetchSettings(
            feeds_file=self.feeds_path,
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            max_new_articles=1,
            max_entries_per_feed=2,
            delay_seconds=0,
        )
        fetched = NewsFetcher(
            fetch_settings,
            session=FakeSession(routes),
            extractor=article_extractor({"https://news.test/p1": LONG_TEXT + " SISÄLTÖ"}),
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        self.assertEqual(fetched.saved, 1)

        settings = Settings(
            articles_dir=self.articles,
            site_dir=self.root / "site",
            state_path=self.root / "state" / "processed.json",
            api_key="test-key",
        )
        processor = NewsProcessor(
            settings,
            llm=FakeLLM(),
            search=FakeSearch(),
            now=lambda: "2026-12-17T10:00:00Z",
        )
        report = processor.run()
        self.assertEqual(report.published, 1)
        data = json.loads(
            (self.root / "site" / "data" / "index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(data["articles"][0]["category"], "Politiikka")
        self.assertEqual(data["articles"][0]["source_names"], ["Politiikka"])

    def test_same_content_from_two_urls_is_saved_once_but_both_urls_marked(self) -> None:
        self.feeds_path.write_text(
            json.dumps(
                [
                    {"nimi": "highfitiede", "rss": "https://rss.test/tiede"},
                ]
            ),
            encoding="utf-8",
        )
        routes = {
            "https://rss.test/tiede": FakeResponse(
                rss_xml(
                    [
                        ("A", "https://news.test/a", "Wed, 16 Dec 2026 10:00:00 GMT"),
                        ("B", "https://news.test/b", "Wed, 16 Dec 2026 10:00:00 GMT"),
                    ]
                )
            ),
            "https://news.test/a": FakeResponse(b"a"),
            "https://news.test/b": FakeResponse(b"b"),
        }
        settings = FetchSettings(
            feeds_file=self.feeds_path,
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            max_new_articles=5,
            max_entries_per_feed=5,
            delay_seconds=0,
        )
        report = NewsFetcher(
            settings,
            session=FakeSession(routes),
            extractor=article_extractor(
                {
                    "https://news.test/a": LONG_TEXT + " SAMA",
                    "https://news.test/b": LONG_TEXT + " SAMA",
                }
            ),
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        self.assertEqual(report.saved, 1)
        self.assertEqual(report.duplicates, 1)
        self.assertEqual(len(list(self.articles.glob("*.txt"))), 1)
        self.assertEqual(
            load_processed_urls(self.url_state),
            {"https://news.test/a", "https://news.test/b"},
        )

    def test_disabled_fetch_does_make_no_requests(self) -> None:
        settings = FetchSettings(
            feeds_file=self.root / "puuttuu.json",
            articles_dir=self.articles,
            url_state_file=self.url_state,
            processed_state_file=self.processed_state,
            enabled=False,
        )
        session = FakeSession({})
        report = NewsFetcher(
            settings, session=session, extractor=article_extractor({}), now=self.now
        ).run()
        self.assertEqual(report.saved, 0)
        self.assertEqual(report.feeds, 0)
        self.assertEqual(session.calls, [])

    def test_fetch_settings_from_env_and_published_fallback(self) -> None:
        import os
        from unittest.mock import patch

        with patch.dict(
            os.environ,
            {
                "NAHKANEWS_FETCH": "0",
                "NAHKANEWS_FETCH_MAX_NEW": "7",
                "NAHKANEWS_FETCH_MAX_PER_FEED": "4",
                "NAHKANEWS_FETCH_DELAY": "0.25",
                "NAHKANEWS_FETCH_TIMEOUT": "9",
                "NAHKANEWS_FEEDS_FILE": "custom/lahteet.json",
                "NAHKANEWS_URL_STATE": "custom/urls.txt",
                "NAHKANEWS_STATE": "custom/processed.json",
            },
            clear=False,
        ):
            settings = FetchSettings.from_env()
        self.assertFalse(settings.enabled)
        self.assertEqual(settings.max_new_articles, 7)
        self.assertEqual(settings.max_entries_per_feed, 4)
        self.assertEqual(settings.delay_seconds, 0.25)
        self.assertEqual(settings.request_timeout, 9)
        self.assertEqual(settings.feeds_file, Path("custom/lahteet.json"))
        self.assertEqual(settings.url_state_file, Path("custom/urls.txt"))
        self.assertEqual(settings.processed_state_file, Path("custom/processed.json"))

        fallback = published_in_helsinki(
            {}, lambda: datetime(2026, 12, 16, 23, 30, tzinfo=timezone.utc)
        )
        self.assertEqual(fallback.date().isoformat(), "2026-12-17")
        self.assertEqual(fallback.strftime("%H:%M"), "01:30")

    def test_read_url_state_ignores_invalid_lines(self) -> None:
        self.url_state.parent.mkdir(parents=True, exist_ok=True)
        self.url_state.write_text(
            "https://news.test/a\n\njavascript:alert(1)\nhttps://news.test/b\n",
            encoding="utf-8",
        )
        self.assertEqual(
            load_processed_urls(self.url_state),
            {"https://news.test/a", "https://news.test/b"},
        )

    def test_default_trafilatura_extractor_handles_trafilatura_2_document(self) -> None:
        html = (
            '<html lang="fi"><head><title>Otsikko testi</title></head><body>'
            "<nav>Etusivu Uutiset</nav><article><h1>Otsikko testi</h1>"
            "<p>Tämä on ensimmäinen kappale, jossa kerrotaan tärkeä lause ja paljon "
            "taustatietoa lukijalle.</p><p>Toinen kappale jatkaa aihetta ja sisältää "
            "riittävästi sanoja, jotta tekstipoiminta tunnistaa sen artikkelin "
            "pääsisällöksi.</p><p>Kolmas kappale täydentää kokonaisuuden ja kertoo, "
            "että kyseessä on pitkä uutisartikkeli, ei pelkkä lyhyt tiivistelmä.</p>"
            "</article></body></html>"
        )
        fetcher = NewsFetcher(
            FetchSettings(
                feeds_file=self.feeds_path,
                articles_dir=self.articles,
                url_state_file=self.url_state,
                processed_state_file=self.processed_state,
            ),
            session=FakeSession({}),
            now=self.now,
        )
        title, text = fetcher._extract_with_trafilatura(
            html.encode("utf-8"), "https://news.test/x", "RSS-otsikko"
        )
        self.assertEqual(title, "RSS-otsikko")
        self.assertGreater(len(text), 250)
        self.assertIn("tärkeä lause", text)

    def test_pending_articles_use_the_new_article_budget(self) -> None:
        (self.articles / "odottaa.txt").write_text("odottaa", encoding="utf-8")
        (self.articles / "odottaa2.txt").write_text("odottaa", encoding="utf-8")
        session = FakeSession({})
        report = NewsFetcher(
            self.settings,
            session=session,
            extractor=article_extractor({}),
            now=self.now,
            sleep=lambda _seconds: None,
        ).run()
        self.assertEqual(report.saved, 0)
        self.assertEqual(report.pending_at_start, 2)
        self.assertEqual(report.feeds, 2)
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
