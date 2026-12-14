"""What ``/model/design-check`` returns: decision rule 0's rows and the verdict recomputed from them.

The rows are ``design_check`` in the serving file (``gold/design_check``, written by R4's replay and
exported by D7). The verdict uses the definitions of ``risk/loansight_risk/design_check.py``
(``interval`` and ``verdict``): chosen minus rule defaults summed over the releases and tiers, with a
95% bootstrap interval that resamples, within each release and tier, the loans in one queue but not
the other (2,000 binomial draws, seed 0). The API doesn't depend on ``loansight_risk`` (scikit-learn,
pyarrow), so the two functions are repeated here; ``api/tests/test_design_check.py`` checks the
result against R4's report. Rows are read in release and tier order, the order the replay writes them,
so the draws match.
"""

from __future__ import annotations

from datetime import UTC
from typing import Any

import numpy as np

from loansight_api.models import DesignCheck, DesignCheckRow, DesignCheckVerdict
from loansight_common.releases import format_release
from loansight_common.schemas import SERVING_TABLES

TABLE = SERVING_TABLES["design_check"]
DRAWS = 2000
SEED = 0
ROW_COLUMNS = tuple(DesignCheckRow.model_fields)


def interval(
    strata: list[tuple[int, int, int]], *, draws: int = DRAWS, seed: int = SEED
) -> tuple[float, float]:
    """95% bootstrap interval of chosen − rule defaults, summed over the strata.

    Each stratum is one release and tier: ``(only_chosen_loans, only_chosen_defaults,
    only_rule_defaults)``. For 0/1 outcomes, resampling a side's loans with replacement is a binomial draw.
    """
    rng = np.random.default_rng(seed)
    diff = np.zeros(draws)
    for n, a, b in strata:
        if n:
            diff += rng.binomial(n, a / n, draws) - rng.binomial(n, b / n, draws)
    lo, hi = np.percentile(diff, [2.5, 97.5])
    return float(lo), float(hi)


def _verdict(rows: list[DesignCheckRow]) -> DesignCheckVerdict:
    lo, hi = interval([(r.only_chosen_loans, r.only_chosen_defaults, r.only_rule_defaults) for r in rows])
    chosen = sum(r.defaults_chosen for r in rows)
    rule = sum(r.defaults_rule for r in rows)
    newest = max(rows, key=lambda r: r.run_at)
    return DesignCheckVerdict(
        population=rows[0].population,
        model_name=rows[0].model_name,
        confirmed=chosen > rule and lo > 0,
        releases=len({r.release for r in rows}),
        first_release=min(r.release for r in rows),
        last_release=max(r.release for r in rows),
        queue_size=max(r.queue_size for r in rows),
        defaults_chosen=chosen,
        defaults_rule=rule,
        defaults_model=sum(r.defaults_model for r in rows),
        difference=chosen - rule,
        interval_low=lo,
        interval_high=hi,
        run_at=newest.run_at,
        code_commit=newest.code_commit,
    )


def read_design_check(cur: Any) -> DesignCheck:
    """Every row, and one verdict per population and model specification."""
    cols = ", ".join(f'"{c}"' for c in TABLE.names)
    records = cur.execute(
        f"SELECT {cols} FROM {TABLE.name} ORDER BY population, model_name, release_month, tier"  # noqa: S608
    ).fetchall()
    rows = []
    for record in records:
        rec = dict(zip(TABLE.names, record, strict=True))
        rec["release"] = format_release(rec.pop("release_month"))
        rec["run_at"] = rec["run_at"].astimezone(UTC).isoformat().replace("+00:00", "Z")
        rows.append(DesignCheckRow(**{k: rec[k] for k in ROW_COLUMNS}))
    groups: dict[tuple[str, str], list[DesignCheckRow]] = {}
    for r in rows:
        groups.setdefault((r.population, r.model_name), []).append(r)
    return DesignCheck(
        draws=DRAWS,
        seed=SEED,
        verdicts=[_verdict(g) for g in groups.values()],
        rows=rows,
    )
