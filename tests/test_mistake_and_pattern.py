"""Unit tests for Steps 11-12: MistakeDetectionEngine & PatternAnalyzer."""
from brain.events import BrainEventType, ExitReason
from brain.intelligence.mistake_detector import FindingCategory, MistakeDetectionEngine
from brain.intelligence.pattern_analyzer import PatternAnalyzer


def test_loss_is_not_automatically_classified_as_confirmed_mistake():
    engine = MistakeDetectionEngine()
    findings = engine.analyze(
        trade={
            "trade_id": "TR-CLEAN-LOSS",
            "direction": "LONG",
            "expected_entry_price": 150.0,
            "actual_entry_price": 150.0,
            "exit_reason": ExitReason.INITIAL_SL.value,
            "net_pnl": -20.0,
        },
        events=[{"event_type": BrainEventType.SL_ORDER_CREATED.value}],
        fills=[],
        features={"candle_body_ratio": 0.6, "btc_alignment": 1.0, "available_rr": 1.8, "trading_cost_r": 0.05},
        post_exit={"is_complete": True, "returned_to_entry": True, "reached_tp1": True, "reached_tp2": False},
    )
    categories = {f.category for f in findings}
    assert FindingCategory.CONFIRMED_ERROR not in categories
    # SL recovery alone is a RESEARCH_HYPOTHESIS, never CONFIRMED_ERROR
    assert FindingCategory.RESEARCH_HYPOTHESIS in categories


def test_missing_sl_on_profitable_trade_is_confirmed_error():
    engine = MistakeDetectionEngine()
    findings = engine.analyze(
        trade={
            "trade_id": "TR-WIN-NO-SL",
            "direction": "LONG",
            "expected_entry_price": 150.0,
            "actual_entry_price": 150.0,
            "exit_reason": ExitReason.TP1.value,
            "net_pnl": 35.0,
        },
        events=[{"event_type": BrainEventType.SL_ORDER_FAILED.value}],
        fills=[{"fill_role": "TP1"}],
    )
    assert any(f.error_code == "ERR-006" and f.category == FindingCategory.CONFIRMED_ERROR for f in findings)


def test_pattern_analyzer_flags_small_samples_and_ranks_hypotheses():
    records = [
        {"symbol": "SOLUSDT", "module": "A", "direction": "LONG", "regime": "TREND", "exit_reason": "TP1", "net_result_r": 1.5, "tp1_hit": True, "tp2_hit": False, "mfe_r": 1.8, "mae_r": 0.3}
        for _ in range(10)
    ] + [
        {"symbol": "INJUSDT", "module": "B", "direction": "SHORT", "regime": "HIGH_VOL", "exit_reason": "INITIAL_SL", "net_result_r": -1.0, "tp1_hit": False, "tp2_hit": False, "mfe_r": 0.4, "mae_r": 1.0, "post_sl_recovered_tp1": True}
        for _ in range(10)
    ] + [
        {"symbol": "BTCUSDT", "module": "A", "direction": "LONG", "regime": "RANGE", "exit_reason": "TP1", "net_result_r": 1.0, "tp1_hit": True, "tp2_hit": False}
    ]

    pa = PatternAnalyzer(min_sample_size=10)
    cohorts = pa.analyze_cohorts(records)
    btc_stats = next(s for s in cohorts["symbol"] if s.group_value == "BTCUSDT")
    assert btc_stats.status == "INSUFFICIENT_DATA"

    hypotheses = pa.generate_hypotheses(cohorts)
    assert len(hypotheses) > 0
    assert hypotheses[0]["status"] == "NOT_VALIDATED"
    assert hypotheses[0]["net_expectancy_r"] == -1.0
