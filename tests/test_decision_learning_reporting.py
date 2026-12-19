"""Step 20 — Final Functional, AI & Safety Tests for Steps 16-19."""
from datetime import datetime, timezone
import pytest

from brain.config import BrainConfig, BrainMode
from brain.decision_engine import AIDecisionEngine
from brain.intelligence.feature_engine import FEATURE_NAMES
from brain.memory.database import DatabaseManager
from brain.memory.repository import BrainRepository
from brain.reporting.ai_explainer import BrainExplainer
from brain.reporting.daily_report import generate_bengali_daily_report, generate_bengali_weekly_report
from brain.research.experiment_manager import ChampionChallengerManager


def test_decision_engine_safety_and_filter_approval_gate():
    feats = {k: 0.5 for k in FEATURE_NAMES}
    pred = {"model_version": "TR-1.0", "estimated_profit_probability": 0.40, "estimated_return_r": -0.10}

    # OBSERVER never filters
    obs = AIDecisionEngine(mode=BrainMode.OBSERVER).evaluate("SIG-1", feats, pred)
    assert obs.decision_applied is False
    assert obs.action == "OBSERVE_ONLY"

    # FILTER without human approval cannot block
    unapproved = AIDecisionEngine(mode=BrainMode.FILTER, human_approved_filter=False, validated_filter=True).evaluate("SIG-1", feats, pred)
    assert unapproved.decision_applied is False

    # FILTER with human approval & validation blocks weak signal
    approved = AIDecisionEngine(mode=BrainMode.FILTER, human_approved_filter=True, validated_filter=True).evaluate("SIG-1", feats, pred)
    assert approved.decision_applied is True
    assert approved.action == "BLOCK"

    # Stale prediction triggers safe fallback
    stale = AIDecisionEngine(mode=BrainMode.FILTER, human_approved_filter=True, validated_filter=True).evaluate(
        "SIG-1", feats, pred, prediction_age_sec=120.0, max_prediction_age_sec=30.0
    )
    assert stale.action == "BLOCK"
    assert stale.reason == "SAFE_FALLBACK_MODEL_UNHEALTHY_OR_STALE"


def test_champion_challenger_requires_human_approval_and_supports_rollback(tmp_path):
    mgr = ChampionChallengerManager(models_dir=str(tmp_path / "models"))
    c1 = tmp_path / "models" / "challenger" / "M-v1"
    c2 = tmp_path / "models" / "challenger" / "M-v2"
    c1.mkdir(parents=True)
    c2.mkdir(parents=True)
    (c1 / "metadata.json").write_text('{"model_version": "M-v1", "metrics": {"roc_auc": 0.60, "brier_score": 0.22}}')
    (c2 / "metadata.json").write_text('{"model_version": "M-v2", "metrics": {"roc_auc": 0.66, "brier_score": 0.19}}')

    with pytest.raises(ValueError, match="human approval"):
        mgr.promote_challenger("M-v1", approved_by="")

    m1 = mgr.promote_challenger("M-v1", approved_by="Raju")
    assert m1["role"] == "CHAMPION"
    m2 = mgr.promote_challenger("M-v2", approved_by="Raju")
    assert m2["role"] == "CHAMPION"

    # Rollback to M-v1
    rb = mgr.rollback_to_archived("M-v1")
    assert rb["model_version"] == "M-v1"
    assert (tmp_path / "models" / "champion" / "M-v1" / "metadata.json").exists()


def test_bengali_reports_and_read_only_explainer(tmp_path):
    db = DatabaseManager(str(tmp_path / "rep.db"))
    db.init_db()
    repo = BrainRepository(db)
    now = datetime.now(timezone.utc)
    repo.save_signal({
        "signal_id": "SIG-R1", "symbol": "SOLUSDT", "module": "ENGINE_1_SMC", "direction": "LONG",
        "entry_price": 150.0, "sl_price": 148.0, "accepted": True, "strategy_version": "V10",
        "config_hash": "h", "execution_mode": "TESTNET", "timestamp_utc": now,
    })
    repo.save_trade({
        "trade_id": "TR-R1", "signal_id": "SIG-R1", "symbol": "SOLUSDT", "module": "ENGINE_1_SMC",
        "direction": "LONG", "execution_mode": "TESTNET", "strategy_version": "V10", "config_hash": "h",
        "status": "CLOSED", "initial_sl_price": 148.0, "initial_qty": 10.0, "remaining_qty": 0.0,
        "net_pnl": 25.0, "exit_reason": "TP1", "opened_at_utc": now, "closed_at_utc": now,
    })

    daily = generate_bengali_daily_report(db)
    weekly = generate_bengali_weekly_report(db)
    assert "দৈনিক রিপোর্ট" in daily
    assert "+25.00 USDT" in daily
    assert "সাপ্তাহিক রিপোর্ট" in weekly

    explainer = BrainExplainer(db)
    res = explainer.answer("গত ৩০ দিনে আমার bot-এর সবচেয়ে বড় ভুল কী?")
    assert res["read_only"] is True
    assert res["sample_size"] == 1
    assert BrainConfig.from_yaml().safety.direct_exchange_access is False
