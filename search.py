#!/usr/bin/env python3
"""
search.py — CLI entry point for the flight ticket tracker.

Usage:
    python3 search.py [--config CONFIG] [--dry-run] [--limit-pairs N]
"""

import argparse
import asyncio
import dataclasses
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from flight_tracker.combine import RankedPair, rank_pairs
from flight_tracker.config import load_config
from flight_tracker.constraints import filter_candidates
from flight_tracker.extractor import Candidate
from flight_tracker.format import booking_urls_for_pair, format_summary
from flight_tracker.history import (
    append_sweep,
    get_all_time_low,
    load_history,
    update_all_time_low,
)
from flight_tracker.queries import DatePair, ScrapeQuery, build_date_pairs, build_query_plan
from flight_tracker.scraper import scrape_query


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _winning_airline(rp: RankedPair) -> str:
    """Return 'Airline A/Airline B' for the winning leg of a ranked pair, or ''."""
    opt = rp.options.get(rp.best_shape)
    if opt is None:
        return ""
    airlines = opt.outbound.airlines if opt.outbound else []
    return "/".join(airlines) if airlines else ""


def _winning_layovers(rp: RankedPair) -> list:
    """Return [{"airport": "HKG", "minutes": 150}] for the winning outbound leg."""
    opt = rp.options.get(rp.best_shape)
    if opt is None:
        return []
    return opt.outbound.layovers if opt.outbound else []


# ---------------------------------------------------------------------------
# Dry-run helpers
# ---------------------------------------------------------------------------

def _fmt_query(q: ScrapeQuery) -> str:
    """Format a single ScrapeQuery for human-readable dry-run output."""
    route = f"{q.origin}→{q.destination}"
    if q.ret_date:
        return f"[{q.mode}] {route} {q.dep_date} {q.ret_date}"
    return f"[{q.mode}] {route} {q.dep_date}"


def run_dry(config: dict, limit_pairs: Optional[int]) -> None:
    """Print the query plan and exit."""
    pairs = build_date_pairs(config)
    all_queries = build_query_plan(config)

    if limit_pairs is not None:
        pairs = pairs[:limit_pairs]
        # Keep only queries whose dates appear in the subset of pairs
        pair_deps = {p.dep for p in pairs}
        pair_rets = {p.ret for p in pairs}
        all_queries = [
            q for q in all_queries
            if (
                # round_trip: dep_date and ret_date both in the subset
                (q.mode == "round_trip" and q.dep_date in pair_deps and q.ret_date in pair_rets)
                # one_way outbound: dep_date in the subset departure dates
                or (q.mode == "one_way" and q.dep_date in pair_deps)
                # one_way return: dep_date == a ret date in the subset
                or (q.mode == "one_way" and q.dep_date in pair_rets)
            )
        ]

    for q in all_queries:
        print(_fmt_query(q))

    print(f"\nTotal: {len(all_queries)} unique queries for {len(pairs)} date pairs")


# ---------------------------------------------------------------------------
# Async runner
# ---------------------------------------------------------------------------

async def run_all_queries(
    queries: List[ScrapeQuery],
    scraper_cfg: dict,
    history_dir: Path,
    currency: str,
    concurrency: int,
) -> List[Tuple[ScrapeQuery, List[Candidate]]]:
    """Run all queries with bounded concurrency; return list of (query, candidates)."""
    sem = asyncio.Semaphore(concurrency)

    async def run_one(query: ScrapeQuery) -> Tuple[ScrapeQuery, List[Candidate]]:
        async with sem:
            candidates = await scrape_query(query, scraper_cfg, history_dir, currency)
            return query, candidates

    tasks = [run_one(q) for q in queries]
    return await asyncio.gather(*tasks)


# ---------------------------------------------------------------------------
# Normal mode
# ---------------------------------------------------------------------------

