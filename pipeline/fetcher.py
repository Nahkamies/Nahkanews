"""Fetch RSS feeds, extract article text and save it as ``uutiset/*.txt``.

The logic follows the original ``feedparser + trafilatura`` fetcher: read
high.fi category feeds, fetch each linked page, extract the main article text,
reject paywalled/dynamic stubs, and remember processed URLs.

The fetcher deliberately receives no API key. It runs as its own GitHub Actions
step before summarisation, so a compromised article page cannot read NVIDIA
credentials from the process environment.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from .research import is_http_url

LOG = logging.getLogger(__name__)

HELSINKI = ZoneInfo("Europe/Helsinki")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
DEFAULT_FEEDS_FILE = Path("uutiset/lahteet.json")
DEFAULT_URLS_FILE = Path("state/processed_urls.txt")

# Same rejection rules as the original article fetcher (1.txt). The original
# variable name "HALUTUT_AVAINSANAT" was misleading: matching text is rejected.
REJECT_PHRASES = (
    "kameraone",
    "seuranta",
    "sisältöä ladataan",
    "tämä artikkeli on vain tilaajille",
)


class FetcherError(RuntimeError):
    """A configuration error that should stop the fetch step."""


@dataclass(frozen=True)
class FeedSource:
    name: str
    rss_url: str


@dataclass(frozen=True)
class FetchSettings:
    feeds_file: Path = DEFAULT_FEEDS_FILE
    articles_dir: Path = Path("uutiset")
    url_state_file: Path = DEFAULT_URLS_FILE
    processed_state_file: Path = Path("state/processed.json")
    max_new_articles: int = 30
    max_entries_per_feed: int = 20
    request_timeout: float = 15.0
    delay_seconds: float = 1.0
    min_text_length: int = 250
    enabled: bool = True

    @classmethod
    def from_env(
        cls,
        *,
        articles_dir: Path | None = None,
        feeds_file: Path | None = None,
        url_state_file: Path | None = None,
        processed_state_file: Path | None = None,
    ) -> "FetchSettings":
        target_articles = articles_dir or Path("uutiset")
        feeds_env = (os.getenv("NAHKANEWS_FEEDS_FILE") or "").strip()
        if feeds_file is not None:
            resolved_feeds = feeds_file
        elif feeds_env:
            resolved_feeds = Path(feeds_env)
        else:
            resolved_feeds = target_articles / "lahteet.json"

        urls_env = (os.getenv("NAHKANEWS_URL_STATE") or "").strip()
        resolved_urls = (
            url_state_file
            if url_state_file is not None
            else Path(urls_env) if urls_env else DEFAULT_URLS_FILE
        )
        state_env = (os.getenv("NAHKANEWS_STATE") or "").strip()
        resolved_state = (
            processed_state_file
            if processed_state_file is not None
            else Path(state_env) if state_env else Path("state/processed.json")
        )
        enabled_raw = (os.getenv("NAHKANEWS_FETCH") or "1").strip().lower()
        return cls(
            feeds_file=resolved_feeds,
            articles_dir=target_articles,
            url_state_file=resolved_urls,
            processed_state_file=resolved_state,
            max_new_articles=_env_int("NAHKANEWS_FETCH_MAX_NEW", 30, 1, 500),
            max_entries_per_feed=_env_int(
                "NAHKANEWS_FETCH_MAX_PER_FEED", 20, 1, 100
            ),
            request_timeout=_env_float("NAHKANEWS_FETCH_TIMEOUT", 15.0, 1.0, 120.0),
            delay_seconds=_env_float("NAHKANEWS_FETCH_DELAY", 1.0, 0.0, 30.0),
            enabled=enabled_raw not in {"0", "false", "no", "off", "disabled"},
        )


@dataclass
class FetchReport:
    feeds: int = 0
    feeds_ok: int = 0
    feed_errors: int = 0
    entries_seen: int = 0
    pending_at_start: int = 0
    attempted: int = 0
    saved: int = 0
    duplicates: int = 0
    rejected: int = 0
    failed: int = 0
    skipped_processed: int = 0
    filenames: list[str] = field(default_factory=list)


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(high, value))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = (os.getenv(name) or "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(high, value))


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _atomic_write_text(path: Path, text: str) -> bool:
    """Write UTF-8 text with LF endings atomically; return True if changed."""
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)
    return True


def load_feed_sources(path: Path) -> list[FeedSource]:
    """Load the RSS list, accepting the original Finnish key names."""
    if not path.exists():
        raise FetcherError(f"Lähdeluetteloa {path} ei löytynyt.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise FetcherError(f"Lähdeluettelon {path} lukeminen epäonnistui: {exc}") from exc
    if isinstance(payload, dict):
        payload = payload.get("lahteet", payload.get("feeds"))
    if not isinstance(payload, list) or not payload:
        raise FetcherError(
            f"Lähdeluettelon {path} pitää olla ei-tyhjä JSON-lista."
        )

    sources: list[FeedSource] = []
    seen_names: set[str] = set()
    for index, item in enumerate(payload, 1):
        if not isinstance(item, dict):
            raise FetcherError(f"Lähde {index} ei ole JSON-objekti.")
        name = _one_line(item.get("nimi") or item.get("name") or "")
        rss_url = str(item.get("rss") or item.get("url") or "").strip()
        if not name:
            raise FetcherError(f"Lähteeltä {index} puuttuu nimi.")
        if len(name) > 80 or any(character in name for character in '\r\n"'):
            raise FetcherError(f"Lähteen {index} nimi on virheellinen.")
        if not is_http_url(rss_url):
            raise FetcherError(
                f"Lähteen {name!r} rss-osoite puuttuu tai ei ole http(s)-osoite."
            )
        if name in seen_names:
            raise FetcherError(f"Lähde {name!r} esiintyy lähdeluettelossa kahdesti.")
        seen_names.add(name)
        sources.append(FeedSource(name=name, rss_url=rss_url))
    return sources


def load_processed_urls(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        LOG.warning("URL-muistin lukeminen epäonnistui: %s", exc)
        return set()
    return {line.strip() for line in lines if is_http_url(line.strip())}


def count_pending_articles(articles_dir: Path, processed_state_file: Path) -> int:
    """Count existing .txt files the summariser has not handled yet."""
    if not articles_dir.exists():
        return 0
    names = [path.name for path in articles_dir.glob("*.txt") if path.is_file()]
    if not names:
        return 0
    processed: set[str] = set()
    if processed_state_file.exists():
        try:
            payload = json.loads(
                processed_state_file.read_text(encoding="utf-8")
            )
            raw = payload.get("processed", {}) if isinstance(payload, dict) else {}
            if isinstance(raw, dict):
                processed = {str(name) for name in raw}
        except (OSError, ValueError, TypeError) as exc:
            LOG.warning("Käsittelytilaa %s ei voitu lukea: %s", processed_state_file, exc)
    return sum(1 for name in names if name not in processed)


def save_processed_urls(path: Path, urls: Iterable[str]) -> None:
    text = "".join(f"{url}\n" for url in sorted(set(urls)))
    _atomic_write_text(path, text)


def source_slug(name: str) -> str:
    ascii_name = (
        unicodedata.normalize("NFKD", name)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_name).strip("_")
    return slug[:50] or "lahde"


def published_in_helsinki(entry: Any, now: Callable[[], datetime]) -> datetime:
    """Use the feed's publication time if present, otherwise the current time."""
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            utc = datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
            return utc.astimezone(HELSINKI)
        except (OverflowError, OSError, TypeError, ValueError):
            pass
    current = now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=HELSINKI)
    return current.astimezone(HELSINKI)


