"""Regenerate the committed fannie_sample fixtures (python generate.py).

Synthetic loans in the real file shape: 114 pipe-delimited fields, no header,
positions as in pipeline/spark_jobs/layouts.yaml. No Fannie Mae data. Each
folder is one scenario for the silver job's checks (see README.md).

Release 1 (r1): 40 loans, months 2019-01..2019-06. Loan 05 prepays in April
(zero-balance 01), loan 06 goes 30->120 days late, loan 07 enters forbearance,
loan 10 is 30 days late in February and current again in March (a cure).
Field 6 (servicer name) is filled except for loan 09; loan 11 moves to a new
servicer in July.
Release 2 (r2): the same rows plus months 2019-07..09; loan 08 defaults out
(zero-balance 03) in September. The other folders are r1 or r2 with one thing
broken, named for the check that must catch it.
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).parent
FIELDS = 114
QUARTER = "2019Q1"
N_LOANS = 40
STATES = ["RI", "CT", "MA", "NH", "VT"]
R1_MONTHS = ["012019", "022019", "032019", "042019", "052019", "062019"]
R2_MONTHS = [*R1_MONTHS, "072019", "082019", "092019"]

PREPAYS = 5  # exits 042019 with zero-balance 01
DELINQUENT = 6  # 30 -> 120 days late, stays in the book
FORBEARANCE = 7  # f102 = F from 042019
DEFAULTS = 8  # exits 092019 with zero-balance 03 (release 2 only)
NO_SERVICER = 9  # field 6 blank in every month
CURES = 10  # 30 days late in 022019, current from 032019
TRANSFERRED = 11  # servicer changes from 072019
SERVICERS = ["Big Bank, N.A.", "Other", "Mortgage Servicing LLC"]


def loan_id(i: int) -> str:
    return f"1000000{i:05d}"


def base_row(i: int) -> dict[int, str]:
    """Origination fields (1-based positions), constant across a loan's months."""
    upb = 150_000 + i * 2_500
    ltv = 60 + i % 40
    return {
        2: loan_id(i),
        4: "RCB"[i % 3],
        8: f"{3.5 + (i % 8) * 0.25:.3f}",
        10: f"{upb}.00",
        13: "360",
        14: "112018",
        15: "012019",
        20: str(ltv),
        21: str(ltv + 5),
        22: "2" if i % 4 == 0 else "1",
        23: str(20 + i % 40),
        24: str(640 + (i * 7) % 180),
        25: str(650 + (i * 5) % 150) if i % 4 == 0 else "",
        26: "YN"[i % 2],
        27: "PCR"[i % 3],
        28: ["SF", "PU", "CO"][i % 3],
        29: "1",
        30: "PSI"[i % 5 % 3],
        31: STATES[i % 5],
        32: "39300" if i % 3 == 0 else "00000",
        34: "25.000" if ltv > 80 else "",
        35: "FRM",
        79: "H" if i % 10 == 0 else "",
        87: "Y" if i % 15 == 0 else "N",
    }


def month_fields(i: int, age: int, month: str) -> dict[int, str]:
    upb = 150_000 + i * 2_500
    dlq = 0
    if i == DELINQUENT and age >= 2:
        dlq = min(age - 1, 4)
    if i == CURES and month == "022019":
        dlq = 1
    forb = "F" if i == FORBEARANCE and month >= "042019" and month[2:] == "2019" else ""
    servicer = SERVICERS[i % 3]
    if i == TRANSFERRED and month >= "072019":
        servicer = SERVICERS[(i + 1) % 3]
    if i == NO_SERVICER:
        servicer = ""
    return {
        3: month,
        6: servicer,
        9: f"{3.5 + (i % 8) * 0.25:.3f}",
        12: f"{upb * (1 - 0.0015 * age):.2f}",
        16: str(age),
        17: str(360 - age),
        40: f"{dlq:02d}",
        41: "",
        42: "N",
        102: forb,
    }


def exit_fields(month: str, last_upb: float, code: str) -> dict[int, str]:
    """The removal row: delinquency XX, rate/age blank, zero-balance code + date + UPB."""
    gone = {9: "", 12: "0.00", 16: "", 17: "", 40: "XX", 42: ""}
    return {3: month, 44: code, 45: month, 46: f"{last_upb:.2f}", **gone}


def render(fields: dict[int, str]) -> str:
    row = [""] * FIELDS
    for pos, val in fields.items():
        row[pos - 1] = val
    assert len(row) == FIELDS
    return "|".join(row)


def rows(months: list[str]) -> list[str]:
    out = []
    for i in range(N_LOANS):
        upb = 150_000 + i * 2_500
        for age, month in enumerate(months):
            if i == PREPAYS and month > "042019" and month.endswith("2019"):
                continue
            if i == DEFAULTS and month > "092019":
                continue
            base = base_row(i)
            if i == PREPAYS and month == "042019":
                base.update(exit_fields(month, upb * (1 - 0.0015 * 2), "01"))
            elif i == DEFAULTS and month == "092019":
                base.update(exit_fields(month, upb * (1 - 0.0015 * 7), "03"))
            else:
                base.update(month_fields(i, age, month))
            out.append(render(base))
    return out


def write(folder: str, lines: list[str]) -> None:
    path = HERE / folder / f"{QUARTER}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    print(f"{folder}/{QUARTER}.csv: {len(lines)} rows")


def patch(lines: list[str], want: int, pick, change) -> list[str]:
    """Copy `lines`, applying `change(fields)` to the first `want` rows `pick` matches."""
    out, hit = [], 0
    for ln in lines:
        f = ln.split("|")
        if hit < want and pick(f):
            change(f)
            hit += 1
        out.append("|".join(f))
    assert hit == want, f"patched {hit} rows, wanted {want}"
    return out


def main() -> None:
    r1 = rows(R1_MONTHS)
    r2 = rows(R2_MONTHS)
    write("r1", r1)
    write("r2", r2)

    def bump_upb(f: list[str]) -> None:
        f[11] = f"{float(f[11]) + 999:.2f}"

    # One past row corrected (an 032019 balance): under 1%, silver rewrites the quarter.
    fix = patch(r2, 1, lambda f: f[1] == loan_id(0) and f[2] == "032019", bump_upb)
    write("r2_small_fix", fix)

    # Five past rows changed: over 1% of past rows, the run must stop.
    bad = patch(r2, 5, lambda f: f[2] == "012019" and f[11] not in ("", "0.00"), bump_upb)
    write("r2_too_many", bad)

    # An active loan's new months are missing: vanished without a zero-balance code.
    gone = [ln for ln in r2 if not (ln.split("|")[1] == loan_id(9) and ln.split("|")[2] > "062019")]
    assert len(gone) == len(r2) - 3
    write("r2_vanished", gone)

    # Three truncated lines (113 fields): the layout gate must stop the load.
    corrupted = [ln.rsplit("|", 1)[0] if k in (3, 50, 100) else ln for k, ln in enumerate(r1)]
    write("r1_corrupted", corrupted)

    # A credit score far out of range: dq_silver must stop the load.
    def wreck_score(f: list[str]) -> None:
        f[23] = "9999"

    write("r1_bad_range", patch(r1, 1, lambda f: f[1] == loan_id(3) and f[2] == "012019", wreck_score))

    # The same loan-month twice: dq_silver must stop the load.
    write("r1_dup", [*r1, r1[0]])


if __name__ == "__main__":
    main()
