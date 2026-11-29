"""Member D end-to-end: champion select -> start -> three events -> ending, on real PostgreSQL.

Uses A's SessionStore, B's committed champion_v1 bundle and C's service through
app.controller. Fault injection wraps A's store to simulate dropped connections
and lost replies. Needs TEST_DATABASE_URL (like A's storage tests).
"""
import json
import os
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from app import bundles
from app.catalog import CURRENT_CATALOG, load_catalog, red_team_ids
from app.controller import (ActionRejected, GameController, Operation, RetryableError,
                            SessionUnavailable, store_factory)
from src.modeling.champion_predict import model_identifier
from src.storage.database import Database

BLUE = [103, 222, 24, 61, 412]  # Ahri, Jinx, Jax, Orianna, Thresh
PLAN = ["contest_dragon", "push_mid_tower", "start_baron"]
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def game_url():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run end-to-end game tests")
    schema = "test_" + uuid4().hex
    with Database(url) as db:
        db.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        db.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        db.initialize()
    sep = "&" if "?" in url else "?"
    try:
        yield f"{url}{sep}options=-csearch_path%3D{schema}"
    finally:
        with Database(url) as db:
            db.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def game(game_url):
    return GameController(store_factory(game_url))


def play_all(game, view, actions=PLAN):
    for action in actions:
        view = game.submit(game.new_event(view, action))
    return game.submit(game.new_finish(view))


def start(game, seed=7, blue=BLUE):
    return game.submit(game.new_start(blue, red_team_ids(), seed))


class FlakyStore:
    """Delegates to A's store; ``faults`` is a list of (method, 'before'|'after') to fail once each."""

    def __init__(self, store, faults):
        self._store, self._faults = store, faults

    def __getattr__(self, name):
        real = getattr(self._store, name)

        def call(*args, **kwargs):
            if (name, "before") in self._faults:
                self._faults.remove((name, "before"))
                raise psycopg.OperationalError("simulated connection drop")
            result = real(*args, **kwargs)
            if (name, "after") in self._faults:
                self._faults.remove((name, "after"))
                raise psycopg.OperationalError("simulated lost reply")
            return result
        return call


def flaky(game_url, faults):
    base = store_factory(game_url)

    @contextmanager
    def open_store():
        with base() as store:
            yield FlakyStore(store, faults)
    return GameController(open_store)


def decision_count(game, session_id):
    return len(game.snapshot(session_id)["decisions"])


# ------------------------------------------------------------------ journey
def test_full_three_event_session(game):
    view = start(game)
    assert view["phase"] == "in_progress" and view["state"]["elapsed_seconds"] == 0
    assert view["prediction"]["stage"] == "opening" and 0 < view["prediction"]["p_blue"] < 1
    assert view["state"]["blue_champion_ids"] == BLUE and view["state"]["red_champion_ids"] == red_team_ids()
    assert [e for e in (view["next_event"]["id"],)] == ["early_dragon"]
    seen = []
    for action in PLAN:
        before = view
        view = game.submit(game.new_event(view, action))
        seen.append(view["decisions"][-1]["event_id"])
        # map, clock, stats and prediction all come from the same committed row
        last = view["decisions"][-1]
        assert view["state"] == last["after_state"] and view["prediction"] == last["prediction_after"]
        assert view["state"]["elapsed_seconds"] > before["state"]["elapsed_seconds"]
        assert view["prediction"]["stage"] == "in_game"
        assert view["revision"] == before["revision"] + 1
    assert seen == ["early_dragon", "mid_tower", "late_baron"] and view["ready_to_finish"]
    view = game.submit(game.new_finish(view))
    assert view["phase"] == "finished" and view["winner"] in ("blue", "red")
    assert view["state"]["elapsed_seconds"] == 1920
    assert [h["event_id"] for h in view["history"]] == [None, "early_dragon", "mid_tower", "late_baron"]
    assert view["finish"]["resolution"]["terminal_p_blue"] == view["history"][-1]["p_blue"]
    assert game.verify_replay(view) == {"checked": True, "matches": True}


def test_same_seed_same_game(game):
    a = play_all(game, start(game, seed=99))
    b = play_all(game, start(game, seed=99))
    assert a["session_id"] != b["session_id"]
    assert a["state"] == b["state"] and a["winner"] == b["winner"]
    assert [d["resolution"] for d in a["decisions"]] == [d["resolution"] for d in b["decisions"]]


