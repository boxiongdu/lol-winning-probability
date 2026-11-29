"""Task bodies for the Rift pipeline DAG (Member D, Week 9).

Each function wraps one teammate interface and runs without Airflow:
  A  init_db, ingest, audit           (src.ingestion CLI / src.ingestion.audit)
  B  export_dataset, train_bundle     (src.features.champion_dataset / src.modeling.train_champion)
  D  validate_bundle, publish_bundle  (gate + atomic pointer swap read by the app)

Every task appends one JSON line to logs/pipeline_runs.jsonl with its status,
duration, counts and error (see ``recorded``); Airflow keeps its own copy of
the same information in its UI. Listed in .airflowignore so the DAG processor
does not parse this module as a DAG.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import logging
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.getenv("RIFT_ROOT", Path(__file__).resolve().parents[1]))
DEFAULT_SAMPLE_ID = "4f67be78-4f12-4dc5-ae52-9a3760fcbf8b"  # A's 2,443-match Challenger sample
DEFAULT_SEEDS = ROOT / "configs" / "seeds.local.json"
SAMPLE_DIR = ROOT / "data" / "sample"

log = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """A pipeline gate failed; the message is safe to show (no secrets)."""


class NotEnoughData(PipelineError):
    """Too few eligible matches to train; the published bundle is kept."""


# ------------------------------------------------------------- bookkeeping
def models_dir() -> Path:
    return Path(os.getenv("MODELS_DIR", ROOT / "models"))


def run_log_path() -> Path:
    return Path(os.getenv("PIPELINE_LOG_PATH", ROOT / "logs" / "pipeline_runs.jsonl"))


def work_dir(run_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in run_id)[:120]
    return ROOT / "data" / "processed" / "pipeline" / safe


def _append_run_log(row: dict) -> None:
    path = run_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")


def recorded(task_id: str):
    """Log status, duration, returned counts and error class/message for one task call."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, run_id: str = "manual", **kwargs):
            started = time.monotonic()
            row = {"type": "task", "run_id": run_id, "task_id": task_id,
                   "started_at": datetime.now(timezone.utc).isoformat()}
            try:
                result = fn(*args, run_id=run_id, **kwargs)
            except NotEnoughData as exc:
                row.update(state="skipped", error=str(exc))
                raise
            except Exception as exc:
                row.update(state="failed", error=f"{type(exc).__name__}: {exc}"[:500])
                raise
            else:
                row.update(state="success", result=result)
                return result
            finally:
                row["duration_seconds"] = round(time.monotonic() - started, 3)
                _append_run_log(row)
        return inner
    return wrap


def summarize_run(run_id: str, expected: list[str]) -> dict:
    """One dag_run row from the task rows of this run (tasks that never ran are 'not_run')."""
    rows = {}
    try:
        for line in run_log_path().read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("type") == "task" and row.get("run_id") == run_id:
                rows[row["task_id"]] = row
    except OSError:
        pass
    tasks = {t: {k: rows[t].get(k) for k in ("state", "duration_seconds", "error")} if t in rows
             else {"state": "not_run"} for t in expected}
    states = {t["state"] for t in tasks.values()}
    state = "failed" if "failed" in states else "skipped" if "skipped" in states else (
        "success" if states == {"success"} else "incomplete")
    summary = {"type": "dag_run", "run_id": run_id, "state": state, "tasks": tasks,
               "published": rows.get("publish_bundle", {}).get("result"),
               "finished_at": datetime.now(timezone.utc).isoformat()}
    _append_run_log(summary)
    return summary


def _database_url(database_url: str | None = None) -> str:
    from src.config import database_url as configured  # loads .env, never logs the value
    return database_url or configured()


