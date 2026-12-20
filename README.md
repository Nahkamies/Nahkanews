# Nahkanews

A lightweight Finnish news digest that fetches, groups and summarises articles — and shows its sources. The website is plain HTML, CSS and JavaScript, hosted for free on GitHub Pages. The newsroom work runs in GitHub Actions, so there is no server to maintain.

![Nahkanews desktop preview](docs/preview-desktop.png)

## What it does

The project is a web version of `koostajatiivistagoogleduck7.py`, rebuilt as a static publishing pipeline:

| Original script | In this project |
| --- | --- |
| Fetches `high.fi` RSS feeds and article pages with `feedparser`, `requests` and `trafilatura` | Built-in `pipeline/fetcher.py`, configured by `uutiset/lahteet.json`; runs automatically before summarisation |
| Reads `uutiset/*.txt` | Reads `uutiset/*.txt` in the repository |
| Groups similar articles with RapidFuzz `token_sort_ratio` | Same algorithm and greedy grouping, with a configurable threshold (default `0.50`) |
| Asks an LLM for a headline and summary | Same Finnish prompts through a provider pool: DeepSeek `deepseek-flash` by default, then the other configured providers when it runs out |
| Classifies tone, extracts claims, searches DuckDuckGo and compares sources | Stored as structured analysis and shown as expandable sections on every story |
| Looks up English Wikipedia keywords | Done through the public MediaWiki API, without a browser package |
| Respects request/token windows | Same sliding-window rate limits, implemented without extra libraries |
| Writes `.txt` summaries and HTML pages | Writes small JSON files; GitHub Pages serves the static site |

The browser adds search, topic filters, sorting, pagination ("Näytä lisää"), reading view with source texts, local bookmarks, light/dark themes and a mobile layout. There are no cookies, analytics, accounts or external fonts. Article fetching and AI processing happen only in GitHub Actions, never in the visitor's browser.

There is also a **blog** at `/blogi`. Posts are ordinary Markdown files in [`blogi/`](blogi/); the workflow compiles them into the site's JSON, so publishing a post requires no server or third-party service. See [Writing blog posts](#writing-blog-posts).

## How it fits together

```text
high.fi RSS feeds (uutiset/lahteet.json)
     │  feedparser
     ▼
pipeline/fetcher.py ──► article pages (requests + trafilatura) ──► uutiset/*.txt
                                                                    │
manually added uutiset/*.txt ───────────────────────────────────────┤
                                                                    ▼
GitHub Actions ──► pipeline/processor.py ──► LLM provider pool + DuckDuckGo + Wikipedia
     │
     ├──► site/data/articles/<id>.json
     ├──► site/data/index.json
     ├──► state/processed.json   (what has already been handled)
     ├──► state/processed_urls.txt  (fetched URLs)
     │
     ├──► commit fetched articles, generated data and state back to main as github-actions[bot]
     └──► deploy site/ as a GitHub Pages artifact

                                 GitHub Pages (static files only)
                                 └── browser loads index.json, then one story JSON
```

The committed website is self-contained. JavaScript never calls an AI API or a news feed from the visitor's browser; the API keys exist only as GitHub Actions secrets.

## Put it online

1. Create a new repository on GitHub and push this folder to its `main` branch:

   ```bash
   git remote add origin https://github.com/YOUR-NAME/YOUR-REPO.git
   git push -u origin main
   ```

   This folder is already a Git repository with an initial commit. If you copy the files elsewhere instead, run `git init -b main`, `git add .` and `git commit -m "Initial Nahkanews site"` first.

2. In the repository, open **Settings → Pages** and set **Build and deployment → Source** to **GitHub Actions**. The site uses root-relative assets and clean paths, so publish it at a domain root (a custom domain or a `<name>.github.io` user site).

