#!/usr/bin/env python3
"""DEPRECATED: This module is superseded by flight_tracker/ + search.py.
Kept as a reference. Do not import this in new code.

This is intentionally pragmatic: it drives Google Flights with Playwright,
captures the rendered page, and uses text/DOM heuristics to extract candidate
itineraries. Flight sites change markup often, so every run also saves raw text
and a screenshot under history/ for debugging.
"""

import argparse
import asyncio
import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright


@dataclass
class FlightCandidate:
    price: str
    airline: Optional[str] = None
    depart_time: Optional[str] = None
    arrive_time: Optional[str] = None
    duration: Optional[str] = None
    stops: Optional[str] = None
    raw_text: str = ""


PRICE_RE = re.compile(r"\$\s?\d[\d,]*")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\s?(?:AM|PM)\b", re.I)
DURATION_RE = re.compile(r"\b\d{1,2}\s?hr(?:\s?\d{1,2}\s?min)?\b", re.I)
STOPS_RE = re.compile(r"\b(?:Nonstop|\d+\s+stop(?:s)?)\b", re.I)


def load_config(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def google_flights_url(route: Dict[str, Any]) -> str:
    currency = route.get("currency", "USD")
    return f"https://www.google.com/travel/flights?hl=en-US&curr={quote_plus(currency)}"


def google_date_aria(iso_date: str) -> str:
    dt = datetime.strptime(iso_date, "%Y-%m-%d")
    return f"{dt.strftime('%A')}, {dt.strftime('%B')} {dt.day}, {dt.year}"


async def drive_google_flights_form(page, route: Dict[str, Any]) -> None:
    """Fill Google Flights' visible form instead of relying on URL params.

    Google currently ignores simple `q=` query URLs for this page, but the
    accessible labels are usable enough for Playwright automation.
    """
    origin = route["origin"]
    destination = route["destination"]

    # Origin often defaults to the nearest city, but make it explicit if needed.
    try:
        origin_label = await page.get_by_label("Where from?").input_value(timeout=2000)
    except Exception:
        origin_label = ""
    if origin not in origin_label:
        await page.get_by_label("Where from?").click()
        await page.keyboard.press("Meta+A")
        await page.keyboard.type(origin)
        await page.wait_for_timeout(1200)
        await page.get_by_text(origin, exact=False).first.click()
        await page.wait_for_timeout(500)

    await page.get_by_label("Where to?").click()
    await page.keyboard.type(destination)
    await page.wait_for_timeout(1500)
    await page.get_by_text(destination, exact=False).first.click()
    await page.wait_for_timeout(800)

    await page.locator("input[placeholder='Departure']").first.click()
    await page.wait_for_timeout(1000)
    await page.locator(f"[aria-label='{google_date_aria(route['departure_date'])}']").click()
    await page.wait_for_timeout(500)
    if route.get("return_date"):
        await page.locator(f"[aria-label='{google_date_aria(route['return_date'])}']").click()
        await page.wait_for_timeout(500)
    await page.get_by_role("button", name="Done").click()
    await page.wait_for_timeout(800)

    await page.get_by_role("button", name=re.compile("Search", re.I)).click()


async def maybe_accept_consent(page) -> None:
    labels = [
        "Accept all",
        "I agree",
        "Agree",
        "Accept",
        "Reject all",  # acceptable if Google only offers consent dialog; results still load
    ]
    for label in labels:
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I)).first
            if await btn.count():
                await btn.click(timeout=2500)
                await page.wait_for_timeout(1000)
                return
        except Exception:
            pass