def _run_ingestion_cli(argv: list[str]) -> tuple[int, dict]:
    """Run A's CLI in-process so its run bookkeeping (ingestion_runs) is reused unchanged."""
    from src.ingestion.__main__ import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    if err.getvalue().strip():
        log.warning("ingestion stderr: %s", err.getvalue().strip()[-2000:])
    text = out.getvalue().strip()
    try:
        payload = json.loads(text) if text else {}
    except json.JSONDecodeError:
        payload = {"stdout": text[-2000:]}
    if code == 1:
        raise PipelineError(f"Ingestion command {argv[0]} failed: {err.getvalue().strip()[-500:]}")
    return code, payload


# ------------------------------------------------------------------ A: data
@recorded("init_db")
def init_db(*, run_id: str = "manual") -> dict:
    _code, counts = _run_ingestion_cli(["init-db"])
    return {"database": counts}


@recorded("ingest")
def ingest(mode: str = "skip", *, run_id: str = "manual", seeds: str | None = None, target: int | None = None,
           start_date: str | None = None, end_date: str | None = None, platform: str = "na1") -> dict:
    """skip (default: use the restored/collected database as is) | rebuild | collect | challenger | fixture."""
    from src.config import load_environment
    load_environment()  # repository .env may hold RIOT_API_KEY; exported values still win
    if mode == "skip":
        _code, counts = _run_ingestion_cli(["status"])
        return {"mode": "skip", "database": counts}
    if mode == "rebuild":
        argv = ["rebuild"]
    elif mode == "fixture":
        argv = ["load-fixture", "--directory", str(SAMPLE_DIR)]
    elif mode == "collect":
        seeds_path = Path(seeds) if seeds else DEFAULT_SEEDS
        if not seeds_path.is_file():
            raise PipelineError("Seeds file not found; put it at configs/seeds.local.json or pass seeds")
        if not os.getenv("RIOT_API_KEY"):
            raise PipelineError("RIOT_API_KEY is not set")
        argv = ["collect", "--seeds", str(seeds_path)] + (["--target", str(int(target))] if target else [])
    elif mode == "challenger":
        if not (start_date and end_date):
            raise PipelineError("challenger mode needs start_date and end_date (UTC YYYY-MM-DD)")
        if not os.getenv("RIOT_API_KEY"):
            raise PipelineError("RIOT_API_KEY is not set")
        argv = ["collect-challenger", "--platform", platform, "--start-date", start_date, "--end-date", end_date]
    else:
        raise PipelineError(f"Unknown ingestion mode: {mode}")
    code, payload = _run_ingestion_cli(argv)
    if code == 2:
        log.warning("Ingestion finished with partial coverage")
    return {"mode": mode, "exit_code": code, "status": payload.get("status"),
            "run_id": payload.get("run_id"), "metrics": payload.get("metrics", {}),
            "database": payload.get("database", {})}


@recorded("audit")
def audit(sample_id: str = DEFAULT_SAMPLE_ID, min_matches: int = 100, *, run_id: str = "manual",
          database_url: str | None = None) -> dict:
    """A's champion-coverage audit for the sample; skips training below ``min_matches``."""
    from src.ingestion.audit import champion_audit
    from src.storage.database import Database

    with Database(_database_url(database_url)) as db:
        report = champion_audit(db, sample_id=sample_id)
    out = work_dir(run_id) / "champion_coverage.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    summary = {"eligible_matches": report["eligible_matches"], "scoped_matches": report["scoped_matches"],
               "invalid_matches": len(report["invalid_matches"]), "observed_champions": report["observed_champions"],
               "patch_counts": report["patch_counts"], "warnings": report["warnings"], "report": str(out)}
    if report["eligible_matches"] < min_matches:
        raise NotEnoughData(f"Only {report['eligible_matches']} eligible matches in sample {sample_id} "
                            f"(need {min_matches}); keeping the published model.")
    return summary


# ----------------------------------------------------------------- B: model
@recorded("export_dataset")
def export_dataset(sample_id: str = DEFAULT_SAMPLE_ID, *, run_id: str = "manual",
                   database_url: str | None = None) -> dict:
    from src.features.champion_dataset import extract
    from src.storage.sessions import digest

    data = extract(_database_url(database_url), sample_id)
    out = work_dir(run_id) / "dataset.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    return {"matches": len(data["matches"]), "dataset_sha256": digest(data), "path": str(out),
            "sampling_status": data["metadata"].get("sampling_status")}


