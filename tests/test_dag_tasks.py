"""Member D: pipeline task wrappers, the bundle gate and atomic publication. Airflow is optional."""
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dags"))
import rift_tasks  # noqa: E402
from app import bundles  # noqa: E402


@pytest.fixture
def models(tmp_path, monkeypatch):
    target = tmp_path / "models"
    shutil.copytree(ROOT / "models" / "champion_v1", target / "champion_v1")
    shutil.copytree(ROOT / "models" / "champion_v1", target / "candidates" / "run1")
    monkeypatch.setenv("MODELS_DIR", str(target))
    monkeypatch.setenv("PIPELINE_LOG_PATH", str(tmp_path / "runs.jsonl"))
    return target


def rewrite(path: Path, edit) -> None:
    data = json.loads(path.read_text())
    edit(data)
    path.write_text(json.dumps(data))
    sums = json.loads((path.parent / "checksums.json").read_text())
    sums[path.name] = rift_tasks._sha256(path)
    (path.parent / "checksums.json").write_text(json.dumps(sums))


# ------------------------------------------------------------------ ingest
@pytest.mark.parametrize("mode, env, expected", [
    ("skip", {}, ["status"]),
    ("rebuild", {}, ["rebuild"]),
    ("fixture", {}, ["load-fixture", "--directory", str(rift_tasks.SAMPLE_DIR)]),
])
def test_ingest_modes_call_member_a_cli(mode, env, expected, tmp_path, monkeypatch):
    monkeypatch.setenv("PIPELINE_LOG_PATH", str(tmp_path / "runs.jsonl"))
    calls = []
    with mock.patch.dict("os.environ", env), mock.patch("src.config.load_environment"), \
            mock.patch.object(rift_tasks, "_run_ingestion_cli",
                              side_effect=lambda argv: calls.append(argv) or (0, {"status": "success"})):
        rift_tasks.ingest(mode, run_id="r")
    assert calls == [expected]


def test_api_modes_need_key_and_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPELINE_LOG_PATH", str(tmp_path / "runs.jsonl"))
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    with mock.patch("src.config.load_environment"):
        with pytest.raises(rift_tasks.PipelineError, match="start_date"):
            rift_tasks.ingest("challenger", run_id="r")
        with pytest.raises(rift_tasks.PipelineError, match="RIOT_API_KEY"):
            rift_tasks.ingest("challenger", run_id="r", start_date="2026-11-01", end_date="2026-11-08")


def test_cli_failure_raises():
    with mock.patch("src.ingestion.__main__.main", return_value=1):
        with pytest.raises(rift_tasks.PipelineError):
            rift_tasks._run_ingestion_cli(["rebuild"])


# -------------------------------------------------------------------- gate
def test_committed_bundle_passes_gate(models):
    result = rift_tasks.validate_bundle_dir(models / "candidates" / "run1")
    assert result["split_matches"] == {"train": 1710, "validation": 367, "test": 366}
    assert result["validation_log_loss"]["in_game"] < result["validation_log_loss"]["in_game_baseline"]
    assert 0 <= result["smoke_game"]["final_p_blue"] <= 1


def test_tampered_file_fails_checksum(models):
    path = models / "candidates" / "run1" / "metrics.json"
    path.write_text(path.read_text().replace("0.", "0.0", 1))
    with pytest.raises(rift_tasks.PipelineError, match="checksum"):
        rift_tasks.validate_bundle_dir(path.parent)


def test_match_in_two_splits_fails(models):
    path = models / "candidates" / "run1" / "split_manifest.json"
    rewrite(path, lambda m: m["splits"]["test"].append(m["splits"]["train"][0]))
    with pytest.raises(rift_tasks.PipelineError, match="in both"):
        rift_tasks.validate_bundle_dir(path.parent)


def test_model_not_beating_baseline_fails(models):
    path = models / "candidates" / "run1" / "metrics.json"

    def worse(m):
        m["metrics"]["validation"]["in_game"]["champion"]["match_weighted"]["log_loss"] = 0.69
    rewrite(path, worse)
    with pytest.raises(rift_tasks.PipelineError, match="below baseline"):
        rift_tasks.validate_bundle_dir(path.parent)


def test_broken_bundle_fails(models):
    path = models / "candidates" / "run1" / "bundle.json"
    rewrite(path, lambda b: b["models"]["in_game"].update(intercept=99.0))  # version id no longer matches
    with pytest.raises(rift_tasks.PipelineError, match="does not load"):
        rift_tasks.validate_bundle_dir(path.parent)


# ----------------------------------------------------------------- publish
def test_publish_swaps_pointer_and_keeps_history(models):
    before = bundles.published_bundle_path()
    assert before == models / "champion_v1" / "bundle.json"
    result = rift_tasks.publish_bundle(str(models / "candidates" / "run1"), run_id="r1")
    now = bundles.published_bundle_path()
    assert now != before and now.is_file() and "bundles" in now.parts
    assert result["previous"] == "champion_v1/bundle.json"
    history = (models / "published_history.jsonl").read_text().splitlines()
    assert json.loads(history[-1])["bundle"] == "champion_v1/bundle.json"
    again = rift_tasks.publish_bundle(str(models / "candidates" / "run1"), run_id="r2")  # idempotent
    assert again["bundle"] == result["bundle"]


def test_failed_validation_keeps_published_bundle(models):
    rift_tasks.publish_bundle(str(models / "candidates" / "run1"), run_id="good")
    pointer = (models / "published.json").read_text()
    bad = models / "candidates" / "bad"
    shutil.copytree(models / "candidates" / "run1", bad)
    (bad / "bundle.json").write_text("{}")
    with pytest.raises(rift_tasks.PipelineError):
        rift_tasks.publish_bundle(str(bad), run_id="bad")
    assert (models / "published.json").read_text() == pointer


# -------------------------------------------------------- run bookkeeping
def test_tasks_record_status_duration_counts_and_errors(models, tmp_path):
    rift_tasks.validate_bundle(str(models / "candidates" / "run1"), run_id="R")
    with pytest.raises(rift_tasks.PipelineError):
        rift_tasks.validate_bundle(str(tmp_path / "missing"), run_id="R2")
    rows = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    ok, bad = rows
    assert ok["state"] == "success" and ok["duration_seconds"] >= 0 and ok["result"]["split_matches"]
    assert bad["state"] == "failed" and "Error" in bad["error"]
    summary = rift_tasks.summarize_run("R", ["validate_bundle", "publish_bundle"])
    assert summary["state"] == "incomplete"
    assert summary["tasks"]["publish_bundle"] == {"state": "not_run"}
    assert rift_tasks.summarize_run("R2", ["validate_bundle"])["state"] == "failed"


@pytest.mark.skipif(importlib.util.find_spec("airflow") is None, reason="Airflow not installed")
def test_dag_imports_with_expected_order():
    from airflow.models.dagbag import DagBag

    bag = DagBag(dag_folder=str(ROOT / "dags"), include_examples=False)
    assert bag.import_errors == {}
    dag = bag.get_dag("rift_pipeline")
    order = ["init_db", "ingest", "audit", "export_dataset", "train_bundle", "validate_bundle", "publish_bundle"]
    assert set(dag.task_ids) == set(order) | {"summarize"}
    for upstream, downstream in zip(order, order[1:]):
        assert downstream in dag.get_task(upstream).downstream_task_ids
    assert dag.get_task("summarize").trigger_rule == "all_done"
