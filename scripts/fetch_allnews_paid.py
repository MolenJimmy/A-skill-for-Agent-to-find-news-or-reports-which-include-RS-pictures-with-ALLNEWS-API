#!/usr/bin/env python3
"""Fetch one page from the ALLNewsAPI paid /search endpoint, append to a cache file.

Design contract (see SKILL.md):
- One API call per invocation; the agent decides whether to fetch the next page
  (early-stop rule: stop after 2 consecutive pages with zero screening hits).
- Appends to the output JSONL, de-duplicating by article URL, so re-runs never
  re-spend requests on articles already cached.
- Logs every request to a budget log so daily usage (5000/day) can be counted.
- Never prints or exposes the API key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = "https://api.allnewsapi.com/search"
# Relative to the current working directory (workspace root). Override with
# --key-file / --budget-log or the ALLNEWSAPI_KEY_FILE / ALLNEWSAPI_BUDGET_LOG
# env vars if your layout differs.
DEFAULT_KEY_FILE = str(Path("allnewsapi_api_key.txt"))
DEFAULT_BUDGET_LOG = str(Path("data") / "api_budget.jsonl")
DEFAULT_LIMITS_FILE = str(Path("data") / "allnewsapi_limits.json")


def call_api(params: dict[str, str], timeout: float, retries: int) -> dict[str, Any]:
    url = f"{API_URL}?{urlencode(params)}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "NewsData-RSFetcher/1.0"})
    for attempt in range(retries + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            if exc.code == 429 or 500 <= exc.code < 600:
                if attempt < retries:
                    time.sleep(min(2 ** attempt, 30))
                    continue
            raise RuntimeError(f"HTTP {exc.code}: {details}") from exc
        except (URLError, TimeoutError) as exc:
            if attempt < retries:
                time.sleep(min(2 ** attempt, 30))
                continue
            raise RuntimeError(f"Request failed after {retries + 1} attempts: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError("API returned invalid JSON") from exc
    raise RuntimeError("Request failed")


def count_today(budget_log: Path) -> int:
    if not budget_log.exists():
        return 0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = 0
    for line in budget_log.read_text(encoding="utf-8").splitlines():
        try:
            if json.loads(line).get("date") == today:
                n += 1
        except json.JSONDecodeError:
            continue
    return n


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch ONE page of ALLNewsAPI paid results (append-mode cache).")
    parser.add_argument("--start", required=True, help="startDate (YYYY-MM-DD), within 1 year of history")
    parser.add_argument("--end", required=True, help="endDate (YYYY-MM-DD)")
    parser.add_argument("--query", required=True, help="q parameter; supports AND/OR/NOT/quotes, no wildcards")
    parser.add_argument("--page", type=int, default=1, help="Page number to fetch (default 1)")
    parser.add_argument("--max", type=int, default=20, choices=range(1, 21), metavar="1..20",
                        help="Articles per request; plan cap is 20 (default 20)")
    parser.add_argument("--searchin", default="title,description",
                        help="Keyword search fields. NOTE: content fulltext matching is broken API-side "
                             "(always returns 0); keep title,description. content=true still returns full text.")
    parser.add_argument("--category", help="Comma-separated categories filter, e.g. science,environment,technology,politics")
    parser.add_argument("--domain", help="BROKEN API-side (2026-11-26 measured: parameter silently ignored, "
                        "returns unfiltered results regardless of syntax). Kept for future fix detection only.")
    parser.add_argument("--output", required=True, help="Output JSONL cache file (appended, dedup by url)")
    parser.add_argument("--budget-log", default=os.environ.get("ALLNEWSAPI_BUDGET_LOG", DEFAULT_BUDGET_LOG))
    parser.add_argument("--key-file", default=os.environ.get("ALLNEWSAPI_KEY_FILE", DEFAULT_KEY_FILE))
    parser.add_argument("--limits-file", default=os.environ.get("ALLNEWSAPI_LIMITS_FILE", DEFAULT_LIMITS_FILE),
                        help="JSON produced by probe_key_tier.py; empty q value disables tier checks")
    parser.add_argument("--ignore-limits", action="store_true",
                        help="Skip tier-limit enforcement even if a limits file exists")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--retries", type=int, default=4)
    args = parser.parse_args()

    api_key = os.environ.get("ALLNEWSAPI_API_KEY") or Path(args.key_file).read_text(encoding="utf-8").strip()
    if not api_key:
        parser.error("API key is empty")

    # Tier-limit enforcement (from probe_key_tier.py output, if present).
    limits: dict[str, Any] = {}
    if not args.ignore_limits:
        limits_path = Path(args.limits_file)
        if limits_path.exists():
            try:
                limits = json.loads(limits_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                print(f"Warning: unreadable limits file {limits_path}, skipping tier checks", file=sys.stderr)
        if limits:
            tier = limits.get("tier")
            if args.page > 1 and limits.get("pagination") is False:
                print(f"Error: key tier '{tier}' has no pagination support (limits file: "
                      f"{args.limits_file}). Page >1 is not possible; run the keyword "
                      f"single-page workflow instead.", file=sys.stderr)
                return 2
            cap = limits.get("max_items") or 0
            if cap and args.max > cap:
                print(f"Note: --max {args.max} exceeds tier cap ({tier}: {cap}/request); using {cap}.",
                      file=sys.stderr)
                args.max = cap

    budget_log = Path(args.budget_log)
    budget_log.parent.mkdir(parents=True, exist_ok=True)
    used = count_today(budget_log)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Bare dates are expanded to the full UTC day: the API treats a bare date as
    # midnight of that day, so bare start=end only matches articles stamped exactly
    # 00:00:00Z (measured 164 vs 9,304 articles for 2026-11-20).
    start_param = f"{args.start}T00:00:00Z" if len(args.start) == 10 else args.start
    end_param = f"{args.end}T23:59:59Z" if len(args.end) == 10 else args.end

    # Page-level ledger: a (query, range, page) combo already fetched is never
    # re-requested, so resuming on another day costs zero extra requests.
    # Safe because the date range is closed (endDate <= today): the result set
    # and page boundaries are stable.
    ledger_path = out_path.with_suffix(out_path.suffix + ".ledger.json")
    ledger_key = json.dumps({"q": args.query, "searchin": args.searchin,
                             "category": args.category, "domain": args.domain,
                             "start": start_param,
                             "end": end_param, "page": args.page}, sort_keys=True)
    ledger: dict[str, dict] = {}
    if ledger_path.exists():
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            ledger = {}
    if ledger_key in ledger:
        info = ledger[ledger_key]
        print(json.dumps({
            "page": args.page,
            "cached_page": True,
            "fetched_at": info.get("fetched_at"),
            "articles_in_page": info.get("articles_in_page"),
            "new_articles_appended": 0,
            "totalArticles": info.get("totalArticles"),
            "nextPage": info.get("nextPage"),
            "cache_file": str(out_path.resolve()),
            "requests_used_today": used,
            "requests_remaining_today": max(0, 5000 - used),
        }, ensure_ascii=False))
        return 0

    params = {
        "apikey": api_key,
        "q": args.query,
        "startDate": start_param,
        "endDate": end_param,
        "searchin": args.searchin,
        "content": "true",
        "max": str(args.max),
        "page": str(args.page),
        "sortby": "relevance",
    }
    if args.category:
        params["category"] = args.category
    if args.domain:
        params["domain"] = args.domain

    try:
        data = call_api(params, args.timeout, args.retries)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    articles = data.get("articles") or []
    total = data.get("totalArticles")
    next_page = data.get("nextPage")

    seen: set[str] = set()
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            try:
                seen.add(json.loads(line).get("url", ""))
            except json.JSONDecodeError:
                continue

    new_count = 0
    with out_path.open("a", encoding="utf-8", newline="\n") as f:
        for art in articles:
            u = art.get("url", "")
            if u in seen:
                continue
            seen.add(u)
            f.write(json.dumps(art, ensure_ascii=False) + "\n")
            new_count += 1

    with budget_log.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "ts": datetime.now(timezone.utc).isoformat(),
            "q": args.query,
            "start": args.start,
            "end": args.end,
            "page": args.page,
        }, ensure_ascii=False) + "\n")

    ledger[ledger_key] = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "articles_in_page": len(articles),
        "totalArticles": total,
        "nextPage": next_page,
    }
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({
        "page": args.page,
        "cached_page": False,
        "articles_in_page": len(articles),
        "new_articles_appended": new_count,
        "totalArticles": total,
        "nextPage": next_page,
        "cache_file": str(out_path.resolve()),
        "requests_used_today": used + 1,
        "requests_remaining_today": max(0, 5000 - used - 1),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
