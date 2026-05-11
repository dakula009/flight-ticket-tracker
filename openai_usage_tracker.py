#!/usr/bin/env python3
"""Terminal tracker for OpenAI organization token usage and costs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone


API_BASE = "https://api.openai.com/v1/organization"


def unix_days_ago(days: int) -> int:
    start = datetime.now(timezone.utc) - timedelta(days=days)
    return int(start.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def fetch_json(path: str, params: dict[str, object], admin_key: str) -> dict[str, object]:
    query = urllib.parse.urlencode(params, doseq=True)
    request = urllib.request.Request(
        f"{API_BASE}{path}?{query}",
        headers={
            "Authorization": f"Bearer {admin_key}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def iter_pages(path: str, params: dict[str, object], admin_key: str):
    page = None
    while True:
        page_params = dict(params)
        if page:
            page_params["page"] = page
        payload = fetch_json(path, page_params, admin_key)
        yield payload
        if not payload.get("has_more"):
            break
        page = payload.get("next_page")
        if not page:
            break


def collect_completions(admin_key: str, days: int, bucket_width: str, group_by: list[str]):
    params: dict[str, object] = {
        "start_time": unix_days_ago(days),
        "bucket_width": bucket_width,
        "limit": 31 if bucket_width == "1d" else 168,
    }
    if group_by:
        params["group_by"] = group_by

    totals: dict[tuple[str, ...], dict[str, int]] = {}
    for page in iter_pages("/usage/completions", params, admin_key):
        for bucket in page.get("data", []):
            for result in bucket.get("results", []):
                key = tuple(str(result.get(field) or "all") for field in group_by) or ("all",)
                item = totals.setdefault(
                    key,
                    {
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cached_tokens": 0,
                        "audio_input_tokens": 0,
                        "audio_output_tokens": 0,
                        "requests": 0,
                    },
                )
                item["input_tokens"] += int(result.get("input_tokens") or 0)
                item["output_tokens"] += int(result.get("output_tokens") or 0)
                item["cached_tokens"] += int(result.get("input_cached_tokens") or 0)
                item["audio_input_tokens"] += int(result.get("input_audio_tokens") or 0)
                item["audio_output_tokens"] += int(result.get("output_audio_tokens") or 0)
                item["requests"] += int(result.get("num_model_requests") or 0)
    return totals


def collect_costs(admin_key: str, days: int):
    params: dict[str, object] = {
        "start_time": unix_days_ago(days),
        "bucket_width": "1d",
        "limit": min(days + 1, 180),
    }
    total = 0.0
    currency = "usd"
    for page in iter_pages("/costs", params, admin_key):
        for bucket in page.get("data", []):
            for result in bucket.get("results", []):
                amount = result.get("amount") or {}
                total += float(amount.get("value") or 0)
                currency = str(amount.get("currency") or currency)
    return total, currency.upper()


def format_int(value: int) -> str:
    return f"{value:,}"


def render(admin_key: str, days: int, bucket_width: str, group_by: list[str]) -> str:
    usage = collect_completions(admin_key, days, bucket_width, group_by)
    cost, currency = collect_costs(admin_key, days)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        "OpenAI API usage tracker",
        f"Updated: {now}",
        f"Window: last {days} day(s), bucket_width={bucket_width}",
        f"Cost: {cost:.4f} {currency}",
        "",
    ]

    if not usage:
        lines.append("No completions usage returned for this period.")
        return "\n".join(lines)

    if group_by:
        lines.append("group | input | output | cached | audio in | audio out | requests")
        lines.append("-" * 78)
    else:
        lines.append("input | output | cached | audio in | audio out | requests")
        lines.append("-" * 62)

    for key, item in sorted(usage.items(), key=lambda row: row[0]):
        columns = [
            format_int(item["input_tokens"]),
            format_int(item["output_tokens"]),
            format_int(item["cached_tokens"]),
            format_int(item["audio_input_tokens"]),
            format_int(item["audio_output_tokens"]),
            format_int(item["requests"]),
        ]
        if group_by:
            lines.append(" / ".join(key) + " | " + " | ".join(columns))
        else:
            lines.append(" | ".join(columns))

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Show OpenAI API token usage in the terminal.")
    parser.add_argument("--days", type=int, default=7, help="Number of days to include.")
    parser.add_argument(
        "--bucket-width",
        choices=("1m", "1h", "1d"),
        default="1d",
        help="Usage API bucket width.",
    )
    parser.add_argument(
        "--group-by",
        default="model",
        help="Comma-separated grouping fields, e.g. model,project_id,user_id,api_key_id. Use '' for none.",
    )
    parser.add_argument("--watch", type=int, default=0, help="Refresh every N seconds.")
    args = parser.parse_args()

    admin_key = os.environ.get("OPENAI_ADMIN_KEY")
    if not admin_key:
        print("Missing OPENAI_ADMIN_KEY. Export an OpenAI admin key before running this tracker.", file=sys.stderr)
        return 2

    group_by = [field for field in args.group_by.split(",") if field]

    while True:
        try:
            output = render(admin_key, args.days, args.bucket_width, group_by)
        except urllib.error.HTTPError as error:
            details = error.read().decode("utf-8", errors="replace")
            print(f"OpenAI API error {error.code}: {details}", file=sys.stderr)
            return 1
        except urllib.error.URLError as error:
            print(f"Network error: {error}", file=sys.stderr)
            return 1

        if args.watch:
            print("\033[2J\033[H", end="")
        print(output)
        if not args.watch:
            return 0
        time.sleep(args.watch)


if __name__ == "__main__":
    raise SystemExit(main())
