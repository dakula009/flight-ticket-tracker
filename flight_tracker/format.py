from typing import Any, Dict, List, Optional
from datetime import datetime, timezone


def _airline_str(pair_dict: Dict[str, Any]) -> str:
    """Extract a display string like ' · China Southern' from a ranked-pair dict."""
    shape = pair_dict.get("best_shape", "")
    options = pair_dict.get("options") or {}
    opt = options.get(shape)
    if not opt:
        return ""
    outbound = opt.get("outbound") or {}
    airlines = outbound.get("airlines") or []
    if not airlines:
        return ""
    return " · " + "/".join(airlines)


def _layover_str(pair_dict: Dict[str, Any]) -> str:
    """Build a short layover string like ' · HKG 2h30m' from a ranked-pair dict.
    Only shows layovers for the outbound leg (most relevant for user).
    Returns empty string if no layovers or shape is round_trip with a combined ticket."""
    shape = pair_dict.get("best_shape", "")
    options = pair_dict.get("options") or {}
    opt = options.get(shape)
    if not opt:
        return ""
    outbound = opt.get("outbound") or {}
    layovers = outbound.get("layovers") or []
    if not layovers:
        return ""
    parts = []
    for lo in layovers:
        hrs = lo["minutes"] // 60
        mins = lo["minutes"] % 60
        if hrs > 0 and mins > 0:
            parts.append(f"{lo['airport']} {hrs}h{mins:02d}m")
        elif hrs > 0:
            parts.append(f"{lo['airport']} {hrs}h")
        else:
            parts.append(f"{lo['airport']} {mins}m")
    return " · " + " + ".join(parts)


def booking_urls_for_pair(pair_dict: Dict[str, Any]) -> List[str]:
    """
    Generate Google Flights deep-link URLs for the winning booking shape.

    Uses the #flt= fragment format:
      round_trip:      one URL for the combined round-trip search
      open_jaw_via_*:  two URLs (outbound one-way + return one-way)
    """
    shape = pair_dict.get("best_shape", "")
    dep = pair_dict.get("dep", "")
    ret = pair_dict.get("ret", "")

    base = "https://www.google.com/travel/flights"
    if shape == "round_trip":
        return [f"{base}#flt=SFO.CKG.{dep}*CKG.SFO.{ret};c:USD;e:1;sd:1;t:f"]
    elif shape.startswith("open_jaw_via_"):
        dest = shape[len("open_jaw_via_"):]  # e.g. "CKG", "WUH", "PVG"
        return [
            f"{base}#flt=SFO.{dest}.{dep};c:USD;e:1;t:o",
            f"{base}#flt=CKG.SFO.{ret};c:USD;e:1;t:o",
        ]
    return []


def format_summary(
    ranked_pairs: List[Dict[str, Any]],
    overall_best: Optional[Dict[str, Any]],
    prev_all_time_low: Optional[int],
    timestamp_utc: str,
) -> str:
    lines = []

    # First line: all-time low banner or best price
    if overall_best is not None:
        best_price = overall_best.get("best_price")
        if best_price is not None and (prev_all_time_low is None or best_price < prev_all_time_low):
            lines.append(f"🚨 New all-time low: ${best_price}!")
        else:
            atl_str = f"${prev_all_time_low}" if prev_all_time_low is not None else "N/A"
            lines.append(f"Best: ${best_price} (all-time low: {atl_str})")
    else:
        lines.append("No results found.")

    lines.append("")

    # Overall best highlight
    if overall_best is not None:
        dep = overall_best.get("dep", "")
        ret = overall_best.get("ret", "")
        price = overall_best.get("best_price", "")
        shape = overall_best.get("best_shape", "")
        lines.append(f"{dep}→{ret} · ${price} · {shape}{_airline_str(overall_best)}{_layover_str(overall_best)}")
        for url in booking_urls_for_pair(overall_best):
            lines.append(f"  {url}")
    else:
        lines.append("(no best found)")

    lines.append("")

    # Top 10 ranked pairs
    medals = ["🥇", "🥈", "🥉"]
    for i, pair in enumerate(ranked_pairs[:10]):
        dep = pair.get("dep", "")
        ret = pair.get("ret", "")
        price = pair.get("best_price", "")
        shape = pair.get("best_shape", "")
        prefix = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"  {prefix} {dep}→{ret} · ${price} · {shape}{_airline_str(pair)}{_layover_str(pair)}")
        urls = booking_urls_for_pair(pair)
        if len(urls) == 1:
            lines.append(f"     {urls[0]}")
        elif len(urls) == 2:
            lines.append(f"     Outbound: {urls[0]}")
            lines.append(f"     Return:   {urls[1]}")

    lines.append("")

    # Timestamp footer
    try:
        dt = datetime.strptime(timestamp_utc, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        human_time = dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except ValueError:
        human_time = timestamp_utc
    lines.append(f"🕒 Searched: {human_time}")

    return "\n".join(lines)
