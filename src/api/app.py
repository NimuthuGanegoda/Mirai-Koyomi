"""
Sri Lanka Holidays API

Main module for the API
Author: NimuthuGanegoda (https://github.com/NimuthuGanegoda)
License: MIT License
URL: https://github.com/NimuthuGanegoda/Mirai-Koyomi

API endpoints:
    [Frontend]
    ------------
    - /public (home page)

    [API - No Auth]
    ------------
    - /api/v1/health (health check - GET/HEAD request)
    - /api/v1/master_calendar (master Sri Lanka Holidays ICS feed)

    [API - With Auth]
    ------------
    - /api/v1/status (status of the API)
    - /api/v1/version (version of the API)
    - /api/v1/coverage (check data coverage for a given year)
    - /api/v1/check_holiday (check whether a given date is a holiday or not)
    - /api/v1/holiday_info (information about a given holiday)
    - /api/v1/holidays (list of holidays for a given year/month)
    - /api/v1/combined_calendar (merge a personal ICS feed with the master ICS)

Docs:
    - /docs (Swagger UI)
    - /redoc (ReDoc)
"""

# pylint: disable=import-error
import hashlib
import json
import aiofiles
import logging
import os
import asyncio
import socket
import ssl
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from secrets import compare_digest
from typing import Annotated
from urllib.parse import urlparse

import httpx
import httpcore
import ipaddress
import redis
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, FileResponse
from fastapi.security import APIKeyHeader, APIKeyQuery
from fastapi.staticfiles import StaticFiles
from icalendar import Calendar


class SafeNetworkBackend(httpcore.AsyncNetworkBackend):
    """Network backend that refuses to open a connection to a non-global IP.

    The connection is re-resolved here (rather than trusting the URL validation
    step) so that a DNS answer cannot change between the check and the connect.
    """

    def __init__(self):
        self.backend = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        **kwargs,
    ) -> httpcore.AsyncNetworkStream:
        loop = asyncio.get_running_loop()
        try:
            addrinfo = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as e:
            raise httpcore.ConnectError(f"DNS resolution failed: {e}")

        valid_ip = None
        for family, type_, proto, canonname, sockaddr in addrinfo:
            ip = sockaddr[0]
            try:
                ip_obj = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if _is_global_unicast(ip_obj):
                valid_ip = ip
                break

        if not valid_ip:
            raise httpcore.ConnectError("Connection to local or private IP is not allowed")

        return await self.backend.connect_tcp(
            valid_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            **kwargs,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        **kwargs,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("Unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self.backend.sleep(seconds)


class SafeAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        verify = kwargs.get("verify", True)
        limits = kwargs.get("limits", httpx.Limits())
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=verify if isinstance(verify, ssl.SSLContext) else httpcore.default_ssl_context(),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            http1=kwargs.get("http1", True),
            http2=kwargs.get("http2", False),
            retries=kwargs.get("retries", 0),
            local_address=kwargs.get("local_address", None),
            uds=kwargs.get("uds", None),
            network_backend=SafeNetworkBackend(),
        )


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
logger.info("Loading environment variables from .env file")
load_dotenv()

# Define API version
API_VERSION = "1.1.2"

# Repository root. This file lives in <root>/src/api/app.py, so the layout is
# resolved from the module location instead of the process working directory.
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data" / "holidays"
JSON_DIR = DATA_DIR / "json"
ICS_DIR = DATA_DIR / "ics"
PUBLIC_DIR = BASE_DIR / "public"

# Data store year limits. YEAR_MIN is fixed; YEAR_MAX is derived from the data
# files that actually exist so adding a new year needs no code change.
YEAR_MIN = 2021
try:
    _available_years = [
        int(p.stem) for p in JSON_DIR.glob("*.json") if p.stem.isdigit()
    ]
    YEAR_MAX = max(_available_years) if _available_years else 2028
except OSError:  # pragma: no cover - defensive
    logger.error("Could not enumerate holiday data files; using fallback YEAR_MAX.")
    YEAR_MAX = 2028

# Get fallback API keys from environment variables
FALLBACK_API_KEYS = [
    key.strip() for key in os.getenv("API_KEYS", "").split(",") if key.strip()
]

# Define API key schemes for authentication (header and query parameter)
api_key_header_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)
api_key_query_scheme = APIKeyQuery(name="api_key", auto_error=False)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Close the Redis connection pool on shutdown."""
    yield
    if REDIS_CLIENT is not None:
        try:
            REDIS_CLIENT.close()
        except Exception:  # pragma: no cover - best effort cleanup
            logger.error("Failed to close Redis connection")


app = FastAPI(lifespan=lifespan)

# CORS is opt-in: set CORS_ALLOWED_ORIGINS to a comma separated list of origins
# when the web frontend is served from a different host than the API.
_cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["X-API-Key"],
    )


@app.middleware("http")
async def add_security_headers(request, call_next):
    """Add baseline security headers to every response."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


