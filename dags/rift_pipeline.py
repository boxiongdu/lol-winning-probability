"""Rift Decisions batch pipeline (Member D wires A's data tasks and B's training).

init_db -> ingest -> audit -> export_dataset -> train_bundle -> validate_bundle -> publish_bundle
                                                                                 \-> summarize (always)

Airflow shows each task's status, duration and error; each task also returns
its counts as XCom and appends a row to logs/pipeline_runs.jsonl, which the app
sidebar reads. A failed validation stops before publish_bundle, so the
previously published bundle stays in place. Gameplay is not orchestrated here.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

try:  # Airflow 3
    from airflow.sdk import Param, dag, get_current_context, task
except ImportError:  # Airflow 2.x fallback
    from airflow.decorators import dag, task
    from airflow.models.param import Param
    from airflow.operators.python import get_current_context
from airflow.exceptions import AirflowSkipException

import rift_tasks

TASKS = ["init_db", "ingest", "audit", "export_dataset", "train_bundle", "validate_bundle", "publish_bundle"]


def _ctx():
    context = get_current_context()
    return context["params"], context["run_id"]


@dag(
    dag_id="rift_pipeline",
    description="A: ingest + audit -> B: dataset + opening/in-game training -> D: validate + publish bundle",
    schedule=None,  # triggered manually for the course project
    start_date=datetime(2026, 11, 1),
    catchup=False,
    max_active_runs=1,  # A's collector must be the only writer per database/region
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
    params={
        "ingest_mode": Param("skip", enum=["skip", "rebuild", "collect", "challenger", "fixture"],
                             description="skip = use the database as restored/collected"),
        "sample_id": Param(rift_tasks.DEFAULT_SAMPLE_ID, type="string",
                           description="A's frozen sampling_runs UUID to train on"),
        "min_matches": Param(100, type="integer", minimum=10),
        "max_opening_excess": Param(0.0, type="number", minimum=0,
                                    description="Allowed opening validation log-loss excess over baseline"),
        "min_in_game_gain": Param(0.02, type="number", minimum=0,
                                  description="In-game validation log loss must beat the baseline by this much"),
        "start_date": Param("", type="string", description="challenger mode only, UTC YYYY-MM-DD"),
        "end_date": Param("", type="string", description="challenger mode only, exclusive"),
    },
    tags=["rift", "week9"],
)
def rift_pipeline():
    @task
    def init_db() -> dict:
        _, run_id = _ctx()
        return rift_tasks.init_db(run_id=run_id)

    @task(retries=0)  # A's CLI already retries HTTP and resumes; avoid duplicate API bursts
    def ingest(_db: dict) -> dict:
        p, run_id = _ctx()
        return rift_tasks.ingest(p["ingest_mode"], run_id=run_id,
                                 start_date=p["start_date"] or None, end_date=p["end_date"] or None)

    @task
    def audit(_ingested: dict) -> dict:
        p, run_id = _ctx()
        try:
            return rift_tasks.audit(p["sample_id"], p["min_matches"], run_id=run_id)
        except rift_tasks.NotEnoughData as exc:
            raise AirflowSkipException(str(exc)) from exc

    @task
    def export_dataset(_audit: dict) -> dict:
        p, run_id = _ctx()
        return rift_tasks.export_dataset(p["sample_id"], run_id=run_id)

    @task(retries=0)
    def train_bundle(dataset: dict) -> dict:
        _, run_id = _ctx()
        return rift_tasks.train_bundle(dataset["path"], run_id=run_id)

    @task(retries=0)
    def validate_bundle(trained: dict) -> dict:
        p, run_id = _ctx()
        result = rift_tasks.validate_bundle(trained["candidate"], run_id=run_id,
                                            max_opening_excess=p["max_opening_excess"],
                                            min_in_game_gain=p["min_in_game_gain"])
        return {"candidate": trained["candidate"], **result}

    @task(retries=0)
    def publish_bundle(validated: dict) -> dict:
        p, run_id = _ctx()
        return rift_tasks.publish_bundle(validated["candidate"], run_id=run_id,
                                         max_opening_excess=p["max_opening_excess"],
                                         min_in_game_gain=p["min_in_game_gain"])

    @task(trigger_rule="all_done")
    def summarize(_published) -> dict:
        _, run_id = _ctx()
        return rift_tasks.summarize_run(run_id, TASKS)

    published = publish_bundle(validate_bundle(train_bundle(export_dataset(audit(ingest(init_db()))))))
    summarize(published)


rift_pipeline()
