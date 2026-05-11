# Claw Changes

**Author:** ran_claw (main agent)
**Date:** 2026-05-11

## What & Why

Added **layover/中转停留时长** information to the flight search output.

Previously, the scraper parsed layover data from Google Flights (`Candidate.layovers`) but it was **discarded** when converting to `LegResult`. Now it's preserved and displayed.

## Files Modified

### 1. `flight_tracker/combine.py`
- Added `layovers: List[Dict[str, Any]]` field to `LegResult` dataclass
- Updated `candidate_to_leg()` to carry over layover data: `[{"airport": "HKG", "minutes": 150}]`
- This makes layover info appear in the JSON output (via `dataclasses.asdict`)

### 2. `flight_tracker/format.py`
- Added `_layover_str()` helper — formats layover list to e.g. `" · HKG 2h30m"`
- Updated `format_summary()` to append layover string to both the overall best line and each ranked pair line

### 3. `telegram_runner.py`
- Added `_fmt_layovers()` inner function — same logic as `_layover_str()` but with Telegram-style brackets: `[HKG 2h30m]`
- Updated `format_telegram()` to display layover after best result and in Top 5 list

## Display Changes

Before:
```
7/15→8/5 · $1,446 · Cathay Pacific · ≤1停
```

After:
```
7/15→8/5 · $1,446 · Cathay Pacific · ≤1停
  中转：[HKG 2h30m]
```

### 4. `search.py` **(revision)**
- Added `_winning_layovers()` helper — extracts raw layover list `[{"airport":"HKG","minutes":150}]` from the winning shape's outbound leg
- Added `"layovers"` field to both `overall_best` and each `ranked_pairs` entry in the JSON payload

### 5. `telegram_runner.py` **(revision)**
- Fixed `_fmt_layovers()` — now reads from the flat `"layovers"` JSON field instead of navigating the missing `options` structure
- (Bug found: original implementation tried to access `options` which doesn't exist in the simplified JSON output)

### 6. `flight_tracker/extractor.py` **(revision — bug fix)**
- Fixed `parse_aria_label()` regex: added `(?:overnight )?` before `layover at`
- Google Flights adds "overnight" modifier for layovers >12h (e.g. "18 hr 40 min overnight layover at HKG")
- Without this fix, any overnight layover was silently dropped from the Candidate

## Notes

- Only outbound-leg layovers are shown (most relevant for departure decision)
- Round-trip shape with no layover shows "直达" (direct/confirmed nonstop) instead
- Layover data comes from Google Flights `aria-label` parsing; format is `{airport code} {X}h{Y}m`
- Google Flights may add qualifiers like "overnight" before "layover" — regex handles these
