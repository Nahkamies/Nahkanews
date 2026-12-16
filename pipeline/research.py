"""Optional web search and Wikipedia lookups for the fact-checking section."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from typing import Iterable
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

LOG = logging.getLogger(__name__)

BLACKLIST_TITLES = {
    "redemption song",
    "aarne juutilainen",
    "monica (singer)",
    "mandatory (company)",
    "trailer (vehicle)",
    "early access",
}
EXCLUDED_SEARCH_DOMAINS = ("baidu.com", "zhihu.com", "zhidao.baidu.com")


def is_http_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class DuckDuckGoSearch:
    """Thin wrapper around ``ddgs`` that never lets a failed search stop a run."""

    def __init__(self, *, sleep=None, clock=None) -> None:
        self.sleep = sleep
        self.clock = clock

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        try:
            from ddgs import DDGS
        except ImportError:
            LOG.warning("ddgs ei ole asennettu; verkkohaku ohitetaan.")
            return []

        try:
            with DDGS() as ddgs:
                raw_results = list(
                    ddgs.text(query, region="wt-wt", max_results=max_results)
                )
        except Exception as exc:  # Search backends fail in many creative ways.
            LOG.warning("DuckDuckGo-haku epäonnistui: %s", exc)
            return []

        results: list[SearchResult] = []
        for item in raw_results or []:
            url = str(item.get("href") or item.get("url") or "").strip()
            if not is_http_url(url):
                continue
            if any(domain in url for domain in EXCLUDED_SEARCH_DOMAINS):
                continue
            title = str(item.get("title") or "Ei otsikkoa").strip()[:300]
            snippet = str(item.get("body") or "").strip()[:500]
            results.append(SearchResult(title=title, url=url, snippet=snippet))
            if len(results) >= max_results:
                break
        return results


class WikipediaLookup:
    """Uses the public MediaWiki API directly, avoiding a browser dependency."""

    def __init__(
        self,
        *,
        lang: str = "en",
        timeout: float = 20,
        opener=urlopen,
        sleep=None,
    ) -> None:
        self.lang = lang
        self.timeout = timeout
        self.opener = opener
        self.sleep = sleep

    def _search_titles(self, keyword: str, limit: int = 3) -> list[str]:
        params = urlencode(
            {
                "action": "query",
                "list": "search",
                "srsearch": keyword,
                "srlimit": limit,
                "format": "json",
                "utf8": 1,
            }
        )
        request = Request(
            f"https://{self.lang}.wikipedia.org/w/api.php?{params}",
            headers={
                "User-Agent": "Nahkanews/1.0 (static news digest; Wikipedia lookup)"
            },
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            hits = payload.get("query", {}).get("search", [])
            return [
                str(hit["title"])
                for hit in hits
                if isinstance(hit, dict) and hit.get("title")
            ]
        except Exception as exc:
            LOG.info("Wikipedia-haku epäonnistui sanalle %r: %s", keyword, exc)
            return []

    def lookup(
        self, keywords: Iterable[str], *, max_keywords: int = 8
    ) -> list[dict[str, str]]:
        links: list[dict[str, str]] = []
        seen: set[str] = set()
        for keyword in list(keywords)[:max_keywords]:
            keyword = str(keyword).strip()
            if not keyword:
                continue
            for title in self._search_titles(keyword):
                lower = title.lower()
                if lower in BLACKLIST_TITLES or lower in seen:
                    continue
                seen.add(lower)
                page_slug = quote(title.replace(" ", "_"), safe="()_,-")
                links.append(
                    {
                        "title": title,
                        "url": f"https://{self.lang}.wikipedia.org/wiki/{page_slug}",
                    }
                )
                break
            if self.sleep:
                self.sleep(0.2)
        return links
