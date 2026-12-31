"""Data-integrity tests for the nightly sync script."""

import json

import pytest

from src.converters import sync_holidays as sync


def _table(rows):
    body = "".join(
        f"<tr><td>Mon</td><td>Jan {day}</td><td>{name}</td><td>{h_type}</td></tr>"
        for day, name, h_type in rows
    )
    return (
        "<html><body><table class='country-table'>"
        f"<tr><th>placeholder</th></tr>{body}</table></body></html>"
    )


def test_nth_weekday_returns_none_when_it_does_not_exist():
    # February 2024 has exactly four Sundays; a fifth does not exist.
    assert sync.get_nth_weekday_of_month(2024, 2, 6, 5) is None
    assert sync.get_nth_weekday_of_month(2024, 2, 6, 4) is not None


def test_normalise_name_ignores_markers_and_punctuation():
    assert sync._normalise_name("Duruthu Full Moon Poya Day *†") == sync._normalise_name(
        "duruthu full moon poya day"
    )


def test_sync_aborts_when_the_scrape_is_too_small(tmp_path, requests_mock, monkeypatch):
    monkeypatch.setattr(sync, "JSON_DIR", tmp_path)
    url = sync.SOURCE_URL_TEMPLATE.format(year=2024)
    requests_mock.get(url, text=_table([(1, "New Year's Day", "National Holiday")]))

    assert sync.sync_year(2024) is False
    assert not (tmp_path / "2024.json").exists()


def test_sync_refuses_to_truncate_existing_data(tmp_path, requests_mock, monkeypatch):
    monkeypatch.setattr(sync, "JSON_DIR", tmp_path)
    existing = [
        {
            "uid": f"sl_{i}@srilanka-holidays.api",
            "summary": f"Holiday {i}",
            "categories": ["Public Holiday"],
            "start": f"2024-01-{i:02d}",
            "end": f"2024-01-{i + 1:02d}",
        }
        for i in range(1, 26)
    ]
    (tmp_path / "2024.json").write_text(json.dumps(existing), encoding="utf-8")

    url = sync.SOURCE_URL_TEMPLATE.format(year=2024)
    rows = [(i, f"Holiday {i}", "National Holiday") for i in range(1, 6)]
    requests_mock.get(url, text=_table(rows))

    assert sync.sync_year(2024) is False
    assert json.loads((tmp_path / "2024.json").read_text(encoding="utf-8")) == existing


def test_sync_preserves_uid_and_categories_for_matched_holidays(
    tmp_path, requests_mock, monkeypatch
):
    monkeypatch.setattr(sync, "JSON_DIR", tmp_path)
    committed = {
        "uid": "sl_999@srilanka-holidays.api",
        "summary": "Duruthu Full Moon Poya Day *†",
        "categories": ["Public Holiday", "Bank Holiday", "Poya Holiday"],
        "start": "2024-01-25",
        "end": "2024-01-26",
    }
    (tmp_path / "2024.json").write_text(json.dumps([committed]), encoding="utf-8")

    url = sync.SOURCE_URL_TEMPLATE.format(year=2024)
    rows = [(25, "Duruthu Full Moon Poya Day", "Poya Day")] + [
        (day, f"Holiday {day}", "National Holiday") for day in range(1, 25)
    ]
    requests_mock.get(url, text=_table(rows))

    assert sync.sync_year(2024) is True

    data = json.loads((tmp_path / "2024.json").read_text(encoding="utf-8"))
    matched = [entry for entry in data if entry["start"] == "2024-01-25"]
    assert len(matched) == 1
    assert matched[0]["uid"] == "sl_999@srilanka-holidays.api"
    assert matched[0]["categories"] == committed["categories"]

    # New holidays continue the global UID sequence instead of restarting.
    new_entries = [entry for entry in data if entry["uid"].startswith("sl_1000@")]
    assert new_entries


def test_find_poya_gap_accepts_monthly_poya():
    from src.converters.sync_holidays import find_poya_gap

    entries = [
        {"summary": "Duruthu Full Moon Poya Day *†", "start": "2028-01-12"},
        {"summary": "Navam Full Moon Poya Day *†", "start": "2028-02-10"},
        {"summary": "Day following Vesak Full Moon Poya Day *†‡", "start": "2028-05-09"},
    ]
    assert find_poya_gap(entries) is None


def test_find_poya_gap_reports_the_2028_style_gap():
    from src.converters.sync_holidays import find_poya_gap

    entries = [
        {"summary": "Duruthu Full Moon Poya Day *†", "start": "2028-01-12"},
        {"summary": "Nawam Full Moon Poya Day *†", "start": "2028-02-25"},
    ]
    assert find_poya_gap(entries) == ("2028-01-12", "2028-02-25", 44)
