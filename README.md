# PolyPulse

Real-time **prediction-market calibration, shock detection, and cross-market analytics** built on public [Polymarket](https://polymarket.com) APIs and spot market data.

> Statistical market-efficiency research only. Not financial advice or a trading bot.

## Motivation

Prediction markets are widely cited as real-time probability forecasts across sports, crypto, finance, tech, and news—yet the headline percentage alone leaves key questions unanswered:

- **Calibration:** When a market prices an event at 75%, does it actually resolve `YES` 75% of the time—and how does accuracy vary by category, liquidity, and time to expiry?
- **Shocks vs. catalysts:** When odds jump sharply, is the move driven by new information, spot-market repricing, or thin-liquidity overreaction that later mean-reverts?
- **Lead-lag:** For finance and crypto events, do prediction-market odds move before or after spot prices?

## Architecture

```text
Polymarket REST APIs (Gamma / CLOB / Data API v2)  +  Spot prices / Google News RSS
                        │
                        ▼
     Scheduled Ingestion (GitHub Actions, 2x/day)
     idempotent, deduplicated ZSTD Parquet snapshots
                        │
                        ▼
              DuckDB Warehouse (SQL)
      staging views → star schema → 8 quality checks
                        │
        ┌───────────────┼───────────────┐
        ▼               ▼               ▼
   Calibration    Shock / Event    Driver Attribution &
  (Brier, log-       Studies        Cross-Market Lead-Lag
   loss, bias)     (z-scores)       (optional Gemini brief)
                        │
                        ▼
        Dark-Mode Streamlit Dashboard (Plotly)
```

## Snapshot Findings (`2026-12-28` Backfill)

Warehouse: **1,000 unique markets** (400 open, 600 resolved binary) · **127,375 price-history points** · **100 live order-book quotes** · **8/8 SQL quality checks passed** (~395 KB total in ZSTD Parquet).

| Metric | Result | Takeaway |
| :--- | :--- | :--- |
| **7d Calibration** (`n=151`) | Brier **`0.0561`** vs. `0.1382` baseline (**skill `+0.594`**) · Log-loss `0.1861` | Crowd probabilities strongly beat base-rate guessing a week before expiry |
| **Volume Concentration** | Gini **`0.569`** · Top 10% share **`43.4%`** | Volume is heavily concentrated in flagship politics & sports markets |
| **Liquidity Efficiency** (`n=95`) | Median spread **`0.001`** · Spearman `r = -0.303` (`p = 0.0028`) | Higher-volume markets exhibit significantly tighter bid-ask spreads |
| **Post-Shock Event Study** (`830` shocks) | `+6h` to `+72h` mean signed move **`-1.17` to `-1.46 pp`** (**`56.8–57.3%`** revert at 6–24h) | Sharp jumps show statistically significant short-term mean reversion |
| **Spot Lead-Lag (`ETH-USD`)** | Peak correlation **`r = -0.470`** at lag **`+1h`** (`n=720h`) | Spot ETH moves lead *"dip to $800"* odds by roughly 1 hour |
| **Spread-Aware Backtest** | `94.2%` win rate (`n=52` OOS), net **`-0.0458/share`** after 2¢ spread | Naive longshot fading looks great by win rate but **does not survive** spread costs |

## Project Structure

```text
.
├── .github/workflows/      # Scheduled ingestion cron & CI (ruff + pytest)
├── .streamlit/config.toml  # Dark-mode theme config
├── data/
│   ├── snapshots/          # Compact deduplicated ZSTD Parquet snapshots
│   ├── summaries/          # Precomputed JSON/Parquet metrics for fast UI load
│   ├── raw/                # Local raw API JSON dumps (gitignored)
│   └── processed/          # Local DuckDB warehouse (gitignored)
├── sql/                    # Staging, star-schema, and data-quality SQL models
├── src/polypulse/
│   ├── analytics/          # Calibration, shocks, driver attribution & spot overlay
│   ├── config.py           # Paths, API endpoints, thresholds
│   ├── http_client.py      # Session reuse, timeouts, retries, capped backoff
│   ├── fetch_markets.py    # Gamma API market fetcher
│   ├── fetch_quotes.py     # CLOB API live order-book quote fetcher
│   ├── fetch_history.py    # Data API v2 historical probability fetcher
│   ├── storage.py          # Normalization, category rules, idempotent Parquet upsert
│   ├── ingest.py           # Unified ingestion orchestrator (--quick for cron)
│   ├── warehouse.py        # DuckDB builder + SQL audit runner
│   ├── alerts.py           # Optional Discord/Telegram shock alerts
│   └── pipeline.py         # End-to-end analytics rebuild
├── dashboard/app.py        # TradingView-inspired Streamlit + Plotly app
└── tests/                  # pytest unit and regression tests
```

## Quickstart

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Run live ingestion + rebuild DuckDB warehouse & summaries
python -m polypulse.ingest --quick
python -m polypulse.pipeline

# Launch dark-mode dashboard
streamlit run dashboard/app.py

# Lint & test
ruff check src tests dashboard
pytest -v
```

### Optional Secrets (GitHub Actions / Environment)
All core analytics and driver classification run at **$0** with zero API keys. Optionally set:
- `GEMINI_API_KEY` — Enables grounded 2-sentence narration on shocked markets (falls back automatically to rule-based explanations).
- `DISCORD_WEBHOOK_URL` or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` — Sends automatic alerts on shocks ≥ 12 pp.

## Status

- [x] Project scaffolding, config, and reusable HTTP client
- [x] Polymarket ingestion client (Gamma markets, CLOB quotes, Data API v2 history)
- [x] Compact Parquet storage, DuckDB star schema, and 8 automated SQL checks
- [x] Automated 2×/day GitHub Actions ingestion cron & CI workflow
- [x] Calibration, liquidity, shock event study, driver attribution & spot lead-lag modules
- [x] Dark-mode Streamlit dashboard and `pytest` suite
- [ ] Optional: Deploy `dashboard/app.py` on Streamlit Community Cloud
