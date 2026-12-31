"""Sanity checks on the committed holiday data.

Full-moon Poya days are roughly 29.5 days apart, so consecutive Poya days in a
year should never be more than about a month apart. The 2028 data once had a
44-day gap (Duruthu 12 Jan -> Nawam 25 Feb), which these tests now catch.
"""

import json
import re
from datetime import date
from pathlib import Path

import pytest

JSON_DIR = Path(__file__).resolve().parents[1] / "data" / "holidays" / "json"
YEARS = sorted(int(p.stem) for p in JSON_DIR.glob("*.json") if p.stem.isdigit())
POYA = re.compile(r"Full Moon Poya Day")
MAX_POYA_GAP_DAYS = 31


def _load(year):
    return json.loads((JSON_DIR / f"{year}.json").read_text(encoding="utf-8"))


def _poya_dates(year):
    return sorted(
        date.fromisoformat(h["start"])
        for h in _load(year)
        if POYA.search(h["summary"]) and not h["summary"].startswith("Day ")
    )


def test_year_files_exist():
    assert YEARS, "no yearly JSON files found"


@pytest.mark.parametrize("year", YEARS)
def test_poya_days_are_roughly_monthly(year):
    poya = _poya_dates(year)
    # 12 full moons a year, or 13 when two fall in one calendar year (Adhi Poson).
    assert 12 <= len(poya) <= 13, f"{year}: {len(poya)} Poya days"
    gaps = [(b - a).days for a, b in zip(poya, poya[1:])]
    assert max(gaps) <= MAX_POYA_GAP_DAYS, (
        f"{year}: Poya gap of {max(gaps)} days between "
        f"{poya[gaps.index(max(gaps))]} and {poya[gaps.index(max(gaps)) + 1]}"
    )


@pytest.mark.parametrize("year", YEARS)
def test_uids_are_unique_and_entries_are_sorted(year):
    entries = _load(year)
    uids = [h["uid"] for h in entries]
    assert len(uids) == len(set(uids)), f"{year}: duplicate UIDs"
    starts = [h["start"] for h in entries]
    assert starts == sorted(starts), f"{year}: entries are not sorted by date"


@pytest.mark.parametrize("year", YEARS)
def test_end_is_exclusive_next_day(year):
    from datetime import timedelta

    for h in _load(year):
        start = date.fromisoformat(h["start"])
        assert date.fromisoformat(h["end"]) == start + timedelta(days=1), h["uid"]
