"""Step 15 — AI Validation Engine (Original vs AI-Filtered + Walk-Forward + Stress Test)."""
from typing import Any, Dict, List
import numpy as np
import pandas as pd

from brain.machine_learning.train import MLTrainer


def _portfolio_metrics(r_series: np.ndarray, cost_penalty_r: float = 0.0) -> Dict[str, float]:
    if len(r_series) == 0:
        return {
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "net_r": 0.0,
            "max_drawdown_r": 0.0,
        }
    adj = r_series - cost_penalty_r
    wins = adj[adj > 0]
    losses = adj[adj < 0]
    gross_win = float(wins.sum())
    gross_loss = float(abs(losses.sum()))
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    cum = np.cumsum(adj)
    peak = np.maximum.accumulate(np.insert(cum, 0, 0.0))[1:]
    dd = np.maximum(0.0, peak - cum)
    max_dd = float(dd.max()) if len(dd) > 0 else 0.0

    return {
        "total_trades": int(len(adj)),
        "win_rate_pct": round(float((adj > 0).mean() * 100.0), 2),
        "profit_factor": round(pf, 2),
        "expectancy_r": round(float(adj.mean()), 3),
        "net_r": round(float(adj.sum()), 3),
        "max_drawdown_r": round(max_dd, 3),
    }


class ValidationEngine:
    """Compares Original Strategy vs AI-Filtered Strategy via walk-forward & cost stress tests."""

    def compare_original_vs_ai(
        self,
        df: pd.DataFrame,
        pred_probs: np.ndarray,
        prob_threshold: float = 0.50,
    ) -> Dict[str, Any]:
        r_all = df["label_net_r"].astype(float).values
        mask = np.asarray(pred_probs, dtype=float) >= prob_threshold
        r_ai = r_all[mask]
        r_rej = r_all[~mask]

        orig = _portfolio_metrics(r_all)
        ai_filt = _portfolio_metrics(r_ai)
        rejected = _portfolio_metrics(r_rej)
        stress_15x = _portfolio_metrics(r_ai, cost_penalty_r=0.05)
        stress_20x = _portfolio_metrics(r_ai, cost_penalty_r=0.10)

        return {
            "threshold": prob_threshold,
            "original_bot": orig,
            "ai_filtered_bot": ai_filt,
            "rejected_signals": rejected,
            "stress_test_1_5x_cost": stress_15x,
            "stress_test_2_0x_cost": stress_20x,
            "improved_expectancy": ai_filt["expectancy_r"] > orig["expectancy_r"],
        }

    def walk_forward_validate(
        self,
        dev_df: pd.DataFrame,
        model_kind: str = "logistic_regression",
        n_folds: int = 3,
        prob_threshold: float = 0.50,
    ) -> List[Dict[str, Any]]:
        df = dev_df.sort_values("entry_time_utc").reset_index(drop=True)
        n = len(df)
        fold_size = n // (n_folds + 1)
        if fold_size < 15:
            raise ValueError("Dataset too small for walk-forward folds.")

        trainer = MLTrainer(models_root="models/challenger/_wf_tmp", min_samples=20)
        fold_reports: List[Dict[str, Any]] = []
        for k in range(1, n_folds + 1):
            train_end = fold_size * k
            test_end = min(n, train_end + fold_size)
            train_slice = df.iloc[:train_end]
            test_slice = df.iloc[train_end:test_end]
            if len(test_slice) < 5:
                continue

            meta = trainer.train_challenger(
                train_slice,
                model_version=f"wf_fold_{k}_{model_kind}",
                model_kind=model_kind,
            )
            import joblib
            bundle = joblib.load(meta["artifact_path"])
            X_test = test_slice[bundle["feature_columns"]].astype(float)
            probs = bundle["pnl_model"].predict_proba(X_test)[:, 1]
            comp = self.compare_original_vs_ai(test_slice, probs, prob_threshold=prob_threshold)
            fold_reports.append({
                "fold": k,
                "train_size": len(train_slice),
                "test_size": len(test_slice),
                "val_auc": meta["metrics"]["roc_auc"],
                "comparison": comp,
            })
        return fold_reports
