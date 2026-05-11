import asyncio
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote_plus

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from flight_tracker.extractor import Candidate, parse_aria_label
from flight_tracker.queries import ScrapeQuery


def _google_flights_url(currency: str = "USD") -> str:
    return f"https://www.google.com/travel/flights?hl=en-US&curr={quote_plus(currency)}"


def _google_date_aria(iso_date: str) -> str:
    """Convert '2026-07-01' to 'Wednesday, July 1, 2026' for aria-label matching."""
    dt = datetime.strptime(iso_date, "%Y-%m-%d")
    return f"{dt.strftime('%A')}, {dt.strftime('%B')} {dt.day}, {dt.year}"


async def _maybe_accept_consent(page) -> None:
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


async def _toggle_trip_mode(page, mode: str) -> None:
    """
    Switch Google Flights to 'One way' or 'Round trip' mode by clicking the pill.

    Google Flights shows a dropdown/button labeled "Round trip" by default.
    Click it, then select "One way" or "Round trip" from the options.
    If already in the correct mode, do nothing.
    """
    desired_label = "One way" if mode == "one_way" else "Round trip"
    current_label = "Round trip" if mode == "one_way" else "One way"

    try:
        # The trip type selector is a <div role="combobox"> (NOT a <button> element).
        # Clicking it opens a <ul role="listbox" aria-label="Select your ticket type.">.
        trip_combobox = page.locator(f"[role='combobox']:has-text('{current_label}')").first
        if not await trip_combobox.count():
            return  # Already in desired mode or can't find the selector

        # force=True dispatches the click directly to the combobox div, bypassing
        # the VfPpkd-aPP78e overlay div that would otherwise intercept pointer events.
        await trip_combobox.click(timeout=5000, force=True)

        # Wait for the options listbox to become visible before clicking the option.
        try:
            await page.wait_for_selector(
                '[aria-label="Select your ticket type."]', state="visible", timeout=3000
            )
        except Exception:
            await page.wait_for_timeout(1000)

        # Now that the listbox is open the option <li> elements are visible and clickable.
        option = page.locator(f"[role='option']:has-text('{desired_label}')").first
        if await option.count():
            await option.click(timeout=3000, force=True)
        else:
            print(f"[scraper] WARNING: _toggle_trip_mode could not find '{desired_label}' option")
        await page.wait_for_timeout(800)

    except Exception as exc:
        # Non-fatal — Google sometimes defaults to round-trip which may be fine
        print(f"[scraper] WARNING: _toggle_trip_mode failed: {exc}")


async def _fill_form_and_search(page, query: ScrapeQuery) -> None:
    """
    Fill the Google Flights search form and click Search.

    Steps:
    1. Toggle trip mode (one_way or round_trip)
    2. Fill origin
    3. Fill destination
    4. Fill departure date using aria-label
    5. Fill return date (only for round_trip mode)
    6. Click Done on the calendar
    7. Click Search
    """
    origin = query.origin
    destination = query.destination

    # 1. Toggle trip mode before touching origin/destination
    await _toggle_trip_mode(page, query.mode)

    # 2. Fill origin — only if not already set
    try:
        origin_label = await page.get_by_label("Where from?").input_value(timeout=2000)
    except Exception:
        origin_label = ""
    if origin not in origin_label:
        await page.get_by_label("Where from?").click(click_count=3)
        await page.keyboard.type(origin)
        await page.wait_for_timeout(1200)
        await page.get_by_text(origin, exact=False).first.click()
        await page.wait_for_timeout(500)

    # 3. Fill destination — type the airport code, then use keyboard to pick the first
    # autocomplete suggestion.  A raw text-click is unreliable because the "Where to?"
    # input field can intercept events intended for the autocomplete list.
    await page.get_by_label("Where to?").click()
    await page.keyboard.type(destination)
    await page.wait_for_timeout(1500)
    await page.keyboard.press("ArrowDown")
    await page.wait_for_timeout(300)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(800)

    # 4. Fill departure date
    await page.locator("input[placeholder='Departure']").first.click()
    await page.wait_for_timeout(1000)
    await page.locator(f"[aria-label='{_google_date_aria(query.dep_date)}']").click()
    await page.wait_for_timeout(500)

    # 5. Fill return date (round_trip only)
    if query.mode == "round_trip" and query.ret_date:
        await page.locator(f"[aria-label='{_google_date_aria(query.ret_date)}']").click()
        await page.wait_for_timeout(500)

    # 6. Click Done.
    # In one-way mode a price calendar loads after date selection, briefly destabilising
    # the Done button (DOM mutations make it transiently non-actionable).  Pressing Escape
    # reliably closes any open calendar/dialog without waiting for DOM stability.
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)
    # If Escape didn't close it (e.g. round-trip where Escape is a no-op), fall back to Done.
    try:
        done = page.get_by_role("button", name="Done")
        if await done.count() and await done.is_visible():
            await done.click(force=True, timeout=3000)
    except Exception:
        pass
    await page.wait_for_timeout(800)

    # 7. Click Search — force=True bypasses Material Design overlay that intercepts events.
    search_btn = page.get_by_role("button", name=re.compile("Search", re.I)).first
    if not await search_btn.count():
        search_btn = page.locator("button:has-text('Search')").first
    await search_btn.click(force=True)


