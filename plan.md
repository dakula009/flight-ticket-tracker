# Smart Flight Ticket Tracker — SFO ↔ CKG/WUH Sweep

## Context

Ran is planning a 3-week trip to China in early-to-mid July 2026. Outbound destination is preferred CKG (Chongqing) but WUH (Wuhan) is acceptable; the return must be CKG → SFO. Hard constraints: ≤ 1 stop and every layover < 6 hours.

The existing scripts (`tracker.py`, `flex_search.py`, `run_and_compare.py`, `send_latest.py`) work but have real gaps:

1. **Hard-coded dates.** `config.json` only sweeps three exact pairs (7/16, 7/17, 7/18 with 21-day return). No support for "sweep early-to-mid July with flexible trip length."
2. **Round-trip CKG only.** No way to express "outbound CKG **or** WUH, return must be CKG" — i.e. no open-jaw.
3. **No layover-duration filter.** Only stop-count is filtered; layover length is invisible to the script.
4. **Fragile extraction.** Regex over visible body text frequently loses the `stops` field and never sees per-segment layovers. Google Flights' aria-labels actually contain all this data verbatim ("Layover (1 of 1) is a 1 hr 30 min layover at Hong Kong …") but we don't parse them.
5. **Tangled responsibilities.** `flex_search.py` mixes config, query generation, scraping orchestration, ranking, history writing, and stdout formatting in a single 250-line file.

The orchestrator agent already handles scheduling, alerts, and WhatsApp delivery. **Scope of this work is the single-pass search script: one good, repeatable, structured run.** The orchestrator decides when to call it.

## Goal

Replace `flex_search.py` (and the old single-shot `run_and_compare.py`) with a `search.py` entry point backed by a small `flight_tracker/` package. One command performs a full sweep over the configured date window, evaluates round-trip + open-jaw structures with hard-filtered constraints, ranks combinations, appends to history, and emits structured JSON for the orchestrator.

`tracker.py`'s Playwright form-driving logic stays as a starting point for the new scraper module; everything else gets rewritten with cleaner boundaries.

## Constraints & Inputs (new `config.json` schema)

```json
{
  "outbound": {
    "origin": "SFO",
    "destinations": ["CKG", "WUH"]
  },
  "return": {
    "origin": "CKG",
    "destination": "SFO"
  },
  "departure_window": { "start": "2026-07-01", "end": "2026-07-15" },
  "trip_length_days": [20, 21, 22],
  "constraints": {
    "max_stops": 1,
    "max_layover_hours": 6
  },
  "booking_shapes": ["round_trip", "open_jaw"],
  "passengers": 1,
  "currency": "USD",
  "scraper": { "headless": true, "slow_mo": 200, "timeout_ms": 60000, "concurrency": 2 },
  "output": { "history_dir": "history", "price_history": "price_history.json" }
}
```

This schema is config-driven for repeatability. CLI flags (`--config`, `--dry-run`, `--limit-pairs`) override for ad-hoc runs.

## Algorithm

