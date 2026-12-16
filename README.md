# Nahkanews

A lightweight Finnish news digest that reads, groups and summarises articles — and shows its sources. The website is plain HTML, CSS and JavaScript, hosted for free on GitHub Pages. The newsroom work runs in GitHub Actions, so there is no server to maintain.

![Nahkanews desktop preview](docs/preview-desktop.png)

## What it does

The project is a web version of `koostajatiivistagoogleduck7.py`, rebuilt as a static publishing pipeline:

| Original script | In this project |
| --- | --- |
| Reads `uutiset/*.txt` | Reads `uutiset/*.txt` in the repository |
| Groups similar articles with RapidFuzz `token_sort_ratio` | Same algorithm and greedy grouping, with a configurable threshold (default `0.50`) |
| Asks an LLM for a headline and summary | Same Finnish prompts, NVIDIA NIM `meta/llama-4-maverick-17b-128e-instruct` by default |
| Classifies tone, extracts claims, searches DuckDuckGo and compares sources | Stored as structured analysis and shown as expandable sections on every story |
| Looks up English Wikipedia keywords | Done through the public MediaWiki API, without a browser package |
| Respects request/token windows | Same sliding-window rate limits, implemented without extra libraries |
| Writes `.txt` summaries and HTML pages | Writes small JSON files; GitHub Pages serves the static site |

The browser adds search, topic filters, sorting, pagination ("Näytä lisää"), reading view with source texts, local bookmarks, light/dark themes and a mobile layout. There are no cookies, analytics, accounts or external fonts.

## How it fits together

```text
uutiset/*.txt
     │  git push to main  (or daily/manual GitHub Actions run)
     ▼
GitHub Actions ──► pipeline/ ──► NVIDIA NIM + DuckDuckGo + Wikipedia
     │
     ├──► site/data/articles/<id>.json
     ├──► site/data/index.json
     ├──► state/processed.json   (what has already been handled)
     │
     ├──► commit generated data back to main as github-actions[bot]
     └──► deploy site/ as a GitHub Pages artifact

                                 GitHub Pages (static files only)
                                 └── browser loads index.json, then one story JSON
```

The committed website is self-contained. JavaScript never calls an AI API from the visitor's browser; the API key exists only as a GitHub Actions secret.

## Put it online

1. Create a new repository on GitHub and push this folder to its `main` branch:

   ```bash
   git remote add origin https://github.com/YOUR-NAME/YOUR-REPO.git
   git push -u origin main
   ```

   This folder is already a Git repository with an initial commit. If you copy the files elsewhere instead, run `git init -b main`, `git add .` and `git commit -m "Initial Nahkanews site"` first.

2. In the repository, open **Settings → Pages** and set **Build and deployment → Source** to **GitHub Actions**. Relative asset paths mean the site works both at `https://NAME.github.io/` and at `https://NAME.github.io/REPO/`.

