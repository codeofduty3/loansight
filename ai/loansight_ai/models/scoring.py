"""Single-profile scoring used by POST /score (in-process) and the MCP ``score_loan`` tool."""

from __future__ import annotations

import pandas as pd

from loansight_ai.models.model import LoanDefaultModel
from loansight_ai.schemas import Driver, LoanProfile, ScoreResult


class ProfileError(ValueError):
    """A categorical value the model has never seen."""


def profile_frame(model: LoanDefaultModel, profile: LoanProfile) -> tuple[pd.DataFrame, dict]:
    data = profile.model_dump()
    defaults: dict = {}
    errors = []
    for c in model.design.numeric:
        if data.get(c) is None:
            data[c] = model.design.medians[c]
            defaults[c] = data[c]
    for c in model.design.categorical:
        v = data.get(c)
        if v is None:
            data[c] = model.design.modes.get(c)
            defaults[c] = data[c]
            continue
        v = str(v).strip().upper()
        data[c] = v
        if v not in model.design.categories[c]:
            errors.append(
                f"{c}={v!r} not in {sorted(x for x in model.design.categories[c] if x != 'MISSING')}"
            )
    if errors:
        raise ProfileError("; ".join(errors))
    return pd.DataFrame([data]), defaults


def score_profile(model: LoanDefaultModel, profile: LoanProfile, top_k: int = 5) -> ScoreResult:
    df, defaults = profile_frame(model, profile)
    pred = model.predict(df).iloc[0]
    drivers = model.explain(df, top_k=top_k)[0]
    return ScoreResult(
        model_version=model.model_version,
        pd_calibrated=round(float(pred.pd_calibrated), 6),
        pd_raw=round(float(pred.pd_raw), 6),
        risk_decile=int(pred.risk_decile),
        reference_base_rate=round(model.reference_base_rate, 6),
        drivers=[Driver(**d) for d in drivers],
        defaults_applied=defaults,
    )