def make_filename(source_name: str, date_iso: str, text: str) -> str:
    digest = hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return f"{source_slug(source_name)}_{date_iso}_{digest}.txt"


def format_article_file(
    *, source: str, date_iso: str, time_text: str, url: str, title: str, text: str
) -> str:
    return (
        f"Lähde: {_one_line(source)}\n"
        f"Päivä: {date_iso}\n"
        f"Kello: {time_text}\n"
        f"Linkki: {url}\n"
        f"Otsikko: {_one_line(title)}\n\n"
        f"{text.strip()}\n"
    )


class NewsFetcher:
    """RSS → full-text extraction → ``uutiset/*.txt`` with URL memory."""

    def __init__(
        self,
        settings: FetchSettings,
        *,
        session: Any | None = None,
        extractor: Callable[[bytes, str, str], tuple[str, str] | None] | None = None,
        sleep: Callable[[float], None] | None = None,
        now: Callable[[], datetime] | None = None,
        feed_parser: Callable[[bytes], Any] | None = None,
    ) -> None:
        self.settings = settings
        if session is None:
            import requests

            session = requests.Session()
            session.headers.update({"User-Agent": USER_AGENT})
        self.session = session
        self.extractor = extractor or self._extract_with_trafilatura
        self.sleep = sleep or time.sleep
        self.now = now or (lambda: datetime.now(HELSINKI))
        if feed_parser is None:
            import feedparser

            feed_parser = feedparser.parse
        self.feed_parser = feed_parser
        self._trafilatura_config: Any | None = None

    # ---- extraction -----------------------------------------------------
    def _get_trafilatura_config(self) -> Any:
        if self._trafilatura_config is None:
            from trafilatura.settings import use_config

            config = use_config()
            config["DEFAULT"]["MIN_EXTRACTED_SIZE"] = str(self.settings.min_text_length)
            config["DEFAULT"]["MIN_OUTPUT_SIZE"] = str(self.settings.min_text_length)
            self._trafilatura_config = config
        return self._trafilatura_config

    def _extract_with_trafilatura(
        self, html_bytes: bytes, url: str, rss_title: str
    ) -> tuple[str, str]:
        """Return ``(title, text)``; trafilatura 2.x returns a Document."""
        data: dict[str, Any] = {}
        try:
            import trafilatura

            document = trafilatura.bare_extraction(
                html_bytes, url=url, config=self._get_trafilatura_config()
            )
            if document is not None:
                if hasattr(document, "as_dict"):
                    data = document.as_dict() or {}
                elif isinstance(document, dict):
                    data = document
        except Exception as exc:
            LOG.debug("Trafilatura ei saanut sisältöä (%s): %s", url, exc)
            data = {}

        if data:
            title = _one_line(data.get("title") or rss_title)
            text = str(data.get("text") or "").strip()
            return title, text

        # Fallback from the original script: remove navigation/boilerplate with
        # BeautifulSoup when the extractor returns nothing at all.
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(html_bytes, "lxml")
            title_tag = soup.find("h1") or soup.find("title")
            title = (
                _one_line(title_tag.get_text(" ", strip=True))
                if title_tag is not None
                else _one_line(rss_title)
            )
            for tag in soup(["script", "style", "nav", "header", "footer"]):
                tag.decompose()
            raw_text = soup.get_text(separator="\n", strip=True)
            lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
            return title or _one_line(rss_title), "\n".join(lines)
        except Exception as exc:
            LOG.debug("Myös BeautifulSoup-fallback epäonnistui (%s): %s", url, exc)
            return _one_line(rss_title), ""

    def _accept_text(
        self, title: str, text: str, rss_title: str
    ) -> tuple[tuple[str, str] | None, str]:
        clean_title = _one_line(title or rss_title or "Ei otsikkoa")
        clean_text = (text or "").strip()
        if len(clean_text) < self.settings.min_text_length:
            return None, f"liian lyhyt ({len(clean_text)} merkkiä)"
        lowered = clean_text.casefold()
        for phrase in REJECT_PHRASES:
            if phrase in lowered:
                return None, f"hylätty fraasin {phrase!r} vuoksi"
        return (clean_title, clean_text), ""

    # ---- feed handling --------------------------------------------------
    def _entries_for(self, source: FeedSource) -> list[Any]:
        response = self.session.get(
            source.rss_url, timeout=self.settings.request_timeout
        )
        response.raise_for_status()
        parsed = self.feed_parser(response.content)
        entries = list(parsed.get("entries") or [])
        if not entries:
            LOG.warning("RSS-syötteessä %s ei ollut yhtään artikkelia.", source.rss_url)
        return entries[: self.settings.max_entries_per_feed]

    # ---- main -----------------------------------------------------------
    def run(self) -> FetchReport:
        report = FetchReport()
        if not self.settings.enabled:
            LOG.info("Artikkelien haku on poistettu käytöstä (NAHKANEWS_FETCH=0).")
            return report

        sources = load_feed_sources(self.settings.feeds_file)
        report.feeds = len(sources)
        pending = count_pending_articles(
            self.settings.articles_dir, self.settings.processed_state_file
        )
        report.pending_at_start = pending
        budget = self.settings.max_new_articles - pending
        if budget <= 0:
            LOG.info(
                "Käsittelemättömiä artikkeleita on jo %d (kiintiö %d); "
                "uusia ei haeta tällä ajolla.",
                pending,
                self.settings.max_new_articles,
            )
            return report
        per_feed: list[tuple[FeedSource, list[Any]]] = []
        for source in sources:
            try:
                entries = self._entries_for(source)
                report.feeds_ok += 1
                report.entries_seen += len(entries)
                per_feed.append((source, entries))
                LOG.info("Lähde %s: %d RSS-riviä.", source.name, len(entries))
            except Exception as exc:
                report.feed_errors += 1
                LOG.warning("RSS-lähteen %s haku epäonnistui: %s", source.name, exc)
                per_feed.append((source, []))

        urls = load_processed_urls(self.settings.url_state_file)
        attempted: set[str] = set()
        self.settings.articles_dir.mkdir(parents=True, exist_ok=True)
        max_rank = max((len(entries) for _, entries in per_feed), default=0)

        # Round-robin across feeds instead of exhausting one category first.
        # The default limit matches the 30 newest articles the summariser can
        # handle in one workflow run, so a daily run does not build a backlog.
        for rank in range(max_rank):
            if report.saved >= budget:
                break
            for source, entries in per_feed:
                if report.saved >= budget:
                    break
                if rank >= len(entries):
                    continue
                entry = entries[rank]
                url = str(entry.get("link") or entry.get("id") or "").strip()
                if not is_http_url(url):
                    LOG.warning("Ohitetaan RSS-rivi ilman kelvollista linkkiä (%s).", source.name)
                    continue
                if url in urls:
                    report.skipped_processed += 1
                    continue
                if url in attempted:
                    continue
                attempted.add(url)
                report.attempted += 1
                rss_title = _one_line(entry.get("title") or "")
                LOG.info("Haetaan: %s", url)

                try:
                    response = self.session.get(
                        url, timeout=self.settings.request_timeout
                    )
                    response.raise_for_status()
                    html_bytes = response.content
                except Exception as exc:
                    report.failed += 1
                    LOG.warning("  Latausvirhe: %s", exc)
                    self._pause(report, budget)
                    continue

                try:
                    extracted = self.extractor(html_bytes, url, rss_title)
                except Exception as exc:
                    report.failed += 1
                    LOG.warning("  Poimintavirhe: %s", exc)
                    self._pause(report, budget)
                    continue
                if not extracted:
                    report.failed += 1
                    LOG.info("  Ohitetaan: sisältöä ei saatu poimittua.")
                    self._pause(report, budget)
                    continue
                raw_title, raw_text = extracted
                accepted, reason = self._accept_text(raw_title, raw_text, rss_title)
                if accepted is None:
                    report.rejected += 1
                    LOG.info("  Ohitetaan (%s).", reason)
                    self._pause(report, budget)
                    continue
                title, text = accepted

                published = published_in_helsinki(entry, self.now)
                date_iso = published.date().isoformat()
                time_text = published.strftime("%H:%M")
                filename = make_filename(source.name, date_iso, text)
                path = self.settings.articles_dir / filename
                if path.exists():
                    report.duplicates += 1
                    LOG.info("  Samansisältöinen artikkeli on jo olemassa: %s", filename)
                else:
                    content = format_article_file(
                        source=source.name,
                        date_iso=date_iso,
                        time_text=time_text,
                        url=url,
                        title=title,
                        text=text,
                    )
                    _atomic_write_text(path, content)
                    report.saved += 1
                    report.filenames.append(filename)
                    LOG.info("  Tallennettu: %s", filename)

                urls.add(url)
                save_processed_urls(self.settings.url_state_file, urls)
                self._pause(report, budget)

        LOG.info(
            "Haku valmis: %d uutta artikkelia, %d ohitettua, %d hylättyä, "
            "%d epäonnistunutta, %d lähdevirhettä.",
            report.saved,
            report.skipped_processed,
            report.rejected,
            report.failed,
            report.feed_errors,
        )
        return report

    def _pause(self, report: FetchReport, budget: int) -> None:
        if (
            self.settings.delay_seconds > 0
            and report.saved < budget
        ):
            self.sleep(self.settings.delay_seconds)


