"""Turns incoming article text files into static JSON for the website."""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date as date_cls
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import prompts
from .research import is_http_url
from .settings import Settings

LOG = logging.getLogger(__name__)

SOURCE_LABELS = {
    "kotimaa": "Kotimaa",
    "etelasavo": "Etelä-Savo",
    "etelä-savo": "Etelä-Savo",
    "keskisuomi": "Keski-Suomi",
    "keski-suomi": "Keski-Suomi",
    "politiikka": "Politiikka",
    "lifestyle": "Lifestyle",
    "viihde": "Viihde",
    "tiede": "Tiede",
    "ulkomaat": "Ulkomaat",
    "ukraina": "Ukraina",
    "pohjoissavo": "Pohjois-Savo",
    "pohjois-savo": "Pohjois-Savo",
    "yle": "Yle",
    "iltasanomat": "Ilta-Sanomat",
    "iltalehti": "Iltalehti",
    "suomenmaa": "Suomenmaa",
    "mtvuutiset": "MTV Uutiset",
    "hs": "Helsingin Sanomat",
    "helsinginsanomat": "Helsingin Sanomat",
}

_HEADER_KEYS = ("Lähde", "Päivä", "Kello", "Linkki", "Otsikko")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FI_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
_TIME = re.compile(r"^(\d{1,2})[:.](\d{2})")
_OPINION_LABELS = {"UUTINEN", "MIELIPIDE", "ANALYYSI"}


class PipelineError(RuntimeError):
    """An error that stops a run and should be shown to the operator."""


class ConfigurationError(PipelineError):
    """No LLM API credentials are configured."""


@dataclass(frozen=True)
class SourceArticle:
    filename: str
    source: str
    date: str
    time: str
    url: str
    title: str
    text: str

    def to_source_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["original_title"] = data.pop("title")
        data["file"] = data.pop("filename")
        return data


@dataclass
class RunReport:
    candidates: int = 0
    groups: int = 0
    published: int = 0
    failed: int = 0
    skipped: int = 0
    published_ids: list[str] = field(default_factory=list)
    index_changed: bool = False


def normalize_date(value: str) -> str:
    """Return an ISO date, or ``""`` when the input cannot be understood."""
    value = (value or "").strip()
    if _ISO_DATE.match(value):
        try:
            return date_cls.fromisoformat(value).isoformat()
        except ValueError:
            return ""
    match = _FI_DATE.match(value)
    if match:
        day, month, year = (int(part) for part in match.groups())
        try:
            return date_cls(year, month, day).isoformat()
        except ValueError:
            return ""
    return ""