def test_versions_pinned_at_start(game):
    view = start(game)
    v = view["versions"]
    assert v["champion_catalog"] == CURRENT_CATALOG and v["scenario"] == "1" and v["simulator"]
    assert {k: v[k] for k in bundles.PINNED_KEYS} == bundles.load_predictor(bundles.published_bundle_path()).versions


# ------------------------------------------------------------ resume/restart
def test_reload_resumes_mid_game_and_finishes(game, game_url):
    view = game.submit(game.new_event(start(game), "contest_dragon"))
    reloaded = GameController(store_factory(game_url)).snapshot(view["session_id"])  # fresh page/process
    assert reloaded == view
    finished = play_all(GameController(store_factory(game_url)), reloaded, PLAN[1:])
    assert finished["phase"] == "finished" and len(finished["decisions"]) == 3


def test_restart_leaves_previous_game_resumable(game):
    first = game.submit(game.new_event(start(game), "give_dragon_and_farm"))
    second = start(game, seed=8, blue=[11, 22, 43, 99, 412])
    assert second["session_id"] != first["session_id"] and second["event_count"] == 0
    assert game.snapshot(first["session_id"])["event_count"] == 1


def test_unknown_session_is_reported(game):
    with pytest.raises(SessionUnavailable):
        game.snapshot(str(uuid4()))


# ------------------------------------------------------- failures and retries
def test_failure_before_commit_is_not_shown_as_done_and_retry_applies_once(game_url, game):
    view = start(game)
    faults = [("append_transition", "before")]
    flaky_game = flaky(game_url, faults)
    op = flaky_game.new_event(view, "contest_dragon")
    with pytest.raises(RetryableError):
        flaky_game.submit(op)
    after_failure = game.snapshot(view["session_id"])
    assert after_failure["revision"] == view["revision"] and after_failure["event_count"] == 0
    retried = flaky_game.submit(Operation.from_dict(op.to_dict()))  # same IDs, as the UI keeps them
    assert retried["event_count"] == 1 and decision_count(game, view["session_id"]) == 1


def test_lost_reply_after_commit_is_recognised_as_committed(game_url, game):
    view = start(game)
    view = flaky(game_url, [("append_transition", "after")]).submit(game.new_event(view, "contest_dragon"))
    assert view["event_count"] == 1
    assert view["decisions"][0]["action_id"] == "contest_dragon"


def test_lost_reply_and_unreachable_check_then_retry_is_idempotent(game_url, game):
    view = start(game)
    flaky_game = flaky(game_url, [("append_transition", "after"), ("transitions", "before")])
    op = flaky_game.new_event(view, "contest_dragon")
    with pytest.raises(RetryableError):
        flaky_game.submit(op)  # saved, but we could not confirm it
    again = flaky_game.submit(op)  # C rejects (session moved on); reconcile finds our transition ID
    assert again["event_count"] == 1 and decision_count(game, view["session_id"]) == 1


def test_lost_start_reply_is_recovered(game_url, game):
    flaky_game = flaky(game_url, [("append_transition", "after")])
    op = flaky_game.new_start(BLUE, red_team_ids(), 5)
    view = flaky_game.submit(op)
    assert view["phase"] == "in_progress" and view["session_id"] == op.session_id


def test_start_retry_after_partial_failure(game_url, game):
    """create_session committed but the start transition did not: retrying the same op completes it."""
    flaky_game = flaky(game_url, [("append_transition", "before")])
    op = flaky_game.new_start(BLUE, red_team_ids(), 5)
    with pytest.raises(RetryableError):
        flaky_game.submit(op)
    assert game.snapshot(op.session_id)["phase"] == "draft"
    assert flaky_game.submit(op)["phase"] == "in_progress"


def test_duplicate_submission_of_same_click_applies_once(game):
    view = start(game)
    op = game.new_event(view, "contest_dragon")
    first = game.submit(op)
    second = game.submit(op)
    assert first["revision"] == second["revision"] and len(second["decisions"]) == 1


def test_second_click_built_from_stale_view_is_rejected(game):
    view = start(game)
    game.submit(game.new_event(view, "contest_dragon"))
    with pytest.raises(ActionRejected):
        game.submit(game.new_event(view, "give_dragon_and_farm"))  # same screen, second button
    assert decision_count(game, view["session_id"]) == 1


