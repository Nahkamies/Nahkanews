from __future__ import annotations

import json
import unittest

from pipeline.quiz import (
    QuizError,
    articles_for_quiz,
    config_fingerprint,
    extract_json,
    load_config,
    select_articles,
    validate_config,
    validate_quiz_response,
)


def make_article(article_id: str, category: str, *, date: str = "2026-12-20", sources: int = 1):
    return {
        "id": article_id,
        "date": date,
        "category": category,
        "title": f"Otsikko {article_id}",
        "summary": f"Tiivistelmä artikkelista {article_id}. " * 3,
        "source_count": sources,
        "analysis": {"fact_check": {"claims": [f"Väite {article_id}"]}},
    }


def valid_response(selected):
    return {
        "intro": "Tänään puhuttiin tärkeistä uutisista.",
        "questions": [
            {
                "article_id": article["id"],
                "question": f"Kysymys artikkelista {article['id']}?",
                "options": ["A vaihtoehto", "B vaihtoehto", "C vaihtoehto", "D vaihtoehto"],
                "correct_index": 0,
                "explanation": "Perustelu oikealle vastaukselle.",
            }
            for article in selected
        ],
    }


class QuizConfigTests(unittest.TestCase):
    def test_default_config_loads_and_quotas_sum_to_question_count(self) -> None:
        config = load_config()
        self.assertEqual(config["question_count"], 10)
        self.assertEqual(sum(config["category_quotas"].values()), 10)
        self.assertEqual(config["model"], "gemini-3.5-flash-lite")

    def test_invalid_quota_sum_is_rejected(self) -> None:
        config = load_config()
        config["category_quotas"] = dict(config["category_quotas"])
        config["category_quotas"]["kotimaa"] += 1
        with self.assertRaises(QuizError):
            validate_config(config)

    def test_fingerprint_changes_when_a_weight_changes(self) -> None:
        config = load_config()
        before = config_fingerprint(config)
        config["category_quotas"] = dict(config["category_quotas"])
        config["category_quotas"]["kotimaa"] = 5
        config["category_quotas"]["ulkomaat"] = 2
        self.assertNotEqual(before, config_fingerprint(config))


class QuizSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config()

    def test_selection_respects_category_quotas(self) -> None:
        articles = []
        for i in range(12):
            articles.append(make_article(f"kotimaa-{i}", "Kotimaa", sources=(i % 3) + 1))
        for i in range(12):
            articles.append(make_article(f"ulkomaat-{i}", "Ulkomaat", sources=(i % 3) + 1))
        for i in range(8):
            articles.append(make_article(f"viihde-{i}", "Viihde"))
        for i in range(5):
            articles.append(make_article(f"tiede-{i}", "Tiede"))
        selected = select_articles(articles, self.config, "2026-12-20")
        self.assertEqual(len(selected), 10)
        categories = [a["category"] for a in selected]
        self.assertEqual(categories.count("Kotimaa"), 4)
        self.assertEqual(categories.count("Ulkomaat"), 3)
        self.assertEqual(categories.count("Viihde"), 2)
        self.assertEqual(categories.count("Tiede"), 1)

    def test_selection_is_deterministic_for_the_same_day(self) -> None:
        articles = [
            make_article(f"{cat}-{i}", cat, sources=i + 1)
            for cat in ("Kotimaa", "Ulkomaat", "Viihde", "Tiede")
            for i in range(12)
        ]
        first = select_articles(articles, self.config, "2026-12-20")
        second = select_articles(articles, self.config, "2026-12-20")
        self.assertEqual([a["id"] for a in first], [a["id"] for a in second])

    def test_missing_categories_are_filled_from_other_candidates(self) -> None:
        articles = [make_article(f"kotimaa-{i}", "Kotimaa") for i in range(15)]
        selected = select_articles(articles, self.config, "2026-12-20")
        self.assertEqual(len(selected), 10)
        self.assertEqual(len({a["id"] for a in selected}), 10)

    def test_previous_day_is_used_only_when_today_has_too_few_articles(self) -> None:
        today = [make_article(f"today-{i}", "Kotimaa", date="2026-12-20") for i in range(4)]
        yesterday = [make_article(f"yesterday-{i}", "Kotimaa", date="2026-12-19") for i in range(10)]
        self.assertGreaterEqual(
            len(articles_for_quiz(today + yesterday, "2026-12-20", self.config)), 10
        )
        self.assertEqual(
            {a["id"] for a in articles_for_quiz(today, "2026-12-20", self.config)},
            {a["id"] for a in today},
        )


class QuizValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config()
        self.articles = [
            make_article(f"{cat}-{i}", cat)
            for cat in ("Kotimaa", "Ulkomaat", "Viihde", "Tiede")
            for i in range(12)
        ]
        self.selected = select_articles(self.articles, self.config, "2026-12-20")

    def test_valid_response_becomes_a_public_quiz(self) -> None:
        quiz = validate_quiz_response(
            valid_response(self.selected),
            self.selected,
            self.config,
            "2026-12-20",
            generated_at="2026-12-20T16:00:00Z",
        )
        self.assertEqual(quiz["date"], "2026-12-20")
        self.assertEqual(len(quiz["questions"]), 10)
        for question in quiz["questions"]:
            self.assertEqual(len(question["options"]), 4)
            self.assertTrue(0 <= question["answer_index"] < 4)
            self.assertEqual(question["options"][question["answer_index"]], "A vaihtoehto")
            self.assertIn("article_id", question)
        self.assertEqual(quiz["config_hash"], config_fingerprint(self.config))

    def test_duplicate_article_or_wrong_option_count_is_rejected(self) -> None:
        response = valid_response(self.selected)
        response["questions"][1]["article_id"] = response["questions"][0]["article_id"]
        with self.assertRaises(QuizError):
            validate_quiz_response(
                response, self.selected, self.config, "2026-12-20", generated_at="x"
            )
        response = valid_response(self.selected)
        response["questions"][0]["options"] = ["a", "b", "c"]
        with self.assertRaises(QuizError):
            validate_quiz_response(
                response, self.selected, self.config, "2026-12-20", generated_at="x"
            )

    def test_wrong_article_set_is_rejected(self) -> None:
        response = valid_response(self.selected)
        response["questions"][0]["article_id"] = "not-a-real-article"
        with self.assertRaises(QuizError):
            validate_quiz_response(
                response, self.selected, self.config, "2026-12-20", generated_at="x"
            )

    def test_code_fenced_json_is_accepted(self) -> None:
        payload = {"intro": "x", "questions": []}
        self.assertEqual(extract_json(f"```json\n{json.dumps(payload)}\n```"), payload)


if __name__ == "__main__":
    unittest.main()