3. In **Settings → Secrets and variables → Actions**, add at least one LLM provider secret. `DEEPSEEK_API_KEY` is the simplest start (from [platform.deepseek.com](https://platform.deepseek.com/)); alternatives are listed under [Using several LLM providers](#using-several-llm-providers). The fetch step runs without these credentials; the summariser needs at least one as soon as there are pending articles.

4. Open the **Actions** tab, select **Koosta ja julkaise sivusto** and choose **Run workflow**. The first successful run publishes the site at the URL shown in the deployment job and in **Settings → Pages**. If the first attempt fails before Pages is enabled, enable the Pages source above and re-run the workflow.

The *Näyteaineisto* (12 demo stories from an older local archive) is included, so the site looks complete immediately. See [Demo content](#demo-content) for how to remove it.

### Optional repository variables

Add these under **Settings → Secrets and variables → Actions → Variables**:

| Variable | Default | Purpose |
| --- | --- | --- |
| `NAHKANEWS_PROVIDER_ORDER` | `gemma-4-31b-it,gemma-4-26b-a4b-it,gemini-3.6-flash,gemini-3-flash-preview,gemini-3.5-flash-lite,gemini-3.1-flash-lite,openrouter,zai,cloudflare,groq,deepseek` | Priority order for the LLM queue; all configured models/providers are still included |
| `DEEPSEEK_MODEL` | `deepseek-flash` | DeepSeek model override (`deepseek-v4-pro` is the stronger alternative) |
| `CLOUDFLARE_MODEL` | `@cf/google/gemma-4-26b-a4b-it` | Workers AI model override |
| `ZAI_MODEL` | `glm-4.7-flash` | Z.AI model override |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Groq model override |
| `CLOUDFLARE_ACCOUNT_ID` | — | Required together with `CLOUDFLARE_API_TOKEN` for Workers AI |
| `NAHKANEWS_FETCH` | `1` | Set to `0` to disable automatic RSS fetching entirely |
| `NAHKANEWS_FETCH_MAX_NEW` | `30` | Pending-summary budget: new articles are fetched only while fewer than this many `.txt` files await summarisation. Keep it at or below `NAHKANEWS_MAX_ARTICLES`. This repository currently uses `60`. |
| `NAHKANEWS_FETCH_MAX_PER_FEED` | `20` | Maximum RSS entries examined per feed and run |
| `NAHKANEWS_FETCH_DELAY` | `1.0` | Delay in seconds between article downloads |
| `NAHKANEWS_FETCH_TIMEOUT` | `15` | HTTP timeout in seconds for each feed or article request |
| `NAHKANEWS_FEEDS_FILE` | `uutiset/lahteet.json` | Alternative RSS source-list path |
| `NAHKANEWS_MAX_ARTICLES` | `30` | Maximum pending articles handled in one run (newest first). This repository currently uses `60`. |
| `NAHKANEWS_SIMILARITY_THRESHOLD` | `0.50` | `token_sort_ratio` cut-off from `0` to `1`; higher means stricter grouping |
| `NAHKANEWS_SEARCH` | `1` | Set to `0` to skip DuckDuckGo searches and the source comparison |
| `NAHKANEWS_WIKIPEDIA` | `1` | Set to `0` to skip Wikipedia lookups |
| `NAHKANEWS_QUIZ_MODEL` | `gemini-3.5-flash-lite` | Optional override for the Google model used by the daily quiz; normally edit `pipeline/quiz_config.json` instead |

The original script used a similarity threshold of `0.35`. The default here is `0.50` because `0.35` grouped unrelated Finnish news based on common words alone. Lower it if you want broader groups.

## Using several LLM providers

The summariser can use several API keys from different providers in one run. `pipeline/llm_pool.py` works through this queue:

**Gemma 4 31B IT → Gemma 4 26B A4B IT → Gemini 3.6 Flash → Gemini 3 Flash Preview → Gemini 3.5 Flash Lite → Gemini 3.1 Flash Lite → OpenRouter → Z.AI → Cloudflare Workers AI → Groq → DeepSeek**

The Google slots all use the same `GEMINI_API_KEY` but have their own request and token limits. Only text chat models suitable for the summariser are loaded; image, TTS, live, transcribe, embedding and rerank models are deliberately left out. The order can be changed with `NAHKANEWS_PROVIDER_ORDER`; the old alias `gemini` (or `google`) expands to the six Google chat models.

The queue only advances when it knows a daily quota is exhausted. Per-minute or token limits, server errors, timeouts and malformed/empty responses are retried on the same model after waiting. HTTP 429 responses are split into per-minute limits (wait and retry) and daily-quota failures (advance to the next model). A wrong API key or another non-quota failure leaves the group pending rather than silently spending credit on the next provider. This avoids falling through to the paid DeepSeek key because of a momentary 503 or RPM limit.

Gemma requests use `reasoning_effort: "minimal"`, which turns Gemma 4 thinking off; for the Gemini 3 models it is the lowest thinking setting. Without that, a short `max_tokens` budget can be consumed by hidden reasoning and return an empty content field. All Google requests use a 180-second timeout.

Google daily request quotas are tracked in `state/llm_daily_quota.json` (committed back by the workflow). They reset at midnight Pacific time. This keeps later hourly runs from retrying a model whose quota was already used earlier that day. The default daily request limits are: Gemma models 14,400 each, Gemini 3.6 Flash and 3 Flash Preview 20 each, and Gemini 3.5 / 3.1 Flash Lite 500 each. A daily-quota response from the API also marks that model exhausted immediately.

Supported provider secrets and variables:

| Provider | GitHub secret(s) | Optional model variable | Default model |
| --- | --- | --- | --- |
| OpenRouter | `OPENROUTER_API_KEY` | `OPENROUTER_MODEL` | `nvidia/nemotron-3.5-super-vl:free` |
| Cloudflare Workers AI | `CLOUDFLARE_API_TOKEN` + variable `CLOUDFLARE_ACCOUNT_ID` | `CLOUDFLARE_MODEL` | `@cf/google/gemma-4-26b-a4b-it` |
| Google Gemini | `GEMINI_API_KEY` | — (six-model queue, see above) | Gemma 4 31B IT first |
| Z.AI | `ZAI_API_KEY` | `ZAI_MODEL` | `glm-4.7-flash` |
| Groq | `GROQ_API_KEY` | `GROQ_MODEL` | `openai/gpt-oss-120b` |
| DeepSeek | `DEEPSEEK_API_KEY` | `DEEPSEEK_MODEL` | `deepseek-flash` |

Only models/providers whose credentials are present are loaded. Add the secret under **Settings → Secrets and variables → Actions → Secrets**; add variable overrides such as `CLOUDFLARE_ACCOUNT_ID` and `NAHKANEWS_PROVIDER_ORDER` under **Variables**. Every configured model/provider is used in that order. The paid DeepSeek key is last.

The default OpenRouter model is the fast NVIDIA Nemotron 3.5 Super VL chat model from its free-models collection; it returned a correct Finnish title and summary from a 4,000-character test prompt in about 1.5 seconds. The top-ranked, much larger Nemotron 3 Ultra free variant was also tested and took over three minutes without an answer, so it is not the default. The OpenRouter request explicitly disables reasoning; otherwise a short 200–600-token answer budget can be spent entirely on hidden reasoning and return no summary text. Set `OPENROUTER_MODEL` to another `:free` model if desired, but verify that the replacement works with reasoning disabled.

When a daily quota is exhausted, the model is skipped for the rest of the day and the next slot is tried. Temporary errors are retried up to four times on the same slot with increasing delays (honouring a provider-supplied Retry-After or Google's RetryInfo delay when available); if they still fail, the group stays pending for a later run without advancing the queue. Z.AI requests also disable thinking explicitly.

Each configured model keeps its own request-rate limiter inside the summariser. Google's per-minute limits are used with an 80 % safety margin (for example Gemma 24 RPM / 12,800 TPM instead of 30 RPM / 16,000 TPM) so the sliding window does not land exactly on the free-tier ceiling. Daily request quotas are kept at their published values. When a model fails or its quota is exhausted, the log shows a line beginning `LLM-pooli:` and names the model without printing any key. API keys are passed only to the summarisation step, never to the fetch step or the browser.

Use separate providers rather than several keys for the same account or project: provider limits are normally per account/project, so extra keys do not add quota. This is normal failover between services, not a way around their terms.

## Automatic article fetching

Every workflow run starts by fetching new articles from RSS, before summarisation. This is the web version of the original `feedparser` + `trafilatura` fetcher.

The feed list lives in [uutiset/lahteet.json](uutiset/lahteet.json) and contains the same ten high.fi category feeds as the original script: **Politiikka, Lifestyle, Viihde, Tiede, Ulkomaat, Kotimaa, Ukraina, Etelä-Savo, Keski-Suomi and Pohjois-Savo**. The feed names such as `highfikotimaa` are displayed as readable category labels on the site.

### What the fetch step does

1. Checks how many `.txt` files are still pending (not in `state/processed.json`). They reserve part of the 30-article budget, so failed summary groups get retried before new articles can crowd them out.
2. Reads every feed with `requests` and parses it with `feedparser` (up to `20` newest entries per feed), skipping links already listed in `state/processed_urls.txt`. Feeds are visited **round-robin**, so the remaining budget is spread across categories instead of being used entirely by the first feed.
3. Downloads each new article page and extracts its main text with `trafilatura` (with a BeautifulSoup fallback, like the original script). RSS titles are used when the page has no usable title.
4. Rejects pages shorter than 250 characters and dynamic/paywalled stubs containing phrases from the original filter (`kameraone`, `seuranta`, `sisältöä ladataan`, `tämä artikkeli on vain tilaajille`).
5. Saves each accepted article as `uutiset/<source>_<date>_<content-hash>.txt` with the normal `Lähde / Päivä / Kello / Linkki / Otsikko` header and the full body. Publication time comes from the RSS item and is converted to Europe/Helsinki time.
6. Remembers the URL in `state/processed_urls.txt` and stops when pending files plus newly saved articles reach the budget of `30` (or when the candidate entries run out). A one-second delay is kept between article downloads.

The summariser then runs on the pending `.txt` files as usual. If a feed or page fails, the error is logged and the other feeds continue; an unsuccessful URL is not marked as processed, so it can be retried while it still appears in the feed. Duplicate same-day content from the same source is saved only once. Fetched `.txt` files, the URL memory and the published JSON are all committed back to the repository, so pending articles survive between runs.

The fetch step runs without any LLM API credentials in its environment; the provider secrets are only exposed to the later summarisation step. Only `http(s)` feed and article URLs are accepted.

### Changing the feeds

Edit [uutiset/lahteet.json](uutiset/lahteet.json). Each item needs `nimi` (the source identifier written to `Lähde`, and used as the filename prefix) and `rss` (an RSS or Atom URL):

```json
[
  { "nimi": "highfikotimaa", "rss": "https://high.fi/kotimaa/rss" },
  { "nimi": "omaurheilu", "rss": "https://example.fi/urheilu/rss" }
]
```

Pushing a change to this file triggers the workflow. A wrapped `{"lahteet": [...]}` object is also accepted. To pause fetching without editing the file, set the repository variable `NAHKANEWS_FETCH` to `0`.

To let a previously fetched URL be fetched again, remove its line from `state/processed_urls.txt` (and delete the old raw article file if you want a fresh copy). Removing only the `.txt` file is not enough because the URL stays remembered.

## Adding articles

Automatic fetching is the default, but you can still add an article manually. Put one UTF-8 `.txt` file directly in `uutiset/` (not in a subfolder) and push it to `main`. A file named like `2026-07-22-kotimaa-esimerkki.txt` is easy to spot later.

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
- `Lähde` values `kotimaa`, `etelasavo` and `keskisuomi` are displayed as **Kotimaa**, **Etelä-Savo** and **Keski-Suomi**. The fetched `highfi…` names map to their categories (`highfipolitiikka` → **Politiikka**, `highfitiede` → **Tiede**, and so on). Other values are shown as-is, with `highfi` removed.
- The optional manual workflow date (`YYYY-MM-DD`) limits summarisation to files whose `Päivä` matches or whose filename contains that date. In that dated mode the RSS fetch step is skipped, so it only works on existing files.
- Up to 30 pending files are processed per run, newest first. The rest stay pending for the next run.

### What happens on a run

1. Tests run, then the RSS fetch step creates or skips `uutiset/*.txt` files as described above.
2. Pending articles — fetched or manually added — are grouped with the same greedy headline-plus-first-200-characters comparison as the original script.
3. For each group, the model writes an `OTSIKKO:` / `TIIVISTELMÄ:` pair. Then it classifies tone (`UUTINEN`, `ANALYYSI` or `MIELIPIDE`), suggests Wikipedia keywords, extracts up to five claims, turns them into search queries, looks them up on DuckDuckGo and writes a short source comparison.
4. A new JSON story is added, `site/data/index.json` is rebuilt, and the source filenames are marked in `state/processed.json`.
5. `python -m pipeline.blog` compiles Markdown blog posts into `site/data/blog.json`.
6. The workflow validates the site, commits fetched articles and generated data to the same branch, then uploads `site/` to GitHub Pages.

If the summary call fails for a group, the provider pool tries the next configured provider. A group that still cannot be summarised is left unprocessed and retried on a later run; successfully published groups are still kept. Search/Wikipedia outages degrade their individual sections gracefully rather than blocking publication. If all providers fail (or the summary step fails for another reason), the workflow still compiles the blog, commits fetched articles and the URL memory, deploys the existing site, and marks the run failed at the end so the problem is visible and the pending articles are kept. If **no** new stories exist, the pipeline only checks/rebuilds the index if needed, so a scheduled run does not create empty commits.

The workflow (fetch + summarise + deploy) starts on:

- a push to `main` touching `uutiset/`, `blogi/`, the pipeline, tests, the validator, workflow file or front-end source;
- an hourly Cloudflare Worker Cron Trigger that calls the GitHub `workflow_dispatch` API (source and setup notes in [`tools/hourly_trigger/`](tools/hourly_trigger/));
- a manual **Run workflow**.

Commits made by the workflow's own `github-actions[bot]` identity do not re-trigger it (guarded by the job condition, `[skip ci]` and the path filter).

The hourly trigger is a Cloudflare Worker Cron Trigger (`0 * * * *`, UTC). It is used because GitHub's own `schedule` events proved unreliable: hourly runs were frequently delayed or dropped, leaving gaps of 3–7 hours. The Worker uses Cloudflare's Workers Free plan and stores its GitHub token only as an encrypted Worker secret. Do not add GitHub's `schedule` back alongside it, or an hour can run twice. To change the frequency, edit the cron in `tools/hourly_trigger/wrangler.toml` and redeploy the Worker. Every run where new articles are found consumes credit or quota from the provider that answers; a run with no new articles makes no model calls. Fetched URLs and pending filenames are remembered, so an article is not fetched or summarised twice.

### Re-running, editing and removing stories

- **Editing a source article does not regenerate it.** Processed files are tracked by filename in `state/processed.json` and also by `source_files` in the published JSON.
- To reprocess an article: delete its generated `site/data/articles/<id>.json` (find `<id>` via `site/data/index.json`), remove its filename from `state/processed.json`, commit, then run the workflow manually. The index is rebuilt automatically.
- To delete a published story: delete its JSON file from `site/data/articles/` and rebuild the index by running the workflow (or `python -m pipeline --rebuild-index` locally). You can also remove its raw `.txt` file from `uutiset/`. Its source filename stays in the processed state unless you remove it, and its source URL stays in `state/processed_urls.txt` unless you remove that too.
- Fetched articles use the same reprocessing steps. To fetch one again, see [Changing the feeds](#changing-the-feeds).
- Do not hand-edit files under `site/data/` unless you also intend to maintain them; the next run can overwrite the index and generated story files.

## Writing blog posts

The blog lives at `/blogi` and starts with an empty state. To publish a post, add a Markdown file to [`blogi/`](blogi/) and commit it to `main`. The workflow rebuilds `site/data/blog.json` and deploys the site automatically. The file [`blogi/_pohja.md`](blogi/_pohja.md) is a copyable template; files whose names start with `_` or `.` are never published.

Use a lowercase filename with a date prefix, for example `2026-12-18-ensimmainen-kirjoitus.md`. The date is read from the filename unless the front matter has a `date:` line. The title and body are required:

```markdown
---
title: Ensimmäinen kirjoitus
excerpt: Lyhyt kuvaus, joka näkyy blogin etusivulla.
---

Tämä on ensimmäinen kappale.

## Aloitus

Voit käyttää **lihavointia**, *kursiivia*, `koodia` ja [linkkejä](https://example.fi).

- Ensimmäinen kohta
- Toinen kohta

> Lainaus erottuu leipätekstistä.
```

Front matter fields:

- `title` — required; shown as the post title.
- `date: YYYY-MM-DD` — optional when the filename starts with the date.
- `excerpt` — optional; a short summary for the blog list. If omitted, one is derived from the first text.
- `draft: true` — optional; hides the post while you are still writing it.
- Posts dated in the future stay hidden until that date (Europe/Helsinki) and appear on the first workflow run of the day.

Supported Markdown: headings with `#`/`##`/`###` (rendered as page subheadings), paragraphs and line breaks, **bold**, *italic*, inline code, fenced code blocks, ordered/unordered lists, blockquotes, horizontal rules and `http(s)` links. Raw HTML is escaped, so scripts or embedded HTML are not passed through. Images are not part of the renderer; link to an external image/page instead.

The slug is the filename without `.md`. It may contain only lowercase letters `a–z`, digits and hyphens. Malformed posts stop the workflow with a clear error in the **Rakenna blogi** step. Edit a file and push again to update a published post.

The compiled format is:

```json
{
  "version": 1,
  "generated_at": "2026-12-18T08:00:00Z",
  "count": 1,
  "posts": [
    {
      "slug": "2026-12-18-ensimmainen-kirjoitus",
      "title": "Ensimmäinen kirjoitus",
      "date": "2026-12-18",
      "excerpt": "Lyhyt kuvaus, joka näkyy blogin etusivulla.",
      "reading_time_minutes": 1,
      "html": "<p>Tämä on ensimmäinen kappale.</p>"
    }
  ]
}
```

The blog page fetches `data/blog.json` only when a visitor opens `/blogi` or a post, so the news front page stays light.

## Daily quiz

The page at `/visailu` shows **Päivän visailu**: a short AI-written recap of the day and ten multiple-choice questions, one from each selected article. It is generated after the summaries by `python -m pipeline.quiz` and saved to `site/data/quiz.json`, so the visitor's browser only fetches a static JSON file.

The quiz uses Google's Gemini API through the existing `GEMINI_API_KEY` secret. The default model is `gemini-3.5-flash-lite`; one or two small requests per day are enough. Article selection happens before the request: today's articles are ranked by how many original sources cover them (then by the number of extracted claims) and sampled from a small top pool per category. If today has fewer articles than the quiz needs, the previous day's articles can fill the gap. Every quiz response is checked for ten distinct article IDs, four distinct options and an in-range answer before it can be published. If the quiz step fails, the news site still deploys.

### Tweaking the quiz

All the usual knobs live in [`pipeline/quiz_config.json`](pipeline/quiz_config.json), so no code changes are needed:

| Setting | Default | What it controls |
| --- | --- | --- |
| `question_count` | `10` | Number of questions and selected articles |
| `options_per_question` | `4` | Number of multiple-choice options |
| `category_quotas` | `kotimaa: 4, ulkomaat: 3, viihde: 2, tiede: 1` | How many questions each topic group gets. The numbers **must sum to `question_count`**. |
| `category_groups` | Domestic, foreign, entertainment and science groups | Which article categories belong to each topic group |
| `selection_spread` | `2` | Higher values sample from a wider pool of relevant articles |
| `fallback_days` | `1` | How many previous days may be used if today's pool is short |
| `publish_after_hour` | `18` | The quiz is generated on the first hourly run after this hour (Europe/Helsinki) |
| `timezone` | `Europe/Helsinki` | Timezone used for the daily publication check |
| `model`, `api_base`, `temperature` | Google Gemini defaults | Model, Google endpoint and question-writing temperature |

The output date and `config_hash` are stored in the quiz JSON. Editing the config therefore makes the next hourly run regenerate that day's quiz; otherwise the generated quiz is reused until the date changes. To regenerate immediately from a checkout with `GEMINI_API_KEY` set (for example locally or in a manual workflow debug run):

```bash
python -m pipeline.quiz --force
```

The prompt and validation rules are in [`pipeline/quiz.py`](pipeline/quiz.py). The quiz is deliberately built as data first: the front end at `site/assets/app.js` shows one question at a time, shows feedback and a source link after each answer, and finishes with a 10-question review.

## Demo content

The 12 initial stories are condensed from the earlier local `output/` HTML archive in `Verkkosivu`. They use July 2026 dates, have no original article body stored (the older HTML archive did not preserve it), and their fact-check result lists are intentionally empty rather than filled with unverifiable search links. Opening a source card explains that the full text is not stored.

`tools/seed_demo.py` recreates these files. They are not a fresh AI run and are not required by the application.

To start with an empty archive:

1. Delete the JSON files in `site/data/articles/` and `site/data/index.json`.
2. Leave `state/processed.json` with `"processed": {}`. Keep `state/processed_urls.txt` if you do not want already fetched URLs to be downloaded again; delete it to start fetching from scratch.
3. Commit and run the workflow (or `python -m pipeline --rebuild-index` locally for an empty index). With fetching enabled and an API key configured, the same run starts filling the archive with current articles. Set `NAHKANEWS_FETCH=0` first if you want to stay empty.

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

# Preview the static site with clean-URL fallback
python tools/dev_server.py --port 8765
# open http://127.0.0.1:8765/blogi
```

Try fetching locally into a temporary folder (no API key needed):

```powershell
python -m pipeline.fetcher --articles shots/test-uutiset --feeds-file uutiset/lahteet.json --url-state shots/test-urls.txt --max-new 2 --max-per-feed 3 --delay 0
```

The first run saves at most two articles. Because pending files reserve the fetch budget, delete `shots/test-uutiset/` and `shots/test-urls.txt` before repeating this small experiment.

Try the real pipeline locally without committing results:

```powershell
$env:DEEPSEEK_API_KEY = "your-key-here"
python -m pipeline --fetch --date 2026-07-22 --articles uutiset --site site
```

`--fetch` first runs the RSS fetcher, then summarises. The pipeline writes raw `.txt` files, URL memory and JSON just as the Action would. Work in a branch or point `--site` (and fetcher arguments) at a temporary folder if you want to experiment.

Useful commands:

| Command | What it does |
| --- | --- |
| `python -m pipeline.fetcher` | Fetch new RSS articles into `uutiset/` without summarising |
| `python -m pipeline.fetcher --max-new 2 --delay 0 --articles shots/test-uutiset --feeds-file uutiset/lahteet.json --url-state shots/test-urls.txt` | Small fetch test into a temporary folder (first run only while those files are pending) |
| `python -m pipeline --fetch` | Fetch first, then process all pending articles |
| `python -m pipeline` | Process all pending articles, or explain that there are none |
| `python -m pipeline --date 2026-07-22` | Limit to one date |
| `python -m pipeline --rebuild-index` | Rebuild `data/index.json` from article JSON files, without LLM calls |
| `python -m pipeline.blog` | Rebuild `site/data/blog.json` from `blogi/*.md` |
| `python scripts/validate_site.py` | Check JSON contract, local assets and accidental key leaks |
| `node tools/browser_smoke.mjs` | Optional headless-Chrome smoke test (start the local server first); writes screenshots and a report to `shots/` |

### Tests

- `tests/test_processor.py` covers input parsing, LLM-response parsing, grouping, deduplication, date filtering, idempotence, failure handling and disabled search.
- `tests/test_client.py` covers the sliding-window rate limiter, the OpenAI-compatible client against a local mock HTTP server, DeepSeek thinking-mode switching, failure classification, and Wikipedia filtering without external network access.
- `tests/test_llm_pool.py` covers provider discovery from secrets, ordering, quota/rate-limit failover, using the next provider for later calls, and exhaustion without retry storms.
- `tests/test_fetcher.py` covers feed-list validation, round-robin fetching, text-file format, URL memory, duplicate handling, rejection filters, retry behaviour and feed failures using fake HTTP sessions and RSS feeds — no external network.
- `tests/test_blog.py` covers front-matter parsing, the safe Markdown renderer, draft/future handling, sorting, empty blog data and stable rebuilds.
- `tools/browser_smoke.mjs` drives headless Chrome over the DevTools protocol. It checks the home feed, search, category filter, sort, load-more, theme persistence, article view, source accordions, fact-check details, local bookmarks, link copying, info/404 routes, mobile layout at 360–390 px, intermediate widths and horizontal overflow. Screenshots are written to the ignored `shots/` folder. Set `CHROME_PATH` if Chrome is not at its default location and `SITE_URL` if the server is not on `http://127.0.0.1:8765/`.

## Project layout

```text
.github/workflows/pages.yml   test → fetch RSS → build blog → summarise → validate → commit → deploy
pipeline/
  __main__.py                 python -m pipeline
  fetcher.py                  RSS fetch, trafilatura extraction, URL memory
  blog.py                     Markdown -> safe HTML -> site/data/blog.json
  client.py                   OpenAI-compatible HTTP client + sliding-window limiter
  llm_pool.py                 ordered API-key/provider pool with automatic failover
  processor.py                parsing, grouping, analysis, JSON persistence
  prompts.py                  Finnish/English prompts from the original script
  research.py                 DuckDuckGo wrapper + MediaWiki API lookup
  settings.py                 environment configuration, defaults and limits
tests/                        unittest suites; no network
blogi/_pohja.md               copyable blog-post template (underscore = ignored)
blogi/                        published blog posts as YYYY-MM-DD-topic.md
tools/
  seed_demo.py                recreate the 12 demo stories
  browser_smoke.mjs           optional local browser test
  dev_server.py               local preview with History API fallback
scripts/validate_site.py      CI gate for data, assets and secret patterns
uutiset/lahteet.json          RSS source list (the ten high.fi category feeds)
uutiset/                      fetched and manually added *.txt articles
state/processed.json          filenames already handled
state/processed_urls.txt      URLs already fetched (created on first fetch)
site/                         the complete static website (deployed as-is)
  index.html
  404.html
  assets/                     styles.css, app.js, favicon.svg (no frameworks)
  data/index.json             lightweight feed index
  data/blog.json              compiled blog list and post HTML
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

- **Rotate the old API key.** The original Python file contains a hard-coded NVIDIA key. It is not included here and must not be committed. Revoke it in your NVIDIA account and create a new key, then store the new one only as a local environment variable if you use that provider.
- `scripts/validate_site.py` blocks common leaked-key patterns in the repository. `.env` and browser-test output are ignored.
- The workflow has `contents: write` so it can commit fetched articles, generated JSON and state files, plus Pages permissions. The RSS fetch step runs in its own process and receives no LLM provider secrets; they are exposed only to the summarisation step. If `main` is protected, allow GitHub Actions to bypass the rule or adapt the workflow to open a pull request.
- RSS feeds and fetched pages are external, untrusted content. Only `http(s)` URLs from the configured feed list are requested. Extraction filters reject common paywall/dynamic stubs, but a publisher can still return unexpected or malicious content; nothing from those pages is rendered as HTML by the site.
- Everything in the article files is untrusted input. Prompts may be affected by prompt injection in article text, so treat generated summaries as leads, not facts. The front end inserts dynamic text with `textContent`, not HTML, and only allows `http(s)` links with `noopener noreferrer`.
- Blog post HTML is generated at build time by the repository's own Markdown renderer. Text and raw HTML are escaped, links are limited to `http(s)`, and the validator rejects scripts, iframes, event-handler attributes and unsafe blog link URLs before deployment.
- The fact-check section is explicitly a machine-generated comparison, not a verdict. AI can summarise incorrectly, merge claims or omit context. Read the original linked reporting before relying on or sharing a detail.
- No visitor data is sent anywhere by the site itself. Bookmarks and theme preference stay in `localStorage`; the site has no backend, cookies or analytics.
- DuckDuckGo can rate-limit or change its HTML without notice. If search fails, stories still publish with an explanatory fact-check note.

## Troubleshooting

| Symptom | Likely fix |
| --- | --- |
| Workflow fails with `Get Pages site failed` | Enable **Settings → Pages → Source: GitHub Actions**, then re-run the job |
| `LLM API -avain puuttuu` | Add at least one provider secret from [Using several LLM providers](#using-several-llm-providers), or make sure there really are pending articles |
| `LLM API -virhe (HTTP 401)` or `(HTTP 403)` | That provider's key is invalid or lacks access. The pool skips it for this run; replace the secret with a current key |
| `LLM API -virhe (HTTP 402)` | The provider account is out of credit. Because this is not a daily-quota signal, the pool does not silently switch providers; top up the account or fix its billing |
| `LLM-pooli: kaikki API-avaimet ovat käytössä loppuun` | Every configured provider failed or hit its quota. Check the preceding `LLM-pooli:` lines, add another provider key, or lower `NAHKANEWS_MAX_ARTICLES` / raise the schedule interval |
| Blogi-step fails with a filename error | Use a lowercase slug such as `2026-12-18-aihe.md`; files starting with `_` are templates and skipped |
| No new articles were fetched | Check the **Hae uudet artikkelit RSS-lähteistä** step log. A URL is skipped when it is in `state/processed_urls.txt`; feeds may have no new items; `NAHKANEWS_FETCH=0` disables fetching. Remove an URL from the memory file to allow a retry. |
| Fetch fails with a feed-list error | Check that `uutiset/lahteet.json` is valid JSON with `nimi` and an `http(s)` `rss` for every source |
| Fetched page was rejected | Pages under 250 characters, paywall/dynamic stubs, non-HTML pages and extraction failures are skipped. The URL is not remembered, so it is retried while it remains in the feed. |
| A new manual file was ignored | It must be a `.txt` directly in `uutiset/` with a non-empty `Otsikko:` header and body; its filename must not already be in `state/processed.json` |
| No new commit after an hourly run | That is expected when there are no pending articles or data changes |
| `git push` rejected | Branch protection or a concurrent push; allow the Actions bot or pull/rebase manually and re-run |
| Hourly runs stopped | Check the Cloudflare Worker `nahkanews-hourly-trigger` cron trigger and its `GITHUB_TRIGGER_TOKEN` secret; the workflow can always be started manually |
| Everything grouped into too few stories | Raise `NAHKANEWS_SIMILARITY_THRESHOLD` (for example to `0.60`) |
| A source link looks long | Fetched articles keep the RSS item's `high.fi` redirect link; the browser follows it to the publisher. Manually added files store their own `Linkki:` value. |
| The summary queue grows | `NAHKANEWS_FETCH_MAX_NEW` is higher than `NAHKANEWS_MAX_ARTICLES`, or the API is failing. Pending files reserve fetch budget, but a lower summary limit still processes fewer than the budget per run. Keep both at the same value (this repository uses 60) and check the summary step log. |

## Design notes

- **Light by construction:** no React/Vue, no CSS framework, no web fonts, no photos or icon fonts. One HTML file, one CSS file, one ES module and a tiny local SVG favicon; feed cards are rendered only as far as needed (9 per page). System font stacks give the editorial look without network requests. The heavier RSS/HTML-extraction libraries run only in GitHub Actions, never in the browser bundle.
- **Clean URLs:** real paths such as `/juttu/<id>`, `/blogi/<slug>`, `/tallennetut` and `/tietoa` use the History API. GitHub Pages serves `site/404.html` for direct deep links; it is a copy of `index.html`, so the app renders the right view. Old `#/…` links are redirected to the clean path.
- **Resilience:** the feed loads first; if a story is missing, the site shows a 404 view. The home view keeps your filters/page when you open a story and restores your scroll position when you come back.
- **Finnish-first:** copy, labels and prompts are Finnish. The prompts are in [`pipeline/prompts.py`](pipeline/prompts.py), so another language edition can be made by translating them and the strings in [`site/index.html`](site/index.html) and [`site/assets/app.js`](site/assets/app.js).
