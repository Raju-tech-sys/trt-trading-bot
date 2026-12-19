"""Unit tests for Steps 13-15: Dataset Builder, ML Trainer/Predictor, Validation Engine."""
from datetime import datetime, timedelta, timezone
import numpy as np

from brain.intelligence.feature_engine import FEATURE_NAMES
from brain.machine_learning.dataset_builder import HistoricalDatasetBuilder
from brain.machine_learning.label_generator import LabelGenerator
from brain.machine_learning.predict import MLPredictor
from brain.machine_learning.train import MLTrainer
from brain.machine_learning.validation import ValidationEngine


def _generate_synthetic_dataset(n: int = 120):
    rng = np.random.default_rng(42)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lbl_gen = LabelGenerator()
    signals, trades, features, labels = [], [], [], []

    for i in range(n):
        sig_id = f"SIG-{i:04d}"
        tr_id = f"TR-{i:04d}"
        entry_t = t0 + timedelta(hours=i * 2)
        exit_t = entry_t + timedelta(minutes=45)

        body = float(rng.uniform(0.1, 0.9))
        btc_align = 1.0 if body > 0.45 else -1.0
        # Underlying signal quality correlated with body & btc_align
        win = (body + 0.25 * btc_align + rng.normal(0, 0.15)) > 0.45
        net_r = float(rng.uniform(1.1, 2.2) if win else -1.0)
        net_pnl = net_r * 20.0

        signals.append({"signal_id": sig_id, "symbol": "SOLUSDT", "timestamp_utc": entry_t.isoformat()})
        trades.append({"trade_id": tr_id, "signal_id": sig_id, "net_pnl": net_pnl})

        feat_row = {"signal_id": sig_id}
        for fname in FEATURE_NAMES:
            feat_row[fname] = float(rng.normal(0, 1))
        feat_row["candle_body_ratio"] = body
        feat_row["btc_alignment"] = btc_align
        features.append(feat_row)

        labels.append(
            lbl_gen.generate(
                signal_id=sig_id,
                trade_id=tr_id,
                source_type="EXECUTED",
                net_pnl=net_pnl,
                net_r=net_r,
                exit_reason="TP1" if win else "INITIAL_SL",
                tp1_hit=win,
                tp2_hit=False,
                entry_time_utc=entry_t,
                exit_time_utc=exit_t,
            ).to_dict()
        )
    return signals, trades, features, labels


def test_ml_pipeline_dataset_train_predict_and_validate(tmp_path):
    signals, trades, features, labels = _generate_synthetic_dataset(120)
    ds_dir = str(tmp_path / "datasets")
    builder = HistoricalDatasetBuilder(output_dir=ds_dir, dev_ratio=0.70)
    paths = builder.build_and_save(signals, trades, features, labels)
    assert all(p.endswith(".parquet") for p in paths.values())

    dev_df, oos_df = builder.load_joined_dev_oos(ds_dir)
    assert len(dev_df) == 84
    assert len(oos_df) == 36  # Locked 30% OOS

    trainer = MLTrainer(models_root=str(tmp_path / "models" / "challenger"), min_samples=40)
    meta = trainer.train_challenger(dev_df, model_version="TR-LR-TEST-1.0", model_kind="logistic_regression")
    assert meta["role"] == "CHALLENGER"
    assert meta["approved_by_human"] is False
    assert "roc_auc" in meta["metrics"]

    # Offline prediction in SHADOW mode
    predictor = MLPredictor(meta["artifact_path"], mode="SHADOW")
    pred = predictor.predict_signal("SIG-OOS-1", oos_df.iloc[0].to_dict())
    assert pred["mode"] == "SHADOW"
    assert pred["decision_applied"] is False
    assert 0.0 <= pred["estimated_profit_probability"] <= 1.0

    # Walk-forward validation on DEV set (OOS remains untouched)
    val_engine = ValidationEngine()
    folds = val_engine.walk_forward_validate(dev_df, model_kind="logistic_regression", n_folds=2)
    assert len(folds) == 2
    assert "original_bot" in folds[0]["comparison"]
    assert "ai_filtered_bot" in folds[0]["comparison"]
