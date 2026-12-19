"""Step 17 — Controlled Self-Learning & Champion/Challenger Lifecycle Manager."""
import json
import os
import shutil
from typing import Any, Dict, Optional


class ChampionChallengerManager:
    """
    Manages model promotion (CHALLENGER -> CHAMPION -> ARCHIVED) and rollback.
    Never promotes automatically; requires explicit human approval.
    """

    def __init__(self, models_dir: str = "models"):
        self.models_dir = models_dir
        self.champion_dir = os.path.join(models_dir, "champion")
        self.challenger_dir = os.path.join(models_dir, "challenger")
        self.archived_dir = os.path.join(models_dir, "archived")
        for d in (self.champion_dir, self.challenger_dir, self.archived_dir):
            os.makedirs(d, exist_ok=True)

    def compare(self, challenger_meta: Dict[str, Any], champion_meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        ch_auc = float(challenger_meta.get("metrics", {}).get("roc_auc", 0.0))
        ch_brier = float(challenger_meta.get("metrics", {}).get("brier_score", 1.0))

        if champion_meta is None:
            return {
                "challenger": challenger_meta.get("model_version"),
                "champion": None,
                "recommend_promotion": ch_auc >= 0.55,
                "reason": "No active champion; challenger meets baseline AUC >= 0.55." if ch_auc >= 0.55 else "AUC < 0.55",
            }

        cp_auc = float(champion_meta.get("metrics", {}).get("roc_auc", 0.0))
        cp_brier = float(champion_meta.get("metrics", {}).get("brier_score", 1.0))
        better = (ch_auc > cp_auc) and (ch_brier <= cp_brier + 0.02)
        return {
            "challenger": challenger_meta.get("model_version"),
            "champion": champion_meta.get("model_version"),
            "challenger_auc": ch_auc,
            "champion_auc": cp_auc,
            "recommend_promotion": better,
            "reason": "Challenger outperforms champion on AUC/Brier; awaiting human approval." if better else "Challenger did not beat champion.",
        }

    def promote_challenger(self, model_version: str, approved_by: str) -> Dict[str, Any]:
        if not approved_by or not approved_by.strip():
            raise ValueError("Explicit human approval (approved_by) is required for promotion.")

        src = os.path.join(self.challenger_dir, model_version)
        if not os.path.exists(src):
            raise FileNotFoundError(f"Challenger model not found: {src}")

        # Archive existing champion if present
        for existing in os.listdir(self.champion_dir):
            cur_path = os.path.join(self.champion_dir, existing)
            if os.path.isdir(cur_path):
                dst_arch = os.path.join(self.archived_dir, existing)
                if os.path.exists(dst_arch):
                    shutil.rmtree(dst_arch)
                shutil.move(cur_path, dst_arch)

        dst = os.path.join(self.champion_dir, model_version)
        shutil.copytree(src, dst)
        meta_path = os.path.join(dst, "metadata.json")
        meta = {}
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        meta["role"] = "CHAMPION"
        meta["approved_by_human"] = True
        meta["approved_by"] = approved_by
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        return meta

    def rollback_to_archived(self, model_version: str) -> Dict[str, Any]:
        arch = os.path.join(self.archived_dir, model_version)
        if not os.path.exists(arch):
            raise FileNotFoundError(f"Archived model not found: {arch}")

        for existing in os.listdir(self.champion_dir):
            cur_path = os.path.join(self.champion_dir, existing)
            if os.path.isdir(cur_path):
                shutil.rmtree(cur_path)

        dst = os.path.join(self.champion_dir, model_version)
        shutil.copytree(arch, dst)
        meta_path = os.path.join(dst, "metadata.json")
        meta = {}
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        meta["role"] = "CHAMPION"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        return meta
