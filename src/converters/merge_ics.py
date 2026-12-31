"""Merge the per-year ICS files into a single master calendar."""

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ICS_DIR = REPO_ROOT / "data" / "holidays" / "ics"
LEGACY_ICS_DIR = "ics"

MASTER_FILENAME = "srilanka-holidays.ics"


def _read_logical_lines(filepath):
    """Read an ICS file and unfold RFC 5545 continuation lines.

    A folded line starts with a space or a tab and continues the previous
    logical line. Reading the file line-by-line without unfolding silently
    corrupts long SUMMARY/DESCRIPTION values.
    """
    with open(filepath, "r", encoding="utf-8") as f:
        raw = f.read()

    logical = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and logical:
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def _year_from_filename(filename):
    match = re.match(r"^(\d{4})\.ics$", filename)
    return int(match.group(1)) if match else None


def merge_all_ics(ics_dir=None):
    """Merge every ``<year>.ics`` file in ``ics_dir`` into the master calendar."""
    if ics_dir is None:
        ics_dir = str(DEFAULT_ICS_DIR) if DEFAULT_ICS_DIR.is_dir() else LEGACY_ICS_DIR

    output_file = os.path.join(ics_dir, MASTER_FILENAME)

    files = sorted(
        f
        for f in os.listdir(ics_dir)
        if f.endswith(".ics") and f != MASTER_FILENAME
    )
    years = sorted(y for y in (_year_from_filename(f) for f in files) if y)
    year_label = f"{years[0]}-{years[-1]}" if years else "holiday"

    vtimezone = [
        "BEGIN:VTIMEZONE",
        "TZID:Asia/Colombo",
        "X-LIC-LOCATION:Asia/Colombo",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0530",
        "TZOFFSETTO:+0530",
        "TZNAME:+0530",
        "DTSTART:19700101T000000",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    master_content = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//NimuthuGanegoda//Sri Lanka Holidays//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Sri Lanka Master Calendar",
        "X-WR-TIMEZONE:Asia/Colombo",
        f"X-WR-CALDESC:Comprehensive collection of Sri Lankan public, bank, and mercantile holidays ({year_label}).",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]
    master_content.extend(vtimezone)

    event_count = 0
    for filename in files:
        filepath = os.path.join(ics_dir, filename)
        in_event = False
        for line in _read_logical_lines(filepath):
            line = line.strip()
            if line == "BEGIN:VEVENT":
                in_event = True
            if in_event:
                # Adjust DTSTART/DTEND for Apple compatibility: date-only values
                # stay untouched, everything else gets an explicit TZID.
                if line.startswith("DTSTART") and "VALUE=DATE" not in line:
                    line = line.replace("DTSTART:", "DTSTART;TZID=Asia/Colombo:")
                if line.startswith("DTEND") and "VALUE=DATE" not in line:
                    line = line.replace("DTEND:", "DTEND;TZID=Asia/Colombo:")

                master_content.append(line)
            if line == "END:VEVENT":
                in_event = False
                event_count += 1

    master_content.append("END:VCALENDAR")

    # Write with CRLF line endings (mandatory for some clients)
    with open(output_file, "wb") as f:
        f.write("\r\n".join(master_content).encode("utf-8"))
        f.write(b"\r\n")

    print(
        f"Successfully merged {len(files)} files ({event_count} events) into "
        f"{output_file} with CRLF and VTIMEZONE"
    )
    return output_file


if __name__ == "__main__":
    merge_all_ics()