# Mount static files on dev server
if os.getenv("ENV") == "DEV":
    logger.info("Mounting static files for DEV environment")
    app.mount("/public", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")


def _make_redis_client() -> redis.Redis | None:
    """Create and verify a Redis client, returning None when it is unavailable."""
    if not os.getenv("REDIS_HOST", ""):
        logger.info("REDIS_HOST is not set; Redis caching disabled.")
        return None

    try:
        port = int(os.getenv("REDIS_PORT", 6379))
    except (TypeError, ValueError):
        logger.error("Invalid REDIS_PORT value. Redis caching disabled.")
        return None

    try:
        client = redis.Redis(
            host=os.getenv("REDIS_HOST", ""),
            port=port,
            decode_responses=True,
            username=os.getenv("REDIS_USERNAME", "") or None,
            password=os.getenv("REDIS_PASSWORD", "") or None,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        client.ping()  # Test connection
        logger.info("Redis connection established successfully.")
        return client
    except (redis.RedisError, OSError, ValueError) as exc:
        logger.error("Failed to connect to Redis (%s). Falling back to file reads.", exc)
        return None


# Initialize Redis client
REDIS_CLIENT: redis.Redis | None = _make_redis_client()


async def _redis_call(func, *args, **kwargs):
    """Run a blocking Redis call in a worker thread.

    The Redis client is synchronous; calling it directly from an async endpoint
    would block the event loop for the duration of every round trip.
    """
    return await asyncio.to_thread(func, *args, **kwargs)


def _check_key_in_redis(provided_hash: str) -> tuple[bool, bool]:
    """Look up a key hash in Redis.

    Returns ``(found_and_active, found_but_revoked)``.
    """
    json_data = REDIS_CLIENT.json().get("API_KEYS_V2", ".api_keys") or []
    if not isinstance(json_data, list):
        logger.error("Unexpected API_KEYS_V2 structure in Redis")
        return False, False

    for entry in json_data:
        if not isinstance(entry, dict):
            logger.warning("Ignoring malformed API key entry in Redis")
            continue
        stored_hash = entry.get("hash")
        if not isinstance(stored_hash, str):
            logger.warning("Ignoring API key entry without a valid hash")
            continue
        if not compare_digest(stored_hash, provided_hash):
            continue
        if entry.get("active") is False:
            return False, True
        return True, False
    return False, False


def _record_key_usage_sync(provided_hash: str) -> None:
    """Increment the per-hour usage counter for a validated key."""
    utc_now = datetime.now(timezone.utc)
    hour_str = utc_now.strftime("%Y%m%d%H")  # 2025112814
    counter_key = f"usage:{provided_hash[:16]}:{hour_str}"

    pipe = REDIS_CLIENT.pipeline()
    pipe.incr(counter_key)
    pipe.expire(counter_key, 86400 * 30)
    pipe.execute()


async def verify_api_key(
    key: str | None = Depends(api_key_header_scheme),
    query_key: str | None = Depends(api_key_query_scheme),
):
    """Validate an API key from Redis, falling back to environment variables.

    The key may be supplied either as the ``X-API-Key`` header or as the
    ``api_key`` query parameter.
    """
    key = key or query_key
    if not key:
        logger.warning("API key is missing in the request")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key. Use 'X-API-Key' header with a valid key.",
        )

    # Hash the provided key for comparison
    provided_hash = hashlib.sha256(key.encode()).hexdigest()

    # Check Redis if available
    if REDIS_CLIENT:
        try:
            logger.info("Checking API key in Redis")
            found, revoked = await _redis_call(_check_key_in_redis, provided_hash)
            if revoked:
                logger.warning("API key marked as revoked in Redis")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or revoked API key. Use 'X-API-Key' header with a valid key.",
                )
            if found:
                try:
                    await _redis_call(_record_key_usage_sync, provided_hash)
                except redis.RedisError:
                    logger.error("Failed to log usage")
                logger.info("API key validated via Redis")
                return key
            logger.warning("API key not found in Redis. Possibly invalid key")
        except redis.RedisError as exc:
            # Redis is unreachable or misconfigured: fall back to the
            # environment keys rather than rejecting every request.
            logger.error("Auth backend failed (%s); falling back to environment keys", exc)

    # Fallback to environment variables
    logger.info("Checking API key against fallback environment variables")
    if not FALLBACK_API_KEYS:
        logger.warning("No fallback API keys found in environment variables")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No valid API keys configured. Please contact the admin.",
        )
    if key in FALLBACK_API_KEYS:
        logger.info("API key validated via environment variables")
        return key

    logger.warning("Rejecting request with invalid API key")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or revoked API key. Use 'X-API-Key' header with a valid key.",
    )