def run_normal(config: dict, limit_pairs: Optional[int]) -> None:
    """Execute the full scrape → filter → rank → history → output pipeline."""
    # Resolve paths
    project_root = Path(__file__).parent
    output_cfg = config.get("output", {})
    history_dir = project_root / output_cfg.get("history_dir", "history")
    history_dir.mkdir(parents=True, exist_ok=True)
    price_history_path = project_root / output_cfg.get("price_history", "price_history.json")

    scraper_cfg = config.get("scraper", {})
    currency = config.get("currency", "USD")
    concurrency = scraper_cfg.get("concurrency", 2)
    constraints = config.get("constraints", {})
    max_stops = constraints.get("max_stops", 1)
    max_layover_hours = constraints.get("max_layover_hours", 6)

    # Build date pairs and queries
    all_pairs = build_date_pairs(config)
    all_queries_full = build_query_plan(config)

    if limit_pairs is not None:
        pairs = all_pairs[:limit_pairs]
        pair_deps = {p.dep for p in pairs}
        pair_rets = {p.ret for p in pairs}
        queries = [
            q for q in all_queries_full
            if (
                (q.mode == "round_trip" and q.dep_date in pair_deps and q.ret_date in pair_rets)
                or (q.mode == "one_way" and q.dep_date in pair_deps)
                or (q.mode == "one_way" and q.dep_date in pair_rets)
            )
        ]
    else:
        pairs = all_pairs
        queries = all_queries_full

    timestamp_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    print(f"Running {len(queries)} queries for {len(pairs)} date pairs …", flush=True)

    # Run all queries concurrently
    raw_results: List[Tuple[ScrapeQuery, List[Candidate]]] = asyncio.run(
        run_all_queries(queries, scraper_cfg, history_dir, currency, concurrency)
    )

    # Filter and build the results dict
    results: Dict[tuple, List[Candidate]] = {}
    successful_queries = 0
    for q, candidates in raw_results:
        key = (q.mode, q.origin, q.destination, q.dep_date, q.ret_date)
        filtered = filter_candidates(candidates, max_stops, max_layover_hours)
        results[key] = filtered
        if filtered:  # consider successful only if at least one candidate passes constraints
            successful_queries += 1

    # Rank pairs
    ranked: List[RankedPair] = rank_pairs(pairs, results, config, top_n=15)

    # History: load, compute prev low, update if needed
    history = load_history(price_history_path)
    prev_all_time_low: Optional[int] = get_all_time_low(history)

    overall_best: Optional[RankedPair] = ranked[0] if ranked else None
    alert = False
    if overall_best is not None:
        new_low = update_all_time_low(history, overall_best.best_price)
        if new_low:
            alert = True

    # Build snapshot and append to history
    snapshot = {
        "timestamp": timestamp_utc,
        "ranked_pairs": [dataclasses.asdict(rp) for rp in ranked],
        "overall_best": dataclasses.asdict(overall_best) if overall_best else None,
        "total_queries": len(queries),
    }
    append_sweep(price_history_path, history, snapshot)

    # Prepare dicts for format_summary (it expects plain dicts)
    ranked_dicts = [dataclasses.asdict(rp) for rp in ranked]
    overall_best_dict = dataclasses.asdict(overall_best) if overall_best else None

    # Print human summary
    summary = format_summary(ranked_dicts, overall_best_dict, prev_all_time_low, timestamp_utc)
    print(summary)

    # Print JSON payload
    json_payload = {
        "timestamp": timestamp_utc,
        "alert": alert,
        "prev_all_time_low": prev_all_time_low,
        "overall_best": (
            {
                "dep": overall_best.dep,
                "ret": overall_best.ret,
                "best_price": overall_best.best_price,
                "best_shape": overall_best.best_shape,
                "airline": _winning_airline(overall_best),
                "layovers": _winning_layovers(overall_best),
                "booking_urls": booking_urls_for_pair(dataclasses.asdict(overall_best)),
            }
            if overall_best
            else None
        ),
        "ranked_pairs": [
            {
                "dep": rp.dep,
                "ret": rp.ret,
                "best_price": rp.best_price,
                "best_shape": rp.best_shape,
                "airline": _winning_airline(rp),
                "layovers": _winning_layovers(rp),
                "booking_urls": booking_urls_for_pair(dataclasses.asdict(rp)),
            }
            for rp in ranked
        ],
        "total_queries": len(queries),
        "successful_queries": successful_queries,
    }
    print("---JSON_OUTPUT---")
    print(json.dumps(json_payload, indent=2))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Flight ticket tracker — search Google Flights for cheapest fares.",
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="path to config.json (default: config.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the query plan and exit, no browser launched",
    )
    parser.add_argument(
        "--limit-pairs",
        metavar="N",
        type=int,
        default=None,
        help="only process the first N date pairs (for smoke testing)",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    try:
        config = load_config(config_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.dry_run:
        run_dry(config, args.limit_pairs)
    else:
        run_normal(config, args.limit_pairs)


if __name__ == "__main__":
    main()
