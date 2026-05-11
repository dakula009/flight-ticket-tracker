import pytest
from flight_tracker.extractor import Candidate, Layover
from flight_tracker.queries import DatePair
from flight_tracker.combine import rank_pairs, build_options, best_candidate, candidate_to_leg

CONFIG = {
    "outbound": {"origin": "SFO", "destinations": ["CKG", "WUH"]},
    "return": {"origin": "CKG", "destination": "SFO"},
}


def make_c(price, dest="CKG"):
    return Candidate(
        price_usd=price,
        airlines=["Test"],
        dep_airport="SFO",
        dep_time="10:00 AM",
        arr_airport=dest,
        arr_time="6:00 PM",
        arr_day_offset=1,
        duration_minutes=900,
        num_stops=1,
        layovers=[Layover("HKG", 90)],
        raw_aria="",
    )


# ---------------------------------------------------------------------------
# best_candidate tests
# ---------------------------------------------------------------------------

def test_best_candidate_picks_cheapest():
    candidates = [make_c(900), make_c(800), make_c(1000)]
    result = best_candidate(candidates)
    assert result is not None
    assert result.price_usd == 800


def test_best_candidate_empty():
    result = best_candidate([])
    assert result is None


# ---------------------------------------------------------------------------
# build_options tests
# ---------------------------------------------------------------------------

def test_open_jaw_wins():
    """RT=900, open_jaw_via_CKG=400+500=900, open_jaw_via_WUH=350+500=850 → best=850."""
    pair = DatePair(dep="2026-07-01", ret="2026-07-21")
    rt_candidates = [make_c(900)]
    outbound_candidates = {
        "CKG": [make_c(400, dest="CKG")],
        "WUH": [make_c(350, dest="WUH")],
    }
    return_candidates = [make_c(500, dest="SFO")]

    options = build_options(pair, rt_candidates, outbound_candidates, return_candidates)

    assert options["round_trip"] is not None
    assert options["round_trip"].total_price == 900

    assert options["open_jaw_via_CKG"] is not None
    assert options["open_jaw_via_CKG"].total_price == 900  # 400+500

    assert options["open_jaw_via_WUH"] is not None
    assert options["open_jaw_via_WUH"].total_price == 850  # 350+500

    # Cheapest is open_jaw_via_WUH
    available = [(shape, opt) for shape, opt in options.items() if opt is not None]
    best_shape, best_opt = min(available, key=lambda x: x[1].total_price)
    assert best_opt.total_price == 850
    assert best_shape == "open_jaw_via_WUH"


def test_rt_wins():
    """RT=700, open_jaw_via_CKG=400+400=800 → best=700, shape='round_trip'."""
    pair = DatePair(dep="2026-07-01", ret="2026-07-21")
    rt_candidates = [make_c(700)]
    outbound_candidates = {
        "CKG": [make_c(400, dest="CKG")],
        "WUH": [],
    }
    return_candidates = [make_c(400, dest="SFO")]

    options = build_options(pair, rt_candidates, outbound_candidates, return_candidates)

    assert options["round_trip"] is not None
    assert options["round_trip"].total_price == 700

    assert options["open_jaw_via_CKG"] is not None
    assert options["open_jaw_via_CKG"].total_price == 800

    assert options["open_jaw_via_WUH"] is None  # no WUH outbound candidates

    available = [(shape, opt) for shape, opt in options.items() if opt is not None]
    best_shape, best_opt = min(available, key=lambda x: x[1].total_price)
    assert best_opt.total_price == 700
    assert best_shape == "round_trip"


def test_missing_return_nulls_open_jaw():
    """No return candidates → open_jaw shapes are None, RT wins."""
    pair = DatePair(dep="2026-07-01", ret="2026-07-21")
    rt_candidates = [make_c(900)]
    outbound_candidates = {
        "CKG": [make_c(400, dest="CKG")],
        "WUH": [make_c(350, dest="WUH")],
    }
    return_candidates = []  # no return flights

    options = build_options(pair, rt_candidates, outbound_candidates, return_candidates)

    assert options["round_trip"] is not None
    assert options["open_jaw_via_CKG"] is None
    assert options["open_jaw_via_WUH"] is None

    available = [(shape, opt) for shape, opt in options.items() if opt is not None]
    best_shape, best_opt = min(available, key=lambda x: x[1].total_price)
    assert best_shape == "round_trip"
    assert best_opt.total_price == 900


