"""Validate the JSON contract, local assets and accidental secret leaks.

Run by CI before anything is committed or deployed:
    python scripts/validate_site.py
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SITE = ROOT / "site"
DATA = SITE / "data"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}$")
SECRET_PATTERNS = [
    # A real key starts at a token boundary. Without the lookbehind, ordinary
    # URL slugs such as ".../an-impossible-task-and-their-reactions-say-it-all"
    # are mistaken for a DeepSeek key because they contain "sk-and-...".
    re.compile(r"(?<![A-Za-z0-9])nvapi-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{24,}"),
]


def is_http_url(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def is_iso_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


class Problems:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, message: str) -> None:
        self.items.append(message)

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            self.add(message)


def validate() -> Problems:
    problems = Problems()
    required = [
        SITE / "index.html",
        SITE / "assets" / "styles.css",
        SITE / "assets" / "app.js",
        SITE / "assets" / "favicon.svg",
        SITE / "404.html",
        SITE / ".nojekyll",
        DATA / "index.json",
        DATA / "blog.json",
    ]
    for path in required:
        problems.check(path.is_file(), f"Puuttuva tiedosto: {path.relative_to(ROOT)}")
    if problems.items:
        return problems

    try:
        index = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.add(f"data/index.json ei ole kelvollista JSONia: {exc}")
        return problems
    problems.check(isinstance(index, dict), "Indeksin juuren pitää olla objekti.")
    if not isinstance(index, dict):
        return problems
    entries = index.get("articles")
    problems.check(isinstance(entries, list), "Indeksistä puuttuu articles-lista.")
    if not isinstance(entries, list):
        return problems
    problems.check(index.get("count") == len(entries), "Indeksin count ei täsmää.")
    problems.check(is_iso_timestamp(index.get("generated_at")), "generated_at puuttuu tai on virheellinen.")

    seen_ids: set[str] = set()
    for number, entry in enumerate(entries):
        prefix = f"Indeksi[{number}]"
        if not isinstance(entry, dict):
            problems.add(f"{prefix}: jutun pitää olla objekti.")
            continue
        article_id = entry.get("id", "")
        problems.check(bool(ID_PATTERN.fullmatch(str(article_id))), f"{prefix}: virheellinen id {article_id!r}.")
        if article_id in seen_ids:
            problems.add(f"{prefix}: id {article_id!r} esiintyy kahdesti.")
        seen_ids.add(str(article_id))
        for field in ("title", "summary", "category"):
            problems.check(
                isinstance(entry.get(field), str) and bool(str(entry.get(field)).strip()),
                f"{prefix}: {field} puuttuu tai on tyhjä.",
            )
        problems.check(
            isinstance(entry.get("source_count"), int) and int(entry["source_count"]) >= 1,
            f"{prefix}: source_count on virheellinen.",
        )
        detail_path = DATA / "articles" / f"{article_id}.json"
        if not detail_path.is_file():
            problems.add(f"{prefix}: artikkelitiedosto puuttuu: {detail_path.name}")
            continue
        try:
            article = json.loads(detail_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.add(f"{prefix}: artikkelitiedosto ei ole JSONia: {exc}")
            continue
        if not isinstance(article, dict):
            problems.add(f"{prefix}: artikkelin juuri ei ole objekti.")
            continue
        problems.check(article.get("id") == article_id, f"{prefix}: artikkelin id ei täsmää indeksiin.")
        problems.check(article.get("title") == entry.get("title"), f"{prefix}: otsikko ei täsmää indeksiin.")
        problems.check(article.get("summary") == entry.get("summary"), f"{prefix}: tiivistelmä ei täsmää indeksiin.")
        problems.check(is_iso_timestamp(article.get("created_at")), f"{prefix}: created_at puuttuu tai on virheellinen.")
        sources = article.get("sources")
        problems.check(isinstance(sources, list) and len(sources) > 0, f"{prefix}: lähteet puuttuvat.")
        if isinstance(sources, list):
            problems.check(len(sources) == entry.get("source_count"), f"{prefix}: lähdemäärä ei täsmää.")
            for source_number, source in enumerate(sources):
                if not isinstance(source, dict):
                    problems.add(f"{prefix}: lähde {source_number + 1} ei ole objekti.")
                    continue
                problems.check(
                    bool(str(source.get("original_title") or source.get("title") or "").strip()),
                    f"{prefix}: lähteen {source_number + 1} otsikko puuttuu.",
                )
                if source.get("url"):
                    problems.check(
                        is_http_url(source.get("url")),
                        f"{prefix}: lähteen {source_number + 1} linkki ei ole http(s)-osoite.",
                    )
        analysis = article.get("analysis")
        problems.check(isinstance(analysis, dict), f"{prefix}: analysis puuttuu.")
        if isinstance(analysis, dict):
            fact = analysis.get("fact_check")
            problems.check(isinstance(fact, dict), f"{prefix}: fact_check puuttuu.")
            if isinstance(fact, dict):
                problems.check(isinstance(fact.get("claims"), list), f"{prefix}: claims ei ole lista.")
                problems.check(isinstance(fact.get("queries"), list), f"{prefix}: queries ei ole lista.")
                for result_number, result in enumerate(fact.get("results") or []):
                    if isinstance(result, dict) and result.get("url"):
                        problems.check(
                            is_http_url(result.get("url")),
                            f"{prefix}: hakutuloksen {result_number + 1} linkki on virheellinen.",
                        )
            for link in analysis.get("wikipedia") or []:
                if isinstance(link, dict) and link.get("url"):
                    problems.check(
                        is_http_url(link.get("url")),
                        f"{prefix}: Wikipedia-linkki on virheellinen.",
                    )

    # Orphan article JSON files are not served but signal a broken index.
    detail_dir = DATA / "articles"
    if detail_dir.exists():
        for path in sorted(detail_dir.glob("*.json")):
            problems.check(
                path.stem in seen_ids,
                f"Indeksistä puuttuva artikkelitiedosto: {path.name}",
            )

    # Blog JSON is generated from blogi/*.md by pipeline.blog.
    try:
        blog = json.loads((DATA / "blog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.add(f"data/blog.json ei ole kelvollista JSONia: {exc}")
        blog = None
    if isinstance(blog, dict):
        posts = blog.get("posts")
        problems.check(isinstance(posts, list), "Blogista puuttuu posts-lista.")
        if isinstance(posts, list):
            problems.check(blog.get("count") == len(posts), "Blogin count ei täsmää.")
            problems.check(
                is_iso_timestamp(blog.get("generated_at")),
                "Blogin generated_at puuttuu tai on virheellinen.",
            )
            blog_slugs: set[str] = set()
            for number, post in enumerate(posts):
                prefix = f"Blogi[{number}]"
                if not isinstance(post, dict):
                    problems.add(f"{prefix}: kirjoituksen pitää olla objekti.")
                    continue
                slug = post.get("slug")
                problems.check(
                    isinstance(slug, str) and bool(ID_PATTERN.fullmatch(slug)),
                    f"{prefix}: virheellinen slug {slug!r}.",
                )
                problems.check(
                    isinstance(slug, str) and slug not in blog_slugs,
                    f"{prefix}: slug {slug!r} esiintyy kahdesti.",
                )
                blog_slugs.add(str(slug))
                for field in ("title", "date", "excerpt", "html"):
                    problems.check(
                        isinstance(post.get(field), str) and bool(post.get(field, "").strip()),
                        f"{prefix}: {field} puuttuu tai on tyhjä.",
                    )
                problems.check(
                    isinstance(post.get("reading_time_minutes"), int)
                    and post.get("reading_time_minutes", 0) >= 1,
                    f"{prefix}: reading_time_minutes on virheellinen.",
                )
                html = str(post.get("html", ""))
                problems.check(
                    not re.search(
                        r"<\s*/?\s*(?:script|iframe|object|embed|style)\b",
                        html,
                        flags=re.IGNORECASE,
                    ),
                    f"{prefix}: blogin HTML sisältää kielletyn tagin.",
                )
                problems.check(
                    not re.search(r"\son[a-z]+\s*=", html, flags=re.IGNORECASE),
                    f"{prefix}: blogin HTML sisältää tapahtumakäsittelijän.",
                )
                for href in re.findall(r'href="([^"]+)"', html, flags=re.IGNORECASE):
                    problems.check(
                        is_http_url(href),
                        f"{prefix}: blogilinkki ei ole http(s)-osoite: {href[:80]}",
                    )
                problems.check(
                    "<a " not in html or "rel=\"noopener noreferrer\"" in html,
                    f"{prefix}: blogilinkistä puuttuu noopener-suoja.",
                )
    elif blog is not None:
        problems.add("Blogin juuren pitää olla objekti.")

    # The daily quiz is optional until the first quiz has been generated.
    quiz_path = DATA / "quiz.json"
    if quiz_path.exists():
        try:
            quiz = json.loads(quiz_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.add(f"data/quiz.json ei ole kelvollista JSONia: {exc}")
            quiz = None
        if isinstance(quiz, dict):
            problems.check(quiz.get("version") == 1, "Visailun version pitää olla 1.")
            problems.check(
                isinstance(quiz.get("date"), str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", quiz["date"])),
                "Visailun date puuttuu tai on virheellinen.",
            )
            problems.check(is_iso_timestamp(quiz.get("generated_at")), "Visailun generated_at puuttuu tai on virheellinen.")
            problems.check(
                isinstance(quiz.get("intro"), str) and bool(quiz["intro"].strip()),
                "Visailun intro puuttuu tai on tyhjä.",
            )
            questions = quiz.get("questions")
            problems.check(isinstance(questions, list) and len(questions) > 0, "Visailulta puuttuu questions-lista.")
            if isinstance(questions, list):
                quiz_ids: set[str] = set()
                for number, question in enumerate(questions):
                    prefix = f"Visailu[{number}]"
                    if not isinstance(question, dict):
                        problems.add(f"{prefix}: kysymyksen pitää olla objekti.")
                        continue
                    article_id = question.get("article_id")
                    problems.check(article_id in seen_ids, f"{prefix}: artikkelia {article_id!r} ei ole indeksissä.")
                    problems.check(bool(question.get("id")), f"{prefix}: id puuttuu.")
                    if question.get("id"):
                        problems.check(question["id"] not in quiz_ids, f"{prefix}: id esiintyy kahdesti.")
                        quiz_ids.add(str(question["id"]))
                    for field in ("question", "article_title", "explanation"):
                        problems.check(
                            isinstance(question.get(field), str) and bool(question[field].strip()),
                            f"{prefix}: {field} puuttuu tai on tyhjä.",
                        )
                    options = question.get("options")
                    problems.check(
                        isinstance(options, list) and len(options) >= 2,
                        f"{prefix}: options-lista on virheellinen.",
                    )
                    if isinstance(options, list):
                        problems.check(
                            all(isinstance(option, str) and option.strip() for option in options),
                            f"{prefix}: tyhjä vastausvaihtoehto.",
                        )
                        problems.check(
                            len({option.strip().casefold() for option in options if isinstance(option, str)})
                            == len(options),
                            f"{prefix}: vastausvaihtoehdot eivät ole erilaisia.",
                        )
                        answer_index = question.get("answer_index")
                        problems.check(
                            isinstance(answer_index, int)
                            and not isinstance(answer_index, bool)
                            and 0 <= answer_index < len(options),
                            f"{prefix}: answer_index on virheellinen.",
                        )
        elif quiz is not None:
            problems.add("data/quiz.json juuren pitää olla objekti.")

    # The static page must stay dependency-free: no remote CSS, fonts or JS.
    html = (SITE / "index.html").read_text(encoding="utf-8")
    for tag in re.findall(r"<(?:script|link|img)\b[^>]*>", html, flags=re.IGNORECASE):
        for attribute in ("src", "href"):
            match = re.search(rf'\b{attribute}="([^"]+)"', tag, flags=re.IGNORECASE)
            if match and not match.group(1).startswith(("/assets/", "/data/", "assets/", "#")):
                problems.add(f"index.html sisältää ulkoisen tai odottamattoman resurssin: {match.group(0)}")
    fallback = (SITE / "404.html").read_text(encoding="utf-8")
    problems.check(
        fallback == html,
        "404.html pitää olla sama kuin index.html, jotta suorat linkit toimivat GitHub Pagesissa.",
    )
    problems.check(
        not re.search(r'href=["\']#/', html),
        "index.html sisältää yhä hash-reitityksen (#/) linkin.",
    )
    for asset in ("site/assets/styles.css", "site/assets/app.js"):
        text = (ROOT / asset).read_text(encoding="utf-8")
        problems.check(
            not re.search(r"https?://", text)
            or (asset.endswith("app.js") and set(re.findall(r"https?://[^\s'\"`)]+", text)) <= {"http://www.w3.org/2000/svg"}),
            f"{asset} sisältää ulkoisen URL:n.",
        )
    problems.check(
        "fonts.googleapis" not in html
        and "cdn." not in html.lower(),
        "Sivusto yrittää ladata ulkoisia kirjastoja.",
    )

    # RSS sources are optional only when fetching has explicitly been disabled.
    feeds_path = ROOT / "uutiset" / "lahteet.json"
    fetch_disabled = (os.getenv("NAHKANEWS_FETCH") or "1").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
        "disabled",
    }
    if feeds_path.exists():
        try:
            from pipeline.fetcher import FetcherError, load_feed_sources

            sources = load_feed_sources(feeds_path)
            problems.check(len(sources) > 0, "uutiset/lahteet.json on tyhjä.")
        except FetcherError as exc:
            problems.add(f"RSS-lähdeluettelo on virheellinen: {exc}")
    elif not fetch_disabled:
        problems.add("RSS-lähdeluettelo uutiset/lahteet.json puuttuu.")

    # Never allow an API key pasted from the original script into the repo.
    skip_dirs = {".git", "__pycache__", ".venv"}
    checked_suffixes = {".py", ".md", ".yml", ".yaml", ".json", ".js", ".html", ".css", ".txt"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in skip_dirs for part in path.parts):
            continue
        if path.suffix.lower() not in checked_suffixes:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                problems.add(f"Mahdollinen API-avain tiedostossa {path.relative_to(ROOT)}. Poista avain reposta!")
                break

    return problems


def main() -> int:
    problems = validate()
    if problems.items:
        print("Sivuston validointi epäonnistui:", file=sys.stderr)
        for item in problems.items:
            print(f"  - {item}", file=sys.stderr)
        return 1
    index = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
    print(f"OK: {index['count']} juttua, JSON-rakenne ja paikalliset assetit kunnossa.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