def test_concurrent_submissions_from_two_tabs_apply_once(game_url):
    view = start(GameController(store_factory(game_url)))
    results, errors = [], []

    def click(action):
        g = GameController(store_factory(game_url))
        try:
            results.append(g.submit(g.new_event(view, action)))
        except ActionRejected as exc:
            errors.append(exc)
    threads = [threading.Thread(target=click, args=(a,)) for a in ("contest_dragon", "give_dragon_and_farm")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 1 and len(errors) == 1
    assert decision_count(GameController(store_factory(game_url)), view["session_id"]) == 1


def test_invalid_requests_are_rejected_without_changes(game):
    view = start(game)
    with pytest.raises(ActionRejected):
        game.new_event(view, "start_baron")  # not an option for the dragon event
    with pytest.raises(ActionRejected):
        game.new_finish(view)
    forged = Operation("finish", view["session_id"], str(uuid4()), view["revision"])
    with pytest.raises(ActionRejected):
        game.submit(forged)  # C refuses to finish before three events
    assert game.snapshot(view["session_id"])["revision"] == view["revision"]


def test_database_unreachable_is_retryable():
    game = GameController(store_factory("postgresql://nobody@127.0.0.1:1/none?connect_timeout=1"))
    with pytest.raises(RetryableError):
        game.snapshot(str(uuid4()))
    with pytest.raises(RetryableError):
        game.submit(game.new_start(BLUE, red_team_ids(), 1))


# --------------------------------------------------- model publication pinning
def _second_bundle(models: Path) -> Path:
    """A valid, different bundle: B's v1 with a shifted in-game intercept and a recomputed ID."""
    target = models / "test_v2"
    shutil.copytree(models / "champion_v1", target)
    bundle = json.loads((target / "bundle.json").read_text())
    model = bundle["models"]["in_game"]
    model["intercept"] += 0.5
    model["model_version"] = model_identifier(model)
    (target / "bundle.json").write_text(json.dumps(bundle))
    return target / "bundle.json"


def test_new_model_applies_to_new_sessions_only(game, tmp_path, monkeypatch):
    models = tmp_path / "models"
    shutil.copytree(ROOT / "models" / "champion_v1", models / "champion_v1")
    monkeypatch.setenv("MODELS_DIR", str(models))
    old = start(game)
    v2 = _second_bundle(models)
    bundles.write_pointer(v2, published_by="test")
    new = start(game, seed=8)
    assert new["versions"]["in_game_model"] != old["versions"]["in_game_model"]
    # the running game keeps predicting with its own model
    old = play_all(game, old)
    assert {d["prediction_after"]["model_version"] for d in old["decisions"]} == {old["versions"]["in_game_model"]}
    assert game.verify_replay(old)["matches"]
    new = game.submit(game.new_event(new, "contest_dragon"))
    assert new["prediction"]["model_version"] == new["versions"]["in_game_model"]


def test_saved_game_with_missing_bundle_explains_itself(game, tmp_path, monkeypatch):
    models = tmp_path / "models"
    shutil.copytree(ROOT / "models" / "champion_v1", models / "champion_v1")
    monkeypatch.setenv("MODELS_DIR", str(models))
    view = start(game)
    monkeypatch.setenv("MODELS_DIR", str(tmp_path / "empty"))  # the bundle it was played with is gone
    with pytest.raises(SessionUnavailable, match="Restore that bundle"):
        game.submit(game.new_event(game.snapshot(view["session_id"]), "contest_dragon"))
    assert game.snapshot(view["session_id"])["event_count"] == 0


# --------------------------------------------------------------- catalog
def test_catalog_names_every_model_champion_and_red_team():
    catalog = load_catalog()
    vocab = json.loads((ROOT / "models" / "champion_v1" / "encoder.json").read_text())["vocabulary"]
    assert set(vocab) <= set(catalog.names)
    assert set(red_team_ids()) <= set(catalog.names) and len(set(red_team_ids())) == 5
    opening = bundles.load_predictor(ROOT / "models" / "champion_v1" / "bundle.json").predict_opening(BLUE, red_team_ids())
    assert opening["coverage_warnings"] == []