1. **Build the query plan.**
   - Date pairs: every `dep ∈ [Jul 1 … Jul 15]` × every `length ∈ {20, 21, 22}` ⇒ **45 (dep, ret) pairs**.
   - Dedupe to unique scrape units:
     - **Round-trip queries (45):** `SFO ↔ CKG` for each pair. (Round-trip with mixed airports isn't a Google Flights option, so RT is CKG-only.)
     - **One-way outbound queries (~30):** `SFO → CKG` and `SFO → WUH` on each of the 15 unique departure dates.
     - **One-way return queries (~17):** `CKG → SFO` on each unique return date (returns dedupe across pairs — e.g. dep=Jul 5/length=21 and dep=Jul 6/length=20 share Jul 26).
   - Total: ~92 unique Google Flights scrapes per full sweep.

2. **Scrape each query** with Playwright (concurrent up to `scraper.concurrency`):
   - Fill the form (one-way vs round-trip mode), submit, wait for results.
   - Read result cards via the `[role="listitem"]` rows on the results list. For each, pull the **`aria-label`** — Google Flights packs price, airline, times, duration, stop count, and per-segment layovers into it as natural language.
   - Save raw artifacts (screenshot, HTML, parsed JSON) under `history/<timestamp>_<query>/` for debugging — same pattern the current `tracker.py` uses.

3. **Extract structured candidates** from each aria-label:
   - Fields: `price`, `airlines[]`, `dep_airport`, `dep_time`, `arr_airport`, `arr_time`, `arr_day_offset` (the `+1`/`+2`), `duration_minutes`, `num_stops`, `layovers[] = [{airport, minutes}, …]`, `raw_aria`.
   - This eliminates the click-to-expand drill-down — aria-labels already carry layover info.

4. **Apply hard constraints** (drop, don't flag):
   - `num_stops ≤ 1`
   - `max(layover.minutes) < 360` (ignore for nonstops, which have no layovers)

5. **Combine into options per (dep, ret) pair:**
   - **`round_trip`:** cheapest filtered candidate from the SFO↔CKG round-trip scrape for that pair. Note: the price shown on Google Flights round-trip results is the combined total assuming the cheapest available return; we record the displayed total. (Trade-off: we don't independently verify the *return* leg's layover for round-trip — see "Known limitation" below.)
   - **`open_jaw_via_CKG`:** cheapest filtered `SFO→CKG` on `dep` + cheapest filtered `CKG→SFO` on `ret`.
   - **`open_jaw_via_WUH`:** cheapest filtered `SFO→WUH` on `dep` + cheapest filtered `CKG→SFO` on `ret`.
   - For each pair, pick the cheapest of the three; record all three for transparency.

6. **Rank** all 45 (dep, ret) pairs by their best total. Keep top-N (e.g. 15) in the structured output.

7. **Append snapshot** to `price_history.json` with: timestamp, ranked pairs, the overall best, the prior all-time low, and which booking shape won.

8. **Emit output:** human-readable summary on stdout (Markdown-friendly, like `send_latest.py` produces — `flight_tracker.format` will own this), then a `---JSON_OUTPUT---` separator and a single JSON object the orchestrator can consume.

### Known limitation (documented, not blocking)

For `round_trip`, we trust Google's displayed combined total but only verify constraints on the outbound leg shown on the results list. To verify the return leg's layover, we'd need to click through to the return-options page per candidate (~ +45 extra scrapes per cycle, fragile). Open-jaw variants don't have this issue (each leg is a separate one-way scrape with full layover data). If it later matters, add it as a follow-up; the package boundary makes that a localized change in `combine.py`.

## File Layout

```
flight-ticket-tracker/
  search.py                       # CLI entry: parse args, load config, run, print summary + JSON
  flight_tracker/                 # new package
    __init__.py
    config.py                     # load + validate config.json, raise clear errors
    queries.py                    # build (dep,ret) pairs and dedupe to unique scrape units
    scraper.py                    # Playwright Google Flights driver (one-way / round-trip)
    extractor.py                  # parse aria-labels → Candidate dataclass with layovers
    constraints.py                # filter by max_stops + max_layover_hours
    combine.py                    # build round_trip / open_jaw_via_X options, rank pairs
    history.py                    # read + append price_history.json (atomic write)
    format.py                     # human summary lines (replaces send_latest.py logic)
  tests/
    test_queries.py               # date math, dedupe correctness
    test_extractor.py             # aria-label parsing against captured fixture HTML
    test_constraints.py           # filter edge cases (nonstop, missing fields)
    test_combine.py               # ranking + open-jaw composition
    fixtures/
      aria_labels.json            # captured real aria-labels for parser tests
  config.json                     # NEW schema (above) — old fields removed
  price_history.json              # existing; new snapshots appended under "sweep_history"
  history/                        # existing; per-scrape artifacts
  requirements.txt                # add: pytest
  tracker.py                      # KEEP for now, but no longer the entry point — its
                                  # Playwright form-driving lives on as a reference;
                                  # scraper.py reuses ~drive_google_flights_form~ pattern
                                  # and ~maybe_accept_consent~. Mark deprecated in a
                                  # one-line module docstring.
  flex_search.py                  # DELETE — superseded
  run_and_compare.py              # DELETE — superseded
  send_latest.py                  # DELETE — superseded by flight_tracker.format
```

## Critical Files & What Gets Reused

- **`tracker.py:56` (`drive_google_flights_form`)** — copy + adapt into `scraper.py`. Add a `mode: Literal["one_way","round_trip"]` parameter that toggles the round-trip/one-way pill before filling the form, and skip the return-date click in one-way mode.
- **`tracker.py:97` (`maybe_accept_consent`)** — port verbatim into `scraper.py`.
- **`tracker.py:35-38` (regex constants)** — port the duration / time / stops regexes into `extractor.py`; add new regexes for layover phrasing in aria-labels (`r"(\d+)\s*hr(?:\s*(\d+)\s*min)?\s*layover at\s+(.+?)(?:\.|$)"`).
- **`flex_search.py:32` (`shift_dates`)** — pattern reused in `queries.py`, generalized to take a per-pair length.
- **`flex_search.py:194-202` (`load_price_record`/`save_price_record`)** — port into `history.py` with an atomic write (write to `.tmp`, `os.replace`).
- **`send_latest.py`** — its formatting layout (overall best, per-route ranked combos with medal emojis, timestamp footer) is the model for `flight_tracker.format`. Keep the look; rebuild it over the new data shape (`booking_shape`, layover info).

## Verification

1. **Unit tests** (`pytest tests/`):
   - `test_queries.py`: 15 dep × 3 lengths = 45 pairs; one-way return dedupe yields the expected unique set (~17).
   - `test_extractor.py`: feeds captured aria-labels (saved as fixtures from a real run) and asserts parsed `Candidate` fields, including multi-layover cases.
   - `test_constraints.py`: a candidate with one 7h layover is dropped; one with two 2h layovers passes; nonstop passes regardless of `max_layover`.
   - `test_combine.py`: given canned per-leg candidate lists, the ranker picks the right open-jaw composition and the right shape (RT vs open-jaw) per pair.

2. **Dry-run smoke** (`python search.py --config config.json --limit-pairs 2 --dry-run`):
   - `--dry-run` prints the query plan without launching a browser. Verify it lists ~92 unique queries for the full window, ~6 for `--limit-pairs 2`.

3. **Live smoke** (`python search.py --config config.json --limit-pairs 1`):
   - Runs the full pipeline against a single (dep, ret) pair (~5 scrapes: 1 RT + 2 outbound + 1 return + dedupe). Should print a ranked summary + JSON, and `history/<ts>_*` artifacts should exist for each scrape.

4. **Full sweep**: `python search.py --config config.json` end-to-end. Confirm:
   - All ~92 scrapes executed (or recorded errors per query in the summary).
   - `price_history.json` gains a new entry under `sweep_history` with `ranked_pairs`, `overall_best`, `prev_all_time_low`.
   - JSON output is valid and contains the orchestrator-consumable schema.

5. **Idempotency**: re-run within a few minutes. Same pairs, similar prices (modulo airline pricing drift), and `price_history.json` grows by exactly one snapshot.

## Out of Scope

- Scheduling, cron, alert thresholds, WhatsApp delivery — handled by the orchestrator agent.
- Booking the ticket / opening Google Flights URLs in a browser — orchestrator's domain.
- Tracking carry-on/checked-bag fees — Google Flights' base fare only.
- Verifying the return leg's layover for round-trip-shape options (see "Known limitation"). Open-jaw covers the same combinations with full constraint enforcement, so this isn't a blind spot in practice.
