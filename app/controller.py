"""Application controller: the only place the UI touches game state (Member D).

Boundaries
* Game transitions go through C's service (start_session / play_event /
  finish_session). Nothing here applies effects, samples outcomes or
  decides eligibility.
* Persistence goes through A's SessionStore only.
* Probabilities come from B's ChampionPredictor, loaded from the bundle the
  session pinned at creation.

Retries
Every user action becomes an ``Operation`` with a fixed session ID and
transition ID, created *before* anything is sent. The UI keeps the operation
until it is confirmed committed. After any failure the controller first asks
storage whether that transition ID was committed (the reply may have been lost)
and only then decides:
* committed            -> success; show the committed state
* transient, unknown   -> RetryableError; keep the operation, retry reuses its IDs
* rejected             -> ActionRejected; drop the operation, show the reason
Views are always rebuilt from committed storage, never from a reply.
"""
from __future__ import annotations

import secrets
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field

import psycopg

from app import bundles
from app.catalog import CURRENT_CATALOG, CatalogNotFound, load_catalog
from src.config import database_url
from src.game.replay import replay_game
from src.game.scenario import load_three_event_scenario
from src.game.service import finish_session, play_event, start_session
from src.storage.database import Database
from src.storage.sessions import SessionConflict, SessionNotFound, SessionStore

TRANSIENT = (psycopg.OperationalError, psycopg.InterfaceError, ConnectionError, TimeoutError)


class RetryableError(RuntimeError):
    """The request may not have been saved. Retry the same operation."""


class ActionRejected(RuntimeError):
    """The request was not saved and retrying it will not help."""


class SessionUnavailable(RuntimeError):
    """A saved session cannot be loaded or resumed (missing, or its artifacts are gone)."""


@dataclass
class Operation:
    kind: str  # start | event | finish
    session_id: str
    transition_id: str
    expected_revision: int
    payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Operation":
        return cls(**data)


def store_factory(url: str | None = None):
    """Open one Database connection per call (A: one SessionStore per connection, no thread sharing)."""
    @contextmanager
    def open_store():
        with Database(url or database_url()) as db:
            yield SessionStore(db)
    return open_store


def ensure_schema(url: str | None = None) -> None:
    """Apply A's ordered migrations once at application startup."""
    with Database(url or database_url()) as db:
        db.initialize()


def _scenario_for(versions: dict) -> dict:
    scenario = load_three_event_scenario()
    if scenario["version"] != versions.get("scenario"):
        raise SessionUnavailable(
            f"This game was played with scenario version {versions.get('scenario')}, "
            f"but this install has version {scenario['version']}. It cannot be resumed here.")
    return scenario


def _predictor_for(versions: dict):
    try:
        return bundles.load_predictor(bundles.bundle_for_versions(versions))
    except bundles.BundleNotFound as exc:
        raise SessionUnavailable(str(exc)) from None


