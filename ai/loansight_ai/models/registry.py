"""File-based model registry (local dir in the PoC; same layout under s3://<bucket>/models/).

    models/{model_version}/model.json        artifact (contract C2)
    models/{model_version}/feature_spec.json request-validation spec
    models/{model_version}/metrics.json      evaluation report
    models/champion.json                     {"model_version": ..., "promoted_at": ..., "reason": ...}

The champion pointer is replaced atomically (write temp file, then os.replace), so a reader
never sees a half-written pointer.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loansight_ai.models.model import LoanDefaultModel

CHAMPION = "champion.json"


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, path)


def save_model(models_dir: Path, model: LoanDefaultModel, metrics: dict[str, Any]) -> Path:
    d = models_dir / model.model_version
    model.save(d)
    (d / "metrics.json").write_text(json.dumps(metrics, indent=2, default=str))
    return d


def champion_version(models_dir: Path) -> str | None:
    p = models_dir / CHAMPION
    return json.loads(p.read_text())["model_version"] if p.exists() else None


def load_champion(models_dir: Path) -> LoanDefaultModel:
    v = champion_version(models_dir)
    if v is None:
        raise FileNotFoundError(f"no champion model in {models_dir}; run loansight_ai.models.train")
    return LoanDefaultModel.load(models_dir / v)


def promote(models_dir: Path, model_version: str, reason: str) -> None:
    if not (models_dir / model_version / "model.json").exists():
        raise FileNotFoundError(model_version)
    atomic_write_json(
        models_dir / CHAMPION,
        {
            "model_version": model_version,
            "promoted_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "reason": reason,
        },
    )