@recorded("train_bundle")
def train_bundle(dataset_path: str, *, run_id: str = "manual") -> dict:
    """B's opening + in-game training into a fresh candidate directory (nothing is published)."""
    from src.features.champion_dataset import load_dataset
    from src.modeling.train_champion import publish

    candidate = models_dir() / "candidates" / work_dir(run_id).name
    if candidate.exists():  # a retried task: B refuses to overwrite, so start clean
        shutil.rmtree(candidate)
    with contextlib.chdir(ROOT):  # B records source hashes relative to the repository root
        result = publish(load_dataset(dataset_path), candidate)
    return {"candidate": str(candidate), "versions": result["versions"], "split_counts": result["split_counts"]}


# ---------------------------------------------------------- D: gate + publish
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _match_weighted(metrics: dict, split: str, stage: str, model: str) -> dict:
    return metrics["metrics"][split][stage][model]["match_weighted"]


def validate_bundle_dir(candidate: str | Path, *, max_opening_excess: float = 0.0,
                        min_in_game_gain: float = 0.02) -> dict:
    """Everything a bundle must pass before the app may use it. Raises PipelineError."""
    from app.catalog import CURRENT_CATALOG, load_catalog, red_team_ids
    from src.game.replay import replay_game
    from src.game.scenario import load_three_event_scenario
    from src.modeling.champion_predict import ChampionPredictor
    from src.storage.sessions import validate_prediction

    candidate = Path(candidate)
    problems: list[str] = []
    required = ("bundle.json", "checksums.json", "metrics.json", "split_manifest.json", "encoder.json")
    missing = [name for name in required if not (candidate / name).is_file()]
    if missing:
        raise PipelineError(f"Candidate {candidate.name} is missing {', '.join(missing)}")
    checksums = json.loads((candidate / "checksums.json").read_text())
    for name, expected in checksums.items():
        if not (candidate / name).is_file() or _sha256(candidate / name) != expected:
            problems.append(f"checksum mismatch: {name}")
    try:
        predictor = ChampionPredictor(candidate / "bundle.json")  # B's own structural checks
    except (ValueError, KeyError, OSError) as exc:
        raise PipelineError(f"Bundle does not load: {exc}") from exc

    manifest = json.loads((candidate / "split_manifest.json").read_text())
    seen: dict[str, str] = {}
    for split, ids in manifest["splits"].items():
        for match_id in ids:
            if match_id in seen:
                problems.append(f"match {match_id} in both {seen[match_id]} and {split}")
            seen[match_id] = split

    vocab = predictor.encoder.vocabulary if hasattr(predictor.encoder, "vocabulary") else \
        json.loads((candidate / "encoder.json").read_text())["vocabulary"]
    unnamed = sorted(set(vocab) - set(load_catalog(CURRENT_CATALOG).names))
    if unnamed:
        problems.append(f"{len(unnamed)} model champions missing from catalog {CURRENT_CATALOG}: {unnamed[:10]}")

    # Full three-event game with this bundle, through C's replay and A's payload checks.
    scenario = load_three_event_scenario()
    versions = {**predictor.versions, "scenario": scenario["version"], "champion_catalog": CURRENT_CATALOG}
    from src.game.engine import THREE_EVENT_SIMULATOR_VERSION
    from src.game.session import create_initial_state
    versions["simulator"] = THREE_EVENT_SIMULATOR_VERSION
    red = red_team_ids()
    blue = [c for c in sorted(load_catalog(CURRENT_CATALOG).names) if c in set(vocab) and c not in red][:5]
    initial = create_initial_state(blue, red, starting_gold=scenario["starting_gold"], objectives=scenario["objectives"])
    try:
        game = replay_game(initial, [(e["id"], e["actions"][0]["id"]) for e in scenario["events"]],
                           random_seed=1, scenario=scenario, predictor=predictor, pinned_versions=versions,
                           loaded_versions={"champion_catalog": CURRENT_CATALOG})
        for prediction in [game["opening_prediction"]] + [d["prediction"] for d in game["decisions"]]:
            validate_prediction(prediction, versions)
    except Exception as exc:  # noqa: BLE001 - any incompatibility blocks publication
        problems.append(f"simulated game failed: {type(exc).__name__}: {exc}")
        game = None

    # Quality gate on VALIDATION only: B's protocol reserves test for reporting, not selection.
    metrics = json.loads((candidate / "metrics.json").read_text())
    val_in = _match_weighted(metrics, "validation", "in_game", "champion")["log_loss"]
    val_in_base = _match_weighted(metrics, "validation", "in_game", "win_rate_baseline")["log_loss"]
    val_op = _match_weighted(metrics, "validation", "opening", "champion")["log_loss"]
    val_op_base = _match_weighted(metrics, "validation", "opening", "win_rate_baseline")["log_loss"]
    # B selects C on validation, so a near-constant model can edge the baseline by chance: require a margin.
    if not val_in <= val_in_base - min_in_game_gain:
        problems.append(f"in-game validation log loss {val_in:.4f} is not at least {min_in_game_gain} "
                        f"below baseline {val_in_base:.4f}")
    if val_op > val_op_base + max_opening_excess:
        problems.append(f"opening validation log loss {val_op:.4f} is worse than baseline {val_op_base:.4f}")
    if problems:
        raise PipelineError("Bundle failed validation: " + "; ".join(problems[:6]))
    test_in = _match_weighted(metrics, "test", "in_game", "champion")["log_loss"]
    return {"versions": predictor.versions, "split_matches": {k: len(v) for k, v in manifest["splits"].items()},
            "validation_log_loss": {"opening": val_op, "opening_baseline": val_op_base,
                                    "in_game": val_in, "in_game_baseline": val_in_base},
            "test_log_loss_in_game_reported_only": test_in,
            "smoke_game": {"winner": game["winner"], "final_p_blue": game["prediction"]["p_blue"]}}