def _validate_and_read_json_file(
    year: int,
) -> tuple[list[dict] | None, int | None, dict | None]:
    """Validate path and load holiday data from JSON file for the given year."""
    base_dir = JSON_DIR
    filename = base_dir / f"{year}.json"

    # Resolve the path to prevent directory traversal
    try:
        resolved_path = filename.resolve()
        inside_data_dir = resolved_path.parent.samefile(base_dir.resolve())
    except OSError:
        logger.warning("Invalid file path received: %s", filename)
        return None, status.HTTP_400_BAD_REQUEST, {"error": "Invalid file path"}

    # Ensure the resolved path is within the intended directory
    if not inside_data_dir:
        logger.warning("Invalid file path received: %s", resolved_path)
        return None, status.HTTP_400_BAD_REQUEST, {"error": "Invalid file path"}

    try:
        with open(resolved_path, "r", encoding="utf-8") as file:
            holiday_data = json.load(file)
            return holiday_data, None, None
    except FileNotFoundError:
        logger.error("Data file not found for year %s", year)
        return (
            None,
            status.HTTP_404_NOT_FOUND,
            {"error": "Data for requested year not available"},
        )
    except json.JSONDecodeError:
        logger.error("Invalid JSON format in file for year %s", year)
        return (
            None,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            {
                "error": "Invalid data format for requested year. Please notify the admin."
            },
        )


def _redis_get_cache_sync(cache_key: str) -> list | None:
    """Read and decode a cached payload (blocking Redis call)."""
    cached = REDIS_CLIENT.get(cache_key)
    if not cached:
        return None
    return json.loads(cached)


def _redis_set_cache_sync(cache_key: str, holiday_data: list) -> None:
    """Store a payload in Redis with a 24-hour TTL (blocking Redis call)."""
    REDIS_CLIENT.setex(cache_key, 86400, json.dumps(holiday_data))


