from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pipeline.blog import (
    BlogError,
    build_blog,
    load_posts,
    parse_post,
    render_inline,
    render_markdown,
)

ROOT = Path(__file__).resolve().parents[1]


class MarkdownTests(unittest.TestCase):
    def test_inline_formatting_links_and_escaping(self) -> None:
        rendered = render_inline(
            "**tärkeä** ja *hieno* sekä `x < y` ja "
            "[linkki](https://example.fi/a?x=1&y=2) <script>alert(1)</script>"
        )
        self.assertIn("<strong>tärkeä</strong>", rendered)
        self.assertIn("<em>hieno</em>", rendered)
        self.assertIn("<code>x &lt; y</code>", rendered)
        self.assertIn(
            '<a href="https://example.fi/a?x=1&amp;y=2" target="_blank" '
            'rel="noopener noreferrer">linkki</a>',
            rendered,
        )
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertNotIn("<script>", rendered)

    def test_inline_rejects_javascript_links(self) -> None:
        rendered = render_inline("[paha](javascript:alert(1))")
        self.assertNotIn("<a ", rendered)
        self.assertNotIn("href=", rendered)
        self.assertIn("[paha](javascript:alert(1))", rendered)

    def test_block_markdown_renders_headings_lists_quotes_and_code(self) -> None:
        source = (
            "# Otsikko\n\n"
            "Kappale, jossa on **lihavointia**.\n"
            "Ja toinen rivi.\n\n"
            "### Alaotsikko\n\n"
            "- yksi\n- kaksi\n\n"
            "1. ensimmäinen\n2. toinen\n\n"
            "> Lainaus\n\n"
            "```python\nprint('<hei>')\n```\n\n"
            "---\n\n"
            "[linkki](https://example.fi)"
        )
        rendered = render_markdown(source)
        self.assertIn("<h2>Otsikko</h2>", rendered)
        self.assertIn("<h3>Alaotsikko</h3>", rendered)
        self.assertIn("<p>Kappale, jossa on <strong>lihavointia</strong>.<br>\nJa toinen rivi.</p>", rendered)
        self.assertIn("<ul><li>yksi</li><li>kaksi</li></ul>", rendered)
        self.assertIn("<ol><li>ensimmäinen</li><li>toinen</li></ol>", rendered)
        self.assertIn("<blockquote><p>Lainaus</p></blockquote>", rendered)
        self.assertIn('<pre><code class="language-python">print(&#x27;&lt;hei&gt;&#x27;)</code></pre>', rendered)
        self.assertIn("<hr>", rendered)
        self.assertIn('href="https://example.fi"', rendered)


class PostParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_filename_date_title_excerpt_and_reading_time(self) -> None:
        path = self.write(
            "2026-12-18-ensimmainen.md",
            "---\n"
            "title: Ensimmäinen kirjoitus\n"
            "excerpt: Lyhyt kuvaus etusivulle.\n"
            "---\n\n"
            "Tässä on ensimmäinen kappale, jossa kerrotaan asioita.\n\n"
            "## Väliotsikko\n\n"
            "Lisää tekstiä **vahvistuksella**.",
        )
        post = parse_post(path)
        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post.slug, "2026-12-18-ensimmainen")
        self.assertEqual(post.title, "Ensimmäinen kirjoitus")
        self.assertEqual(post.date, "2026-12-18")
        self.assertEqual(post.excerpt, "Lyhyt kuvaus etusivulle.")
        self.assertEqual(post.reading_time_minutes, 1)
        self.assertIn("<h2>Väliotsikko</h2>", post.html)
        self.assertIn("<strong>vahvistuksella</strong>", post.html)

    def test_excerpt_is_derived_and_date_can_come_from_front_matter(self) -> None:
        path = self.write(
            "oma-kirjoitus.md",
            "---\n"
            "title: Oma otsikko\n"
            "date: 2026-12-10\n"
            "---\n\n"
            "Tämä on pitkä ensimmäinen kappale, josta tiivistelmä muodostetaan "
            "ilman erillistä excerpt-kenttää. " * 4,
        )
        post = parse_post(path)
        assert post is not None
        self.assertEqual(post.date, "2026-12-10")
        self.assertTrue(post.excerpt.startswith("Tämä on pitkä ensimmäinen kappale"))
        self.assertLessEqual(len(post.excerpt), 191)

    def test_draft_returns_none(self) -> None:
        path = self.write(
            "2026-12-16-luonnos.md",
            "---\ntitle: Luonnos\ndraft: true\n---\n\nVielä kesken.",
        )
        self.assertIsNone(parse_post(path))

    def test_malformed_posts_raise_clear_errors(self) -> None:
        cases = {
            "2026-12-16-ei-otsikkoa.md": "---\n---\n\nTeksti.",
            "ei-paivaa.md": "---\ntitle: Teksti\n---\n\nTeksti.",
            "2026-12-16-avaamaton.md": "---\ntitle: Teksti\n\nTeksti.",
            "Iso Kirjain.md": "---\ntitle: Teksti\ndate: 2026-12-16\n---\n\nTeksti.",
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(BlogError):
                    parse_post(self.write(name, content))


class BlogBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.blog_dir = self.root / "blogi"
        self.blog_dir.mkdir()
        self.output = self.root / "site" / "data" / "blog.json"
        self.today = date(2026, 12, 17)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_post(self, slug: str, title: str, date_line: str = "", body: str = "") -> None:
        prefix = f"date: {date_line}\n" if date_line else ""
        (self.blog_dir / f"{slug}.md").write_text(
            f"---\ntitle: {title}\n{prefix}---\n\n{body or 'Kirjoituksen tekstiä.'}",
            encoding="utf-8",
        )

    def test_build_sorts_and_hides_future_posts_and_keeps_timestamp_stable(self) -> None:
        self.write_post("2026-12-01-eka", "Ensimmäinen")
        self.write_post("2026-12-15-toka", "Toinen", "2026-12-15")
        self.write_post("2026-12-20-tuleva", "Tuleva", "2026-12-20")
        (self.blog_dir / "2026-12-16-luonnos.md").write_text(
            "---\ntitle: Luonnos\ndraft: true\n---\n\nEi vielä.",
            encoding="utf-8",
        )
        (self.blog_dir / "_pohja.md").write_text("---\ntitle: Pohja\n---\n\nPohja.", encoding="utf-8")

        changed = build_blog(
            self.blog_dir,
            self.output,
            today=self.today,
            now=lambda: "2026-12-17T08:00:00Z",
        )
        self.assertTrue(changed)
        payload = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(payload["count"], 2)
        self.assertEqual([post["slug"] for post in payload["posts"]], ["2026-12-15-toka", "2026-12-01-eka"])
        self.assertEqual(payload["generated_at"], "2026-12-17T08:00:00Z")
        self.assertIn("html", payload["posts"][0])

        unchanged = build_blog(
            self.blog_dir,
            self.output,
            today=self.today,
            now=lambda: "2026-12-17T09:00:00Z",
        )
        self.assertFalse(unchanged)
        self.assertEqual(
            json.loads(self.output.read_text(encoding="utf-8"))["generated_at"],
            "2026-12-17T08:00:00Z",
        )

        self.write_post("2026-12-17-uusi", "Uusi kirjoitus")
        added = build_blog(
            self.blog_dir,
            self.output,
            today=self.today,
            now=lambda: "2026-12-17T10:00:00Z",
        )
        self.assertTrue(added)
        payload = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["generated_at"], "2026-12-17T10:00:00Z")
        self.assertEqual(payload["posts"][0]["slug"], "2026-12-17-uusi")

    def test_future_post_appears_once_the_date_arrives(self) -> None:
        self.write_post("2026-12-18-tuleva", "Tuleva kirjoitus")
        self.assertEqual(load_posts(self.blog_dir, today=date(2026, 12, 17)), [])
        posts = load_posts(self.blog_dir, today=date(2026, 12, 18))
        self.assertEqual([post.slug for post in posts], ["2026-12-18-tuleva"])

    def test_repository_blog_data_is_valid_and_template_is_not_published(self) -> None:
        payload = json.loads((ROOT / "site" / "data" / "blog.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["count"], len(payload["posts"]))
        self.assertTrue((ROOT / "blogi" / "_pohja.md").is_file())
        posts = load_posts(ROOT / "blogi", today=date(2026, 12, 17))
        self.assertTrue(posts)
        self.assertNotIn("_pohja", [post.slug for post in posts])
        self.assertEqual([post["slug"] for post in payload["posts"]], [post.slug for post in posts])


if __name__ == "__main__":
    unittest.main()
