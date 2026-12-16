from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pipeline.processor import (
    NewsProcessor,
    SourceArticle,
    group_articles,
    normalize_date,
    normalize_time,
    parse_article_text,
    parse_bullets,
    parse_opinion_response,
    parse_summary_response,
)
from pipeline.settings import Settings


def article_text(
    source: str,
    date: str,
    title: str,
    body: str,
    *,
    time: str = "10:15",
    url: str = "https://example.com/uutinen",
) -> str:
    return (
        f"Lähde: {source}\nPäivä: {date}\nKello: {time}\n"
        f"Linkki: {url}\nOtsikko: {title}\n\n{body}\n"
    )


class FakeLLM:
    def __init__(self, *, fail_summary: bool = False) -> None:
        self.fail_summary = fail_summary
        self.calls: list[str] = []

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        if "Ei klikkiotsikkoa" in system_prompt:
            self.calls.append("summary")
            if self.fail_summary:
                return ""
            first_title = user_prompt.split("Alkuperäiset otsikot:\n- ", 1)[1].split(
                "\n", 1
            )[0]
            return (
                f"OTSIKKO: Kooste aiheesta {first_title[:30]}\n"
                "TIIVISTELMÄ: Tämä on ensimmäinen rivi.\n"
                "Tämä on toinen rivi, joka kuuluu samaan tiivistelmään."
            )
        if "LUOKKA" in system_prompt:
            self.calls.append("opinion")
            return "LUOKKA: UUTINEN\nPERUSTELU: Teksti on neutraali uutinen."
        if "Extract the most important people" in system_prompt:
            self.calls.append("keywords")
            return "- Esimerkkiaihe\n- Toinen aihe"
        if "todennettavissa olevat väittämät" in system_prompt:
            self.calls.append("claims")
            return "- Ensimmäinen väittämä.\n- Toinen väittämä."
        if "SEO expert" in system_prompt:
            self.calls.append("queries")
            return "- ensimmäinen haku\n- toinen haku"
        if "Olet faktantarkistaja" in system_prompt:
            self.calls.append("comparison")
            return "Lähteet tukevat osaa väittämistä."
        raise AssertionError(f"Tuntematon prompti: {system_prompt[:80]}")


class FakeSearch:
    def __init__(self, *, empty: bool = False) -> None:
        self.empty = empty
        self.queries: list[str] = []

    def search(self, query: str, max_results: int = 5):
        self.queries.append(query)
        if self.empty:
            return []
        return [
            {
                "title": "Riippumaton lähde",
                "url": "https://news.example.org/juttu",
                "snippet": "Lähde käsittelee samaa aihetta.",
            }
        ]


class FakeWikipedia:
    def __init__(self) -> None:
        self.keywords: list[str] = []

    def lookup(self, keywords, max_keywords: int = 8):
        self.keywords = list(keywords)
        return [{"title": "Esimerkkiaihe", "url": "https://en.wikipedia.org/wiki/Example"}]


class ParsingTests(unittest.TestCase):
    def test_header_format_and_multiline_body(self) -> None:
        content = article_text(
            "kotimaa",
            "2026-07-22",
            "Otsikko testi",
            "Ensimmäinen kappale.\n\nToinen kappale.\nOtsikko: tämä on leipätekstiä.",
        )
        article = parse_article_text(content, "juttu.txt")
        self.assertEqual(article.source, "kotimaa")
        self.assertEqual(article.date, "2026-07-22")
        self.assertEqual(article.time, "10:15")
        self.assertEqual(article.title, "Otsikko testi")
        self.assertIn("Toinen kappale.", article.text)
        self.assertIn("Otsikko: tämä on leipätekstiä.", article.text)

    def test_finnish_date_time_and_missing_title(self) -> None:
        self.assertEqual(normalize_date("22.7.2026"), "2026-07-22")
        self.assertEqual(normalize_date("2026-02-30"), "")
        self.assertEqual(normalize_time("9.05"), "09:05")
        with self.assertRaises(ValueError):
            parse_article_text("Lähde: Yle\nPäivä: 2026-07-22\n\nTekstiä")

    def test_summary_parsing_with_markdown_and_fallback(self) -> None:
        parsed = parse_summary_response(
            "**OTSIKKO:** Uusi otsikko\n**TIIVISTELMÄ:** Eka rivi\n"
            "ja toinen rivi."
        )
        self.assertEqual(
            parsed, ("Uusi otsikko", "Eka rivi ja toinen rivi.")
        )
        self.assertEqual(
            parse_summary_response("Raaka otsikko\nRaaka tiivistelmä"),
            ("Raaka otsikko", "Raaka tiivistelmä"),
        )
        self.assertEqual(
            parse_summary_response("**OTSIKKO**: Toinen muoto\n**TIIVISTELMÄ**: Toimii."),
            ("Toinen muoto", "Toimii."),
        )
        self.assertIsNone(parse_summary_response("Vain yksi rivi"))

    def test_opinion_parser(self) -> None:
        result = parse_opinion_response(
            "LUOKKA: [ANALYYSI]\nPERUSTELU: Taustoittava juttu."
        )
        self.assertEqual(result["label"], "ANALYYSI")
        self.assertEqual(result["explanation"], "Taustoittava juttu.")
        bold = parse_opinion_response("**LUOKKA:** UUTINEN\n**PERUSTELU:** Neutraali.")
        self.assertEqual(bold["label"], "UUTINEN")
        self.assertEqual(bold["explanation"], "Neutraali.")
        self.assertIsNone(parse_opinion_response("en tiedä")["label"])

    def test_bullet_parser(self) -> None:
        self.assertEqual(
            parse_bullets("- yksi\n2. kaksi\n* kolme\n\n- neljä", limit=3),
            ["yksi", "kaksi", "kolme"],
        )
        self.assertEqual(
            parse_bullets("Tässä väitteet:\n- ensimmäinen\n- toinen", limit=5),
            ["ensimmäinen", "toinen"],
        )