async def _fetch_holiday_data(year: int) -> tuple[list[dict] | None, int | None, dict | None]:
    """Fetch holiday data from Redis cache or fallback to file reading."""
    cache_key = f"holidays:{year}"
    holiday_data = None

    # Try Redis cache
    if REDIS_CLIENT:
        try:
            logger.info("Checking Redis cache for %s", cache_key)
            holiday_data = await _redis_call(_redis_get_cache_sync, cache_key)
            if holiday_data is not None:
                logger.info("Cache hit for %s in Redis", cache_key)
                return holiday_data, None, None
        except redis.RedisError:
            logger.error(
                "Redis cache failed for %s, falling back to file read", cache_key
            )
        except json.JSONDecodeError:
            logger.error("Failed to decode cached data for %s in Redis", cache_key)

    # If Redis cache is not available or no cache hit, read from file
    if holiday_data is None:
        logger.info(
            "No cache hit for %s, reading from file for year %s", cache_key, year
        )
        holiday_data, err_status, err_detail = await asyncio.to_thread(
            _validate_and_read_json_file, year
        )
        if err_status is not None:
            return None, err_status, err_detail

        # Cache in Redis with 24-hour TTL
        if holiday_data and REDIS_CLIENT:
            try:
                await _redis_call(_redis_set_cache_sync, cache_key, holiday_data)
                logger.info("Cached %s in Redis", cache_key)
            except redis.RedisError:
                logger.error("Failed to cache %s in Redis", cache_key)
                # Continue without caching if Redis fails

        return holiday_data, None, None

    return holiday_data, None, None


def _find_matching_holidays(
    holiday_data: list[dict], date_to_check: date
) -> list[dict]:
    """Find holidays that match the provided date."""
    matches = []
    for holiday in holiday_data:
        try:
            start_date = date.fromisoformat(holiday["start"])
            end_date = date.fromisoformat(holiday["end"])
        except (ValueError, KeyError):
            logger.warning("Invalid holiday entry detected: %s", holiday)
            continue  # Skip invalid holiday entries

        if start_date <= date_to_check < end_date:
            matches.append(
                {
                    "id": holiday.get("uid"),
                    "holiday": holiday.get("summary"),
                    "type": holiday.get("categories"),
                    "holiday_start": holiday.get("start"),
                    "holiday_end": holiday.get("end"),
                }
            )
    return matches


async def get_holiday_info(year: int, month: int, day: int):
    """Process provided date and return holiday information with status code"""
    try:
        date_to_check = date(year, month, day)
    except (ValueError, TypeError):
        logger.error(
            "Invalid date provided: year=%s, month=%s, day=%s", year, month, day
        )
        return None, status.HTTP_400_BAD_REQUEST, {"error": "Invalid date provided"}

    holiday_data, err_status, err_detail = await _fetch_holiday_data(year)
    if err_status is not None:
        return date_to_check, err_status, err_detail

    matches = _find_matching_holidays(holiday_data or [], date_to_check)

    if matches:
        result = {
            "day": date_to_check.strftime("%A"),
            "week": date_to_check.strftime("%W"),
            "month": date_to_check.strftime("%B"),
            "is_holiday": True,
            "count": len(matches),
            "holidays": matches,
        }

        # Backwards-compatibility: if exactly one holiday, include the old top-level fields
        if len(matches) == 1:
            single = matches[0]
            result.update(
                {
                    "id": single.get("id"),
                    "holiday": single.get("holiday"),
                    "type": single.get("type"),
                    "holiday_start": single.get("holiday_start"),
                    "holiday_end": single.get("holiday_end"),
                    "deprecated_warning": "This response structure is deprecated and will be removed in future versions. Please migrate to the new 'holidays' array format to ensure future compatibility.",
                }
            )

        return date_to_check, status.HTTP_200_OK, result

    return date_to_check, status.HTTP_200_OK, {"is_holiday": False}


# Resolve home page on Vercel
if os.getenv("VERCEL") == "1":

    @app.get("/", include_in_schema=False)
    async def root_vercel():
        """Return home page on VERCEL"""
        return RedirectResponse(url="/index.html", status_code=307)


