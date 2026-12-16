"""End-to-end smoke test, no Docker or network needed.

Runs both DAGs with dag.test(): S3 is mocked with moto, the Fannie Mae and HMDA
APIs are mocked with `responses`, and Spark runs in local mode. Spark writes its
Parquet to a temp folder (the real stack writes to s3a://), because the hadoop-aws
jars are only in the Docker image.

    PYTHONPATH=src python tests/e2e_local.py
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="loansight_e2e_"))
os.environ.update(
    {
        "AIRFLOW_HOME": str(TMP / "airflow"),
        "AIRFLOW__CORE__LOAD_EXAMPLES": "False",
        "AIRFLOW__CORE__DAGS_FOLDER": str(ROOT / "dags"),
        "AIRFLOW_CONN_SPARK_DEFAULT": json.dumps({"conn_type": "spark", "host": "local[2]"}),
        "SPARK_JOBS_DIR": str(ROOT / "spark_jobs"),
        "SPARK_DRIVER_HOST": "127.0.0.1",
        "SHARED_DIR": str(TMP / "shared"),
        "S3_BUCKET": "loansight-test",
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
        "FANNIE_QUARTERS": "2019Q1-2019Q2",
        "FANNIE_TOKEN_URL": "https://auth.example.test/token",
        "FANNIE_CLIENT_ID": "id",
        "FANNIE_CLIENT_SECRET": "secret",
        "FANNIE_API_BASE": "https://api.example.test/v1",
        "FANNIE_LIST_PATH": "/loan-performance/files",
        "FANNIE_FILE_URL_PATH": "/loan-performance/files/{file}/url",
        "HMDA_YEARS": "2019",
        "HMDA_STATES": "MA,RI",
        "HMDA_WATCH_NEW_YEARS": "false",
    }
)
os.environ["PYTHONPATH"] = f"{ROOT / 'src'}:{os.environ.get('PYTHONPATH', '')}"
sys.path.insert(0, str(ROOT / "src"))

import responses  # noqa: E402
from moto import mock_aws  # noqa: E402

FANNIE_FIXTURE = ROOT.parent / "tests" / "fixtures" / "fannie_sample" / "r1" / "2019Q1.csv"
FANNIE_FIXTURE_ROWS = 238


def fannie_zip(quarter: str, bad_row: bool = False) -> bytes:
    """The committed silver fixture, loan IDs prefixed per quarter so the two
    quarters do not share loans. Realistic values, so dq_silver passes."""
    lines = []
    for ln in FANNIE_FIXTURE.read_text().splitlines():
        fields = ln.split("|")
        fields[1] = quarter[-1] + fields[1][1:]
        lines.append("|".join(fields))
    if bad_row:
        lines.append("|".join([""] * 113))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{quarter}.csv", "\n".join(lines) + "\n")
    return buf.getvalue()


HMDA_HEADER = "activity_year,lei,derived_msa-md,state_code,county_code,action_taken,loan_type,loan_amount"


def hmda_csv(state: str, n: int) -> str:
    rows = [f"2019,LEI{i:05d},14460,{state},25021,1,1,{300000 + i}" for i in range(n)]
    return HMDA_HEADER + "\n" + "\n".join(rows) + "\n"


def mock_apis(rsps: responses.RequestsMock, bad_quarter: str | None = None) -> dict[str, bytes]:
    zips = {q: fannie_zip(q, bad_row=(q == bad_quarter)) for q in ("2019Q1", "2019Q2")}
    rsps.post("https://auth.example.test/token", json={"access_token": "tok", "expires_in": 3600})
    rsps.get(
        "https://api.example.test/v1/loan-performance/files",
        json={
            "data": [
                {"fileName": f"{q}.zip", "lastModified": "2026-10-29", "size": len(b)}
                for q, b in zips.items()
            ]
            + [{"fileName": "2025Q4.zip", "lastModified": "2026-10-29"}]
        },
    )
    for q, body in zips.items():
        rsps.get(
            f"https://api.example.test/v1/loan-performance/files/{q}.zip/url",
            json={"url": f"https://signed.example.test/{q}.zip?sig=abc"},
        )
        rsps.get(f"https://signed.example.test/{q}.zip", body=body)
    base = "https://ffiec.cfpb.gov/v2/data-browser-api/view"
    rsps.get(f"{base}/filers", json={"institutions": [{"lei": "X", "name": "Bank", "period": 2019}]})
    rsps.get(
        f"{base}/nationwide/aggregations",
        json={"aggregations": [{"count": 99, "sum": 1.0}], "servedFrom": "cache"},
    )
    for st, n in (("MA", 40), ("RI", 15)):
        rsps.get(
            f"{base}/csv",
            body=hmda_csv(st, n),
            match=[
                responses.matchers.query_param_matcher({"years": "2019", "states": st, "loan_types": "1"})
            ],
        )
    return zips


def run(dag_id: str):
    from airflow.models.dagbag import DagBag

    dag = DagBag(str(ROOT / "dags"), include_examples=False).get_dag(dag_id)
    return dag.test()


def main() -> int:
    import subprocess

    subprocess.run(
        [sys.executable, "-m", "airflow", "db", "migrate"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    from loansight.config import Settings

    out_root = TMP / "s3a_out"
    Settings.s3a_uri = lambda self, *parts: str(out_root / self.key(*parts))  # local Parquet for the test
    Settings.silver_s3a = lambda self: str(out_root / "silver")

    from loansight import storage
    from loansight.config import get_settings

    failures = []
    with mock_aws():
        cfg = get_settings()
        storage.client(cfg).create_bucket(Bucket=cfg.s3_bucket)

        # 1) Fannie Mae, happy path
        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            rsps.add_passthru("http://127.0.0.1")
            zips = mock_apis(rsps)
            dr = run("fannie_release")
        keys = sorted(storage.list_keys(cfg, "bronze/"))
        print("\nFannie run state:", dr.state)
        print("\n".join(keys))
        m = storage.get_json(cfg, "manifests/2026-10-29.json")
        by_quarter = {r["quarter"]: r for r in (m or {}).get("quarters", [])}
        for q, body in zips.items():
            rec = by_quarter.get(q)
            ok = rec and rec["row_count"] == FANNIE_FIXTURE_ROWS and rec["size_bytes"] == len(body)
            silver_rec = (rec or {}).get("silver", {})
            ok = ok and silver_rec.get("mode") == "initial" and silver_rec.get("status") == "ok"
            print(q, "manifest ok" if ok else f"MANIFEST PROBLEM: {rec}")
            if not ok:
                failures.append(f"fannie {q}")
            part = out_root / "silver" / "fannie_performance" / f"acq_quarter={q}"
            state = out_root / "silver" / "_state" / "fannie_mae" / f"{q}.json"
            if not (part.is_dir() and any(part.glob("*.parquet")) and state.is_file()):
                failures.append(f"silver output missing for {q}")
        stored = (
            storage.client(cfg)
            .get_object(Bucket=cfg.s3_bucket, Key="bronze/fannie_mae/zip/2026-10-29/2019Q1.zip")["Body"]
            .read()
        )
        if stored != zips["2019Q1"]:
            failures.append("zip in S3 differs from download")

        # 2) Same release again: detect_release must short-circuit
        import loansight.fannie_api as fa
        from loansight import release

        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            mock_apis(rsps)
            again = release.detect(cfg, fa.get_source(cfg))
        print("Detect after load (expect None):", again)
        if again is not None:
            failures.append("re-detects the loaded release")

        # 3) HMDA
        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            mock_apis(rsps)
            dr = run("hmda_bronze")
        print("\nHMDA run state:", dr.state)
        m = storage.get_json(cfg, "bronze/_manifests/hmda/2019.json")
        print(json.dumps({k: m[k] for k in ("year", "version", "row_count", "rows_by_state")} if m else None))
        if not m or m["row_count"] != 55 or m["rows_by_state"] != {"MA": 40, "RI": 15}:
            failures.append("hmda manifest")
        print("\n".join(k for k in sorted(storage.list_keys(cfg, "bronze/hmda/"))))

    print("\nRESULT:", "PASS" if not failures else f"FAIL {failures}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
