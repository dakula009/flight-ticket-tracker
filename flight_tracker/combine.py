from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Any
from flight_tracker.extractor import Candidate
from flight_tracker.queries import DatePair, ScrapeQuery


@dataclass
class LegResult:
    """Best candidate for a single leg (one-way or round-trip)."""
    price_usd: int
    airlines: List[str]
    dep_airport: str
    dep_time: str
    arr_airport: str
    arr_time: str
    duration_minutes: int
    num_stops: int
    layovers: List[Dict[str, Any]]  # [{"airport": "HKG", "minutes": 150}]


@dataclass
class PairOption:
    """One booking-shape option for a (dep, ret) date pair."""
    shape: str            # "round_trip", "open_jaw_via_CKG", "open_jaw_via_WUH", etc.
    total_price: int      # combined USD price
    outbound: LegResult
    ret: Optional[LegResult]  # None for round-trip (combined ticket)


@dataclass
class RankedPair:
    dep: str              # ISO departure date
    ret: str              # ISO return date
    best_price: int
    best_shape: str       # shape of the winning option
    options: Dict[str, Optional[PairOption]]  # all three shapes, value=None if unavailable


def candidate_to_leg(c: Candidate) -> LegResult:
    """Convert a Candidate to a LegResult, preserving layover details."""
    return LegResult(
        price_usd=c.price_usd,
        airlines=c.airlines,
        dep_airport=c.dep_airport,
        dep_time=c.dep_time,
        arr_airport=c.arr_airport,
        arr_time=c.arr_time,
        duration_minutes=c.duration_minutes,
        num_stops=c.num_stops,
        layovers=[{"airport": l.airport, "minutes": l.minutes} for l in c.layovers],
    )


def best_candidate(candidates: List[Candidate]) -> Optional[Candidate]:
    """Return cheapest candidate, or None if list is empty."""
    if not candidates:
        return None
    return min(candidates, key=lambda c: c.price_usd)


def build_options(
    pair: DatePair,
    rt_candidates: List[Candidate],
    outbound_candidates: Dict[str, List[Candidate]],  # key: IATA destination code
    return_candidates: List[Candidate],
) -> Dict[str, Optional[PairOption]]:
    """
    Build shape options for a (dep, ret) pair.

    - "round_trip": cheapest rt_candidate as a combined ticket.
    - "open_jaw_via_{DEST}": one shape per key in outbound_candidates —
      cheapest outbound to DEST + cheapest return leg. None if either leg has no candidates.
    """
    options: Dict[str, Optional[PairOption]] = {}

    # round_trip shape
    rt_best = best_candidate(rt_candidates)
    if rt_best is not None:
        options["round_trip"] = PairOption(
            shape="round_trip",
            total_price=rt_best.price_usd,
            outbound=candidate_to_leg(rt_best),
            ret=None,
        )
    else:
        options["round_trip"] = None

    # open_jaw shapes — one per outbound destination in the config
    ret_best = best_candidate(return_candidates)
    for dest, candidates in outbound_candidates.items():
        shape_name = f"open_jaw_via_{dest}"
        dest_best = best_candidate(candidates)
        if dest_best is not None and ret_best is not None:
            options[shape_name] = PairOption(
                shape=shape_name,
                total_price=dest_best.price_usd + ret_best.price_usd,
                outbound=candidate_to_leg(dest_best),
                ret=candidate_to_leg(ret_best),
            )
        else:
            options[shape_name] = None

    return options


def rank_pairs(
    pairs: List[DatePair],
    results: Dict[tuple, List[Candidate]],  # key: (mode, origin, dest, dep_date, ret_date_or_None)
    config: dict,
    top_n: int = 15,
) -> List[RankedPair]:
    """
    For each DatePair, build options using build_options, pick the cheapest shape,
    create a RankedPair. Sort all pairs by best_price ascending. Return top_n.
    """
    outbound_origin = config["outbound"]["origin"]
    outbound_destinations = config["outbound"]["destinations"]
    return_origin = config["return"]["origin"]
    return_destination = config["return"]["destination"]

    ranked: List[RankedPair] = []

    for pair in pairs:
        # Look up round-trip candidates
        rt_key = ("round_trip", outbound_origin, return_origin, pair.dep, pair.ret)
        rt_candidates = results.get(rt_key, [])

        # Look up outbound one-way candidates per destination
        outbound_candidates: Dict[str, List[Candidate]] = {}
        for dest in outbound_destinations:
            ow_key = ("one_way", outbound_origin, dest, pair.dep, None)
            outbound_candidates[dest] = results.get(ow_key, [])

        # Look up return one-way candidates
        ret_key = ("one_way", return_origin, return_destination, pair.ret, None)
        return_candidates = results.get(ret_key, [])

        options = build_options(pair, rt_candidates, outbound_candidates, return_candidates)

        # Find the cheapest available option
        available = [(shape, opt) for shape, opt in options.items() if opt is not None]
        if not available:
            # No options available for this pair — skip it
            continue

        best_shape, best_opt = min(available, key=lambda x: x[1].total_price)

        ranked.append(RankedPair(
            dep=pair.dep,
            ret=pair.ret,
            best_price=best_opt.total_price,
            best_shape=best_shape,
            options=options,
        ))

    ranked.sort(key=lambda rp: rp.best_price)
    return ranked[:top_n]
