"""Step 13 — Chronological Historical Dataset Builder (Parquet + Locked OOS Split)."""
import os
from typing import Any, Dict, List, Tuple
import pandas as pd

from brain.intelligence.feature_engine import FEATURE_NAMES, FEATURE_VERSION


class HistoricalDatasetBuilder:
    """Builds chronologically ordered, leak-free Parquet datasets with a locked 30% OOS holdout."""

    def __init__(self, output_dir: str = "datasets", dev_ratio: float = 0.70):
        self.output_dir = output_dir
        self.dev_ratio = dev_ratio

    def build_and_save(
        self,
        signals: List[Dict[str, Any]],
        trades: List[Dict[str, Any]],
        features: List[Dict[str, Any]],
        labels: List[Dict[str, Any]],
    ) -> Dict[str, str]:
        os.makedirs(self.output_dir, exist_ok=True)

        df_sig = pd.DataFrame(signals)
        df_tr = pd.DataFrame(trades)
        df_feat = pd.DataFrame(features)
        df_lbl = pd.DataFrame(labels)

        # Preserve strict chronological order by timestamp_utc / entry_time_utc
        if not df_sig.empty and "timestamp_utc" in df_sig.columns:
            df_sig = df_sig.sort_values("timestamp_utc").reset_index(drop=True)

        if not df_lbl.empty and "entry_time_utc" in df_lbl.columns:
            df_lbl = df_lbl.sort_values("entry_time_utc").reset_index(drop=True)
            split_idx = int(len(df_lbl) * self.dev_ratio)
            df_lbl["split"] = [
                "DEV" if i < split_idx else "FINAL_OOS_LOCKED"
                for i in range(len(df_lbl))
            ]

        if not df_feat.empty:
            df_feat["feature_version"] = FEATURE_VERSION

        paths = {
            "signals": os.path.join(self.output_dir, "signals.parquet"),
            "trades": os.path.join(self.output_dir, "trades.parquet"),
            "features": os.path.join(self.output_dir, "features.parquet"),
            "labels": os.path.join(self.output_dir, "labels.parquet"),
        }
        df_sig.to_parquet(paths["signals"], index=False)
        df_tr.to_parquet(paths["trades"], index=False)
        df_feat.to_parquet(paths["features"], index=False)
        df_lbl.to_parquet(paths["labels"], index=False)
        return paths

    @staticmethod
    def load_joined_dev_oos(datasets_dir: str = "datasets") -> Tuple[pd.DataFrame, pd.DataFrame]:
        """Load features + labels joined on signal_id, separated into DEV and locked OOS."""
        feat_df = pd.read_parquet(os.path.join(datasets_dir, "features.parquet"))
        lbl_df = pd.read_parquet(os.path.join(datasets_dir, "labels.parquet"))
        merged = pd.merge(feat_df, lbl_df, on="signal_id", how="inner", suffixes=("", "_lbl"))
        merged = merged.sort_values("entry_time_utc").reset_index(drop=True)
        dev_df = merged[merged["split"] == "DEV"].reset_index(drop=True)
        oos_df = merged[merged["split"] == "FINAL_OOS_LOCKED"].reset_index(drop=True)
        return dev_df, oos_df

    @staticmethod
    def feature_columns(df: pd.DataFrame) -> List[str]:
        return [c for c in FEATURE_NAMES if c in df.columns]
