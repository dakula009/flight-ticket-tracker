from pathlib import Path
from typing import Any, Dict, List, Optional
import json, os


def load_history(path: Path) -> Dict[str, Any]:
    """Load price_history.json. Returns empty structure if file doesn't exist."""
    if path.exists():
        with open(path, "r") as f:
            data = json.load(f)
    else:
        data = {}
    if "sweep_history" not in data:
        data["sweep_history"] = []
    if "all_time_low" not in data:
        data["all_time_low"] = None
    return data


def append_sweep(path: Path, history: Dict[str, Any], snapshot: Dict[str, Any]) -> None:
    """Append one sweep snapshot to sweep_history. Atomic write."""
    history.setdefault("sweep_history", []).append(snapshot)
    tmp_path = path.with_suffix(".tmp")
    with open(tmp_path, "w") as f:
        json.dump(history, f, indent=2)
    os.replace(tmp_path, path)


def get_all_time_low(history: Dict[str, Any]) -> Optional[int]:
    """Return the lowest price_usd seen across all sweep snapshots, or None."""
    low = None
    for snap in history.get("sweep_history", []):
        price = None
        if isinstance(snap, dict):
            overall_best = snap.get("overall_best")
            if overall_best and isinstance(overall_best, dict):
                price = overall_best.get("best_price")
        if price is not None:
            if low is None or price < low:
                low = price
    atl = history.get("all_time_low")
    if atl is not None:
        if low is None or atl < low:
            low = atl
    return low


def update_all_time_low(history: Dict[str, Any], price: int) -> bool:
    """
    Update all_time_low if price < current low.
    Returns True if this is a new all-time low.
    Mutates history in place.
    """
    current = history.get("all_time_low")
    if current is None or price < current:
        history["all_time_low"] = price
        return True
    return False