def normalize_time(value: str) -> str:
    match = _TIME.match((value or "").strip())
    if not match:
        return ""
    hour, minute = int(match.group(1)), int(match.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return f"{hour:02d}:{minute:02d}"
    return ""


def parse_article_text(content: str, filename: str = "artikkeli.txt") -> SourceArticle:
    """Parse the header-plus-body format used by the original Python script.

    Headers must start at the beginning of a line. Article text begins on the
    line after ``Otsikko:`` and may contain blank lines or header-like words.
    """
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = content.split("\n")
    headers: dict[str, str] = {}
    body_start: int | None = None
    for index, line in enumerate(lines):
        for key in _HEADER_KEYS:
            prefix = f"{key}:"
            if line.startswith(prefix):
                if key not in headers:
                    headers[key] = line[len(prefix) :].strip()
                if key == "Otsikko" and body_start is None:
                    body_start = index + 1
                break

    title = headers.get("Otsikko", "").strip()
    if not title:
        raise ValueError("Otsikko: puuttuu tai on tyhjä")
    if body_start is None:
        raise ValueError("Otsikko: rivin jälkeen ei ole artikkelin tekstiä")
    text = "\n".join(lines[body_start:]).strip()
    if not text:
        raise ValueError("Artikkelin teksti on tyhjä")

    return SourceArticle(
        filename=Path(filename).name,
        source=headers.get("Lähde", "").strip() or "Tuntematon",
        date=normalize_date(headers.get("Päivä", "")),
        time=normalize_time(headers.get("Kello", "")),
        url=headers.get("Linkki", "").strip(),
        title=" ".join(title.split()),
        text=text,
    )


def parse_article_file(path: Path) -> SourceArticle:
    return parse_article_text(path.read_text(encoding="utf-8-sig"), path.name)


def display_source(raw: str) -> str:
    """Map feed names such as ``etelasavo`` to reader-friendly category names."""
    cleaned = re.sub(r"highfi", "", (raw or "").strip(), flags=re.IGNORECASE).strip()
    if not cleaned:
        return "Tuntematon"
    key = re.sub(r"[\s_-]+", "", cleaned.lower())
    compact_labels = {
        re.sub(r"[\s_-]+", "", name.lower()): label
        for name, label in SOURCE_LABELS.items()
    }
    return compact_labels.get(key, cleaned)


def slugify(value: str, *, max_length: int = 64) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii").lower()
    ascii_value = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    if len(ascii_value) > max_length:
        ascii_value = ascii_value[:max_length].rsplit("-", 1)[0].rstrip("-")
    return ascii_value or "juttu"


def group_articles(
    articles: list[SourceArticle], threshold: float = 0.50
) -> list[list[int]]:
    """Greedy grouping with rapidfuzz token_sort_ratio, like the original."""
    from rapidfuzz import fuzz

    count = len(articles)
    if count <= 1:
        return [[0]] if count == 1 else []

    fingerprint = [
        f"{article.title} {article.text[:200]}" for article in articles
    ]
    cut_off = threshold * 100
    visited = [False] * count
    groups: list[list[int]] = []
    for i in range(count):
        if visited[i]:
            continue
        visited[i] = True
        group = [i]
        for j in range(i + 1, count):
            if visited[j]:
                continue
            if fuzz.token_sort_ratio(fingerprint[i], fingerprint[j]) >= cut_off:
                visited[j] = True
                group.append(j)
        groups.append(group)
    return groups


def build_combined_text(
    group_indices: Iterable[int], articles: list[SourceArticle]
) -> str:
    parts: list[str] = []
    for i in group_indices:
        article = articles[i]
        parts.append(
            f"--- Lähde: {article.source} | Otsikko: {article.title} | "
            f"Linkki: {article.url} ---"
        )
        parts.append(article.text)
        parts.append("")
    return "\n".join(parts)


def parse_summary_response(response: str) -> tuple[str, str] | None:
    """Read the requested OTSIKKO/TIIVISTELMÄ pair from a model response."""
    if not response:
        return None
    # Models sometimes surround the labels in Markdown bold. Normalise only
    # those labels so emphasis inside the actual summary is left untouched.
    normalized = re.sub(
        r"\*\*(OTSIKKO|TIIVISTELMÄ)\s*(?::\s*)?\*\*\s*:?",
        r"\1:",
        response,
        flags=re.IGNORECASE,
    )
    title_match = re.search(
        r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?OTSIKKO[ \t]*:[ \t]*(.+?)[ \t]*$",
        normalized,
    )
    summary_match = re.search(
        r"(?ims)^[ \t]*(?:#{1,4}[ \t]*)?TIIVISTELMÄ[ \t]*:[ \t]*(.+)",
        normalized,
    )
    if title_match and summary_match:
        title = " ".join(title_match.group(1).split())
        summary = " ".join(summary_match.group(1).split())
        if title and summary:
            return title[:240], summary

    nonempty = [line.strip() for line in normalized.splitlines() if line.strip()]
    if len(nonempty) >= 2:
        return nonempty[0][:240], " ".join(nonempty[1:])
    return None


def parse_bullets(response: str | None, *, limit: int) -> list[str]:
    if not response:
        return []
    bullets: list[str] = []
    plain_lines: list[str] = []
    for raw_line in response.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        is_bullet = bool(re.match(r"^(?:[-*•]|\d+[.)])\s+", line))
        line = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line)
        line = line.strip().strip('"').strip()
        if not line:
            continue
        if is_bullet:
            bullets.append(line[:400])
        else:
            plain_lines.append(line[:400])
    items = bullets if bullets else plain_lines
    return items[:limit]


def parse_opinion_response(response: str | None) -> dict[str, str | None]:
    if not response:
        return {
            "label": None,
            "explanation": "Sävyarviota ei voitu tehdä.",
            "raw": None,
        }
    normalized = response.replace("**", "")
    label_match = re.search(
        r"(?im)^\s*(?:#{1,4}\s*)?LUOKKA\s*:\s*\[?\s*(UUTINEN|MIELIPIDE|ANALYYSI)",
        normalized,
    )
    explanation_match = re.search(
        r"(?im)^\s*(?:#{1,4}\s*)?PERUSTELU\s*:\s*(.+?)\s*$", normalized
    )
    label = label_match.group(1).upper() if label_match else None
    if label not in _OPINION_LABELS:
        label = None
    explanation = (
        explanation_match.group(1).strip()
        if explanation_match
        else "Perustelua ei saatu."
    )
    return {"label": label, "explanation": explanation, "raw": response.strip()}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _write_json(path: Path, payload: Any) -> bool:
    """Atomically write formatted JSON. Returns True when content changed."""
    new_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == new_text:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(new_text, encoding="utf-8")
    os.replace(temporary, path)
    return True


