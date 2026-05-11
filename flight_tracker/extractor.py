import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class Layover:
    airport: str
    minutes: int


@dataclass
class Candidate:
    price_usd: int
    airlines: List[str]
    dep_airport: str
    dep_time: str
    arr_airport: str
    arr_time: str
    arr_day_offset: int
    duration_minutes: int
    num_stops: int
    layovers: List[Layover]
    raw_aria: str


def _parse_date(month_day: str) -> Optional[datetime]:
    try:
        return datetime.strptime(month_day.strip(), "%B %d").replace(year=2000)
    except ValueError:
        return None


def _day_offset(dep_month_day: str, arr_month_day: str) -> int:
    dep = _parse_date(dep_month_day)
    arr = _parse_date(arr_month_day)
    if dep is None or arr is None:
        return 0
    dep_ref = dep.replace(year=2000)
    arr_ref = arr.replace(year=2000)
    delta = (arr_ref - dep_ref).days
    if delta < 0:
        delta += 366
    return delta


def parse_aria_label(text: str) -> Optional[Candidate]:
    # Google Flights uses narrow no-break space ( ) between time and AM/PM
    text = text.replace(" ", " ")

    # "From 1640 US dollars" or "From 857 dollars" (US is present on live pages)
    price_m = re.search(r"From ([\d,]+)\s+(?:US\s+)?dollars", text)
    if not price_m:
        return None
    price_usd = int(price_m.group(1).replace(",", ""))

    # Airlines live inside "N stop flight with X and Y." or "Nonstop flight with X."
    airline_m = re.search(r"(?:Nonstop|\d+ stops?) flight with (.+?)\.", text)
    if airline_m:
        raw = airline_m.group(1)
        airlines = [a.strip() for a in re.split(r"\s+and\s+|,\s*", raw) if a.strip()]
    else:
        airlines = []

    dep_m = re.search(r"Leaves (.+?) at (\d{1,2}:\d{2} [AP]M) on (\w+), (\w+ \d+)", text)
    if not dep_m:
        return None
    dep_airport = dep_m.group(1)
    dep_time = dep_m.group(2)
    dep_month_day = dep_m.group(4)

    arr_m = re.search(r"arrives at (.+?) at (\d{1,2}:\d{2} [AP]M) on (\w+), (\w+ \d+)", text)
    if not arr_m:
        return None
    arr_airport = arr_m.group(1)
    arr_time = arr_m.group(2)
    arr_month_day = arr_m.group(4)

    arr_day_offset = _day_offset(dep_month_day, arr_month_day)

    dur_m = re.search(r"Total duration (\d+) hr(?: (\d+) min)?", text)
    if dur_m:
        duration_minutes = int(dur_m.group(1)) * 60 + int(dur_m.group(2) or 0)
    else:
        duration_minutes = 0

    if "Nonstop" in text:
        num_stops = 0
    else:
        stop_m = re.search(r"(\d+) stop", text)
        num_stops = int(stop_m.group(1)) if stop_m else 0

    layovers = []
    for lm in re.finditer(
        r"Layover \(\d+ of \d+\) is a (\d+) hr(?: (\d+) min)? (?:overnight )?layover at (.+?)\.", text
    ):
        lmin = int(lm.group(1)) * 60 + int(lm.group(2) or 0)
        layovers.append(Layover(airport=lm.group(3), minutes=lmin))

    return Candidate(
        price_usd=price_usd,
        airlines=airlines,
        dep_airport=dep_airport,
        dep_time=dep_time,
        arr_airport=arr_airport,
        arr_time=arr_time,
        arr_day_offset=arr_day_offset,
        duration_minutes=duration_minutes,
        num_stops=num_stops,
        layovers=layovers,
        raw_aria=text,
    )
