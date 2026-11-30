#!/usr/bin/env python3
"""Detect the ALLNewsAPI key tier/limits with 2-3 probe requests.

Writes the detected limits to a JSON file (default data/allnewsapi_limits.json)
so that fetch_allnews_paid.py and the agent workflow can adapt without
burning requests on trial-and-error. Probe requests are logged to the same
budget log as normal fetches.

Detected fields:
- tier: "paid-starter" (pagination + >=20 items + fulltext), "free",
  or "unknown" (unexpected API behaviour; raw messages are preserved).
- max_items: largest per-request article count confirmed by a probe.
- pagination: whether page >= 2 is accepted.
- content_fulltext: whether the content field comes back non-empty.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_URL = "https://api.allnewsapi.com/search"
DEFAULT_LIMITS_FILE = str(Path("data") / "allnewsapi_limits.json")
DEFAULT_BUDGET_LOG = str(Path("data") / "api_budget.jsonl")
DEFAULT_KEY_FILE = str(Path("allnewsapi_api_key.txt"))


def call_api(params: dict[str, str], timeout: float, retries: int) -> tuple[int, str]:
    """Return (http_status, body). HTTPError bodies are returned instead of raised."""
    url = f"{API_URL}?{urlencode(params)}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "NewsAPI-TierProbe/1.0"})
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.status, response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            # 4xx means the probe answer itself (e.g. tier limits); return it.
            if 400 <= exc.code < 500:
                return exc.code, exc.read().decode("utf-8", errors="replace")
            last_exc = RuntimeError(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:300]}")
        except (URLError, TimeoutError) as exc:
            last_exc = exc
        if attempt < retries:
            time.sleep(min(2 ** attempt, 30))
    raise RuntimeError(f"Probe request failed after {retries + 1} attempts: {last_exc}")


def probe(params: dict[str, str], timeout: float, retries: int) -> dict[str, Any]:
    status, body = call_api(params, timeout, retries)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        data = {}
    return {"status": status, "data": data, "raw": body[:500]}


def log_request(budget_log: Path, q: str, extra: str) -> None:
    with budget_log.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "ts": datetime.now(timezone.utc).isoformat(),
            "q": q,
            "probe": extra,
        }, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Detect ALLNewsAPI key tier/limits (2-3 requests).")
    parser.add_argument("--probe-date", default=(datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d"),
                        help="Date to probe against (defaults to yesterday UTC)")
    parser.add_argument("--limits-file", default=os.environ.get("ALLNEWSAPI_LIMITS_FILE", DEFAULT_LIMITS_FILE))
    parser.add_argument("--budget-log", default=os.environ.get("ALLNEWSAPI_BUDGET_LOG", DEFAULT_BUDGET_LOG))
    parser.add_argument("--key-file", default=os.environ.get("ALLNEWSAPI_KEY_FILE", DEFAULT_KEY_FILE))
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args()

    api_key = os.environ.get("ALLNEWSAPI_API_KEY") or Path(args.key_file).read_text(encoding="utf-8").strip()
    if not api_key:
        parser.error("API key is empty")

    budget_log = Path(args.budget_log)
    budget_log.parent.mkdir(parents=True, exist_ok=True)
    limits_path = Path(args.limits_file)
    limits_path.parent.mkdir(parents=True, exist_ok=True)

    day = args.probe_date
    base = {
        "apikey": api_key,
        "q": "news",  # generic term; a page must exist for any reasonable index
        "startDate": f"{day}T00:00:00Z",
        "endDate": f"{day}T23:59:59Z",
        "searchin": "title,description",
        "sortby": "relevance",
    }

    notes: list[str] = []
    tier = "unknown"
    max_items = 0
    pagination: bool | None = None
    content_fulltext: bool | None = None

    # Probe 1: paid-style request (max=20, content=true).
    p1 = probe({**base, "max": "20", "page": "1", "content": "true"}, args.timeout, args.retries)
    log_request(budget_log, base["q"], "tier_probe_max20")

    if p1["status"] == 200:
        arts = p1["data"].get("articles") or []
        max_items = 20
        content_fulltext = bool(arts and (arts[0].get("content") or "").strip())
        if not content_fulltext:
            notes.append("content=true returned no/empty content field; fulltext may be unavailable.")
        # Probe 2: pagination check.
        p2 = probe({**base, "max": "20", "page": "2", "content": "false"}, args.timeout, args.retries)
        log_request(budget_log, base["q"], "tier_probe_page2")
        if p2["status"] == 200:
            pagination = True
            tier = "paid-starter"
        else:
            pagination = False
            msg = str(p2["data"].get("message") or p2["raw"][:200])
            notes.append(f"page=2 rejected: HTTP {p2['status']} {msg}")
            tier = "paid-no-pagination"
    else:
        msg = str(p1["data"].get("message") or p1["raw"][:200])
        notes.append(f"max=20 probe rejected: HTTP {p1['status']} {msg}")
        # Probe 1b: free-style request (max=5).
        p1b = probe({**base, "max": "5", "page": "1", "content": "true"}, args.timeout, args.retries)
        log_request(budget_log, base["q"], "tier_probe_max5")
        if p1b["status"] != 200:
            msg2 = str(p1b["data"].get("message") or p1b["raw"][:200])
            notes.append(f"max=5 probe also rejected: HTTP {p1b['status']} {msg2}")
        else:
            tier = "free"
            max_items = 5
            arts = p1b["data"].get("articles") or []
            content_fulltext = bool(arts and (arts[0].get("content") or "").strip())
            # Probe 2b: confirm pagination really is blocked.
            p2b = probe({**base, "max": "5", "page": "2", "content": "false"}, args.timeout, args.retries)
            log_request(budget_log, base["q"], "tier_probe_page2_free")
            pagination = p2b["status"] == 200
            if not pagination:
                notes.append(f"page=2 rejected: HTTP {p2b['status']} "
                             f"{str(p2b['data'].get('message') or p2b['raw'][:200])}")

    limits = {
        "detected_at": datetime.now(timezone.utc).isoformat(),
        "probe_date": day,
        "tier": tier,
        "max_items": max_items,
        "pagination": pagination,
        "content_fulltext": content_fulltext,
        "requests_spent": 2 if tier == "paid-starter" else (3 if tier in ("free", "paid-no-pagination") else "2-4"),
        "notes": notes,
    }
    limits_path.write_text(json.dumps(limits, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({"limits_file": str(limits_path.resolve()), **limits}, ensure_ascii=False, indent=1))
    if tier == "free":
        print("\nWARNING: free-tier key detected (no pagination, no/limited fulltext). "
              "Full-day sweeps are NOT possible with this key; the skill will degrade "
              "to keyword mode and coverage will be partial.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