class NewsProcessor:
    """Groups pending articles, requests analysis, and publishes JSON files."""

    def __init__(
        self,
        settings: Settings,
        *,
        llm: Any | None = None,
        search: Any | None = None,
        wikipedia: Any | None = None,
        now: Any | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.search = search
        self.wikipedia = wikipedia
        self.now = now or _utc_now

    # ---- state and candidate selection ---------------------------------
    @property
    def data_dir(self) -> Path:
        return self.settings.site_dir / "data"

    @property
    def articles_json_dir(self) -> Path:
        return self.data_dir / "articles"

    def load_state(self) -> dict[str, str]:
        processed: dict[str, str] = {}
        if self.settings.state_path.exists():
            try:
                payload = json.loads(
                    self.settings.state_path.read_text(encoding="utf-8")
                )
                raw = payload.get("processed", {}) if isinstance(payload, dict) else {}
                if isinstance(raw, dict):
                    processed.update(
                        {str(key): str(value) for key, value in raw.items()}
                    )
            except (OSError, ValueError, TypeError) as exc:
                LOG.warning("Tilatiedostoa ei voitu lukea: %s", exc)

        # The JSON articles are the source of truth too. This makes a run
        # idempotent even if a crash happened between writing an article and
        # updating the state file.
        if self.articles_json_dir.exists():
            for article_path in sorted(self.articles_json_dir.glob("*.json")):
                try:
                    payload = json.loads(article_path.read_text(encoding="utf-8"))
                    for name in payload.get("source_files", []):
                        processed.setdefault(str(name), payload.get("created_at", ""))
                except (OSError, ValueError, TypeError):
                    continue
        return processed

    def _save_state(self, processed: dict[str, str]) -> None:
        payload = {
            "version": 1,
            "updated_at": self.now(),
            "processed": dict(sorted(processed.items())),
        }
        _write_json(self.settings.state_path, payload)

    def _candidate_articles(self, target_date: str | None) -> list[SourceArticle]:
        directory = self.settings.articles_dir
        if not directory.exists():
            LOG.warning("Artikkelikansiota %s ei ole olemassa.", directory)
            return []
        processed = self.load_state()
        candidates: list[SourceArticle] = []
        for path in sorted(directory.glob("*.txt")):
            if path.name in processed:
                continue
            try:
                article = parse_article_file(path)
            except (OSError, UnicodeError, ValueError) as exc:
                LOG.warning("Ohitetaan %s: %s", path.name, exc)
                continue
            if target_date and target_date not in (article.date, path.stem):
                # Fall back to the substring convention used by the original
                # script's YYYY-MM-DD filenames.
                if target_date not in path.name:
                    continue
                if not article.date:
                    article = SourceArticle(
                        **{**asdict(article), "date": target_date}
                    )
            candidates.append(article)
        candidates.sort(
            key=lambda a: (a.date or "", a.time or "", a.filename), reverse=True
        )
        return candidates[: self.settings.max_articles]

    # ---- LLM helpers ----------------------------------------------------
    def _complete(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str | None:
        if self.llm is None:
            raise ConfigurationError("LLM API -avain puuttuu; tiivistämistä ei voi tehdä.")
        try:
            return self.llm.complete(system_prompt, user_prompt, max_tokens=max_tokens)
        except Exception as exc:
            LOG.warning("LLM-kutsu epäonnistui: %s", exc)
            return None

    def _summarize(
        self, combined_text: str, original_titles: list[str]
    ) -> tuple[str, str] | None:
        originals = "\n".join(f"- {title}" for title in original_titles)
        user_prompt = (
            f"Alkuperäiset otsikot:\n{originals}\n\n"
            f"Uutisartikkelien sisältö:\n{combined_text[:2500]}\n\n"
            "Muista vastata tasan kahdella rivillä:\nOTSIKKO: ...\nTIIVISTELMÄ: ..."
        )
        response = self._complete(prompts.SUMMARY_SYSTEM, user_prompt, 500)
        return parse_summary_response(response) if response else None

    def _research_sources(self, queries: list[str]) -> list[dict[str, str]]:
        if not self.search or not queries:
            return []
        for query in queries[:5]:
            try:
                results = self.search.search(query, max_results=5) or []
            except Exception as exc:
                LOG.warning("Verkkohaku epäonnistui: %s", exc)
                continue
            converted: list[dict[str, str]] = []
            for item in results:
                if hasattr(item, "to_dict"):
                    item = item.to_dict()
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or item.get("link") or item.get("href") or "")
                if not is_http_url(url):
                    continue
                converted.append(
                    {
                        "title": str(item.get("title") or "Ei otsikkoa")[:300],
                        "url": url[:2000],
                        "snippet": str(item.get("snippet") or item.get("body") or "")[
                            :500
                        ],
                    }
                )
                if len(converted) >= 5:
                    break
            if converted:
                return converted
        return []

    def _analyse(
        self, combined_text: str
    ) -> dict[str, Any]:
        # Opinion assessment.
        opinion_response = self._complete(
            prompts.OPINION_SYSTEM, combined_text[:2000], 200
        )
        opinion = parse_opinion_response(opinion_response)

        # Wikipedia keywords and links.
        wikipedia_links: list[dict[str, str]] = []
        keyword_response = self._complete(
            prompts.KEYWORDS_SYSTEM, combined_text[:2000], 300
        )
        keywords = parse_bullets(keyword_response, limit=8)
        if keywords and self.wikipedia and self.settings.wikipedia_enabled:
            try:
                wikipedia_links = list(
                    self.wikipedia.lookup(keywords, max_keywords=8) or []
                )
            except Exception as exc:
                LOG.warning("Wikipedia-haku epäonnistui: %s", exc)

        # Claims, search queries, sources and comparison.
        claims_response = self._complete(
            prompts.CLAIMS_SYSTEM, combined_text[:2000], 300
        )
        claims = parse_bullets(claims_response, limit=5)
        queries: list[str] = []
        results: list[dict[str, str]] = []
        comparison = ""
        if claims:
            claims_text = "\n".join(f"- {claim}" for claim in claims)
            queries_response = self._complete(
                prompts.QUERIES_SYSTEM, claims_text, 300
            )
            queries = parse_bullets(queries_response, limit=5)
            if self.settings.search_enabled:
                results = self._research_sources(queries)
            if results:
                sources_text = "\n\n".join(
                    f"Lähde {i + 1}: {item['title']}\nKatkelma: {item['snippet'][:500]}"
                    for i, item in enumerate(results)
                )
                user_prompt = (
                    f"Alkuperäinen artikkeli:\n{combined_text[:3000]}\n\n"
                    f"Muut lähteet:\n{sources_text}"
                )
                comparison = (
                    self._complete(prompts.COMPARISON_SYSTEM, user_prompt, 600) or ""
                )
                if not comparison:
                    comparison = "Vertailu epäonnistui."
            else:
                comparison = (
                    "Vertailua ei voitu tehdä (ei vaihtoehtoisia lähteitä)."
                )
        else:
            comparison = "Faktantarkistusta ei voitu suorittaa (ei selkeitä väittämiä)."

        return {
            "opinion": opinion,
            "wikipedia": wikipedia_links,
            "fact_check": {
                "claims": claims,
                "queries": queries,
                "results": results,
                "comparison": comparison,
            },
        }

    # ---- persistence ----------------------------------------------------
    def _next_id(self, title: str, date: str, used: set[str]) -> str:
        base = f"{date or 'juttu'}-{slugify(title, max_length=58)}"
        candidate = base
        suffix = 2
        while candidate in used or (
            self.articles_json_dir / f"{candidate}.json"
        ).exists():
            candidate = f"{base}-{suffix}"
            suffix += 1
        used.add(candidate)
        return candidate

    def _article_payload(
        self,
        article_id: str,
        title: str,
        summary: str,
        group: list[SourceArticle],
        analysis: dict[str, Any],
        created_at: str,
    ) -> dict[str, Any]:
        first = group[0]
        source_names: list[str] = []
        for article in group:
            name = display_source(article.source)
            if name not in source_names:
                source_names.append(name)
        published_at = (
            f"{first.date}T{first.time}:00" if first.date and first.time else ""
        )
        return {
            "schema_version": 1,
            "id": article_id,
            "title": title,
            "summary": summary,
            "created_at": created_at,
            "date": first.date,
            "time": first.time,
            "published_at": published_at,
            "category": display_source(first.source),
            "source_names": source_names,
            "source_count": len(group),
            "source_files": [article.filename for article in group],
            "sources": [article.to_source_dict() for article in group],
            "analysis": analysis,
        }

    @staticmethod
    def _index_entry(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": payload["id"],
            "title": payload["title"],
            "summary": payload["summary"],
            "date": payload.get("date", ""),
            "time": payload.get("time", ""),
            "published_at": payload.get("published_at", ""),
            "created_at": payload.get("created_at", ""),
            "category": payload.get("category", "Tuntematon"),
            "source_names": payload.get("source_names", []),
            "source_count": payload.get("source_count", 1),
            "opinion_label": (
                (payload.get("analysis") or {}).get("opinion") or {}
            ).get("label"),
        }

    def rebuild_index(self) -> bool:
        entries: list[dict[str, Any]] = []
        if self.articles_json_dir.exists():
            for path in sorted(self.articles_json_dir.glob("*.json")):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    entries.append(self._index_entry(payload))
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    LOG.warning("Ohitetaan virheellinen artikkelitiedosto %s: %s", path, exc)
        entries.sort(
            key=lambda item: (
                item.get("published_at") or "",
                item.get("created_at") or "",
                item["id"],
            ),
            reverse=True,
        )
        index_path = self.data_dir / "index.json"
        existing_meta: dict[str, Any] = {}
        if index_path.exists():
            try:
                existing_meta = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                existing_meta = {}
        if not isinstance(existing_meta, dict):
            existing_meta = {}

        if existing_meta.get("articles") == entries and "generated_at" in existing_meta:
            return False
        index_payload = {
            "version": 1,
            "generated_at": self.now(),
            "count": len(entries),
            "articles": entries,
        }
        return _write_json(index_path, index_payload)

    # ---- main entry point ----------------------------------------------
    def run(self, target_date: str | None = None) -> RunReport:
        if target_date and not normalize_date(target_date):
            raise ValueError("Päivämäärän muoto on YYYY-MM-DD.")
        candidates = self._candidate_articles(target_date)
        report = RunReport(candidates=len(candidates))
        if not candidates:
            # Rebuild lightly even when there is nothing new: this repairs an
            # index that drifted after a manually deleted/edited article file.
            report.index_changed = self.rebuild_index()
            LOG.info("Ei käsiteltäviä artikkeleita.")
            return report
        if self.llm is None:
            raise ConfigurationError(
                "Yhtään LLM API -avainta ei ole määritetty. Lisää vähintään "
                "yksi GitHub Actions -salaisuus: DEEPSEEK_API_KEY, "
                "GEMINI_API_KEY, CLOUDFLARE_API_TOKEN (+ CLOUDFLARE_ACCOUNT_ID), "
                "ZAI_API_KEY tai GROQ_API_KEY."
            )

        processed = self.load_state()
        used_ids: set[str] = set()
        groups = group_articles(candidates, self.settings.similarity_threshold)
        report.groups = len(groups)
        LOG.info(
            "Käsitellään %d artikkelia (%d aiheryhmää).", len(candidates), len(groups)
        )

        for number, indices in enumerate(groups, 1):
            group = [candidates[i] for i in indices]
            combined = build_combined_text(indices, candidates)
            LOG.info(
                "Ryhmä %d/%d: %d lähdettä, %r",
                number,
                len(groups),
                len(group),
                group[0].title,
            )
            summary_result = self._summarize(combined, [a.title for a in group])
            if not summary_result:
                LOG.error("Ryhmän %d tiivistelmän generointi epäonnistui.", number)
                report.failed += 1
                continue
            title, summary = summary_result
            analysis = self._analyse(combined)
            created_at = self.now()
            article_id = self._next_id(title, group[0].date, used_ids)
            payload = self._article_payload(
                article_id, title, summary, group, analysis, created_at
            )
            article_path = self.articles_json_dir / f"{article_id}.json"
            if not _write_json(article_path, payload):
                LOG.warning("Artikkelin %s sisältö ei muuttunut.", article_id)
            for article in group:
                processed[article.filename] = created_at
            self._save_state(processed)
            report.published += 1
            report.published_ids.append(article_id)
            for article in group:
                LOG.info("  Julkaistu: %s (%s)", title, article.filename)

        if report.published:
            report.index_changed = self.rebuild_index()
        LOG.info(
            "Valmis: %d julkaistu, %d epäonnistui, %d ehdokasta.",
            report.published,
            report.failed,
            report.candidates,
        )
        return report


def rebuild_index_only(settings: Settings) -> bool:
    processor = NewsProcessor(settings)
    return processor.rebuild_index()