def _build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m pipeline.fetcher",
        description="Hakee uudet artikkelit RSS-syötteistä ja tallentaa ne uutiset-kansioon.",
    )
    parser.add_argument("--articles", default=None, help="Artikkelikansio (oletus: uutiset).")
    parser.add_argument("--feeds-file", default=None, help="RSS-lähdeluettelo JSON.")
    parser.add_argument("--url-state", default=None, help="Käsiteltyjen URL:ien muistitiedosto.")
    parser.add_argument("--processed-state", default=None, help="Tiivistettyjen artikkelien tilatiedosto.")
    parser.add_argument("--max-new", type=int, default=None, help="Odottavien ja uusien artikkelien yhteiskiintiö per ajo.")
    parser.add_argument("--max-per-feed", type=int, default=None, help="Tutkittavien RSS-rivien enimmäismäärä per lähde.")
    parser.add_argument("--delay", type=float, default=None, help="Viive artikkelihakujen välillä sekunteina.")
    parser.add_argument("--timeout", type=float, default=None, help="HTTP-aikakatkaisu sekunteina.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("fetcher")
    try:
        settings = FetchSettings.from_env(
            articles_dir=Path(args.articles) if args.articles else None,
            feeds_file=Path(args.feeds_file) if args.feeds_file else None,
            url_state_file=Path(args.url_state) if args.url_state else None,
            processed_state_file=Path(args.processed_state) if args.processed_state else None,
        )
        overrides: dict[str, Any] = {}
        if args.max_new is not None:
            overrides["max_new_articles"] = max(1, min(500, args.max_new))
        if args.max_per_feed is not None:
            overrides["max_entries_per_feed"] = max(1, min(100, args.max_per_feed))
        if args.delay is not None:
            overrides["delay_seconds"] = max(0.0, min(30.0, args.delay))
        if args.timeout is not None:
            overrides["request_timeout"] = max(1.0, min(120.0, args.timeout))
        if overrides:
            settings = replace(settings, **overrides)
        report = NewsFetcher(settings).run()
    except FetcherError as exc:
        log.error("%s", exc)
        return 2
    except Exception:
        log.exception("Artikkelien haku kaatui odottamattomaan virheeseen.")
        return 1
    if not settings.enabled:
        print("Artikkelien haku on poistettu käytöstä.")
    else:
        print(
            f"Haettu {report.saved} uutta artikkelia "
            f"({report.attempted} yritystä, {report.rejected} hylättyä, "
            f"{report.failed} epäonnistunutta, {report.pending_at_start} odottamassa)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
