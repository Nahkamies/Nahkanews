"""Configuration shared by the command-line pipeline and its tests."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_MODEL = "deepseek-flash"
DEFAULT_BASE_URL = "https://api.deepseek.com"


@dataclass(frozen=True)
class Settings:
    """Runtime paths and limits.

    Secrets are read from the environment by :meth:`from_env`; no API key is
    ever stored in the repository.
    """

    articles_dir: Path = Path("uutiset")
    site_dir: Path = Path("site")
    state_path: Path = Path("state/processed.json")
    api_key: str = ""
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    max_articles: int = 30
    similarity_threshold: float = 0.50
    max_requests_per_minute: int = 15
    max_requests_per_day: int = 14_400
    max_tokens_per_minute: int = 12_000
    max_tokens_per_day: int = 999_999
    search_enabled: bool = True
    wikipedia_enabled: bool = True
    wikipedia_lang: str = "en"
    request_timeout: float = 90.0
    max_retries: int = 3
    @classmethod
    def from_env(cls, articles_dir: str = "uutiset", site_dir: str = "site") -> "Settings":
        try:
            threshold = float(os.getenv("NAHKANEWS_SIMILARITY_THRESHOLD", "0.50"))
        except ValueError:
            threshold = 0.50
        threshold = min(1.0, max(0.0, threshold))
        try:
            max_articles = max(1, int(os.getenv("NAHKANEWS_MAX_ARTICLES", "30")))
        except ValueError:
            max_articles = 30
        return cls(
            articles_dir=Path(articles_dir),
            site_dir=Path(site_dir),
            state_path=Path(os.getenv("NAHKANEWS_STATE", "state/processed.json")),
            api_key=(
                os.getenv("NAHKANEWS_API_KEY")
                or os.getenv("DEEPSEEK_API_KEY")
                or os.getenv("NVIDIA_API_KEY")
                or ""
            ).strip(),
            base_url=(
                os.getenv("NAHKANEWS_API_BASE")
                or os.getenv("NIM_BASE_URL")
                or DEFAULT_BASE_URL
            ).strip(),
            model=(
                os.getenv("NAHKANEWS_MODEL")
                or os.getenv("NIM_MODEL")
                or DEFAULT_MODEL
            ).strip(),
            max_articles=max_articles,
            similarity_threshold=threshold,
            search_enabled=os.getenv("NAHKANEWS_SEARCH", "1").strip().lower()
            not in {"0", "false", "no", "off"},
            wikipedia_enabled=os.getenv("NAHKANEWS_WIKIPEDIA", "1").strip().lower()
            not in {"0", "false", "no", "off"},
        )
