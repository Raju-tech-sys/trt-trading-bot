"""Step 18 — Read-Only AI Brain Dashboard (Streamlit/CLI Summary)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from brain.config import BrainConfig
from brain.memory.database import DatabaseManager
from brain.reporting.daily_report import build_period_analytics, generate_bengali_daily_report


def run_dashboard() -> None:
    cfg = BrainConfig.from_yaml()
    db = DatabaseManager(os.path.join(ROOT, cfg.database.path))
    db.init_db()
    stats_30d = build_period_analytics(db, days=30)

    try:
        import streamlit as st
        st.set_page_config(page_title="T.R Technology AI Brain", layout="wide")
        st.title("🧠 T.R Technology AI Brain (Read-Only)")
        st.caption(f"Mode: {cfg.mode.value} | Version: {cfg.version} | Read-Only: {cfg.read_only}")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Signals (30d)", stats_30d["signals_total"])
        c2.metric("Closed Trades", stats_30d["trades_closed"])
        c3.metric("Win Rate", f"{stats_30d['win_rate_pct']}%")
        c4.metric("Net PnL", f"${stats_30d['net_pnl_usdt']:+.2f}")
        st.text(generate_bengali_daily_report(db))
    except ImportError:
        print(generate_bengali_daily_report(db))


if __name__ == "__main__":
    run_dashboard()
