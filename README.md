# 🇱🇰 Sri Lanka Holidays API

<div align="center">

![License](https://img.shields.io/github/license/NimuthuGanegoda/Mirai-Koyomi?style=for-the-badge&color=blue)
![Data Coverage](https://img.shields.io/badge/Data-2021--2028-blue?style=for-the-badge)
![Tests](https://img.shields.io/github/actions/workflow/status/NimuthuGanegoda/Mirai-Koyomi/tests.yml?branch=master&label=tests&style=for-the-badge)

</div>

---

## 📖 **Description**

Sri Lanka Holidays API is an asynchronous FastAPI application that provides data about Sri Lankan public, bank and mercantile holidays. The API uses Redis for caching with a fallback to local JSON file reads, so it keeps serving data when Redis is unavailable.

It serves data for the years **2021 to 2028**. 2027 follows the official Government Gazette (Extraordinary No. 2493/05, 16 June 2026). 2028 is **tentative** until its gazette is published, so treat it as subject to change.

### Data provenance

The nightly sync (`src/converters/sync_holidays.py`) scrapes [officeholidays.com](https://www.officeholidays.com/countries/sri-lanka) and writes `data/holidays/json/<year>.json`. Committed UIDs and category sets are preserved across syncs so calendar subscriptions do not see duplicate events. Always confirm dates for the current year against the Government Gazette before relying on them.

---

## ⚡ **Quick Subscription (Apple/Google/Outlook)**

For the most secure and reliable experience, use the direct HTTPS raw link below for your calendar subscription:

**Master Calendar Link (2021-2028):**  
`https://raw.githubusercontent.com/NimuthuGanegoda/Mirai-Koyomi/master/data/holidays/ics/srilanka-holidays.ics`

**[Connect to Apple Calendar (Webcal)](webcal://raw.githubusercontent.com/NimuthuGanegoda/Mirai-Koyomi/master/data/holidays/ics/srilanka-holidays.ics)**

> 💡 **Note**: Always use the **HTTPS** `raw.githubusercontent.com` link to avoid insecure connection warnings and ensure the direct `.ics` file is delivered to your application. For Apple devices, clicking the Webcal link will automatically prompt you to subscribe.

---

## ✨ **Core Features**

*   🚀 **FastAPI Backend**: Built with Python's FastAPI for high performance and asynchronous request handling.
*   📅 **Extended Coverage**: Holiday data spanning **2021 through 2028**.
*   🔒 **Secure Access**: Authenticated endpoints using API key validation (via the `X-API-Key` header or the `api_key` query parameter).
*   ⚡ **Redis Caching & Fallback**: Fast lookups via Redis for API keys and holiday data. Falls back to local JSON files and environment variables when Redis is unavailable.
*   🔄 **Combined Calendar Integration**: Build an aggregated `.ics` calendar from a personal ICS feed alongside Sri Lankan public holidays.
*   🛡️ **SSRF Protection**: User-supplied ICS URLs are validated and re-checked at connect time against non-global IP ranges.
*   🧪 **Tested**: `pytest` suite covering the endpoints, auth paths, SSRF validation and data integrity, run on pushes to `master` and on pull requests.

---

## ⚙️ **Configuration & Environment Variables**

The application reads a `.env` file (ignored by git) or standard environment variables:

| Variable | Description |
|----------|-------------|
| `API_KEYS` | Comma-separated list of fallback API keys used when Redis is unavailable. Blank entries are ignored. |
| `REDIS_HOST` | Hostname of the Redis server. |
| `REDIS_PORT` | Port number of the Redis server (default `6379`). A non-numeric value disables Redis instead of crashing the app. |
| `REDIS_USERNAME` | Username for Redis authentication (optional). |
| `REDIS_PASSWORD` | Password for Redis authentication (optional). |
| `CORS_ALLOWED_ORIGINS` | Comma-separated origins allowed to call the API from a browser. CORS is disabled when unset. |
| `ENV` | Set to `DEV` to mount the static site under `/public`. |
| `VERCEL` | Set to `1` when deploying on Vercel to route the root URL to `/index.html`. |

> The Redis client needs the **RedisJSON** module for API-key storage (`JSON.GET`). Without it the API still works — every request falls back to `API_KEYS`.

---

## 🛣️ **API Endpoints**

### Public & Documentation
*   `GET /public` - Serves the home page (only when `ENV=DEV`).
*   `GET /docs` - Swagger UI documentation.
*   `GET /redoc` - ReDoc API documentation.

### Unauthenticated APIs
*   `GET|HEAD /api/v1/health` - Simple health check.
*   `GET /api/v1/master_calendar` - The master Sri Lanka Holidays ICS feed (2021-2028).

### Authenticated APIs
*(Require a valid API key passed via the `X-API-Key` header or the `api_key` query parameter)*

*   `GET /api/v1/status` - Operational status, Redis connectivity, version info and a UTC timestamp.
*   `GET /api/v1/version` - Current API version and data store limits.
*   `GET /api/v1/coverage?year=YYYY` - Checks data coverage for a year.
*   `GET /api/v1/check_holiday?year&month&day` - Checks whether a date is a holiday.
*   `GET /api/v1/holiday_info?year&month&day` - Detailed information about a holiday on a date.
*   `GET /api/v1/holidays?year&month&type&format` - Lists holidays, with optional month, type and `simple`/`full` formatting.
*   `GET /api/v1/combined_calendar?ics_url` - Merges a user-provided ICS feed with the master calendar.

---

## 📂 **Project Structure**

```bash
.
├── 📁 data/holidays/       # Holiday datasets
│   ├── 📁 json/            # JSON (source of truth)
│   ├── 📁 ics/             # Per-year ICS + srilanka-holidays.ics master
│   ├── 📁 csv/             # CSV exports
│   └── 📁 xml/             # XML exports
├── 📁 public/              # Static website assets
├── 📁 src/
│   ├── 📁 api/app.py       # FastAPI application
│   └── 📁 converters/      # ICS/JSON/CSV/XML converters and the nightly sync
├── 📁 tests/               # pytest suite
├── 📁 requirements/        # base.txt, github.txt, dev.txt
└── 📄 README.md
```

`json/`, `ics/`, `csv/` and `xml/` at the repository root are symlinks to `data/holidays/*` for backwards compatibility.

---

## 🛠️ **Local Development**

1. **Clone the repository.**
2. **Install dependencies:**
   ```bash
   pip install -r requirements/dev.txt
   ```
3. **Set up your `.env` file** matching the configuration section above.
4. **Run the development server:**
   ```bash
   uvicorn app:app --reload
   ```

### Running the tests

```bash
python -m pytest tests/ src/tests/ -q
```

### Updating holiday data

```bash
# Sync the current year and the following two
python src/converters/sync_holidays.py

# Sync specific years
python src/converters/sync_holidays.py 2027 2028

# Sync every year that has a data file
python src/converters/sync_holidays.py --all
```

The sync refuses to overwrite a year when the scrape returns fewer than 20 holidays, fewer than half of the entries already stored, or a gap of more than 31 days between full-moon Poya days (a sign that a Poya is missing or misdated). It reuses existing UIDs so calendar clients do not see churn.

The data-integrity tests in `tests/test_data_integrity.py` apply the same Poya-gap rule to every committed year.

To regenerate the derived formats from an ICS file:

```bash
python src/converters/icalendar_to_csv.py data/holidays/ics/2027.ics
python src/converters/icalendar_to_xml.py data/holidays/ics/2027.ics
python src/converters/icalendar_to_json.py data/holidays/ics/2027.ics
python src/converters/merge_ics.py
```

Each converter accepts an optional `output_dir=` argument.

---

<div align="center">
Developed for the Sri Lankan Developer Community.
</div>
