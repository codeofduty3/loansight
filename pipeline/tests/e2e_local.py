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


def fannie_zip(quarter: str, n_loans: int, bad_row: bool = False) -> bytes:
    lines = []
    for i in range(n_loans):
        for month in range(3):
            fields = [""] * 114
            fields[1], fields[2] = f"{quarter}{i:06d}", f"0{month + 1}2019"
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
    zips = {q: fannie_zip(q, 50, bad_row=(q == bad_quarter)) for q in ("2019Q1", "2019Q2")}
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
            dr = run("fannie_mae_bronze")
        keys = sorted(storage.list_keys(cfg, "bronze/"))
        print("\nFannie run state:", dr.state)
        print("\n".join(keys))
        for q, body in zips.items():
            m = storage.get_json(cfg, f"bronze/_manifests/fannie_mae/{q}.json")
            ok = m and m["status"] == "ok" and m["row_count"] == 150 and m["zip_size_bytes"] == len(body)
            print(q, "manifest ok" if ok else f"MANIFEST PROBLEM: {m}")
            if not ok:
                failures.append(f"fannie {q}")
        stored = (
            storage.client(cfg)
            .get_object(Bucket=cfg.s3_bucket, Key="bronze/fannie_mae/zip/release=2026-10-29/2019Q1.zip")[
                "Body"
            ]
            .read()
        )
        if stored != zips["2019Q1"]:
            failures.append("zip in S3 differs from download")

        # 2) Same release again: sensor must find nothing new (soft-fail -> skipped)
        from airflow.sdk import PokeReturnValue  # noqa: F401

        import loansight.fannie_api as fa

        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            mock_apis(rsps)
            todo = [f for f in fa.get_source(cfg).list_files() if f.quarter in cfg.fannie_quarters]
            from loansight import manifest

            pending = [
                f.quarter
                for f in todo
                if (manifest.read_latest(cfg, "fannie_mae", f.quarter) or {}).get("source_version")
                != f.version
            ]
        print("Pending after load (expect []):", pending)
        if pending:
            failures.append("re-detects loaded files")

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