async def scrape_google_flights(route: Dict[str, Any], scraper_cfg: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    url = google_flights_url(route)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    route_name = f"{route['origin']}-{route['destination']}-{route['departure_date']}-{route.get('return_date', 'oneway')}"
    run_dir = out_dir / f"{timestamp}_{route_name}"
    run_dir.mkdir(parents=True, exist_ok=True)

    result: Dict[str, Any] = {
        "timestamp_utc": timestamp,
        "source": "google_flights",
        "url": url,
        "route": route,
        "candidates": [],
        "artifacts": {},
        "errors": [],
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=scraper_cfg.get("headless", True),
            slow_mo=scraper_cfg.get("slow_mo", 0),
        )
        context = await browser.new_context(
            locale="en-US",
            timezone_id="America/Los_Angeles",
            viewport={"width": 1440, "height": 1200},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()
        page.set_default_timeout(scraper_cfg.get("timeout_ms", 60000))

        try:
            await page.goto(url, wait_until="domcontentloaded")
            await maybe_accept_consent(page)
            await drive_google_flights_form(page, route)
            try:
                await page.wait_for_load_state("networkidle", timeout=30000)
            except PlaywrightTimeoutError:
                result["errors"].append("networkidle timeout; continuing with current page")

            # Give Google Flights' client app a little time to render cards.
            await page.wait_for_timeout(8000)

            screenshot_path = run_dir / "page.png"
            html_path = run_dir / "page.html"
            text_path = run_dir / "page.txt"
            await page.screenshot(path=str(screenshot_path), full_page=True)
            html = await page.content()
            text = await page.locator("body").inner_text(timeout=10000)
            html_path.write_text(html, encoding="utf-8")
            text_path.write_text(text, encoding="utf-8")
            result["artifacts"] = {
                "screenshot": str(screenshot_path),
                "html": str(html_path),
                "text": str(text_path),
            }

            candidates = await extract_candidates_from_dom(page)
            if not candidates:
                candidates = extract_candidates_from_text(text)
            result["candidates"] = [asdict(c) for c in candidates]

        except Exception as exc:
            result["errors"].append(f"{type(exc).__name__}: {exc}")
        finally:
            await context.close()
            await browser.close()

    json_path = run_dir / "result.json"
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    result["artifacts"]["json"] = str(json_path)
    return result


async def extract_candidates_from_dom(page) -> List[FlightCandidate]:
    """Try to identify repeated result-card-ish DOM chunks containing prices."""
    candidates: List[FlightCandidate] = []

    # Google has used listitem/presentation cards for flight rows. Keep this broad
    # and filter by text features instead of relying on class names.
    blocks = page.locator("[role='listitem'], li, div")
    count = min(await blocks.count(), 1500)
    seen = set()
    for i in range(count):
        try:
            txt = (await blocks.nth(i).inner_text(timeout=250)).strip()
        except Exception:
            continue
        if len(txt) < 40 or len(txt) > 1200:
            continue
        if txt in seen:
            continue
        seen.add(txt)
        prices = PRICE_RE.findall(txt)
        times = TIME_RE.findall(txt)
        if not prices or len(times) < 2:
            continue
        if not ("stop" in txt.lower() or "hr" in txt.lower()):
            continue
        candidates.append(candidate_from_text_block(txt))
        if len(candidates) >= 20:
            break
    return dedupe_candidates(candidates)


def extract_candidates_from_text(text: str) -> List[FlightCandidate]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    candidates: List[FlightCandidate] = []
    for idx, line in enumerate(lines):
        if not PRICE_RE.search(line):
            continue
        window = "\n".join(lines[max(0, idx - 8): idx + 10])
        if TIME_RE.search(window) and (STOPS_RE.search(window) or DURATION_RE.search(window)):
            candidates.append(candidate_from_text_block(window))
    return dedupe_candidates(candidates)[:20]


def candidate_from_text_block(txt: str) -> FlightCandidate:
    prices = PRICE_RE.findall(txt)
    times = TIME_RE.findall(txt)
    duration = DURATION_RE.search(txt)
    stops = STOPS_RE.search(txt)
    airline = guess_airline(txt)
    return FlightCandidate(
        price=prices[-1] if prices else "",
        airline=airline,
        depart_time=times[0] if len(times) >= 1 else None,
        arrive_time=times[1] if len(times) >= 2 else None,
        duration=duration.group(0) if duration else None,
        stops=stops.group(0) if stops else None,
        raw_text=txt,
    )


def guess_airline(txt: str) -> Optional[str]:
    known = [
        "Air China", "United", "China Eastern", "China Southern", "Cathay Pacific",
        "EVA Air", "Korean Air", "Asiana", "Singapore Airlines", "ANA", "Japan Airlines",
        "Hainan", "Sichuan", "Xiamen", "Delta", "American", "Qatar", "Emirates",
        "Turkish Airlines", "Starlux", "Air Canada", "Lufthansa",
    ]
    lower = txt.lower()
    for name in known:
        if name.lower() in lower:
            return name
    # Fallback: Google often puts the carrier on a short line near the end.
    for line in txt.splitlines():
        clean = line.strip()
        if 3 <= len(clean) <= 40 and not PRICE_RE.search(clean) and not TIME_RE.search(clean):
            if any(word in clean.lower() for word in ["air", "airlines", "china", "united", "cathay"]):
                return clean
    return None


def dedupe_candidates(candidates: List[FlightCandidate]) -> List[FlightCandidate]:
    deduped = []
    seen = set()
    for c in candidates:
        key = (c.price, c.airline, c.depart_time, c.arrive_time, c.duration, c.stops)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(c)
    return deduped


def print_summary(result: Dict[str, Any]) -> None:
    route = result["route"]
    print(f"{route['origin']} → {route['destination']} {route['departure_date']} → {route.get('return_date', '')}")
    print(f"Source: {result['source']}")
    print(f"URL: {result['url']}")
    if result["errors"]:
        print("Errors/warnings:")
        for err in result["errors"]:
            print(f"  - {err}")
    print(f"Artifacts: {json.dumps(result.get('artifacts', {}), indent=2)}")
    print("")
    candidates = result.get("candidates", [])
    if not candidates:
        print("No structured candidates extracted. Check page.txt/page.png artifacts.")
        return
    print(f"Extracted {len(candidates)} candidate(s):")
    for i, c in enumerate(candidates[:10], 1):
        bits = [c.get("price")]
        if c.get("airline"):
            bits.append(c["airline"])
        if c.get("depart_time") and c.get("arrive_time"):
            bits.append(f"{c['depart_time']}–{c['arrive_time']}")
        if c.get("duration"):
            bits.append(c["duration"])
        if c.get("stops"):
            bits.append(c["stops"])
        print(f"  {i}. " + " | ".join(filter(None, bits)))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--route-index", type=int, default=0)
    args = parser.parse_args()

    config = load_config(Path(args.config))
    route = config["routes"][args.route_index]
    history_dir = Path(config.get("output", {}).get("history_dir", "history"))
    result = await scrape_google_flights(route, config.get("scraper", {}), history_dir)
    print_summary(result)


if __name__ == "__main__":
    asyncio.run(main())
