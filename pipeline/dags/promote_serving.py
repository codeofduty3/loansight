"""Promote a built release to production: one manual run, with the `release` param.

Trigger it by hand with a quarter-end month that has a serving file (e.g. 2026-06). The DAG
copies that release's pointer to serving/production.json (loansight.serving_promote) and asks
production's API to read it. Nothing else writes production's pointer, so a daily run builds
staging only.

Tasks
-----
promote   Reads serving/{release}/pointer.json, writes serving/production.json, then POSTs
          production's /serving/reload (a failed reload only means the API switches on its timer).
"""

from datetime import timedelta

import pendulum
from airflow.decorators import dag, task
from airflow.models.param import Param

from loansight.config import get_settings

cfg = get_settings()


@dag(
    dag_id="promote_serving",
    schedule=None,
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    params={
        "release": Param(
            "",
            type="string",
            description="The release to make production's: a quarter-end month (e.g. 2026-06).",
        ),
    },
    tags=["loansight", "serving"],
    default_args={"retries": 0},
)
def promote_serving():
    @task(execution_timeout=timedelta(minutes=30))
    def promote(release: str) -> dict:
        from loansight import serving_promote

        result = serving_promote.promote(release, cfg)
        return {"release": result["release"], "reload": result["reload"]}

    promote("{{ params.release }}")


promote_serving()
