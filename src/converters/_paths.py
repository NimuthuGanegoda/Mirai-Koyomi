"""Shared output-directory resolution for the ICS converters.

The converters are used both as imported functions (from the test-suite and the
API) and as standalone scripts (from the GitHub Actions workflows), so the
repository root is derived from this file's location rather than from the
process working directory.
"""

import os

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA_DIR = os.path.join(REPO_ROOT, "data", "holidays")

# Historical fallback used when the data directory is not present (for example
# in an older checkout layout).
LEGACY_DIR = os.path.abspath(
    os.path.join(os.curdir, os.pardir, "srilanka-holidays")
)


def resolve_output_dir(dir_name, file_path=None, output_dir=None):
    """Return the directory a converter should write into.

    Priority:
      1. an explicit ``output_dir`` (used by tests and by callers that want a
         specific location),
      2. ``<repo>/data/holidays/<dir_name>`` when it exists,
      3. the legacy ``../srilanka-holidays/<dir_name>`` fallback.
    """
    if output_dir:
        path = os.path.abspath(output_dir)
        os.makedirs(path, exist_ok=True)
        return path

    real_dir = os.path.join(DATA_DIR, dir_name)
    if os.path.isdir(real_dir):
        return real_dir

    fallback = os.path.join(LEGACY_DIR, dir_name)
    os.makedirs(fallback, exist_ok=True)
    return fallback
