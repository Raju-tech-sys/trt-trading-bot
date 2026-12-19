"""SQLAlchemy ORM models for all 14 T.R Technology AI Brain memory tables."""
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base


Base = declarative_base()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"

    version = Column(String(32), primary_key=True)
    description = Column(String(255), nullable=False)
    applied_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class SignalRecord(Base):
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    signal_id = Column(String(128), unique=True, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    module = Column(String(64), nullable=False)
    engine = Column(String(64), nullable=True)
    direction = Column(String(16), nullable=False)
    timeframe = Column(String(16), default="15m", nullable=False)
    entry_price = Column(Float, nullable=False)
    sl_price = Column(Float, nullable=False)
    tp1_price = Column(Float, nullable=True)
    tp2_price = Column(Float, nullable=True)
    quality_score = Column(Float, nullable=True)
    accepted = Column(Boolean, default=False, nullable=False)
    rejection_reason = Column(String(128), nullable=True)
    strategy_version = Column(String(32), nullable=False)
    config_hash = Column(String(64), nullable=False)
    execution_mode = Column(String(16), nullable=False, index=True)  # BACKTEST|TESTNET|SHADOW|LIVE
    timestamp_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)
    metadata_json = Column(JSON, nullable=True)


class TradeRecord(Base):
    __tablename__ = "trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_id = Column(String(128), unique=True, nullable=False, index=True)
    signal_id = Column(String(128), ForeignKey("signals.signal_id"), nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    module = Column(String(64), nullable=False)
    direction = Column(String(16), nullable=False)
    execution_mode = Column(String(16), nullable=False, index=True)
    strategy_version = Column(String(32), nullable=False)
    config_hash = Column(String(64), nullable=False)

    status = Column(String(24), default="OPEN", nullable=False, index=True)  # OPEN|CLOSED
    expected_entry_price = Column(Float, nullable=True)
    actual_entry_price = Column(Float, nullable=True)
    initial_sl_price = Column(Float, nullable=False)
    current_sl_price = Column(Float, nullable=True)
    tp1_price = Column(Float, nullable=True)
    tp2_price = Column(Float, nullable=True)
    initial_qty = Column(Float, nullable=False)
    remaining_qty = Column(Float, nullable=False)
    leverage = Column(Integer, default=5, nullable=False)
    risk_usd = Column(Float, nullable=True)

    avg_exit_price = Column(Float, nullable=True)
    exit_reason = Column(String(48), nullable=True, index=True)
    gross_pnl = Column(Float, nullable=True)
    total_fees = Column(Float, default=0.0, nullable=False)
    funding_pnl = Column(Float, default=0.0, nullable=False)
    net_pnl = Column(Float, nullable=True)
    net_result_r = Column(Float, nullable=True)

    opened_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)
    closed_at_utc = Column(DateTime(timezone=True), nullable=True, index=True)


class TradeEventRecord(Base):
    __tablename__ = "trade_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(128), unique=True, nullable=False, index=True)
    trade_id = Column(String(128), ForeignKey("trades.trade_id"), nullable=True, index=True)
    signal_id = Column(String(128), nullable=True, index=True)
    event_type = Column(String(48), nullable=False, index=True)
    symbol = Column(String(32), nullable=False)
    direction = Column(String(16), nullable=True)
    quantity = Column(Float, nullable=True)
    price = Column(Float, nullable=True)
    previous_value = Column(String(128), nullable=True)
    new_value = Column(String(128), nullable=True)
    reason_code = Column(String(64), nullable=True)
    source_component = Column(String(64), nullable=False)
    strategy_version = Column(String(32), nullable=False)
    exchange_timestamp_utc = Column(DateTime(timezone=True), nullable=True)
    timestamp_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)
    payload_json = Column(JSON, nullable=True)


