from pathlib import Path
from typing import Any, Dict
import json
from datetime import date


def load_config(path: Path) -> Dict[str, Any]:
    """Load and validate config.json. Raises ValueError on invalid config."""
    with open(path) as f:
        cfg = json.load(f)

    def require(condition: bool, msg: str) -> None:
        if not condition:
            raise ValueError(msg)

    outbound = cfg.get("outbound", {})
    require(isinstance(outbound.get("origin"), str) and outbound["origin"],
            "outbound.origin must be a non-empty string")
    require(
        isinstance(outbound.get("destinations"), list)
        and len(outbound["destinations"]) > 0
        and all(isinstance(d, str) and d for d in outbound["destinations"]),
        "outbound.destinations must be a non-empty list of strings",
    )

    ret = cfg.get("return", {})
    require(isinstance(ret.get("origin"), str) and ret["origin"],
            "return.origin must be a non-empty string")
    require(isinstance(ret.get("destination"), str) and ret["destination"],
            "return.destination must be a non-empty string")

    dw = cfg.get("departure_window", {})

    def parse_iso(val: Any, field: str) -> date:
        require(isinstance(val, str), f"{field} must be a string")
        try:
            return date.fromisoformat(val)
        except ValueError:
            raise ValueError(f"{field} must be a valid ISO date (YYYY-MM-DD), got {val!r}")

    start_date = parse_iso(dw.get("start"), "departure_window.start")
    end_date = parse_iso(dw.get("end"), "departure_window.end")
    require(end_date >= start_date,
            "departure_window.end must be >= departure_window.start")

    tld = cfg.get("trip_length_days")
    require(
        isinstance(tld, list)
        and len(tld) > 0
        and all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in tld),
        "trip_length_days must be a non-empty list of positive integers",
    )

    constraints = cfg.get("constraints", {})
    max_stops = constraints.get("max_stops")
    require(isinstance(max_stops, int) and not isinstance(max_stops, bool) and max_stops >= 0,
            "constraints.max_stops must be a non-negative integer")
    max_layover = constraints.get("max_layover_hours")
    require(isinstance(max_layover, (int, float)) and max_layover > 0,
            "constraints.max_layover_hours must be a positive number")

    booking_shapes = cfg.get("booking_shapes")
    valid_shapes = {"round_trip", "open_jaw"}
    require(
        isinstance(booking_shapes, list)
        and len(booking_shapes) > 0
        and all(s in valid_shapes for s in booking_shapes),
        f"booking_shapes must be a non-empty list with values in {valid_shapes}",
    )

    return cfg