3. In **Settings → Secrets and variables → Actions**, add a repository secret named `NVIDIA_API_KEY` with an NVIDIA NIM API key ([build.nvidia.com](https://build.nvidia.com)). The key is only needed when there are pending articles.

4. Open the **Actions** tab, select **Koosta ja julkaise sivusto** and choose **Run workflow**. The first successful run publishes the site at the URL shown in the deployment job and in **Settings → Pages**. If the first attempt fails before Pages is enabled, enable the Pages source above and re-run the workflow.

The *Näyteaineisto* (12 demo stories from an older local archive) is included, so the site looks complete immediately. See [Demo content](#demo-content) for how to remove it.

### Optional repository variables

Add these under **Settings → Secrets and variables → Actions → Variables**:

| Variable | Default | Purpose |
| --- | --- | --- |
| `NIM_MODEL` | `meta/llama-4-maverick-17b-128e-instruct` | Alternative NVIDIA NIM model ID |
| `NIM_BASE_URL` | `https://integrate.api.nvidia.com/v1` | OpenAI-compatible API base URL |
| `NAHKANEWS_MAX_ARTICLES` | `30` | Maximum pending articles handled in one run (newest first) |
| `NAHKANEWS_SIMILARITY_THRESHOLD` | `0.50` | `token_sort_ratio` cut-off from `0` to `1`; higher means stricter grouping |
| `NAHKANEWS_SEARCH` | `1` | Set to `0` to skip DuckDuckGo searches and the source comparison |
| `NAHKANEWS_WIKIPEDIA` | `1` | Set to `0` to skip Wikipedia lookups |

The original script used a similarity threshold of `0.35`. The default here is `0.50` because `0.35` grouped unrelated Finnish news based on common words alone. Lower it if you want broader groups.

## Adding articles

Put one UTF-8 text file per article directly in `uutiset/` (not in a subfolder) and push it to `main`. A file named like `2026-07-22-kotimaa-esimerkki.txt` is easy to spot later.

```text
Lähde: kotimaa
Päivä: 2026-07-22
Kello: 10:15
Linkki: https://example.fi/juttu
Otsikko: Jutun alkuperäinen otsikko

Tähän artikkelin leipäteksti. Voit käyttää useita
kappaleita ja rivinvaihtoja.
```

- `Otsikko:` and the text after it are required. `Lähde`, `Päivä`, `Kello` and `Linkki` are optional, but fill them in for a useful source card.
- `Päivä` may be `YYYY-MM-DD` or `22.7.2026`; `Kello` may be `10:15` or `10.15`.
- `Lähde` values `kotimaa`, `etelasavo` and `keskisuomi` are displayed as **Kotimaa**, **Etelä-Savo** and **Keski-Suomi**. Other values are shown as-is, with `highfi` removed.
- The optional manual workflow date (`YYYY-MM-DD`) limits a run to files whose `Päivä` matches or whose filename contains that date.
- Up to 30 pending files are processed per run, newest first. The rest stay pending for the next run.

### What happens on a run

1. Pending articles are grouped with the same greedy headline-plus-first-200-characters comparison as the original script.
2. For each group, the model writes an `OTSIKKO:` / `TIIVISTELMÄ:` pair. Then it classifies tone (`UUTINEN`, `ANALYYSI` or `MIELIPIDE`), suggests Wikipedia keywords, extracts up to five claims, turns them into search queries, looks them up on DuckDuckGo and writes a short source comparison.
3. A new JSON story is added, `site/data/index.json` is rebuilt, and the source filenames are marked in `state/processed.json`.
4. The workflow runs tests and `scripts/validate_site.py`, commits the new data to the same branch, then uploads `site/` to GitHub Pages.

If the summary call fails for a group, that group is left unprocessed and retried on a later run; successfully published groups are still kept. Search/Wikipedia outages degrade their individual sections gracefully rather than blocking publication. If **no** new stories exist, the pipeline only checks/rebuilds the index if needed, so a scheduled run does not create empty commits.

The workflow starts on:

- a push to `main` touching `uutiset/`, the pipeline, tests, the validator, workflow file or front-end source;
- a daily schedule at `05:17 UTC`;
- a manual **Run workflow**.

Generated data commits do not re-trigger the workflow (`[skip ci]` plus the path filter).

### Re-running, editing and removing stories

- **Editing a source article does not regenerate it.** Processed files are tracked by filename in `state/processed.json` and also by `source_files` in the published JSON.
- To reprocess an article: delete its generated `site/data/articles/<id>.json` (find `<id>` via `site/data/index.json`), remove its filename from `state/processed.json`, commit, then run the workflow manually. The index is rebuilt automatically.
- To delete a published story: delete its JSON file from `site/data/articles/` and rebuild the index by running the workflow (or `python -m pipeline --rebuild-index` locally). Its source filename stays in the processed state unless you remove it.
- Do not hand-edit files under `site/data/` unless you also intend to maintain them; the next run can overwrite the index and generated story files.

## Demo content

The 12 initial stories are condensed from the earlier local `output/` HTML archive in `Verkkosivu`. They use July 2026 dates, have no original article body stored (the older HTML archive did not preserve it), and their fact-check result lists are intentionally empty rather than filled with unverifiable search links. Opening a source card explains that the full text is not stored.

`tools/seed_demo.py` recreates these files. They are not a fresh AI run and are not required by the application.

To start with an empty archive:

1. Delete the JSON files in `site/data/articles/` and `site/data/index.json`.
2. Leave `state/processed.json` with `"processed": {}`.
3. Commit and run the workflow, or run `python -m pipeline --rebuild-index` locally to create an empty index.

## Local development

Requirements: Python 3.10+ (3.12 is used in CI). Node 22+ is optional, only for the browser smoke test.

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
source .venv/bin/activate
pip install -r requirements.txt

# Unit tests (no network calls)
python -m unittest discover -s tests -v

# Validate the committed site data and dependencies
python scripts/validate_site.py

# Preview the static site
python -m http.server 8765 --directory site
# open http://127.0.0.1:8765/
```

Try the real pipeline locally without committing results:

```powershell
$env:NVIDIA_API_KEY = "your-key-here"
python -m pipeline --date 2026-07-22 --articles uutiset --site site
```

The pipeline writes JSON just as the Action would. Work in a branch or point `--site` at a temporary folder if you want to experiment.

Useful commands:

| Command | What it does |
| --- | --- |
| `python -m pipeline` | Process all pending articles, or explain that there are none |
| `python -m pipeline --date 2026-07-22` | Limit to one date |
| `python -m pipeline --rebuild-index` | Rebuild `data/index.json` from article JSON files, without LLM calls |
| `python scripts/validate_site.py` | Check JSON contract, local assets and accidental key leaks |
| `node tools/browser_smoke.mjs` | Optional headless-Chrome smoke test (start the local server first); writes screenshots and a report to `shots/` |

### Tests

- `tests/test_processor.py` covers input parsing, LLM-response parsing, grouping, deduplication, date filtering, idempotence, failure handling and disabled search.
- `tests/test_client.py` covers the sliding-window rate limiter, the NVIDIA client against a local mock HTTP server, and Wikipedia filtering without external network access.
- `tools/browser_smoke.mjs` drives headless Chrome over the DevTools protocol. It checks the home feed, search, category filter, sort, load-more, theme persistence, article view, source accordions, fact-check details, local bookmarks, link copying, info/404 routes, mobile layout at 360–390 px, intermediate widths and horizontal overflow. Screenshots are written to the ignored `shots/` folder. Set `CHROME_PATH` if Chrome is not at its default location and `SITE_URL` if the server is not on `http://127.0.0.1:8765/`.

## Project layout

```text
.github/workflows/pages.yml   test → process → validate → commit → deploy
pipeline/
  __main__.py                 python -m pipeline
  client.py                   NVIDIA NIM client + sliding-window limiter
  processor.py                parsing, grouping, analysis, JSON persistence
  prompts.py                  Finnish/English prompts from the original script
  research.py                 DuckDuckGo wrapper + MediaWiki API lookup
  settings.py                 environment configuration, defaults and limits
tests/                        unittest suites; no network
tools/
  seed_demo.py                recreate the 12 demo stories
  browser_smoke.mjs           optional local browser test
scripts/validate_site.py      CI gate for data, assets and secret patterns
uutiset/                      drop new *.txt articles here
state/processed.json          filenames already handled
site/                         the complete static website (deployed as-is)
  index.html
  404.html
  assets/                     styles.css, app.js, favicon.svg (no frameworks)
  data/index.json             lightweight feed index
  data/articles/<id>.json     full story, sources and analysis
docs/preview-desktop.png      README preview image (desktop)
docs/preview-mobile.png       README preview image (mobile)
```

### Data shapes

`site/data/index.json` contains the fields needed for the feed:

```json
{
  "id": "2026-07-22-helsingin-poliisi-vastasi-aiempaa-useampiin-tehtaviin",
  "title": "Helsingin poliisi vastasi aiempaa useampiin tehtäviin alkuvuonna",
  "summary": "…",
  "date": "2026-07-22",
  "time": "22:29",
  "published_at": "2026-07-22T22:29:00",
  "created_at": "2026-07-22T20:15:00Z",
  "category": "Kotimaa",
  "source_names": ["Kotimaa"],
  "source_count": 1,
  "opinion_label": "ANALYYSI"
}
```

Each `site/data/articles/<id>.json` adds `sources` (original title, URL, date/time and optionally the original body) and `analysis` (`opinion`, `wikipedia`, `fact_check` with `claims`, `queries`, `results` and `comparison`). The browser fetches the feed index once and a story JSON only when that story is opened.

## Security, privacy and accuracy

- **Rotate the old API key.** The original Python file contains a hard-coded NVIDIA key. It is not included here and must not be committed. Revoke it in your NVIDIA account and create a new key, then store the new one only as the GitHub secret `NVIDIA_API_KEY` (or a local environment variable).
- `scripts/validate_site.py` blocks common leaked-key patterns in the repository. `.env` and browser-test output are ignored.
- The workflow has `contents: write` so it can commit generated JSON, plus Pages permissions. If `main` is protected, allow GitHub Actions to bypass the rule or adapt the workflow to open a pull request.
- Everything in the article files is untrusted input. Prompts may be affected by prompt injection in article text, so treat generated summaries as leads, not facts. The front end inserts dynamic text with `textContent`, not HTML, and only allows `http(s)` links with `noopener noreferrer`.
- The fact-check section is explicitly a machine-generated comparison, not a verdict. AI can summarise incorrectly, merge claims or omit context. Read the original linked reporting before relying on or sharing a detail.
- No visitor data is sent anywhere by the site itself. Bookmarks and theme preference stay in `localStorage`; the site has no backend, cookies or analytics.
- DuckDuckGo can rate-limit or change its HTML without notice. If search fails, stories still publish with an explanatory fact-check note.

## Troubleshooting

| Symptom | Likely fix |
| --- | --- |
| Workflow fails with `Get Pages site failed` | Enable **Settings → Pages → Source: GitHub Actions**, then re-run the job |
| `NVIDIA_API_KEY puuttuu` | Add the repository secret, or make sure there really are pending articles |
| A new file was ignored | It must be a `.txt` directly in `uutiset/` with a non-empty `Otsikko:` header and body; its filename must not already be in `state/processed.json` |
| No new commit after a scheduled run | That is expected when there are no pending articles or data changes |
| `git push` rejected | Branch protection or a concurrent push; allow the Actions bot or pull/rebase manually and re-run |
| The scheduled workflow stopped | GitHub disables schedules in inactive repositories after about 60 days; re-enable the workflow or use a manual run |
| Everything grouped into too few stories | Raise `NAHKANEWS_SIMILARITY_THRESHOLD` (for example to `0.60`) |
| A source link looks long | The demo uses the original `high.fi` redirect links that were present in the old archive; new runs store the `Linkki:` value from each article file |

## Design notes

- **Light by construction:** no React/Vue, no CSS framework, no web fonts, no photos or icon fonts. One HTML file, one CSS file, one ES module and a tiny local SVG favicon; feed cards are rendered only as far as needed (9 per page). System font stacks give the editorial look without network requests.
- **Progressive URLs:** hash routes (`#/juttu/<id>`, `#/tallennetut`, `#/tietoa`) need no server rewrite rules, which is why the site works on GitHub Pages project paths.
- **Resilience:** the feed loads first; if a story is missing, the site shows a 404 view. The home view keeps your filters/page when you open a story and restores your scroll position when you come back.
- **Finnish-first:** copy, labels and prompts are Finnish. The prompts are in [`pipeline/prompts.py`](pipeline/prompts.py), so another language edition can be made by translating them and the strings in [`site/index.html`](site/index.html) and [`site/assets/app.js`](site/assets/app.js).
