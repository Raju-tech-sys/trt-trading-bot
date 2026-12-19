"""Step 14 — Chronological ML Trainer (all trained models start as CHALLENGER)."""
from datetime import datetime, timezone
import json
import os
from typing import Any, Dict, List
import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from brain.intelligence.feature_engine import FEATURE_NAMES, FEATURE_VERSION
from brain.machine_learning.calibration import compute_classification_metrics


def _build_classifier(model_kind: str) -> Any:
    if model_kind == "logistic_regression":
        return Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(max_iter=1000, random_state=42)),
        ])
    if model_kind == "xgboost":
        try:
            from xgboost import XGBClassifier
            return Pipeline([
                ("imputer", SimpleImputer(strategy="median")),
                ("clf", XGBClassifier(n_estimators=120, max_depth=3, learning_rate=0.05, eval_metric="logloss", random_state=42)),
            ])
        except ImportError:
            pass
    if model_kind == "lightgbm":
        try:
            from lightgbm import LGBMClassifier
            return Pipeline([
                ("imputer", SimpleImputer(strategy="median")),
                ("clf", LGBMClassifier(n_estimators=120, max_depth=3, learning_rate=0.05, verbose=-1, random_state=42)),
            ])
        except ImportError:
            pass
    # Reliable built-in GBDT fallback
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("clf", HistGradientBoostingClassifier(max_depth=3, max_iter=100, learning_rate=0.05, random_state=42)),
    ])


class MLTrainer:
    """Trains reproducible CHALLENGER models on chronological pre-entry features only."""

    def __init__(self, models_root: str = "models/challenger", min_samples: int = 40):
        self.models_root = models_root
        self.min_samples = min_samples

    def train_challenger(
        self,
        dev_df: pd.DataFrame,
        model_version: str,
        model_kind: str = "logistic_regression",
        dataset_version: str = "ds-v1",
    ) -> Dict[str, Any]:
        if len(dev_df) < self.min_samples:
            raise ValueError(f"Insufficient samples ({len(dev_df)} < {self.min_samples}); training suspended.")

        df = dev_df.sort_values("entry_time_utc").reset_index(drop=True)
        feat_cols = [c for c in FEATURE_NAMES if c in df.columns]
        if not feat_cols:
            raise ValueError("No valid pre-entry feature columns found.")

        # Chronological split: 60% train, 20% calibration, 20% validation (with purge of overlapping labels)
        n = len(df)
        i_cal = int(n * 0.60)
        i_val = int(n * 0.80)

        train_raw = df.iloc[:i_cal].copy()
        cal_df = df.iloc[i_cal:i_val].copy()
        val_df = df.iloc[i_val:].copy()

        # Purge train rows whose label_known_at_utc overlaps calibration start
        if "label_known_at_utc" in train_raw.columns and not cal_df.empty:
            cal_start = pd.to_datetime(cal_df["entry_time_utc"].iloc[0], utc=True)
            known_ts = pd.to_datetime(train_raw["label_known_at_utc"], utc=True)
            purged = train_raw[known_ts <= cal_start]
            if len(purged) >= 20:
                train_df = purged
            else:
                train_df = train_raw
        else:
            train_df = train_raw

        X_train = train_df[feat_cols].astype(float)
        y_pnl_train = train_df["label_net_profitable"].astype(int).values
        y_tp1_train = train_df["label_tp1_reached"].astype(int).values
        y_r_train = train_df["label_net_r"].astype(float).values

        # Model A: Probability of positive net PnL (with separate calibration slice when class balance allows)
        base_pnl = _build_classifier(model_kind)
        base_pnl.fit(X_train, y_pnl_train)
        if len(np.unique(cal_df["label_net_profitable"])) > 1 and len(cal_df) >= 10:
            pnl_model = CalibratedClassifierCV(FrozenEstimator(base_pnl), method="sigmoid")
            pnl_model.fit(cal_df[feat_cols].astype(float), cal_df["label_net_profitable"].astype(int).values)
        else:
            pnl_model = base_pnl

        # Model B: Probability of TP1 reach
        tp1_model = _build_classifier(model_kind)
        tp1_model.fit(X_train, y_tp1_train)

        # Model C: Expected return in R (regression)
        ret_model = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("reg", Ridge(alpha=1.0)),
        ])
        ret_model.fit(X_train, y_r_train)

        # Evaluate on validation slice
        X_val = val_df[feat_cols].astype(float)
        val_probs = pnl_model.predict_proba(X_val)[:, 1]
        metrics = compute_classification_metrics(val_df["label_net_profitable"].astype(int).values, val_probs)
        naive_base_rate = float(y_pnl_train.mean())
        metrics["naive_baseline_rate"] = round(naive_base_rate, 4)

        out_dir = os.path.join(self.models_root, model_version)
        os.makedirs(out_dir, exist_ok=True)
        bundle = {
            "model_version": model_version,
            "model_kind": model_kind,
            "feature_columns": feat_cols,
            "feature_version": FEATURE_VERSION,
            "pnl_model": pnl_model,
            "tp1_model": tp1_model,
            "ret_model": ret_model,
        }
        artifact_path = os.path.join(out_dir, "model_bundle.joblib")
        joblib.dump(bundle, artifact_path)

        metadata = {
            "model_version": model_version,
            "model_kind": model_kind,
            "role": "CHALLENGER",
            "approved_by_human": False,
            "feature_version": FEATURE_VERSION,
            "feature_columns": feat_cols,
            "dataset_version": dataset_version,
            "trained_at_utc": datetime.now(timezone.utc).isoformat(),
            "train_samples": int(len(train_df)),
            "cal_samples": int(len(cal_df)),
            "val_samples": int(len(val_df)),
            "metrics": metrics,
            "artifact_path": artifact_path,
        }
        with open(os.path.join(out_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2)

        return metadata