@recorded("validate_bundle")
def validate_bundle(candidate: str, *, run_id: str = "manual", max_opening_excess: float = 0.0,
                    min_in_game_gain: float = 0.02) -> dict:
    return validate_bundle_dir(candidate, max_opening_excess=max_opening_excess, min_in_game_gain=min_in_game_gain)


@recorded("publish_bundle")
def publish_bundle(candidate: str, *, run_id: str = "manual", max_opening_excess: float = 0.0,
                   min_in_game_gain: float = 0.02) -> dict:
    """Re-validate, copy into an immutable bundles/<id>/ directory, then swap the pointer atomically.

    The previous pointer is appended to models/published_history.jsonl. Running
    games are unaffected: they resolve their own pinned bundle (app.bundles).
    """
    from app import bundles

    checks = validate_bundle_dir(candidate, max_opening_excess=max_opening_excess, min_in_game_gain=min_in_game_gain)
    in_game = checks["versions"]["in_game_model"]
    target = models_dir() / "bundles" / in_game
    if target.exists():
        if json.loads((target / "checksums.json").read_text()) != json.loads((Path(candidate) / "checksums.json").read_text()):
            raise PipelineError(f"{target.name} already exists with different contents")
    else:
        tmp = target.with_name(target.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(candidate, tmp)
        tmp.replace(target)
    previous = bundles.published_info()
    history = models_dir() / "published_history.jsonl"
    with history.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"replaced_at": datetime.now(timezone.utc).isoformat(), **previous}, default=str) + "\n")
    record = bundles.write_pointer(target / "bundle.json", published_by=f"airflow:{run_id}",
                                   extra={"validation": checks["validation_log_loss"]})
    return {"bundle": record["bundle"], "versions": record["versions"], "previous": previous.get("bundle")}
