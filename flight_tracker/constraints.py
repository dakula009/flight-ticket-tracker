from typing import List
from flight_tracker.extractor import Candidate


def filter_candidates(
    candidates: List[Candidate],
    max_stops: int,
    max_layover_hours: float,
) -> List[Candidate]:
    """Drop candidates that violate max_stops or max_layover_hours. Never flags."""
    result = []
    max_layover_minutes = max_layover_hours * 60
    for c in candidates:
        if c.num_stops > max_stops:
            continue
        if c.layovers and any(l.minutes >= max_layover_minutes for l in c.layovers):
            continue
        result.append(c)
    return result
