import pytest
from flight_tracker.extractor import Candidate, Layover
from flight_tracker.constraints import filter_candidates


def make_candidate(price, stops, layover_minutes_list):
    """Helper: create a Candidate with given stops and layovers."""
    layovers = [Layover("HKG", m) for m in layover_minutes_list]
    return Candidate(
        price_usd=price,
        airlines=["Test Airline"],
        dep_airport="SFO",
        dep_time="10:00 AM",
        arr_airport="CKG",
        arr_time="6:00 PM",
        arr_day_offset=1,
        duration_minutes=900,
        num_stops=stops,
        layovers=layovers,
        raw_aria="",
    )


def test_nonstop_passes():
    c = make_candidate(500, 0, [])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == [c]


def test_one_stop_short_layover_passes():
    c = make_candidate(600, 1, [90])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == [c]


def test_one_stop_long_layover_dropped():
    # Exactly 6 hours (360 min) = max_layover_hours * 60: must be strictly less, so dropped
    c = make_candidate(700, 1, [360])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == []


def test_one_stop_359min_passes():
    # 359 min < 360 min threshold — passes
    c = make_candidate(700, 1, [359])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == [c]


def test_two_stops_dropped():
    c = make_candidate(400, 2, [60, 60])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == []


def test_one_stop_450min_dropped():
    c = make_candidate(800, 1, [450])
    result = filter_candidates([c], max_stops=1, max_layover_hours=6)
    assert result == []


def test_empty_list():
    result = filter_candidates([], max_stops=1, max_layover_hours=6)
    assert result == []


def test_mixed_batch():
    # 4 candidates: 2 pass, 2 dropped
    c_nonstop = make_candidate(900, 0, [])           # passes
    c_short = make_candidate(850, 1, [90])            # passes
    c_too_many_stops = make_candidate(300, 2, [60])   # dropped: stops=2 > max=1
    c_long_layover = make_candidate(400, 1, [400])    # dropped: 400 >= 360
    result = filter_candidates(
        [c_nonstop, c_short, c_too_many_stops, c_long_layover],
        max_stops=1,
        max_layover_hours=6,
    )
    assert len(result) == 2
    assert c_nonstop in result
    assert c_short in result
