"""PolyPulse — Dark-mode TradingView-inspired Polymarket analytics dashboard."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SUMMARIES_DIR = PROJECT_ROOT / "data" / "summaries"
SNAPSHOTS_DIR = PROJECT_ROOT / "data" / "snapshots"

BG = "#0B0F17"
PANEL = "#131926"
GRID = "#1F2937"
TEXT = "#E6EDF3"
MUTED = "#8B949E"
ACCENT = "#00D4AA"
AMBER = "#F5A623"
CORAL = "#FF5B6E"
BLUE = "#4C9AFF"

st.set_page_config(
    page_title="PolyPulse — Prediction Market Analytics",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    f"""
    <style>
      .stApp {{ background-color: {BG}; color: {TEXT}; }}
      div[data-testid="metric-container"] {{
          background-color: {PANEL};
          border: 1px solid {GRID};
          border-radius: 10px;
          padding: 14px 16px;
      }}
      .driver-card {{
          background-color: {PANEL};
          border: 1px solid {GRID};
          border-radius: 10px;
          padding: 14px 18px;
          margin-bottom: 12px;
      }}
      .badge {{
          display: inline-block;
          padding: 2px 8px;
          border-radius: 999px;
          font-size: 0.72rem;
          font-weight: 600;
          letter-spacing: 0.03em;
          margin-right: 6px;
      }}
      .badge-up {{ background: rgba(0,212,170,0.16); color: {ACCENT}; }}
      .badge-down {{ background: rgba(255,91,110,0.16); color: {CORAL}; }}
      .badge-tag {{ background: rgba(76,154,255,0.16); color: {BLUE}; }}
      .muted {{ color: {MUTED}; font-size: 0.85rem; }}
    </style>
    """,
    unsafe_allow_html=True,
)


def _style_fig(fig: go.Figure, height: int = 380, title: str = "") -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(color=TEXT, size=15)),
        template="plotly_dark",
        paper_bgcolor=PANEL,
        plot_bgcolor=PANEL,
        font=dict(color=TEXT, size=12),
        height=height,
        margin=dict(l=48, r=24, t=48, b=40),
        legend=dict(bgcolor="rgba(0,0,0,0)", orientation="h", y=1.08),
        xaxis=dict(gridcolor=GRID, zerolinecolor=GRID),
        yaxis=dict(gridcolor=GRID, zerolinecolor=GRID),
    )
    return fig


@st.cache_data(ttl=3600)
def load_json(name: str) -> dict:
    path = SUMMARIES_DIR / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


@st.cache_data(ttl=3600)
def load_parquet(folder: str, name: str) -> pd.DataFrame:
    base = SUMMARIES_DIR if folder == "summaries" else SNAPSHOTS_DIR
    path = base / name
    return pd.read_parquet(path) if path.exists() else pd.DataFrame()


def main() -> None:
    cal = load_json("calibration_summary.json")
    drivers = load_json("driver_explanations.json")
    spot_meta = load_json("spot_and_backtest.json")
    brief = load_json("daily_brief.json")
    audit = load_json("data_audit.json")
    shock_meta = load_json("shock_summary.json")

    event_study = load_parquet("summaries", "event_study.parquet")
    overlay_df = load_parquet("summaries", "spot_overlay.parquet")
    markets_df = load_parquet("snapshots", "markets.parquet")
    quotes_df = load_parquet("snapshots", "quotes.parquet")

    # Sidebar
    st.sidebar.markdown("## 📈 PolyPulse")
    st.sidebar.caption("Live Polymarket calibration, shock attribution & spot lead-lag analytics.")
    st.sidebar.divider()
    if audit:
        counts = audit.get("table_counts", {})
        st.sidebar.markdown("**Warehouse Snapshot**")
        st.sidebar.write(f"- Markets: **{counts.get('dim_markets', 0):,}**")
        st.sidebar.write(f"- History points: **{counts.get('fct_price_history', 0):,}**")
        st.sidebar.write(f"- Live quotes: **{counts.get('fct_quotes', 0):,}**")
        st.sidebar.write(
            f"- Quality checks: **{'PASS' if audit.get('all_checks_passed') else 'CHECK'}**"
        )
    if brief.get("updated_at_utc"):
        st.sidebar.caption(f"Last updated: {brief['updated_at_utc'][:16].replace('T', ' ')} UTC")
    st.sidebar.divider()
    st.sidebar.caption("Statistical research only — not financial advice.")

    # Header
    st.title("PolyPulse")
    st.caption(
        "Measuring whether prediction-market crowds are calibrated, why odds suddenly spike, "
        "and how probabilities move relative to spot markets."
    )

    if brief.get("bullets"):
        with st.container(border=True):
            st.markdown("**Automated Brief**")
            for bullet in brief["bullets"]:
                st.markdown(f"- {bullet}")

    # Top KPI strip
    primary_h = cal.get("primary_horizon", "7d")
    h_info = cal.get("horizons", {}).get(primary_h, {})
    structure = cal.get("structure", {})
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Tracked Markets", f"{structure.get('total_markets', 0):,}")
    k2.metric(
        f"Brier Score ({primary_h} out)",
        f"{h_info.get('brier', 0):.4f}" if h_info else "n/a",
        delta=f"Skill {h_info.get('brier_skill_score', 0):+.3f}" if h_info else None,
    )
    k3.metric("Volume Gini", f"{structure.get('volume_gini', 0):.3f}")
    k4.metric("Detected Shocks", f"{shock_meta.get('total_shocks', 0):,}")

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "⚡ Live Shocks & Drivers",
            "🎯 Crowd Calibration",
            "📊 Event Study & Liquidity",
            "📉 Polymarket × Spot",
        ]
    )

    # --- TAB 1: Live Shocks & Drivers ---
    with tab1:
        items = drivers.get("items", [])
        if not items:
            st.info("No attributed shocks available yet. Run `python -m polypulse.pipeline`.")
        else:
            cats = sorted({i["category"] for i in items})
            selected_cats = st.multiselect("Filter by category", cats, default=cats)
            filtered = [i for i in items if i["category"] in selected_cats]

            for item in filtered:
                delta_val = float(item["delta_pp"])
                badge_cls = "badge-up" if delta_val >= 0 else "badge-down"
                headlines_html = ""
                if item.get("headlines"):
                    links = " · ".join(
                        f'<a href="{h["link"]}" target="_blank" style="color:{BLUE};">'
                        f'{h["title"][:70]}...</a>'
                        for h in item["headlines"][:2]
                    )
                    headlines_html = f'<div class="muted" style="margin-top:6px;">Sources: {links}</div>'
                st.markdown(
                    f"""
                    <div class="driver-card">
                      <div>
                        <span class="badge {badge_cls}">{delta_val:+.1f} pp</span>
                        <span class="badge badge-tag">{item['driver_tag']}</span>
                        <span class="badge badge-tag">{item['category'].upper()}</span>
                        <span class="muted">{item['timestamp_utc'][:16].replace('T', ' ')} UTC</span>
                      </div>
                      <div style="font-size:1.05rem;font-weight:600;margin:6px 0 4px 0;">
                        {item['question']}
                      </div>
                      <div class="muted">
                        {item['price_before']*100:.1f}% → {item['price_after']*100:.1f}% ·
                        Vol ${item['volume_usd']:,.0f} · Liq ${item['liquidity_usd']:,.0f} ·
                        narrator: {item['narrator']}
                      </div>
                      <div style="margin-top:6px;">{item['explanation']}</div>
                      {headlines_html}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    # --- TAB 2: Crowd Calibration ---
    with tab2:
        horizons = list(cal.get("horizons", {}).keys())
        if not horizons:
            st.info("Calibration summary not available yet.")
        else:
            default_idx = horizons.index(primary_h) if primary_h in horizons else 0
            choice = st.selectbox("Forecast horizon before resolution", horizons, index=default_idx)
            h_data = cal["horizons"][choice]
            rel_df = pd.DataFrame(h_data.get("reliability", []))

            c1, c2 = st.columns([3, 2])
            with c1:
                if not rel_df.empty:
                    fig = go.Figure()
                    fig.add_trace(
                        go.Scatter(
                            x=[0, 1],
                            y=[0, 1],
                            mode="lines",
                            name="Perfect Calibration",
                            line=dict(color=MUTED, dash="dash"),
                        )
                    )
                    err_plus = (rel_df["ci_high"] - rel_df["actual_rate"]).clip(lower=0)
                    err_minus = (rel_df["actual_rate"] - rel_df["ci_low"]).clip(lower=0)
                    fig.add_trace(
                        go.Scatter(
                            x=rel_df["mean_pred"],
                            y=rel_df["actual_rate"],
                            mode="lines+markers",
                            name="Observed Frequency (95% CI)",
                            line=dict(color=ACCENT, width=2.5),
                            marker=dict(size=9, color=ACCENT),
                            error_y=dict(
                                type="data",
                                symmetric=False,
                                array=err_plus,
                                arrayminus=err_minus,
                                color=ACCENT,
                            ),
                        )
                    )
                    fig.update_xaxes(title="Implied Probability", tickformat=".0%", range=[0, 1])
                    fig.update_yaxes(title="Actual YES Rate", tickformat=".0%", range=[0, 1])
                    st.plotly_chart(
                        _style_fig(fig, title=f"Reliability Diagram ({choice} before resolution)"),
                        width="stretch",
                    )
            with c2:
                by_cat_df = pd.DataFrame(cal.get("by_category", []))
                if not by_cat_df.empty:
                    fig_cat = go.Figure(
                        go.Bar(
                            x=by_cat_df["brier"],
                            y=by_cat_df["category"].str.upper(),
                            orientation="h",
                            marker_color=BLUE,
                            text=by_cat_df["n_markets"].map(lambda n: f"n={n}"),
                            textposition="auto",
                        )
                    )
                    fig_cat.update_xaxes(title="Brier Score (lower is better)")
                    st.plotly_chart(
                        _style_fig(fig_cat, title="Calibration Error by Category"),
                        width="stretch",
                    )

            fl = cal.get("favorite_longshot_bias", {})
            if fl.get("longshots_n"):
                m1, m2, m3 = st.columns(3)
                m1.metric(
                    "Longshots (≤20% implied)",
                    f"{(fl['longshots_actual_rate'] or 0)*100:.1f}% actual",
                    delta=f"vs {(fl['longshots_mean_pred'] or 0)*100:.1f}% implied (n={fl['longshots_n']})",
                )
                m2.metric(
                    "Favorites (≥80% implied)",
                    f"{(fl['favorites_actual_rate'] or 0)*100:.1f}% actual",
                    delta=f"vs {(fl['favorites_mean_pred'] or 0)*100:.1f}% implied (n={fl['favorites_n']})",
                )
                m3.metric("Log-Loss", f"{h_data.get('log_loss', 0):.4f}")

            misses = pd.DataFrame(cal.get("biggest_misses", []))
            if not misses.empty:
                st.subheader("Largest Historical Calibration Misses")
                st.dataframe(misses, width="stretch", hide_index=True)

    # --- TAB 3: Event Study & Liquidity ---
    with tab3:
        c1, c2 = st.columns(2)
        with c1:
            if not event_study.empty:
                fig_es = go.Figure()
                fig_es.add_hline(y=0, line_dash="dash", line_color=MUTED)
                fig_es.add_trace(
                    go.Scatter(
                        x=pd.concat([event_study["offset_hours"], event_study["offset_hours"][::-1]]),
                        y=pd.concat([event_study["ci_high"], event_study["ci_low"][::-1]]),
                        fill="toself",
                        fillcolor="rgba(0, 212, 170, 0.14)",
                        line=dict(color="rgba(0,0,0,0)"),
                        name="95% CI",
                    )
                )
                fig_es.add_trace(
                    go.Scatter(
                        x=event_study["offset_hours"],
                        y=event_study["mean_signed_move"],
                        mode="lines+markers",
                        name="Mean Signed Post-Shock Move",
                        line=dict(color=ACCENT, width=2.5),
                    )
                )
                fig_es.update_xaxes(title="Hours After Shock")
                fig_es.update_yaxes(title="Signed Move (+drift / -reversion)")
                st.plotly_chart(
                    _style_fig(fig_es, title="Post-Shock Event Study"),
                    width="stretch",
                )
            else:
                st.info("Event study data is empty.")

        with c2:
            if not markets_df.empty and not quotes_df.empty:
                liq = quotes_df.merge(
                    markets_df[["market_id", "volume_usd", "category"]],
                    on="market_id",
                    how="left",
                )
                liq = liq[(liq["spread"].notna()) & (liq["spread"] >= 0) & (liq["volume_usd"] > 0)]
                if not liq.empty:
                    fig_sp = go.Figure(
                        go.Scatter(
                            x=np.log10(liq["volume_usd"]),
                            y=liq["spread"],
                            mode="markers",
                            marker=dict(
                                size=8,
                                color=liq["total_depth_usd"].clip(upper=50000)
                                if "total_depth_usd" in liq
                                else ACCENT,
                                colorscale="Tealgrn",
                                opacity=0.85,
                            ),
                            text=liq["category"],
                        )
                    )
                    fig_sp.update_xaxes(title="log₁₀(Market Volume USD)")
                    fig_sp.update_yaxes(title="Bid-Ask Spread")
                    st.plotly_chart(
                        _style_fig(fig_sp, title="Liquidity Efficiency: Spread vs. Volume"),
                        width="stretch",
                    )

        cat_df = pd.DataFrame(structure.get("category_breakdown", []))
        if not cat_df.empty:
            st.subheader("Volume Concentration by Category")
            st.dataframe(
                cat_df[["category", "markets", "active", "total_volume_usd", "volume_share"]],
                width="stretch",
                hide_index=True,
            )

    # --- TAB 4: Polymarket x Spot Overlay ---
    with tab4:
        overlays = spot_meta.get("overlays", [])
        if overlays and not overlay_df.empty:
            options = {f"{o['ticker_label']} — {o['question'][:60]}": o for o in overlays}
            sel_label = st.selectbox("Select aligned market", list(options.keys()))
            sel = options[sel_label]
            sub = overlay_df[overlay_df["market_id"] == sel["market_id"]].copy()
            sub["timestamp_utc"] = pd.to_datetime(sub["timestamp_utc"])

            fig_ov = make_subplots(specs=[[{"secondary_y": True}]])
            fig_ov.add_trace(
                go.Scatter(
                    x=sub["timestamp_utc"],
                    y=sub["polymarket_prob"] * 100,
                    name="Polymarket Odds (%)",
                    line=dict(color=ACCENT, width=2.2),
                ),
                secondary_y=False,
            )
            fig_ov.add_trace(
                go.Scatter(
                    x=sub["timestamp_utc"],
                    y=sub["spot_close"],
                    name=sel["ticker_label"],
                    line=dict(color=AMBER, width=2.0),
                ),
                secondary_y=True,
            )
            _style_fig(fig_ov, height=400, title=sel["question"])
            fig_ov.update_yaxes(title_text="Implied Probability (%)", secondary_y=False)
            fig_ov.update_yaxes(title_text=sel["ticker_label"], secondary_y=True)
            st.plotly_chart(fig_ov, width="stretch")

            lags_df = pd.DataFrame(sel.get("lags", []))
            if not lags_df.empty:
                fig_lag = go.Figure(
                    go.Bar(
                        x=lags_df["lag_hours"],
                        y=lags_df["corr"],
                        marker_color=np.where(lags_df["corr"] >= 0, ACCENT, CORAL),
                    )
                )
                fig_lag.update_xaxes(
                    title="Lag (hours)  ·  Negative = Odds lead Spot  |  Positive = Spot leads Odds"
                )
                fig_lag.update_yaxes(title="Cross-Correlation")
                st.plotly_chart(
                    _style_fig(fig_lag, height=300, title="Lead-Lag Cross-Correlation"),
                    width="stretch",
                )
        else:
            st.info(
                "No active crypto/finance markets matched a spot ticker in the current snapshot."
            )

        bt = spot_meta.get("backtest", {})
        st.subheader("Spread-Aware Out-of-Sample Check")
        if bt.get("status") == "ok":
            b1, b2, b3, b4 = st.columns(4)
            b1.metric("Test Trades", bt["test_trades"])
            b2.metric("Win Rate", f"{bt['test_win_rate']*100:.1f}%")
            b3.metric("Gross Edge / Share", f"{bt['avg_gross_edge_per_share']:+.4f}")
            b4.metric(
                "Net Edge (after spread)",
                f"{bt['avg_net_edge_per_share']:+.4f}",
                delta="Survives spread" if bt["survives_spread"] else "Killed by spread",
            )
            st.caption(
                f"Strategy: {bt['strategy']} · Strict 60/40 time-split "
                f"(train n={bt['train_n']}, test n={bt['test_n']}, "
                f"spread assumption {bt['spread_assumption']*100:.1f}¢)."
            )
        else:
            st.caption(f"Backtest status: {bt.get('status', 'unavailable')}")


if __name__ == "__main__":
    main()
