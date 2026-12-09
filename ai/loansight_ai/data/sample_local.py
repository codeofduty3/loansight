"""Make 20% loan-level samples from manually downloaded Fannie Mae quarter files (no API needed).

Same sampling rule as research/data-prototyping/scripts/sample_quarters.sh and Julio's sample_fannie
(``hash(loan_id) % 5 = 0``), same output: ``{quarter}_sample.parquet`` with columns f1..f114 as VARCHAR.

    python -m loansight_ai.data.sample_local ~/Downloads/2019Q1.zip ~/Downloads/2020Q1.zip --out ~/fannie_raw
"""

from __future__ import annotations

import argparse
import re
import tempfile
import zipfile
from pathlib import Path

import duckdb

from loansight_ai.data.build_gold import sql_literal


def sample_file(src: Path, out_dir: Path, memory: str) -> Path:
    m = re.search(r"(\d{4})(Q[1-4])", src.name, re.IGNORECASE)
    if not m:
        raise SystemExit(f"{src.name}: cannot find a quarter like 2019Q1 in the file name")
    quarter = f"{m.group(1)}{m.group(2).upper()}"
    out = out_dir / f"{quarter}_sample.parquet"
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        csv = src
        if src.suffix.lower() == ".zip":
            with zipfile.ZipFile(src) as z:
                name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
                print(f"{quarter}: extracting {name} ...")
                csv = Path(z.extract(name, tmp))
        cols = "{" + ", ".join(f"'f{i}': 'VARCHAR'" for i in range(1, 115)) + "}"
        src_sql = (
            f"read_csv({sql_literal(str(csv))}, delim='|', header=false, columns={cols}, all_varchar=true)"
        )
        con = duckdb.connect()
        con.execute(f"SET memory_limit='{memory}'")
        con.execute(f"SET temp_directory={sql_literal(tmp)}")
        dest = sql_literal(str(out))
        con.execute(f"COPY (SELECT * FROM {src_sql} WHERE hash(f2) % 5 = 0) TO {dest} (FORMAT PARQUET)")  # noqa: S608 - trusted identifiers, escaped values
        n = con.execute(f"SELECT count(DISTINCT f2) FROM read_parquet({sql_literal(str(out))})").fetchone()[0]  # noqa: S608 - trusted identifiers, escaped values
    print(f"{quarter}: {n:,} loans sampled -> {out}")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", type=Path, help="quarter .zip or .csv files, e.g. 2019Q1.zip")
    p.add_argument("--out", type=Path, default=Path.home() / "fannie_raw")
    p.add_argument("--memory", default="6GB")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for f in a.files:
        sample_file(f.expanduser(), a.out, a.memory)


if __name__ == "__main__":
    main()