@app.api_route("/api/v1/health", methods=["GET", "HEAD"])
async def api_health():
    """Return status of the API (health check)"""
    return Response(status_code=status.HTTP_200_OK)


@app.get("/api/v1/status")
async def api_status(
    api_key: str = Depends(verify_api_key),
):
    """Return status of the API"""
    return {
        "status": "ok",
        "api_version": API_VERSION,
        "API_Key_Validation": "successful",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "redis_connected": REDIS_CLIENT is not None,
        "data_store_year_min": YEAR_MIN,
        "data_store_year_max": YEAR_MAX,
        "message": "The Sri Lanka Holidays API is operational and running smoothly.",
    }


@app.get("/api/v1/version")
async def api_version(
    api_key: str = Depends(verify_api_key),
):
    """Return version of the API"""
    return {
        "version": API_VERSION,
        "data_store_year_min": YEAR_MIN,
        "data_store_year_max": YEAR_MAX,
    }


@app.get("/api/v1/coverage")
async def api_coverage_year(
    year: Annotated[int, Query(ge=YEAR_MIN, le=YEAR_MAX)],
    api_key: str = Depends(verify_api_key),
):
    """Return current data coverage in the API for a given year"""
    resolved_path = (JSON_DIR / f"{year}.json").resolve()

    # Ensure the resolved path is within the intended directory
    try:
        inside_data_dir = resolved_path.parent.samefile(JSON_DIR.resolve())
    except OSError:
        inside_data_dir = False
    if not inside_data_dir:
        return {
            "year": year,
            "error": "Invalid file path",
        }

    # Check if the file exists
    if resolved_path.is_file():
        return {
            "year": year,
            "coverage": "ok",
        }

    return {
        "year": year,
        "coverage": "Data not available for requested year.",
    }


@app.get("/api/v1/check_holiday")
async def check_holiday(
    year: Annotated[int, Query(ge=YEAR_MIN, le=YEAR_MAX)],
    month: Annotated[int, Query(ge=1, le=12)],
    day: Annotated[int, Query(ge=1, le=31)],
    response: Response,
    api_key: str = Depends(verify_api_key),
):
    """Return whether a given date is a holiday or not"""
    date_provided, status_code, result = await get_holiday_info(year, month, day)
    if response:
        response.status_code = status_code
    if status_code != status.HTTP_200_OK:
        return {"response": result}
    if result["is_holiday"]:
        return {"date": date_provided, "response": True}
    return {"date": date_provided, "response": False}


@app.get("/api/v1/holiday_info")
async def holiday_info(
    year: Annotated[int, Query(ge=YEAR_MIN, le=YEAR_MAX)],
    month: Annotated[int, Query(ge=1, le=12)],
    day: Annotated[int, Query(ge=1, le=31)],
    response: Response,
    api_key: str = Depends(verify_api_key),
):
    """Return information about a given holiday"""
    date_provided, status_code, result = await get_holiday_info(year, month, day)
    if response:
        response.status_code = status_code
    return {"date": date_provided, "response": result}


class HolidaysQueryParams:
    def __init__(
        self,
        year: Annotated[int, Query(ge=YEAR_MIN, le=YEAR_MAX)],
        month: Annotated[int | None, Query(ge=1, le=12)] = None,
        type: Annotated[str | None, Query()] = None,
        format: Annotated[str, Query()] = "full",
    ):
        self.year = year
        self.month = month
        self.type = type
        self.format = format


