# PolyPulse

Real-time **prediction-market calibration, shock detection, and cross-market analytics** built on public [Polymarket](https://polymarket.com) APIs and spot market data.

> Statistical market-efficiency research only. Not financial advice or a trading bot.

## Motivation

Prediction markets are widely cited as real-time probability forecasts across sports, crypto, finance, tech, and news—yet the headline percentage alone leaves key questions unanswered:

- **Calibration:** When a market prices an event at 75%, does it actually resolve `YES` 75% of the time—and how does accuracy vary by category, liquidity, and time to expiry?
- **Shocks vs. catalysts:** When implied odds jump sharply, is the move driven by new information, spot-market moves, or thin-liquidity overreaction that later mean-reverts?
- **Lead-lag:** For finance and crypto events, do prediction-market odds move before or after spot prices?

## Architecture

```text
Polymarket REST APIs (Gamma / CLOB / Data API)   +   Spot prices / RSS / GDELT
                        │
                        ▼
        Scheduled Ingestion (GitHub Actions)
        idempotent, deduplicated Parquet snapshots
                        │
                        ▼
              DuckDB Warehouse (SQL)
      staging views → star schema → quality checks
                        │
        ┌───────────────┼───────────────┐
        ▼               ▼               ▼
   Calibration    Shock / Event    Driver Tagging &
  (Brier, log-       Studies       Cross-Market
   loss, bias)     (z-scores)        Lead-Lag
                        │
                        ▼
         Dark-Mode Streamlit Dashboard
```

## Planned Capabilities

- **Market microstructure:** Volume concentration (Pareto/Gini) and bid-ask spread vs. liquidity curves.
- **Crowd calibration:** Brier score, log-loss, reliability diagrams with bootstrap confidence intervals, horizon slicing (`30d`, `7d`, `24h`), and favorite-longshot bias checks.
- **Shock & overreaction analysis:** Rolling volatility/z-score spike detection with post-shock trajectory event studies.
- **Automated driver classification:** Rule-based attribution (`THIN_LIQUIDITY`, `NEWS_CATALYST`, `CROSS_MARKET_MOVE`, `EXPIRY_CONVERGENCE`, `UNEXPLAINED_FLOW`) paired with timestamped news context and optional grounded summaries.
- **Cross-market overlay:** Lead-lag correlation against spot assets (`yfinance` / CoinGecko) and spread-aware out-of-sample testing.

## Project Structure

```text
.
├── .github/workflows/  # Scheduled ingestion & CI
├── data/
│   ├── raw/            # Local raw API snapshots (gitignored)
│   └── processed/      # DuckDB warehouse & processed tables (gitignored)
├── sql/                # Staging, star-schema, and data-quality SQL models
├── src/polypulse/      # Ingestion, analytics, and attribution pipeline
├── dashboard/          # Streamlit + Plotly dark-mode app
├── reports/figures/    # Exported charts
└── tests/              # Unit and data-quality tests
```

## Local Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

