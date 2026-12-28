"""Centralized paths, API endpoints, categories, and analytical thresholds."""

from pathlib import Path

# Project directories (resolved relative to this file: src/polypulse/config.py)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
SUMMARIES_DIR = DATA_DIR / "summaries"
SQL_DIR = PROJECT_ROOT / "sql"
DASHBOARD_DIR = PROJECT_ROOT / "dashboard"
REPORTS_DIR = PROJECT_ROOT / "reports"
FIGURES_DIR = REPORTS_DIR / "figures"

DUCKDB_PATH = PROCESSED_DATA_DIR / "polypulse.duckdb"

# Public, no-key Polymarket REST API endpoints
GAMMA_API_BASE = "https://gamma-api.polymarket.com"
CLOB_API_BASE = "https://clob.polymarket.com"
DATA_API_BASE = "https://data-api.polymarket.com"

# HTTP defaults (polite timeouts and retries for free public endpoints)
REQUEST_TIMEOUT_SECONDS = 20
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.5
USER_AGENT = "polypulse/0.1 (market-efficiency research)"

# Ingestion defaults
DEFAULT_PAGE_SIZE = 100
TARGET_CATEGORIES = (
    "sports",
    "crypto",
    "finance",
    "tech",
    "politics",
    "news",
)

# Analytical thresholds (tuned later once real distributions are audited in T8)
MIN_LIQUIDITY_USD = 1_000.0
MIN_VOLUME_USD = 5_000.0
SHOCK_PROB_JUMP_THRESHOLD = 0.08  # 8 percentage points
SHOCK_ZSCORE_THRESHOLD = 3.0
SHOCK_VOLUME_SPIKE_MULT = 3.0
CALIBRATION_BINS = 10
BOOTSTRAP_SAMPLES = 1_000


def ensure_directories() -> None:
    """Create expected local directories if they are missing."""
    for path in (
        RAW_DATA_DIR,
        PROCESSED_DATA_DIR,
        SNAPSHOTS_DIR,
        SUMMARIES_DIR,
        SQL_DIR,
        DASHBOARD_DIR,
        FIGURES_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
