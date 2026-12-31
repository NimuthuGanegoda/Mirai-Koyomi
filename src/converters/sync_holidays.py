"""Sync Sri Lankan holiday data from officeholidays.com into the JSON data store.

The committed JSON files are the source of truth for UIDs and categories, so
this script reuses them wherever a scraped holiday can be matched. That keeps
calendar subscriptions stable: an unchanged holiday keeps its UID and is not
re-imported as a brand new event on every nightly run.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parents[2]
JSON_DIR = BASE_DIR / "data" / "holidays" / "json"
SOURCE_URL_TEMPLATE = "https://www.officeholidays.com/countries/sri-lanka/{year}"

UID_DOMAIN = "@srilanka-holidays.api"
REQUEST_TIMEOUT = 30
MIN_EXPECTED_HOLIDAYS = 20
MIN_RATIO_OF_EXISTING = 0.5
# Consecutive full-moon Poya days are about 29.5 days apart; a larger gap means
# a Poya was dropped or misdated, so the year is not written.
MAX_POYA_GAP_DAYS = 31


def get_nth_weekday_of_month(year, month, weekday, n):
    """Return the n-th ``weekday`` of ``month``, or None when it does not exist.

    The previous implementation kept counting into the following month, which
    silently produced a wrong date for months without an n-th occurrence.
    """
    count = 0
    current = datetime(year, month, 1)
    while current.month == month:
        if current.weekday() == weekday:
            count += 1
            if count == n:
                return current
        current += timedelta(days=1)
    return None


def get_observances(year):
    static_obs = [
        {"month": 10, "day": 1, "name": "Children's Day"},
        {"month": 10, "day": 6, "name": "Teachers' Day"},
    ]

    observances = []
    for obs in static_obs:
        d = datetime(year, obs["month"], obs["day"])
        observances.append(
            {
                "name": obs["name"],
                "start": d.strftime("%Y-%m-%d"),
                "end": (d + timedelta(days=1)).strftime("%Y-%m-%d"),
            }
        )

    # Mother's Day (2nd Sunday in May)
    md = get_nth_weekday_of_month(year, 5, 6, 2)
    if md is not None:
        observances.append(
            {
                "name": "Mother's Day",
                "start": md.strftime("%Y-%m-%d"),
                "end": (md + timedelta(days=1)).strftime("%Y-%m-%d"),
            }
        )

    # Father's Day (3rd Sunday in June)
    fd = get_nth_weekday_of_month(year, 6, 6, 3)
    if fd is not None:
        observances.append(
            {
                "name": "Father's Day",
                "start": fd.strftime("%Y-%m-%d"),
                "end": (fd + timedelta(days=1)).strftime("%Y-%m-%d"),
            }
        )

    return observances


def get_markers(summary, type_text):
    """Derive the official Sri Lankan marker suffixes for a holiday.

    The markers are ``*`` public, ``†`` bank and ``‡`` mercantile. This is a
    heuristic over the source site's own type column; holidays that already
    exist in the JSON store keep their committed categories instead (see
    ``sync_year``), so the heuristic only affects genuinely new entries.
    """
    markers = ""
    is_public = any(
        x in type_text.lower() or x in summary.lower()
        for x in ["public", "national", "poya"]
    )
    is_bank = any(
        x in type_text.lower() or x in summary.lower()
        for x in ["public", "bank", "poya"]
    )
    is_merc = any(
        x in type_text.lower() or x in summary.lower()
        for x in [
            "public",
            "mercantile",
            "new year",
            "thai pongal",
            "may day",
            "christmas",
        ]
    )

    if is_public:
        markers += "*"
    if is_bank:
        markers += "†"
    if is_merc:
        markers += "‡"
    return markers


def _normalise_name(name):
    """Normalise a holiday name for matching scraped rows against stored data."""
    text = str(name or "").lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _categories_from_markers(markers, name):
    categories = []
    if "*" in markers:
        categories.append("Public Holiday")
    if "†" in markers:
        categories.append("Bank Holiday")
    if "‡" in markers:
        categories.append("Mercantile Holiday")
    if "Poya" in name and "Poya Holiday" not in categories:
        categories.append("Poya Holiday")
    return categories


def _parse_holiday_rows(rows, year):
    """Yield holiday dicts for a year, reporting rows that cannot be parsed."""
    holidays_count = 0
    skipped = 0
    for row in rows:
        cols = row.find_all("td")
        if len(cols) < 4:
            skipped += 1
            continue

        # Format: Day, Date, Holiday Name, Type, Comments
        date_raw = cols[1].text.strip()  # e.g., "Jan 15"
        name = cols[2].text.strip()
        h_type = cols[3].text.strip()

        try:
            date_obj = datetime.strptime(f"{date_raw} {year}", "%b %d %Y")
        except ValueError:
            skipped += 1
            continue

        start_date = date_obj.strftime("%Y-%m-%d")
        end_date = (date_obj + timedelta(days=1)).strftime("%Y-%m-%d")
        markers = get_markers(name, h_type)
        summary = f"{name} {markers}".strip()

        holidays_count += 1
        yield {
            "uid": "",  # assigned by sync_year once the sequence is known
            "summary": summary,
            "categories": _categories_from_markers(markers, name),
            "start": start_date,
            "end": end_date,
        }

    if skipped:
        print(f"Warning: skipped {skipped} unparseable row(s) for {year}.")


def find_poya_gap(entries):
    """Return (earlier, later, gap_days) for the widest Poya gap above the limit.

    Returns None when every gap between consecutive full-moon Poya days is
    within MAX_POYA_GAP_DAYS. "Day following ... Poya" entries are not Poya
    days themselves and are ignored.
    """
    poya = sorted(
        datetime.strptime(e["start"], "%Y-%m-%d")
        for e in entries
        if "Full Moon Poya Day" in e["summary"] and not e["summary"].startswith("Day ")
    )
    worst = None
    for a, b in zip(poya, poya[1:]):
        gap = (b - a).days
        if gap > MAX_POYA_GAP_DAYS and (worst is None or gap > worst[2]):
            worst = (a.date().isoformat(), b.date().isoformat(), gap)
    return worst


def _load_existing(year):
    """Load the stored data for a year, returning (entries, by_name, by_start)."""
    path = JSON_DIR / f"{year}.json"
    if not path.is_file():
        return [], {}, {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Warning: could not read existing data for {year}: {exc}")
        return [], {}, {}

    by_name = {}
    by_start = {}
    for entry in data:
        by_name.setdefault(_normalise_name(entry.get("summary")), entry)
        by_start.setdefault(entry.get("start"), entry)
    return data, by_name, by_start


def _next_uid_sequence():
    """Return the next free number in the global ``sl_<n>@...`` UID sequence."""
    max_seq = 0
    for path in JSON_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for entry in data:
            match = re.match(r"^sl_(\d+)@srilanka-holidays\.api$", str(entry.get("uid", "")))
            if match:
                max_seq = max(max_seq, int(match.group(1)))
    return max_seq + 1


def _observance_uid(existing_by_start, date_str):
    """Reuse the stored observance UID for a date, or mint a stable one."""
    existing = existing_by_start.get(date_str)
    if existing and str(existing.get("uid", "")).startswith("sl_obs_"):
        return existing["uid"]
    return f"sl_obs_{date_str.replace('-', '')}{UID_DOMAIN}"


def sync_year(year):
    """Scrape one year and update its JSON file. Returns True on success."""
    url = SOURCE_URL_TEMPLATE.format(year=year)
    print(f"Syncing {year} from {url}...")

    try:
        response = requests.get(
            url, headers={"User-Agent": "Mozilla/5.0"}, timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        print(f"Error syncing {year}: {exc}")
        return False

    soup = BeautifulSoup(response.text, "html.parser")
    table = soup.find("table", class_="country-table")
    if not table:
        print(f"No table found for {year}; refusing to overwrite existing data.")
        return False

    rows = table.find_all("tr")[1:]  # Skip header
    scraped = list(_parse_holiday_rows(rows, year))

    if not scraped:
        print(f"No holidays parsed for {year}; refusing to overwrite existing data.")
        return False

    existing, existing_by_name, existing_by_start = _load_existing(year)

    # Guard against a partial scrape truncating a complete data file.
    if len(scraped) < MIN_EXPECTED_HOLIDAYS:
        print(
            f"Aborting {year}: only {len(scraped)} holidays parsed "
            f"(expected at least {MIN_EXPECTED_HOLIDAYS})."
        )
        return False
    gap = find_poya_gap(scraped)
    if gap:
        print(
            f"Aborting {year}: Poya days {gap[0]} and {gap[1]} are {gap[2]} days apart "
            f"(limit {MAX_POYA_GAP_DAYS}); a Poya is probably missing or misdated."
        )
        return False
    if existing and len(scraped) < len(existing) * MIN_RATIO_OF_EXISTING:
        print(
            f"Aborting {year}: parsed {len(scraped)} holidays but "
            f"{len(existing)} are stored (below the {MIN_RATIO_OF_EXISTING:.0%} safety threshold)."
        )
        return False

    # Reuse committed UIDs and categories for holidays that already exist so
    # calendar clients do not see churn on every sync.
    next_seq = _next_uid_sequence()
    matched = 0
    for holiday in scraped:
        stored = existing_by_name.get(_normalise_name(holiday["summary"]))
        if stored is None:
            stored = existing_by_start.get(holiday["start"])
        if stored is not None:
            holiday["uid"] = stored.get("uid") or ""
            if stored.get("categories"):
                holiday["categories"] = stored["categories"]
            matched += 1
        if not holiday["uid"]:
            holiday["uid"] = f"sl_{next_seq}{UID_DOMAIN}"
            next_seq += 1

    # Add observances that do not collide with an existing holiday.
    existing_starts = {h["start"] for h in scraped}
    observances = get_observances(year)
    for obs in observances:
        if obs["start"] in existing_starts:
            continue
        scraped.append(
            {
                "uid": _observance_uid(existing_by_start, obs["start"]),
                "summary": obs["name"],
                "categories": ["Observance"],
                "start": obs["start"],
                "end": obs["end"],
            }
        )

    scraped.sort(key=lambda x: (x["start"], x["summary"]))

    json_path = JSON_DIR / f"{year}.json"
    temp_path = json_path.with_suffix(".json.tmp")
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(scraped, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(temp_path, json_path)
    except OSError as exc:
        print(f"Error writing {json_path}: {exc}")
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        return False

    print(
        f"Updated {json_path} with {len(scraped)} entries "
        f"({matched} matched existing, {len(observances)} observance(s) considered)."
    )
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "years",
        nargs="*",
        type=int,
        help="Years to sync (default: the current year and the following two).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Sync every year that already has a data file.",
    )
    args = parser.parse_args(argv)

    if args.all:
        years = sorted(
            int(p.stem) for p in JSON_DIR.glob("*.json") if p.stem.isdigit()
        )
    elif args.years:
        years = args.years
    else:
        current_year = datetime.now().year
        years = list(range(current_year, current_year + 3))

    if not years:
        print("No years to sync.")
        return 0

    results = {year: sync_year(year) for year in years}
    failed = [year for year, ok in results.items() if not ok]
    if failed:
        print(f"Sync failed for: {', '.join(str(y) for y in failed)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
