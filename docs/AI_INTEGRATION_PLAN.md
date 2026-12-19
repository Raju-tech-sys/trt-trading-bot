# AI Brain Integration Plan (Step 01)

## 1. Core Design Principles
- **Zero Disruption:** `ProTraderV10Bot` remains the sole signal generator and order executor.
- **OBSERVER Mode First:** AI Brain starts strictly read-only (`mode: "OBSERVER"`, `direct_exchange_access: false`).
- **Non-Blocking:** All Brain writes/analysis run via an independent in-memory event queue (`queue.Queue`) or background worker so protective SL/TP placement is never delayed.
- **No Look-Ahead Bias:** Snapshots and features use only completed-candle data available at `signal_id` generation time.

---

## 2. Exact Hook Points in Existing V10 Codebase

| Hook Point | File & Location | Event Emitted to AI Brain |
|---|---|---|
| **H1: Regime Assessment** | `pro_trader_v10.py` `run_cycle()` after `regime_detector.assess()` | `REGIME_ASSESSED` (regime, `btc_trend`, `adx_14`, `atr_pct`, `atr_percentile`, `risk_multiplier`) |
| **H2: Signal Generation (All Candidates)** | `pro_trader_v10.py` `run_cycle()` after Engine 1/2/3 candidate collection | `SIGNAL_GENERATED` + `MarketSnapshot` (for every candidate, **including rejected** signals) |
| **H3: Signal Fusion Decision** | `pro_trader_v10.py` `run_cycle()` after `fusion.fuse()` | `SIGNAL_ACCEPTED` / `SIGNAL_REJECTED` (with `reason`, `score`, `score_components`) |
| **H4: Risk Gate Decision** | `pro_trader_v10.py` `run_cycle()` after `risk_mgr.can_open_trade()` | `RISK_GATE_APPROVED` / `RISK_GATE_BLOCKED` (`reason`, `risk_pct`, `equity`) |
| **H5: Trade Execution Lifecycle** | `pro_trader_v10.py` `execute_trade()` | `ENTRY_ORDER_CREATED`, `ENTRY_ORDER_FILLED` (actual `avgPrice`), `SL_ORDER_CREATED`/`FAILED`, `TP1_ORDER_CREATED`, `TP2_ORDER_CREATED` |
| **H6: Position Management & SL Shifts** | `pro_trader_v10.py` `manage_active_positions()` | `SL_RESTORED`, `BREAKEVEN_ACTIVATED`, `STOP_LOSS_MODIFIED` (old SL, new SL, profit %), plus MFE/MAE tick update |
| **H7: Trade Close & Post-Exit** | Position disappearance detected in `run_cycle()` + `_cmd_close()` in `web_server.py` | `EXIT_COMPLETED` (explicit exit reason + Binance `userTrades`/`income` reconciliation) -> triggers **Trade Autopsy**, **Mistake Detector**, and **180-min Post-Exit Tracker** |

---

## 3. Phased Rollout Alignment
1. **Steps 02–04 (Foundation & Memory):** Set up `brain/` package, `config/brain.yaml`, and SQLite `database/tr_brain.db` (14 tables).
2. **Steps 05–12 (Diagnostic Brain v1.0):** Market snapshots, 24+ ATR-normalized features, full lifecycle event logger, Trade Autopsy, MFE/MAE, 180m Post-Exit Tracker, Mistake Detector (`ERR-001`..`ERR-025`), and Statistical Pattern Analyzer.
3. **Steps 13–17 (ML & Controlled Learning v2.0–v3.0):** Chronological dataset builder, Logistic Regression / XGBoost / LightGBM challengers, walk-forward validation, and `OBSERVER -> ANALYST -> ADVISOR -> FILTER` (human-approved only).
4. **Steps 18–20 (Dashboard, Reporting & Verification v4.0):** Streamlit/Plotly AI Brain dashboard, Bengali/English daily/weekly reports, and full safety/functional test suite.