class GameController:
    def __init__(self, open_store=None):
        self.open_store = open_store or store_factory()

    # ------------------------------------------------------------------ reads
    def snapshot(self, session_id: str) -> dict:
        """Everything the UI shows, from one committed read."""
        try:
            with self.open_store() as store:
                session = store.load_session(session_id)
                transitions = store.transitions(session_id)
        except SessionNotFound:
            raise SessionUnavailable("No saved game has that ID.") from None
        except TRANSIENT as exc:
            raise RetryableError("Can't reach the game database. Check it is running, then retry.") from exc
        return build_view(session, transitions)

    def committed(self, op: Operation) -> bool:
        """Was this operation's transition saved? Raises TRANSIENT if storage is unreachable."""
        with self.open_store() as store:
            try:
                rows = store.transitions(op.session_id)
            except SessionNotFound:
                return False
        return any(row["transition_id"] == op.transition_id for row in rows)

    # -------------------------------------------------------- operation builders
    @staticmethod
    def new_start(blue_ids, red_ids, seed: int | None = None) -> Operation:
        """Freeze picks, seed and the published bundle now, so a retry sends identical data."""
        bundle_path = bundles.published_bundle_path()
        predictor = bundles.load_predictor(bundle_path)
        scenario = load_three_event_scenario()
        versions = {**predictor.versions, "scenario": scenario["version"], "champion_catalog": CURRENT_CATALOG}
        return Operation(
            kind="start", session_id=str(uuid.uuid4()), transition_id=str(uuid.uuid4()), expected_revision=0,
            payload={"blue": list(blue_ids), "red": list(red_ids),
                     "seed": int(seed) if seed is not None else secrets.randbelow(2**31),
                     "versions": versions, "bundle": str(bundle_path)})

    @staticmethod
    def new_event(view: dict, action_id: str) -> Operation:
        event = view["next_event"]
        if event is None:
            raise ActionRejected("There is no event to play right now.")
        if action_id not in {a["id"] for a in event["actions"]}:
            raise ActionRejected(f"{action_id} is not an option for this event.")
        return Operation("event", view["session_id"], str(uuid.uuid4()), view["revision"],
                         {"event_id": event["id"], "action_id": action_id})

    @staticmethod
    def new_finish(view: dict) -> Operation:
        if not view["ready_to_finish"]:
            raise ActionRejected("The game can end only after all three events.")
        return Operation("finish", view["session_id"], str(uuid.uuid4()), view["revision"])

    # ----------------------------------------------------------------- writes
    def submit(self, op: Operation) -> dict:
        """Run ``op`` through C's service; return the committed view or raise (see module doc)."""
        try:
            self._call_service(op)
        except Exception as exc:  # noqa: BLE001 - every failure is reconciled first
            try:
                if self.committed(op):
                    return self.snapshot(op.session_id)
            except TRANSIENT:
                raise RetryableError(
                    "Couldn't confirm whether your move was saved (database unreachable). "
                    "Retry: it is safe and will not apply the move twice.") from exc
            if isinstance(exc, TRANSIENT):
                raise RetryableError(
                    "Your move was not saved because the database connection failed. "
                    "Retry: it is safe and will not apply the move twice.") from exc
            if isinstance(exc, (SessionUnavailable, ActionRejected)):
                raise
            if isinstance(exc, SessionConflict):
                raise ActionRejected("This game changed in another tab or request. Showing the latest saved state.") from exc
            if isinstance(exc, (ValueError, SessionNotFound)):
                raise ActionRejected(f"Move not saved: {exc}") from exc
            raise ActionRejected(f"Move not saved: unexpected {type(exc).__name__}. Showing the latest saved state.") from exc
        return self.snapshot(op.session_id)

    def _call_service(self, op: Operation) -> None:
        with self.open_store() as store:
            if op.kind == "start":
                p = op.payload
                predictor = bundles.load_predictor(p["bundle"])
                if predictor.versions != {k: p["versions"][k] for k in bundles.PINNED_KEYS}:
                    raise ActionRejected("The model changed before the game started. Press Start again.")
                scenario = _scenario_for(p["versions"])
                start_session(p["blue"], p["red"], starting_gold=scenario["starting_gold"],
                              objectives=scenario["objectives"], predictor=predictor, store=store,
                              session_id=op.session_id, transition_id=op.transition_id,
                              random_seed=p["seed"], versions=p["versions"])
                return
            session = store.load_session(op.session_id)
            if session["revision"] != op.expected_revision:
                raise SessionConflict("Stale revision")
            scenario = _scenario_for(session["versions"])
            if op.kind == "event":
                play_event(op.session_id, op.transition_id, op.payload["event_id"], op.payload["action_id"],
                           scenario=scenario, predictor=_predictor_for(session["versions"]), store=store)
            elif op.kind == "finish":
                finish_session(op.session_id, op.transition_id, scenario=scenario, store=store)
            else:
                raise ActionRejected(f"Unknown operation {op.kind}")

    # ----------------------------------------------------------------- replay
    def verify_replay(self, view: dict) -> dict:
        """Re-run C's replay with the pinned artifacts and compare with what was saved."""
        if view["phase"] != "finished":
            return {"checked": False, "reason": "game not finished"}
        versions = view["versions"]
        try:
            replay = replay_game(
                view["initial_state"], [(d["event_id"], d["action_id"]) for d in view["decisions"]],
                random_seed=view["random_seed"], scenario=_scenario_for(versions),
                predictor=_predictor_for(versions), pinned_versions=versions,
                loaded_versions={"champion_catalog": versions["champion_catalog"]})
        except (SessionUnavailable, ValueError) as exc:
            return {"checked": False, "reason": str(exc)}
        same = (replay["winner"] == view["winner"] and replay["state"] == view["state"]
                and [d["resolution"]["outcome"] for d in replay["decisions"]]
                == [d["resolution"]["outcome"] for d in view["decisions"]])
        return {"checked": True, "matches": same}


def build_view(session: dict, transitions: list[dict]) -> dict:
    """Pure: committed session + history -> the single state every widget renders."""
    versions = session["versions"]
    scenario = load_three_event_scenario()
    scenario_ok = scenario["version"] == versions.get("scenario")
    try:
        catalog = load_catalog(versions.get("champion_catalog", CURRENT_CATALOG))
    except CatalogNotFound:
        catalog = None
    decisions = [t for t in transitions if t["kind"] == "decision"]
    finish = next((t for t in transitions if t["kind"] == "finish"), None)
    history = []
    for t in transitions:
        if t["kind"] in ("start", "decision"):
            history.append({"label": "Start" if t["kind"] == "start" else t["event_id"],
                            "event_id": t.get("event_id"), "action_id": t.get("action_id"),
                            "elapsed_seconds": t["after_state"]["elapsed_seconds"],
                            "p_blue": t["prediction_after"]["p_blue"],
                            "outcome": (t.get("resolution") or {}).get("outcome")})
    count, phase = session["event_count"], session["phase"]
    next_event = None
    if scenario_ok and phase == "in_progress" and count < len(scenario["events"]):
        next_event = scenario["events"][count]
    return {
        "session_id": session["session_id"],
        "phase": phase,
        "revision": session["revision"],
        "event_count": count,
        "state": session["current_state"],
        "initial_state": session["initial_state"],
        "prediction": session["latest_prediction"],
        "versions": versions,
        "random_seed": session["random_seed"],
        "winner": session["winner"],
        "history": history,
        "decisions": decisions,
        "finish": finish,
        "next_event": next_event,
        "ready_to_finish": scenario_ok and phase == "in_progress" and count == len(scenario["events"]),
        "scenario_ok": scenario_ok,
        "catalog": catalog,
        "updated_at": session.get("updated_at"),
    }