def test_all_options_recorded():
    """Options dict has round_trip plus one open_jaw key per destination, even when None."""
    pair = DatePair(dep="2026-07-01", ret="2026-07-21")
    options = build_options(pair, [], {"CKG": [], "WUH": []}, [])

    assert "round_trip" in options
    assert "open_jaw_via_CKG" in options
    assert "open_jaw_via_WUH" in options


def test_third_destination_pvg_can_win():
    """A third outbound destination (PVG) is included and wins when cheapest."""
    pair = DatePair(dep="2026-07-01", ret="2026-07-21")
    outbound_candidates = {
        "CKG": [make_c(400, dest="CKG")],
        "WUH": [make_c(380, dest="WUH")],
        "PVG": [make_c(300, dest="PVG")],  # cheapest outbound
    }
    return_candidates = [make_c(500, dest="SFO")]

    options = build_options(pair, [make_c(900)], outbound_candidates, return_candidates)

    assert "open_jaw_via_PVG" in options
    assert options["open_jaw_via_PVG"] is not None
    assert options["open_jaw_via_PVG"].total_price == 800  # 300+500

    available = [(shape, opt) for shape, opt in options.items() if opt is not None]
    best_shape, best_opt = min(available, key=lambda x: x[1].total_price)
    assert best_shape == "open_jaw_via_PVG"
    assert best_opt.total_price == 800


# ---------------------------------------------------------------------------
# rank_pairs tests
# ---------------------------------------------------------------------------

def _make_results_for_pair(pair, rt_price, ckg_price, wuh_price, ret_price):
    """Build a results dict for a single DatePair."""
    results = {}
    if rt_price is not None:
        results[("round_trip", "SFO", "CKG", pair.dep, pair.ret)] = [make_c(rt_price)]
    if ckg_price is not None:
        results[("one_way", "SFO", "CKG", pair.dep, None)] = [make_c(ckg_price, dest="CKG")]
    if wuh_price is not None:
        results[("one_way", "SFO", "WUH", pair.dep, None)] = [make_c(wuh_price, dest="WUH")]
    if ret_price is not None:
        results[("one_way", "CKG", "SFO", pair.ret, None)] = [make_c(ret_price, dest="SFO")]
    return results


def test_ranking_sorts_ascending():
    """Multiple pairs are ranked by best_price ascending."""
    pair_a = DatePair(dep="2026-07-01", ret="2026-07-21")
    pair_b = DatePair(dep="2026-07-02", ret="2026-07-22")
    pair_c = DatePair(dep="2026-07-03", ret="2026-07-23")

    results = {}
    results.update(_make_results_for_pair(pair_a, rt_price=1200, ckg_price=None, wuh_price=None, ret_price=None))
    results.update(_make_results_for_pair(pair_b, rt_price=800, ckg_price=None, wuh_price=None, ret_price=None))
    results.update(_make_results_for_pair(pair_c, rt_price=1000, ckg_price=None, wuh_price=None, ret_price=None))

    ranked = rank_pairs([pair_a, pair_b, pair_c], results, CONFIG, top_n=10)

    assert len(ranked) == 3
    prices = [rp.best_price for rp in ranked]
    assert prices == sorted(prices)
    assert prices[0] == 800


def test_top_n_limits():
    """With 5 pairs and top_n=3, returns only 3 results."""
    pairs = [DatePair(dep=f"2026-07-0{i}", ret=f"2026-07-2{i}") for i in range(1, 6)]
    results = {}
    for i, pair in enumerate(pairs):
        results.update(_make_results_for_pair(pair, rt_price=1000 + i * 100, ckg_price=None, wuh_price=None, ret_price=None))

    ranked = rank_pairs(pairs, results, CONFIG, top_n=3)

    assert len(ranked) == 3