class OrderFillRecord(Base):
    __tablename__ = "order_fills"

    id = Column(Integer, primary_key=True, autoincrement=True)
    fill_id = Column(String(128), unique=True, nullable=False, index=True)
    trade_id = Column(String(128), ForeignKey("trades.trade_id"), nullable=False, index=True)
    exchange_order_id = Column(String(64), nullable=True, index=True)
    client_order_id = Column(String(64), nullable=True)
    symbol = Column(String(32), nullable=False)
    side = Column(String(16), nullable=False)
    fill_role = Column(String(24), nullable=False)  # ENTRY|TP1|TP2|SL|EXIT
    is_partial = Column(Boolean, default=False, nullable=False)
    qty = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    commission = Column(Float, default=0.0, nullable=False)
    commission_asset = Column(String(16), default="USDT", nullable=False)
    realized_pnl = Column(Float, default=0.0, nullable=False)
    filled_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)


class MarketSnapshotRecord(Base):
    __tablename__ = "market_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_id = Column(String(128), unique=True, nullable=False, index=True)
    signal_id = Column(String(128), ForeignKey("signals.signal_id"), nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    timeframe = Column(String(16), nullable=False)
    candle_close_utc = Column(DateTime(timezone=True), nullable=False)
    captured_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    close_price = Column(Float, nullable=False)
    ema20 = Column(Float, nullable=True)
    ema50 = Column(Float, nullable=True)
    ema200 = Column(Float, nullable=True)
    rsi14 = Column(Float, nullable=True)
    atr14 = Column(Float, nullable=True)
    adx14 = Column(Float, nullable=True)
    bb_upper = Column(Float, nullable=True)
    bb_middle = Column(Float, nullable=True)
    bb_lower = Column(Float, nullable=True)
    funding_rate = Column(Float, nullable=True)
    regime = Column(String(32), nullable=True)
    btc_trend = Column(String(16), nullable=True)
    open_positions_count = Column(Integer, default=0, nullable=False)
    portfolio_risk_pct = Column(Float, default=0.0, nullable=False)
    account_equity = Column(Float, nullable=True)
    spread_pct = Column(Float, nullable=True)
    missing_fields_json = Column(JSON, nullable=True)
    raw_context_json = Column(JSON, nullable=True)


class TradeExcursionRecord(Base):
    __tablename__ = "trade_excursions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_id = Column(String(128), ForeignKey("trades.trade_id"), unique=True, nullable=False, index=True)
    mfe_price = Column(Float, nullable=False)
    mae_price = Column(Float, nullable=False)
    mfe_r = Column(Float, nullable=False)
    mae_r = Column(Float, nullable=False)
    mfe_atr = Column(Float, nullable=True)
    mae_atr = Column(Float, nullable=True)
    time_to_mfe_sec = Column(Integer, nullable=True)
    time_to_mae_sec = Column(Integer, nullable=True)
    thresholds_crossed_json = Column(JSON, nullable=True)
    ambiguous_ohlc = Column(Boolean, default=False, nullable=False)
    updated_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class PostExitObservationRecord(Base):
    __tablename__ = "post_exit_observations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_id = Column(String(128), ForeignKey("trades.trade_id"), unique=True, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    direction = Column(String(16), nullable=False)
    original_entry = Column(Float, nullable=False)
    original_sl = Column(Float, nullable=False)
    original_tp1 = Column(Float, nullable=True)
    original_tp2 = Column(Float, nullable=True)
    exit_time_utc = Column(DateTime(timezone=True), nullable=False)
    observe_until_utc = Column(DateTime(timezone=True), nullable=False)
    is_complete = Column(Boolean, default=False, nullable=False, index=True)

    returned_to_entry = Column(Boolean, nullable=True)
    reached_tp1 = Column(Boolean, nullable=True)
    reached_tp2 = Column(Boolean, nullable=True)
    time_to_recover_sec = Column(Integer, nullable=True)
    post_exit_mfe_r = Column(Float, nullable=True)
    post_exit_mae_r = Column(Float, nullable=True)
    checkpoints_json = Column(JSON, nullable=True)
    updated_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class DetectedMistakeRecord(Base):
    __tablename__ = "detected_mistakes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    finding_id = Column(String(128), unique=True, nullable=False, index=True)
    trade_id = Column(String(128), ForeignKey("trades.trade_id"), nullable=False, index=True)
    error_code = Column(String(32), nullable=False, index=True)
    category = Column(String(32), nullable=False)  # CONFIRMED_ERROR|OBSERVATION|RESEARCH_HYPOTHESIS|...
    severity = Column(String(16), nullable=False)
    description = Column(Text, nullable=False)
    observed_value = Column(String(128), nullable=True)
    expected_value = Column(String(128), nullable=True)
    supporting_evidence_json = Column(JSON, nullable=True)
    suggested_research = Column(Text, nullable=True)
    detection_version = Column(String(32), nullable=False)
    is_finalized = Column(Boolean, default=False, nullable=False)
    detected_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class ModelPredictionRecord(Base):
    __tablename__ = "model_predictions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    prediction_id = Column(String(128), unique=True, nullable=False, index=True)
    signal_id = Column(String(128), ForeignKey("signals.signal_id"), nullable=False, index=True)
    model_version = Column(String(64), nullable=False, index=True)
    mode = Column(String(16), nullable=False)  # SHADOW|ADVISOR|FILTER
    prob_positive_pnl = Column(Float, nullable=True)
    prob_tp1_reach = Column(Float, nullable=True)
    expected_return_r = Column(Float, nullable=True)
    decision_applied = Column(Boolean, default=False, nullable=False)
    recommended_action = Column(String(32), nullable=True)
    predicted_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class ModelRegistryRecord(Base):
    __tablename__ = "model_registry"

    id = Column(Integer, primary_key=True, autoincrement=True)
    model_version = Column(String(64), unique=True, nullable=False, index=True)
    model_type = Column(String(32), nullable=False)
    role = Column(String(24), default="CHALLENGER", nullable=False)  # CHAMPION|CHALLENGER|ARCHIVED
    feature_version = Column(String(32), nullable=False)
    dataset_version = Column(String(32), nullable=False)
    artifact_path = Column(String(255), nullable=False)
    metrics_json = Column(JSON, nullable=True)
    trained_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    approved_by_human = Column(Boolean, default=False, nullable=False)


class StrategyVersionRecord(Base):
    __tablename__ = "strategy_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_version = Column(String(32), nullable=False, index=True)
    config_hash = Column(String(64), nullable=False)
    description = Column(Text, nullable=True)
    parameters_json = Column(JSON, nullable=False)
    created_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    __table_args__ = (UniqueConstraint("strategy_version", "config_hash", name="uq_strategy_ver_hash"),)


class ResearchExperimentRecord(Base):
    __tablename__ = "research_experiments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    experiment_id = Column(String(64), unique=True, nullable=False, index=True)
    hypothesis = Column(Text, nullable=False)
    status = Column(String(24), default="PLANNED", nullable=False)  # PLANNED|RUNNING|COMPLETED|REJECTED
    baseline_metrics_json = Column(JSON, nullable=True)
    candidate_metrics_json = Column(JSON, nullable=True)
    conclusion = Column(Text, nullable=True)
    created_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    completed_at_utc = Column(DateTime(timezone=True), nullable=True)


class PerformanceMetricRecord(Base):
    __tablename__ = "performance_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    metric_id = Column(String(128), unique=True, nullable=False, index=True)
    period_type = Column(String(24), nullable=False, index=True)  # DAILY|WEEKLY|BACKTEST|OOS
    execution_mode = Column(String(16), nullable=False)
    strategy_version = Column(String(32), nullable=False)
    total_trades = Column(Integer, default=0, nullable=False)
    win_rate = Column(Float, default=0.0, nullable=False)
    profit_factor = Column(Float, default=0.0, nullable=False)
    expectancy_r = Column(Float, default=0.0, nullable=False)
    net_pnl = Column(Float, default=0.0, nullable=False)
    max_drawdown_pct = Column(Float, default=0.0, nullable=False)
    recorded_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)


class SystemErrorRecord(Base):
    __tablename__ = "system_errors"

    id = Column(Integer, primary_key=True, autoincrement=True)
    error_id = Column(String(128), unique=True, nullable=False, index=True)
    component = Column(String(64), nullable=False, index=True)
    severity = Column(String(16), nullable=False)
    message = Column(Text, nullable=False)
    traceback_text = Column(Text, nullable=True)
    occurred_at_utc = Column(DateTime(timezone=True), default=utc_now, nullable=False, index=True)


Index("ix_trades_symbol_status", TradeRecord.symbol, TradeRecord.status)
Index("ix_signals_symbol_time", SignalRecord.symbol, SignalRecord.timestamp_utc)
