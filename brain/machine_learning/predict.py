"""Step 14 — Offline ML Predictor (zero exchange access, SHADOW mode by default)."""
from typing import Any, Dict, Optional
import joblib
import pandas as pd


class MLPredictor:
    """Runs inference from frozen joblib model bundles without exchange access."""

    def __init__(self, artifact_path: str, mode: str = "SHADOW"):
        self.bundle = joblib.load(artifact_path)
        self.model_version: str = self.bundle["model_version"]
        self.feature_columns = self.bundle["feature_columns"]
        self.mode = mode

    def predict_signal(self, signal_id: str, features: Dict[str, Optional[float]]) -> Dict[str, Any]:
        row = {col: features.get(col) for col in self.feature_columns}
        X = pd.DataFrame([row], columns=self.feature_columns).astype(float)

        prob_pnl = float(self.bundle["pnl_model"].predict_proba(X)[0, 1])
        prob_tp1 = float(self.bundle["tp1_model"].predict_proba(X)[0, 1])
        exp_r = float(self.bundle["ret_model"].predict(X)[0])

        return {
            "signal_id": signal_id,
            "model_version": self.model_version,
            "estimated_profit_probability": round(prob_pnl, 4),
            "estimated_tp1_probability": round(prob_tp1, 4),
            "estimated_return_r": round(exp_r, 4),
            "mode": self.mode,
            "decision_applied": False,
        }
