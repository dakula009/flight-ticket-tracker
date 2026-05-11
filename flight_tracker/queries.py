from dataclasses import dataclass
from datetime import date, timedelta
from typing import List, Literal, Optional


@dataclass(frozen=True)
class DatePair:
    dep: str
    ret: str


@dataclass(frozen=True)
class ScrapeQuery:
    mode: Literal["one_way", "round_trip"]
    origin: str
    destination: str
    dep_date: str
    ret_date: Optional[str]


def build_date_pairs(config: dict) -> List[DatePair]:
    """
    Cross-product: every date in [departure_window.start .. departure_window.end]
    × every length in trip_length_days.
    Returns 15 dates × 3 lengths = 45 DatePairs (for the default config).
    """
    dw = config["departure_window"]
    start = date.fromisoformat(dw["start"])
    end = date.fromisoformat(dw["end"])
    lengths = config["trip_length_days"]

    pairs: List[DatePair] = []
    current = start
    while current <= end:
        dep_str = current.isoformat()
        for length in lengths:
            ret_str = (current + timedelta(days=length)).isoformat()
            pairs.append(DatePair(dep=dep_str, ret=ret_str))
        current += timedelta(days=1)
    return pairs


def build_query_plan(config: dict) -> List[ScrapeQuery]:
    """
    Build all deduplicated scrape units from the config.

    For "round_trip" in booking_shapes:
      One ScrapeQuery(mode="round_trip", origin=outbound.origin,
        destination=return.origin, dep_date=pair.dep, ret_date=pair.ret)
      per DatePair. (round-trip only makes sense SFO<->CKG, same airport.)

    For "open_jaw" in booking_shapes:
      Outbound one-ways: for each unique dep_date, for each dest in outbound.destinations:
        ScrapeQuery(mode="one_way", origin=outbound.origin, destination=dest,
          dep_date=dep_date, ret_date=None)
      Return one-ways: for each unique ret_date across all DatePairs:
        ScrapeQuery(mode="one_way", origin=return.origin, destination=return.destination,
          dep_date=ret_date, ret_date=None)

    Deduplication: if the same (mode, origin, destination, dep_date, ret_date) appears
    more than once, keep only one.

    Returns: List[ScrapeQuery] — round_trip queries first, then outbound one-ways,
    then return one-ways.
    """
    pairs = build_date_pairs(config)
    booking_shapes = config["booking_shapes"]
    outbound_origin = config["outbound"]["origin"]
    outbound_destinations = config["outbound"]["destinations"]
    return_origin = config["return"]["origin"]
    return_destination = config["return"]["destination"]

    seen: set = set()
    round_trips: List[ScrapeQuery] = []
    outbound_one_ways: List[ScrapeQuery] = []
    return_one_ways: List[ScrapeQuery] = []

    if "round_trip" in booking_shapes:
        for pair in pairs:
            q = ScrapeQuery(
                mode="round_trip",
                origin=outbound_origin,
                destination=return_origin,
                dep_date=pair.dep,
                ret_date=pair.ret,
            )
            key = (q.mode, q.origin, q.destination, q.dep_date, q.ret_date)
            if key not in seen:
                seen.add(key)
                round_trips.append(q)

    if "open_jaw" in booking_shapes:
        unique_dep_dates: List[str] = []
        dep_dates_seen: set = set()
        for pair in pairs:
            if pair.dep not in dep_dates_seen:
                dep_dates_seen.add(pair.dep)
                unique_dep_dates.append(pair.dep)

        for dep_date in unique_dep_dates:
            for dest in outbound_destinations:
                q = ScrapeQuery(
                    mode="one_way",
                    origin=outbound_origin,
                    destination=dest,
                    dep_date=dep_date,
                    ret_date=None,
                )
                key = (q.mode, q.origin, q.destination, q.dep_date, q.ret_date)
                if key not in seen:
                    seen.add(key)
                    outbound_one_ways.append(q)

        unique_ret_dates: List[str] = []
        ret_dates_seen: set = set()
        for pair in pairs:
            if pair.ret not in ret_dates_seen:
                ret_dates_seen.add(pair.ret)
                unique_ret_dates.append(pair.ret)

        for ret_date in unique_ret_dates:
            q = ScrapeQuery(
                mode="one_way",
                origin=return_origin,
                destination=return_destination,
                dep_date=ret_date,
                ret_date=None,
            )
            key = (q.mode, q.origin, q.destination, q.dep_date, q.ret_date)
            if key not in seen:
                seen.add(key)
                return_one_ways.append(q)

    return round_trips + outbound_one_ways + return_one_ways
