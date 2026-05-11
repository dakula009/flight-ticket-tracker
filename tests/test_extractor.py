import json
import pytest
from pathlib import Path
from flight_tracker.extractor import parse_aria_label, Candidate

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "aria_labels.json").read_text())


def test_cathay_pacific():
    """Index 0: Cathay Pacific 1-stop via HKG."""
    result = parse_aria_label(FIXTURES[0])
    assert result is not None
    assert result.price_usd == 857
    assert result.airlines == ["Cathay Pacific"]
    assert result.num_stops == 1
    assert len(result.layovers) == 1
    assert result.layovers[0].minutes == 90  # 1 hr 30 min
    assert result.duration_minutes == 1120   # 18 hr 40 min
    assert result.arr_day_offset == 2


def test_nonstop():
    """Index 1: Nonstop China Eastern."""
    result = parse_aria_label(FIXTURES[1])
    assert result is not None
    assert result.price_usd == 2450
    assert result.airlines == ["China Eastern"]
    assert result.num_stops == 0
    assert result.layovers == []
    assert result.duration_minutes == 800  # 13 hr 20 min
    assert result.arr_day_offset == 1


def test_multi_airline():
    """Index 2: Korean Air + Asiana Airlines, 1 stop, 450-min layover."""
    result = parse_aria_label(FIXTURES[2])
    assert result is not None
    assert result.price_usd == 1386
    assert result.airlines == ["Korean Air", "Asiana Airlines"]
    assert result.num_stops == 1
    assert len(result.layovers) == 1
    assert result.layovers[0].minutes == 450  # 7 hr 30 min


def test_one_way_no_round_trip_label():
    """Index 3: China Southern, no 'round trip total' label, price=780, layover=165min."""
    result = parse_aria_label(FIXTURES[3])
    assert result is not None
    assert result.price_usd == 780
    assert result.num_stops == 1
    assert len(result.layovers) == 1
    assert result.layovers[0].minutes == 165  # 2 hr 45 min


def test_air_china_united():
    """Index 4: Air China + United, 1 stop, 355-min layover (5h55m)."""
    result = parse_aria_label(FIXTURES[4])
    assert result is not None
    assert result.price_usd == 1200
    assert result.airlines == ["Air China", "United"]
    assert result.num_stops == 1
    assert len(result.layovers) == 1
    assert result.layovers[0].minutes == 355  # 5 hr 55 min


def test_non_flight_returns_none():
    """Index 5: Not a flight card — should return None."""
    result = parse_aria_label(FIXTURES[5])
    assert result is None
