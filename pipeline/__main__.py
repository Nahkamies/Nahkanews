"""Command-line entry point: ``python -m pipeline``."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from .llm_pool import DailyQuotaStore, ProviderPool, provider_specs_from_env
from .processor import ConfigurationError, NewsProcessor, normalize_date
from .research import DuckDuckGoSearch, WikipediaLookup
from .settings import Settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pipeline",
        description="Koostaa uutisartikkeleista Nahkanews-sivuston JSON-datan.",
    )
    parser.add_argument(
        "--articles",
        default="uutiset",
        help="Kansio, jossa on käsittelemättömät .txt-artikkelit (oletus: uutiset).",
    )
    parser.add_argument(
        "--site",
        default="site",
        help="Staattisen sivuston juuri, johon data/ kirjoitetaan (oletus: site).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Käsittele vain tämän päivän (YYYY-MM-DD) artikkelit. Oletus: kaikki uudet.",
    )
    parser.add_argument(
        "--rebuild-index",
        action="store_true",
        help="Rakenna data/index.json uudelleen ilman LLM-kutsuja.",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Hae ensin uudet artikkelit RSS-syötteistä ennen tiivistämistä.",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Näytä yksityiskohtaisempi loki."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("pipeline")
    if args.date:
        try:
            date.fromisoformat(args.date)
        except ValueError:
            log.error("Virheellinen päivämäärä %r. Käytä muotoa YYYY-MM-DD.", args.date)
            return 2
        target_date = normalize_date(args.date)
    else:
        target_date = None

    settings = Settings.from_env(args.articles, args.site)
    if args.fetch:
        from .fetcher import FetcherError, FetchSettings, NewsFetcher

        fetch_settings = FetchSettings.from_env(articles_dir=Path(args.articles))
        try:
            fetch_report = NewsFetcher(fetch_settings).run()
        except FetcherError as exc:
            log.error("%s", exc)
            return 2
        except Exception:
            log.exception("Artikkelien haku kaatui odottamattomaan virheeseen.")
            return 1
        print(
            f"Haettu {fetch_report.saved} uutta artikkelia "
            f"({fetch_report.attempted} yritystä)."
        )

    if args.rebuild_index:
        processor = NewsProcessor(settings)
        changed = processor.rebuild_index()
        print("Indeksi päivitetty." if changed else "Indeksi oli jo ajan tasalla.")
        return 0

    providers = provider_specs_from_env()
    quota_store = DailyQuotaStore(
        settings.state_path.parent / "llm_daily_quota.json"
    )
    llm = (
        ProviderPool(settings, providers, quota_store=quota_store)
        if providers
        else None
    )
    if llm is not None:
        log.info("LLM-pooli: %s", llm.describe())
    search = DuckDuckGoSearch() if settings.search_enabled else None
    wikipedia = (
        WikipediaLookup(lang=settings.wikipedia_lang)
        if settings.wikipedia_enabled
        else None
    )
    processor = NewsProcessor(
        settings, llm=llm, search=search, wikipedia=wikipedia
    )
    try:
        report = processor.run(target_date)
    except ConfigurationError as exc:
        log.error("%s", exc)
        return 2
    except Exception:
        log.exception("Käsittely kaatui odottamattomaan virheeseen.")
        return 1

    if report.candidates == 0:
        print("Ei uusia artikkeleita käsiteltäväksi.")
        return 0
    print(
        f"Valmis: {report.published} julkaistua aiheryhmää, "
        f"{report.failed} epäonnistunutta, {report.candidates} artikkelia."
    )
    if report.failed and report.published == 0:
        log.error("Yhtään tiivistelmää ei saatu julkaistua. Tarkista API-avain ja loki.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
