import pytest
from datetime import date
from flight_tracker.queries import build_date_pairs, build_query_plan, DatePair, ScrapeQuery

DEFAULT_CONFIG = {
    "outbound": {"origin": "SFO", "destinations": ["CKG", "WUH"]},
    "return": {"origin": "CKG", "destination": "SFO"},
    "departure_window": {"start": "2026-07-01", "end": "2026-07-15"},
    "trip_length_days": [20, 21, 22],
    "booking_shapes": ["round_trip", "open_jaw"],
    "passengers": 1,
    "currency": "USD",
    "constraints": {"max_stops": 1, "max_layover_hours": 6},
    "scraper": {"headless": True, "slow_mo": 0, "timeout_ms": 60000, "concurrency": 2},
    "output": {"history_dir": "history", "price_history": "price_history.json"},
}


# ---------------------------------------------------------------------------
# build_date_pairs tests
# ---------------------------------------------------------------------------

def test_date_pairs_count():
    pairs = build_date_pairs(DEFAULT_CONFIG)
    # 15 departure dates (Jul 1–Jul 15) × 3 trip lengths = 45 pairs
    assert len(pairs) == 45


def test_date_pairs_first():
    pairs = build_date_pairs(DEFAULT_CONFIG)
    # First departure date = Jul 1, first length = 20 → return = Jul 21
    assert pairs[0] == DatePair(dep="2026-07-01", ret="2026-07-21")


def test_date_pairs_last():
    pairs = build_date_pairs(DEFAULT_CONFIG)
    # Last departure date = Jul 15, last length = 22 → return = Aug 6
    assert pairs[-1] == DatePair(dep="2026-07-15", ret="2026-08-06")


# ---------------------------------------------------------------------------
# build_query_plan tests
# ---------------------------------------------------------------------------

def test_query_plan_rt_count():
    queries = build_query_plan(DEFAULT_CONFIG)
    rt = [q for q in queries if q.mode == "round_trip"]
    assert len(rt) == 45


def test_query_plan_outbound_count():
    queries = build_query_plan(DEFAULT_CONFIG)
    # one_way outbound: 15 dep dates × 2 destinations = 30
    outbound = [
        q for q in queries
        if q.mode == "one_way" and q.origin == "SFO"
    ]
    assert len(outbound) == 30


def test_query_plan_return_count():
    queries = build_query_plan(DEFAULT_CONFIG)
    # one_way return: unique ret dates — Jul 1+20=Jul21 .. Jul15+22=Aug6 → 17 unique dates
    returns = [
        q for q in queries
        if q.mode == "one_way" and q.origin == "CKG" and q.destination == "SFO"
    ]
    assert len(returns) == 17


def test_query_plan_total():
    queries = build_query_plan(DEFAULT_CONFIG)
    # 45 round-trip + 30 outbound one-way + 17 return one-way = 92
    assert len(queries) == 92


def test_query_plan_rt_first():
    queries = build_query_plan(DEFAULT_CONFIG)
    first = queries[0]
    assert first.mode == "round_trip"
    assert first.origin == "SFO"
    assert first.destination == "CKG"
    assert first.dep_date == "2026-07-01"
    assert first.ret_date == "2026-07-21"


def test_no_duplicate_queries():
    queries = build_query_plan(DEFAULT_CONFIG)
    keys = [(q.mode, q.origin, q.destination, q.dep_date, q.ret_date) for q in queries]
    assert len(keys) == len(set(keys))