@app.get("/api/v1/holidays")
async def holidays_list(
    params: Annotated[HolidaysQueryParams, Depends()],
    response: Response,
    api_key: str = Depends(verify_api_key),
):
    """Return list of holidays for a given year or year/month, optionally filtered by type"""
    # Validate format
    if params.format not in ["simple", "full"]:
        response.status_code = status.HTTP_400_BAD_REQUEST
        return {"error": "Invalid format. Use 'simple' or 'full'"}

    # Safely construct file path
    base_dir = JSON_DIR
    resolved_path = (base_dir / f"{params.year}.json").resolve()

    # Ensure path is within json directory
    try:
        inside_data_dir = resolved_path.parent.samefile(base_dir.resolve())
    except OSError:
        inside_data_dir = False
    if not inside_data_dir:
        response.status_code = status.HTTP_400_BAD_REQUEST
        return {"error": "Invalid file path"}

    # Load holiday data
    try:
        async with aiofiles.open(resolved_path, "r", encoding="utf-8") as file:
            content = await file.read()
            holiday_data = json.loads(content)
    except FileNotFoundError:
        response.status_code = status.HTTP_404_NOT_FOUND
        return {"error": "Data for requested year not available"}
    except json.JSONDecodeError:
        response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        return {
            "error": "Invalid data format for requested year. Please notify the admin."
        }

    # Filter and format holidays
    result = []
    # Track seen dates when returning simple format to avoid duplicates
    seen_dates = set()
    type_lower = params.type.lower() if params.type else None

    for holiday in holiday_data:
        try:
            if "start" not in holiday or "end" not in holiday:
                continue  # Skip invalid holiday entries
            start_date = date.fromisoformat(holiday["start"])
            # Filter by month if provided
            if params.month and start_date.month != params.month:
                continue
            # Filter by type if provided
            if type_lower and type_lower not in [
                cat.lower() for cat in holiday.get("categories", [])
            ]:
                continue
            # Format output
            if params.format == "simple":
                # Avoid adding the same date multiple times
                if holiday["start"] in seen_dates:
                    continue
                seen_dates.add(holiday["start"])
                result.append(holiday["start"])
            else:
                result.append(
                    {
                        "date": holiday["start"],
                        "name": holiday["summary"],
                        "type": holiday["categories"],
                        "start": holiday["start"],
                        "end": holiday["end"],
                        "id": holiday["uid"],
                    }
                )
        except (ValueError, KeyError):
            continue  # Skip holidays with invalid data
    response.status_code = status.HTTP_200_OK
    return {"holidays": result}


def _is_global_unicast(ip_obj) -> bool:
    """Return True only for addresses that are safe to contact."""
    return (
        ip_obj.is_global
        and not ip_obj.is_multicast
        and not ip_obj.is_unspecified
        and not ip_obj.is_reserved
    )


def _ensure_public_ip(ip_obj) -> None:
    """Raise a 400 response when an address is not globally routable."""
    if not _is_global_unicast(ip_obj):
        raise HTTPException(status_code=400, detail="Invalid URL provided")