class GroupingTests(unittest.TestCase):
    @staticmethod
    def article(title: str, body: str) -> SourceArticle:
        return SourceArticle(
            filename=f"{title[:12]}.txt",
            source="kotimaa",
            date="2026-07-22",
            time="10:00",
            url="https://example.com",
            title=title,
            text=body,
        )

    def test_similar_articles_group_together(self) -> None:
        articles = [
            self.article(
                "Poliisi kiristi ylinopeuksien valvontaa",
                "Poliisi kiristi ylinopeuksien valvontaa ja liikennevirhemaksuja "
                "määrättiin aiempaa enemmän.",
            ),
            self.article(
                "Poliisi kiristi ylinopeuksien valvontaa",
                "Poliisi kiristi ylinopeuksien valvontaa ja liikennevirhemaksuja "
                "määrättiin aiempaa enemmän.",
            ),
            self.article(
                "Ahomansikoita kasvaa runsaasti",
                "Metsissä ja tienpientareilla kasvaa tänä kesänä poikkeuksellisen "
                "paljon ahomansikoita.",
            ),
        ]
        self.assertEqual(group_articles(articles), [[0, 1], [2]])
        self.assertEqual(group_articles([]), [])
        self.assertEqual(group_articles(articles[:1]), [[0]])


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "uutiset").mkdir()
        self.settings = Settings(
            articles_dir=self.root / "uutiset",
            site_dir=self.root / "site",
            state_path=self.root / "state" / "processed.json",
            api_key="test-key",
        )
        self.clock_value = 0

    def tearDown(self) -> None:
        self.temp.cleanup()

    def now(self) -> str:
        self.clock_value += 1
        return f"2026-07-22T10:00:{self.clock_value:02d}Z"

    def write_articles(self, rows: list[tuple[str, str, str, str]]) -> None:
        for filename, source, date, title in rows:
            # Keep bodies distinct between unrelated topics: rapidfuzz's
            # token_sort_ratio otherwise rises above the grouping threshold
            # simply because two Finnish sentences share common words.
            body = f"{title}. {title}. {title}. {title}."
            (self.root / "uutiset" / filename).write_text(
                article_text(source, date, title, body), encoding="utf-8"
            )

    def test_run_publishes_grouped_articles_and_is_idempotent(self) -> None:
        self.write_articles(
            [
                ("a.txt", "kotimaa", "2026-07-22", "Poliisi valvoo nopeuksia"),
                ("b.txt", "kotimaa", "2026-07-22", "Poliisi valvoo nopeuksia"),
                ("c.txt", "etelasavo", "2026-07-21", "Sillan korjaus alkaa"),
            ]
        )
        llm = FakeLLM()
        search = FakeSearch()
        wiki = FakeWikipedia()
        processor = NewsProcessor(
            self.settings, llm=llm, search=search, wikipedia=wiki, now=self.now
        )
        report = processor.run()

        self.assertEqual(report.candidates, 3)
        self.assertEqual(report.groups, 2)
        self.assertEqual(report.published, 2)
        self.assertEqual(report.failed, 0)
        self.assertTrue(report.index_changed)
        index = json.loads(
            (self.root / "site" / "data" / "index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(index["count"], 2)
        self.assertEqual(index["articles"][0]["date"], "2026-07-22")
        self.assertEqual(index["articles"][0]["source_count"], 2)
        self.assertEqual(index["articles"][1]["category"], "Etelä-Savo")

        detail_path = (
            self.root / "site" / "data" / "articles" / f"{index['articles'][0]['id']}.json"
        )
        detail = json.loads(detail_path.read_text(encoding="utf-8"))
        self.assertEqual(len(detail["sources"]), 2)
        self.assertIn("toinen rivi", detail["summary"])
        self.assertEqual(detail["analysis"]["opinion"]["label"], "UUTINEN")
        self.assertEqual(detail["analysis"]["wikipedia"][0]["title"], "Esimerkkiaihe")
        self.assertEqual(
            detail["analysis"]["fact_check"]["results"][0]["url"],
            "https://news.example.org/juttu",
        )
        self.assertIn("Lähteet tukevat", detail["analysis"]["fact_check"]["comparison"])
        self.assertEqual(search.queries, ["ensimmäinen haku", "ensimmäinen haku"])
        self.assertEqual(wiki.keywords, ["Esimerkkiaihe", "Toinen aihe"])

        state = json.loads(self.settings.state_path.read_text(encoding="utf-8"))
        self.assertEqual(set(state["processed"]), {"a.txt", "b.txt", "c.txt"})

        second = NewsProcessor(
            self.settings, llm=FakeLLM(), search=FakeSearch(), now=self.now
        ).run()
        self.assertEqual(second.candidates, 0)
        self.assertEqual(second.published, 0)

        # Even with a lost state file, already-published source files are not
        # processed (and paid for) twice.
        self.settings.state_path.unlink()
        third = NewsProcessor(
            self.settings, llm=FakeLLM(), search=FakeSearch(), now=self.now
        ).run()
        self.assertEqual(third.candidates, 0)

    def test_date_filter_keeps_other_articles_pending(self) -> None:
        self.write_articles(
            [
                ("a_2026-07-22.txt", "kotimaa", "2026-07-22", "Päivän uutinen"),
                ("b_2026-07-21.txt", "kotimaa", "2026-07-21", "Eilinen uutinen"),
            ]
        )
        report = NewsProcessor(
            self.settings, llm=FakeLLM(), search=FakeSearch(), now=self.now
        ).run("2026-07-22")
        self.assertEqual(report.published, 1)
        state = json.loads(self.settings.state_path.read_text(encoding="utf-8"))
        self.assertEqual(set(state["processed"]), {"a_2026-07-22.txt"})
        index = json.loads(
            (self.root / "site" / "data" / "index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(index["count"], 1)

    def test_failed_summary_is_not_marked_processed_or_published(self) -> None:
        self.write_articles(
            [("a.txt", "kotimaa", "2026-07-22", "Epäonnistuva juttu")]
        )
        report = NewsProcessor(
            self.settings,
            llm=FakeLLM(fail_summary=True),
            search=FakeSearch(),
            now=self.now,
        ).run()
        self.assertEqual(report.published, 0)
        self.assertEqual(report.failed, 1)
        self.assertFalse(self.settings.state_path.exists())
        self.assertFalse((self.root / "site" / "data" / "index.json").exists())

    def test_search_disabled_still_builds_fact_check_shell(self) -> None:
        self.write_articles(
            [("a.txt", "kotimaa", "2026-07-22", "Hakua testaava juttu")]
        )
        settings = Settings(
            articles_dir=self.root / "uutiset",
            site_dir=self.root / "site",
            state_path=self.root / "state" / "processed.json",
            api_key="test-key",
            search_enabled=False,
        )
        report = NewsProcessor(
            settings, llm=FakeLLM(), search=FakeSearch(), now=self.now
        ).run()
        self.assertEqual(report.published, 1)
        article_path = next((self.root / "site" / "data" / "articles").glob("*.json"))
        detail = json.loads(article_path.read_text(encoding="utf-8"))
        self.assertEqual(detail["analysis"]["fact_check"]["results"], [])
        self.assertIn(
            "ei vaihtoehtoisia lähteitä",
            detail["analysis"]["fact_check"]["comparison"],
        )


if __name__ == "__main__":
    unittest.main()