async def _extract_candidates(page) -> List[Candidate]:
    """
    Extract all flight result card aria-labels and parse them into Candidates.

    Strategy:
    1. Find all [role="listitem"] elements on the page
    2. For each, get the aria-label attribute (NOT inner_text)
    3. Pass to parse_aria_label — if it returns a Candidate, keep it
    4. Deduplicate by (price_usd, dep_time, arr_time, airlines tuple)
    5. Return up to 20 candidates
    """
    # Aria-labels are on <div role="link"> cards, not role="listitem"
    items = page.locator("[role='link']")
    count = await items.count()
    seen = set()
    result = []
    for i in range(min(count, 200)):
        try:
            label = await items.nth(i).get_attribute("aria-label", timeout=300)
        except Exception:
            continue
        if not label or not label.startswith("From "):
            continue
        c = parse_aria_label(label)
        if c is None:
            continue
        key = (c.price_usd, c.dep_time, c.arr_time, tuple(c.airlines))
        if key in seen:
            continue
        seen.add(key)
        result.append(c)
        if len(result) >= 20:
            break
    return result


async def scrape_query(
    query: ScrapeQuery,
    scraper_cfg: dict,
    history_dir: Path,
    currency: str = "USD",
) -> List[Candidate]:
    """
    Run one Google Flights query (one-way or round-trip).

    - Launches a browser, navigates to Google Flights, fills the form, waits for results
    - Saves artifacts (page.png, page.html, aria_labels.json, result.json) under
      history/<timestamp>_<origin>-<dest>-<dep>[-<ret>]/
    - Returns filtered candidates (may be empty if extraction fails)
    - Never raises — catches all exceptions, logs them in result["errors"]
    """
    url = _google_flights_url(currency)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ret_suffix = query.ret_date or "oneway"
    run_dir = history_dir / f"{timestamp}_{query.origin}-{query.destination}-{query.dep_date}-{ret_suffix}"
    run_dir.mkdir(parents=True, exist_ok=True)

    errors = []
    candidates = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=scraper_cfg.get("headless", True),
            slow_mo=scraper_cfg.get("slow_mo", 200),
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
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
        # Spoof navigator.webdriver to reduce headless detection by Google
        await page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page.set_default_timeout(scraper_cfg.get("timeout_ms", 60000))

        try:
            await page.goto(url, wait_until="domcontentloaded")
            await _maybe_accept_consent(page)
            await _fill_form_and_search(page, query)
            try:
                await page.wait_for_load_state("networkidle", timeout=30000)
            except PlaywrightTimeoutError:
                errors.append("networkidle timeout; continuing with current page")
            await page.wait_for_timeout(6000)

            # Save artifacts
            screenshot_path = run_dir / "page.png"
            html_path = run_dir / "page.html"
            await page.screenshot(path=str(screenshot_path), full_page=True)
            html_path.write_text(await page.content(), encoding="utf-8")

            candidates = await _extract_candidates(page)

            # Save aria-labels for debugging
            aria_path = run_dir / "aria_labels.json"
            aria_labels = []
            items = page.locator("[role='link']")
            count = await items.count()
            for i in range(min(count, 100)):
                try:
                    label = await items.nth(i).get_attribute("aria-label", timeout=200)
                    if label and label.startswith("From "):
                        aria_labels.append(label)
                except Exception:
                    pass
            aria_path.write_text(json.dumps(aria_labels, ensure_ascii=False, indent=2), encoding="utf-8")

        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            await context.close()
            await browser.close()

    result = {
        "timestamp_utc": timestamp,
        "query": {
            "mode": query.mode,
            "origin": query.origin,
            "destination": query.destination,
            "dep_date": query.dep_date,
            "ret_date": query.ret_date,
        },
        "candidates_count": len(candidates),
        "errors": errors,
    }
    (run_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    return candidates
