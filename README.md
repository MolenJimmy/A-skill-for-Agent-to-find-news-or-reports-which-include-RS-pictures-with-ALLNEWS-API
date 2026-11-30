# remote-sensing-news

An agent skill for finding news articles whose illustrations are **remote-sensing imagery** (satellite / nadir sensor views) or **geo-locatable imagery** (aerial / oblique / street-level photos with position clues), fetched through the [ALLNewsAPI](https://allnewsapi.com) paid Search endpoint, verified in two screening passes, and archived as full text + all qualifying images.

Designed to be driven by an AI coding agent (e.g. Claude Code / Trae / Cursor): the agent reads `SKILL.md`, runs the bundled fetch script one API call at a time, and makes the screening / image-verification decisions itself.

## What it does

Given a date range, the pipeline runs day by day (each day fully closes before the next one starts):

1. **Fetch (full-day sweep)** — pulls the *entire* article index of each day page by page (20 articles per request) into a JSONL cache. No keyword pre-filtering by default, so candidates whose signal words appear only in the body text are never missed.
2. **Text screening** — a STRONG / NEGATIVE keyword pass over title + description + content ranks candidates by location-entity count and signal strength. (Multilingual signal words: English, German, French, Spanish, Portuguese, Russian, Turkish, Italian, Romanian, Polish, Dutch…)
3. **Article-page verification** — for every surviving candidate, the original article page is fetched and **all embedded images** (not just the API main image) are extracted: `<img>`, lazy-load attrs, `og:image`, `<source srcset>`, with ads / logos / recommendation-card images filtered out.
4. **Image verification** — downloaded images are judged by the agent into two categories:
   - **Category A — strict remote sensing**: near-nadir, sensor-like texture, street-block scale or larger;
   - **Category B — geo-locatable imagery**: oblique aerial / elevated / street-level shots with identifiable landmarks, signs, road patterns.
5. **Save** — every qualifying image of a hit article is archived at original resolution, sorted into `遥感影像新闻/` (RS imagery) and `地理影像新闻/` (geo imagery) folders by publish date, with a per-image provenance list in `article.md`.

## Key design points

- **Budget-aware**: 5000 requests/day on the Starter plan; every request is logged to a budget ledger, and the script reports `requests_used_today` / `requests_remaining_today`.
- **Page-level ledger**: every fetched `(query, date-range, page)` tuple is recorded; resuming an interrupted day on another day replays only the *missing* pages — zero duplicate spend.
- **Append-dedup cache**: articles are deduplicated by URL on append, so re-runs never re-pay for already-cached pages or articles.
- **Early-stop / degradation**: keyword sub-queries and partial sweeps are used only when the budget runs low; hard-measured API quirks (bare-date trap, broken `content` search, ignored `domain` parameter, 20-item cap, 400 on `q` > 100 chars) are documented in `SKILL.md` and handled or avoided by the script.
- **No hardcoded secrets**: the API key is read from the `ALLNEWSAPI_API_KEY` environment variable or a local key file — never printed, never committed.

## Setup

Requirements: Python 3.10+ (stdlib only, no third-party packages).

1. Get an ALLNewsAPI key (pagination / full text requires a paid plan).
2. Provide the key in either way:
   - `set ALLNEWSAPI_API_KEY=YOUR_KEY` (recommended), or
   - put the key in a local file `allnewsapi_api_key.txt` next to your working directory.
3. **First use: detect your key tier** —
   ```bash
   python scripts/probe_key_tier.py
   ```
   This spends 2–3 requests and writes `data/allnewsapi_limits.json` (per-request item cap, pagination availability, full-text availability). The fetch script reads that file automatically: it refuses `--page > 1` on keys without pagination and caps `--max` to the tier limit, so you never waste requests discovering limits the hard way. Re-run the probe whenever you switch keys.
4. Optional environment variables to relocate files: `ALLNEWSAPI_KEY_FILE`, `ALLNEWSAPI_BUDGET_LOG`, `ALLNEWSAPI_LIMITS_FILE` (or the corresponding CLI flags).

All paths (cache, output, ledgers) are **relative to your working directory**:

```
<workdir>/
├── allnewsapi_api_key.txt      # local key file (never commit this)
├── data/
│   ├── allnewsapi_limits.json  # detected key-tier limits (from probe_key_tier.py)
│   ├── api_budget.jsonl        # budget log (keep — deletes would break usage counting)
│   └── rs_cache/               # per-day full sweep caches + .ledger.json page ledgers
└── rs_news/
    └── <YYYY-MM-DD>/
        ├── 遥感影像新闻/        # category A hits (strict RS imagery)
        └── 地理影像新闻/        # category B hits (geo-locatable imagery)
```

## Usage

Fetch page 1 of a full-day sweep:

```bash
python scripts/fetch_allnews_paid.py \
  --start 2026-11-01 --end 2026-11-01 \
  --query "" \
  --output data/rs_cache/2026-11-01_fullday.jsonl
```

Then continue with `--page 2`, `--page 3`, … until the JSON output reports `"nextPage": null`. The agent follows the screening / verification / archiving workflow in [SKILL.md](SKILL.md) — that file is the actual skill "program"; the script is only the fetch primitive.

Useful flags: `--max` (1–20, plan cap is 20), `--category`, `--key-file`, `--budget-log`, `--timeout`, `--retries`.

## Installing as an agent skill

Copy this folder into your agent's skill directory (e.g. `~/.claude/skills/remote-sensing-news/` or your IDE's equivalent) and instruct the agent: *"Use the remote-sensing-news skill to fetch news for date range X and find RS / geo-imagery articles."* The agent will pick up `SKILL.md` and run the pipeline.

## Known API limits (measured 2026-11, encoded in the script/docs)

- 5000 requests/day (Starter); >20 items per request → 403; bare dates resolve to midnight-only → expanded to full ISO day automatically.
- Content full-text keyword search is broken API-side (title/description only); `domain` filter is silently ignored; `ai_entity_type` unusable without `ai_entity_name`.
- Deep pagination caps at 500 pages (~10,000 articles per query-day).
- Typical yield of "main/embedded image is RS or geo-locatable" in a general news day is **~0.04%** — a single day producing 0–5 hits is normal; do not loosen the criteria.

## Repository layout

```
SKILL.md                      # the agent-facing workflow (the skill itself)
scripts/fetch_allnews_paid.py # one-request-at-a-time fetcher with ledger + budget log
scripts/probe_key_tier.py     # first-use key-tier detector (writes data/allnewsapi_limits.json)
references/query-themes.md    # fallback keyword sub-queries (≤100 chars each)
```

## Security note

Never commit `allnewsapi_api_key.txt` or any file containing your key. The script only ever sends the key as the `apikey` query parameter to `api.allnewsapi.com` and never prints or logs it.