def validate_ics_url(
    ics_url: str = Query(..., description="The user's ICS feed URL (e.g., from Canvas, Moodle, Edu Mail)")
) -> str:
    """Validate the ICS URL to prevent SSRF.

    Literal IP hosts and hostnames are both resolved, and *every* resolved
    address must be globally routable. The connection is re-resolved in
    ``SafeNetworkBackend`` as well, so a DNS answer cannot change between this
    check and the actual connect.
    """
    parsed_url = urlparse(ics_url)
    if parsed_url.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=400, detail="Invalid URL scheme. Must be http or https."
        )

    hostname = parsed_url.hostname
    if not hostname:
        raise HTTPException(status_code=400, detail="Invalid URL provided")

    # Literal IP address in the URL (covers IPv4 and IPv6 forms).
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _ensure_public_ip(literal_ip)
        return ics_url

    # Hostname: resolve the IPv4 address (kept for compatibility) ...
    try:
        _ensure_public_ip(ipaddress.ip_address(socket.gethostbyname(hostname)))
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=400, detail="Failed to fetch the provided ICS URL"
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid URL provided") from exc

    # ... and additionally every address returned by getaddrinfo, so IPv6,
    # CGNAT and multi-address hosts are all covered.
    try:
        addrinfo = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        # Fail closed: if the second lookup cannot be completed we cannot prove
        # every address is public, so refuse the URL.
        raise HTTPException(
            status_code=400, detail="Failed to fetch the provided ICS URL"
        ) from exc

    for info in addrinfo:
        try:
            _ensure_public_ip(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue

    return ics_url


def merge_calendars(user_ics_text: str, sl_ics_text: str) -> bytes:
    """Parse and merge two ICS calendars"""
    try:
        user_cal = Calendar.from_ical(user_ics_text)
    except Exception as e:
        logger.error("Failed to parse user ICS: %s", str(e))
        raise HTTPException(status_code=400, detail="Invalid ICS format in the provided URL")

    try:
        sl_cal = Calendar.from_ical(sl_ics_text)
    except Exception as e:
        logger.error("Failed to parse SL ICS: %s", str(e))
        raise HTTPException(status_code=500, detail="Failed to parse the Sri Lanka Holidays Master ICS")

    # Create merged calendar
    merged_cal = Calendar()
    merged_cal.add('prodid', '-//Sri Lanka Holidays Combined API//')
    merged_cal.add('version', '2.0')

    # Add events from user cal
    for component in user_cal.walk('vevent'):
        merged_cal.add_component(component)

    # Add events from SL cal
    for component in sl_cal.walk('vevent'):
        merged_cal.add_component(component)

    return merged_cal.to_ical()


@app.get("/api/v1/master_calendar")
async def master_calendar(response: Response):
    """Return the Master Sri Lanka Holidays ICS calendar (public, no API key required)"""
    master_path = ICS_DIR / "srilanka-holidays.ics"
    if master_path.is_file():
        response.headers["Cache-Control"] = "public, max-age=3600"
        return FileResponse(
            master_path, media_type="text/calendar", filename="srilanka-holidays.ics"
        )
    raise HTTPException(status_code=404, detail="Master ICS file not found")


@app.get("/api/v1/combined_calendar")
async def combined_calendar(
    api_key: str = Depends(verify_api_key),
    ics_url: str = Depends(validate_ics_url),
):
    """Return a merged calendar of the provided ICS URL and Sri Lanka Holidays"""
    try:
        # Add timeout and size limits to prevent DoS, using SafeNetworkBackend to block private IPs
        async with httpx.AsyncClient(transport=SafeAsyncHTTPTransport(), timeout=10.0, max_redirects=3) as client:
            # Fetch user ICS
            user_content = bytearray()
            async with client.stream("GET", ics_url) as user_response:
                if user_response.status_code != 200:
                    raise HTTPException(status_code=400, detail="Failed to fetch the provided ICS URL")

                async for chunk in user_response.aiter_bytes():
                    user_content.extend(chunk)
                    if len(user_content) > 5 * 1024 * 1024:  # 5MB limit
                        raise HTTPException(status_code=400, detail="Provided ICS file is too large")

            user_text = user_content.decode("utf-8", errors="ignore")

            # Fetch Sri Lanka Holidays Master ICS locally for offline support
            sl_ics_path = ICS_DIR / "srilanka-holidays.ics"
            try:
                async with aiofiles.open(sl_ics_path, "r", encoding="utf-8") as sl_file:
                    sl_response_text = await sl_file.read()
            except FileNotFoundError:
                raise HTTPException(
                    status_code=500,
                    detail="Local Sri Lanka Holidays Master ICS file not found",
                )

            # Parse calendars
            ical_content = merge_calendars(user_text, sl_response_text)
            return Response(content=ical_content, media_type="text/calendar")

    except HTTPException:
        raise
    except httpx.ConnectError as e:
        logger.error("SSRF attempt blocked or connection error in combined_calendar: %s", str(e))
        raise HTTPException(status_code=400, detail="Invalid or unreachable URL provided")
    except Exception as e:
        logger.error("Error in combined_calendar: %s", str(e))
        raise HTTPException(
            status_code=500, detail="Failed to process and merge calendars"
        )
