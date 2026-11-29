"""Rift Decisions: champion select -> three events -> simulated result (Member D).

Run from the repository root:  streamlit run app/streamlit_app.py

Everything shown comes from one committed snapshot (controller.build_view):
the map, clock, statistics and probabilities can never disagree. Moves are
sent through app.controller, which calls C's service; this file only renders
and turns clicks into operations.
"""
from __future__ import annotations

import html
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # streamlit puts only app/ on sys.path
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app import bundles  # noqa: E402
from app.catalog import (CURRENT_CATALOG, load_catalog, red_team, red_team_ids,  # noqa: E402
                         validate_blue_picks)
from app.controller import (ActionRejected, GameController, Operation, RetryableError,  # noqa: E402
                            SessionUnavailable, ensure_schema)
from app.labels import STATS, action_label, clock, effects_text, event_text, event_title  # noqa: E402
from app.map_view import BLUE, RED, build_map, build_probability_history  # noqa: E402

PIPELINE_LOG = Path(os.getenv("PIPELINE_LOG_PATH", ROOT / "logs" / "pipeline_runs.jsonl"))

st.set_page_config(page_title="Rift Decisions", page_icon="🗺️", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 1.4rem;}
.prob-bar {display:flex; height:34px; border-radius:6px; overflow:hidden; gap:2px;
           font-weight:600; color:#fff; font-size:15px;}
.prob-bar div {display:flex; align-items:center; padding:0 12px; white-space:nowrap;}
.lineup {display:flex; flex-wrap:wrap; gap:6px; margin:2px 0 6px 0;}
.chip {padding:3px 10px; border-radius:999px; font-size:0.9rem; border:1px solid rgba(128,128,128,.35);}
.chip b {font-weight:600;}
.effect {opacity:.8; font-size:0.88rem; margin:-4px 0 12px 2px; line-height:1.45;}
.clock {font-size:2.1rem; font-weight:700; font-variant-numeric: tabular-nums; line-height:1.1;}
.muted {opacity:.7; font-size:.9rem;}
.winner {padding:18px 22px; border-radius:10px; color:#fff; font-size:1.6rem; font-weight:700;}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------- startup
@st.cache_resource(show_spinner="Connecting to the game database…")
def _schema_ready(url: str) -> bool:
    ensure_schema(url)  # once per database URL per server process
    return True


try:
    from src.config import database_url
    _schema_ready(database_url())
except Exception as exc:  # noqa: BLE001 - show the fix, never the connection string
    st.title("Rift Decisions")
    st.error(
        f"**Can't reach the game database** ({type(exc).__name__}). Games are saved in PostgreSQL, "
        "so it must be running first.\n\n"
        "- With Docker: `docker compose up -d --wait db`\n"
        "- Check `DATABASE_URL` in your `.env` (default `postgresql://rift:rift_local@localhost:5432/rift`)")
    if st.button("Try again", type="primary"):
        _schema_ready.clear()
        st.rerun()
    st.stop()

controller = GameController()
ss = st.session_state
ss.setdefault("view", None)
ss.setdefault("pending", None)
ss.setdefault("notice", None)


# ------------------------------------------------------------- operations
def _set_view(view: dict | None) -> None:
    ss.view = view
    if view is None:
        st.query_params.pop("session", None)
    else:
        st.query_params["session"] = view["session_id"]


def _reload(session_id: str) -> None:
    try:
        _set_view(controller.snapshot(session_id))
    except (RetryableError, SessionUnavailable) as exc:
        ss.notice = ("error", str(exc))


def run_operation(op: Operation) -> None:
    """Send one operation; keep it while its outcome is unknown so a retry reuses its IDs."""
    ss.pending = op.to_dict()
    try:
        view = controller.submit(op)
    except RetryableError as exc:
        ss.notice = ("retry", str(exc))
        return
    except (ActionRejected, SessionUnavailable) as exc:
        ss.pending = None
        ss.notice = ("warning", str(exc))
        if op.kind != "start":
            _reload(op.session_id)
        return
    ss.pending = None
    ss.notice = None
    _set_view(view)


def on_start(picks: list[int], seed_text: str) -> None:
    if ss.pending:
        return
    seed = int(seed_text) if seed_text.strip().isdigit() else None
    try:
        op = controller.new_start(picks, red_team_ids(), seed)
    except Exception as exc:  # noqa: BLE001 - missing/invalid model bundle
        ss.notice = ("error", f"Can't load the published model bundle: {type(exc).__name__}: {exc}")
        return
    run_operation(op)


def on_action(revision: int, action_id: str) -> None:
    view = ss.view
    if ss.pending or view is None or view["revision"] != revision:
        return  # duplicate or stale click: the first one is already being handled
    try:
        run_operation(controller.new_event(view, action_id))
    except ActionRejected as exc:
        ss.notice = ("warning", str(exc))


def on_finish(revision: int) -> None:
    view = ss.view
    if ss.pending or view is None or view["revision"] != revision:
        return
    try:
        run_operation(controller.new_finish(view))
    except ActionRejected as exc:
        ss.notice = ("warning", str(exc))


def on_retry() -> None:
    if ss.pending:
        run_operation(Operation.from_dict(ss.pending))


def on_discard() -> None:
    op = ss.pending
    ss.pending = None
    ss.notice = ("info", "Discarded the unconfirmed move and reloaded the last saved state.")
    if op and op["kind"] != "start":
        _reload(op["session_id"])
    elif op:  # a start may have been saved even though the reply was lost
        try:
            _set_view(controller.snapshot(op["session_id"]))
            ss.notice = ("info", "Your game had already started; resumed it.")
        except (RetryableError, SessionUnavailable):
            pass


def on_new_game(keep_picks: bool = False) -> None:
    picks = [] if not keep_picks or ss.view is None else list(ss.view["state"]["blue_champion_ids"])
    ss.pending = None
    ss.notice = None
    _set_view(None)
    ss.blue_picks = picks


def on_resume(text_key: str) -> None:
    sid = ss.get(text_key, "").strip()
    if not sid:
        return
    ss.pending = None
    ss.notice = None
    _reload(sid)


# ---------------------------------------------------------------- helpers
def chips(ids, catalog, color, roles=None) -> str:
    out = []
    for i, cid in enumerate(ids):
        role = f"<span class='muted'>{html.escape(roles[i])} · </span>" if roles else ""
        out.append(f"<span class='chip' style='border-color:{color}'>{role}<b>{html.escape(catalog.name(cid))}</b></span>")
    return "<div class='lineup'>" + "".join(out) + "</div>"


def prob_bar(p_blue: float) -> str:
    b = max(min(p_blue * 100, 96.0), 4.0)
    return (f'<div class="prob-bar"><div style="width:{b:.1f}%;background:{BLUE}">Blue {p_blue:.1%}</div>'
            f'<div style="width:{100 - b:.1f}%;background:{RED};justify-content:flex-end">'
            f'Red {1 - p_blue:.1%}</div></div>')


def stats_table(state: dict, before: dict | None) -> str:
    rows = []
    for stat, (label, _noun) in STATS.items():
        cells = []
        for side in ("blue", "red"):
            value = state[side][stat]
            change = value - before[side][stat] if before else 0
            text = f"{value:,}" + (f" <b>({change:+,})</b>" if change else "")
            cells.append(text)
        diff = state["blue"][stat] - state["red"][stat]
        rows.append(f"<tr><td>{label}</td><td>{cells[0]}</td><td>{cells[1]}</td><td>{diff:+,}</td></tr>")
    return (f'<table style="width:100%"><thead><tr><th></th>'
            f'<th><span style="color:{BLUE}">■</span> Blue</th><th><span style="color:{RED}">■</span> Red</th>'
            f'<th>Blue − Red</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')


def history_points(view: dict) -> list[dict]:
    return [{"label": "Start" if h["event_id"] is None else event_title(h["event_id"]),
             "clock": clock(h["elapsed_seconds"]), "p_blue": h["p_blue"]} for h in view["history"]]


def last_decision_for_map(view: dict) -> dict | None:
    if not view["decisions"]:
        return None
    d = view["decisions"][-1]
    return {"event_id": d["event_id"], "label": action_label(d["action_id"]), "outcome": d["resolution"]["outcome"]}


def show_notice() -> None:
    if not ss.notice:
        return
    kind, message = ss.notice
    if kind == "retry" and ss.pending:
        st.error(f"⚠️ {message}")
        c1, c2, _ = st.columns([1, 1.6, 4])
        c1.button("Retry", type="primary", on_click=on_retry, key="retry_btn")
        c2.button("Discard and reload", on_click=on_discard, key="discard_btn")
    elif kind == "error":
        st.error(message)
    elif kind == "warning":
        st.warning(message)
    else:
        st.info(message)


def latest_pipeline_run() -> dict | None:
    try:
        lines = PIPELINE_LOG.read_text(encoding="utf-8").strip().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("type") == "dag_run":
            return row
    return None


# ---------------------------------------------------------------- routing
if ss.view is None and ss.pending is None and st.query_params.get("session"):
    _reload(st.query_params["session"])  # page reload or shared link: recover the saved game
    if ss.view is None:
        st.query_params.pop("session", None)

view = ss.view
busy = ss.pending is not None

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Rift Decisions")
    st.button("New game", on_click=on_new_game, width="stretch", disabled=busy and view is None)
    with st.expander("Resume a saved game"):
        st.text_input("Game ID", key="resume_id", placeholder="paste a game ID")
        st.button("Resume", on_click=on_resume, args=("resume_id",), width="stretch")
        st.caption("Reloading the page also resumes: the game ID is kept in the address bar.")
    if view:
        st.divider()
        st.subheader("This game")
        st.code(view["session_id"], language=None)
        v = view["versions"]
        st.caption(f"Seed {view['random_seed']} · scenario v{v['scenario']} · simulator v{v['simulator']}  \n"
                   f"Opening model `{v['opening_model']}`  \nIn-game model `{v['in_game_model']}`  \n"
                   f"Champions `{v['champion_catalog']}`")
        st.caption("These are fixed for the whole game. A newly published model applies to new games only.")
    st.divider()
    st.subheader("Published model")
    info = bundles.published_info()
    st.caption(f"`{info['bundle']}` · {info.get('published_by', '')}"
               + (f"  \n{info['published_at'][:19].replace('T', ' ')} UTC" if info.get("published_at") else ""))
    if view and info.get("versions") and info["versions"].get("in_game_model") != view["versions"]["in_game_model"]:
        st.info("A newer model has been published. It will be used when you start a new game.")
    run = latest_pipeline_run()
    if run:
        icon = {"success": "✅", "failed": "❌"}.get(run.get("state"), "•")
        st.caption(f"Last pipeline run {icon} {run.get('state')} · {run.get('run_id', '')[:40]}")

show_notice()

# =============================================================== DRAFT
if view is None:
    catalog = load_catalog(CURRENT_CATALOG)
    red = red_team()
    red_ids = red_team_ids()
    st.title("Pick your champions")
    st.caption("You play Blue. Choose five champions, then make three calls during the game. "
               "Win probability comes from a model trained on 2,443 Challenger ranked games; "
               "action success chances are simulation assumptions.")
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("🔵 Blue (you)")
        picks = st.multiselect(
            "Blue champions", options=catalog.options(exclude=tuple(red_ids)), format_func=catalog.name,
            max_selections=5, key="blue_picks", placeholder="Type to search…", label_visibility="collapsed")
        problems = validate_blue_picks(picks, red_ids, catalog)
        if picks:
            st.markdown(chips(picks, catalog, BLUE), unsafe_allow_html=True)
        if problems:
            st.caption(" ".join(problems))
        with st.expander("Advanced"):
            seed_text = st.text_input("Random seed (blank = random)", key="seed_text",
                                      help="Same champions + seed + choices = same game. Shown in the sidebar.")
        st.button("Start game", type="primary", disabled=bool(problems) or busy, width="stretch",
                  on_click=on_start, args=(list(picks), ss.get("seed_text", "")))
    with right:
        st.subheader("🔴 Red (fixed)")
        st.markdown(chips(red_ids, catalog, RED, [c["role"] for c in red["champions"]]), unsafe_allow_html=True)
        st.caption(f"Predefined composition `{red['version']}`. Roles are for display; the model does not use roles.")
    st.stop()

# =============================================================== GAME
catalog = view["catalog"] or load_catalog(CURRENT_CATALOG)
state = view["state"]
p_now = view["prediction"]["p_blue"]
finished = view["phase"] == "finished"
history = history_points(view)
before_state = view["decisions"][-1]["before_state"] if view["decisions"] and not finished else None

if not view["scenario_ok"]:
    st.error("This game was saved with a different scenario version than this install has, so it can't continue. "
             "Start a new game.")

head, prob = st.columns([1, 4], gap="large")
with head:
    st.markdown(f"<div class='muted'>Game clock</div><div class='clock'>{clock(state['elapsed_seconds'])}</div>",
                unsafe_allow_html=True)
with prob:
    delta = ""
    if len(history) > 1:
        delta = f" ({100 * (history[-1]['p_blue'] - history[-2]['p_blue']):+.1f} pts since last step)"
    label = "Final Blue win probability" if finished else "Blue win probability"
    st.markdown(f"**{label}**{delta}")
    st.markdown(prob_bar(p_now), unsafe_allow_html=True)
    warnings = view["prediction"].get("coverage_warnings") or []
    if warnings:
        st.caption("Model coverage notes: " + "; ".join(warnings))

lb, lr = st.columns(2)
lb.markdown(chips(state["blue_champion_ids"], catalog, BLUE), unsafe_allow_html=True)
lr.markdown(chips(state["red_champion_ids"], catalog, RED), unsafe_allow_html=True)

if finished:
    fin = view["finish"]["resolution"]
    won = view["winner"] == "blue"
    st.markdown(f"<div class='winner' style='background:{BLUE if won else RED}'>"
                f"{'🏆 Blue wins' if won else 'Red wins'} · {clock(state['elapsed_seconds'])}</div>",
                unsafe_allow_html=True)
    st.markdown(
        f"The game was decided by one weighted draw at the end: Blue wins if the draw is below Blue's "
        f"final win probability. Draw **{fin['random_draw']:.3f}** vs **{fin['terminal_p_blue']:.3f}** → "
        f"**{view['winner'].capitalize()}**. A {fin['terminal_p_blue']:.0%} chance is not a guarantee.")

left, right = st.columns([3, 2], gap="large")
with left:
    st.plotly_chart(build_map(state, None if finished else (view["next_event"] or {}).get("id"),
                              last_decision_for_map(view)),
                    width="stretch", config={"displayModeBar": False}, key=f"map_{view['revision']}")

with right:
    rev = view["revision"]
    if view["next_event"]:
        ev = view["next_event"]
        n = view["event_count"] + 1
        st.subheader(f"Event {n} of 3 · {event_title(ev['id'])}")
        st.caption(f"Window {clock(ev['starts_at_seconds'])}–{clock(ev['ends_at_seconds'])}. "
                   "Time skips ahead to the window; both teams keep earning gold.")
        st.markdown(event_text(ev["id"]))
        for action in ev["actions"]:
            st.button(f"{action_label(action['id'])}  ·  {action['success_chance']:.0%} success",
                      key=f"act_{rev}_{action['id']}", type="primary", width="stretch", disabled=busy,
                      on_click=on_action, args=(rev, action["id"]))
            st.markdown(f"<div class='effect'>✓ {html.escape(effects_text(action['success']))}<br>"
                        f"✗ {html.escape(effects_text(action['failure']))}</div>", unsafe_allow_html=True)
    elif view["ready_to_finish"]:
        st.subheader("All three calls made")
        st.markdown("The rest of the game plays out to 32:00. The winner is drawn from Blue's current win probability.")
        st.button("Play out the game", key=f"finish_{rev}", type="primary", width="stretch",
                  disabled=busy, on_click=on_finish, args=(rev,))
    elif finished:
        st.subheader("Recap")
        check = controller.verify_replay(view)
        if check.get("checked"):
            if check["matches"]:
                st.success("Replay check: re-running the saved choices with the same seed and model reproduced this game exactly.")
            else:
                st.error("Replay check: re-running the saved choices produced a different result. Please report this game ID.")
        else:
            st.caption(f"Replay check skipped: {check.get('reason')}")
        c1, c2 = st.columns(2)
        c1.button("New game", type="primary", width="stretch", on_click=on_new_game, key="new_after")
        c2.button("Same champions", width="stretch", on_click=on_new_game, args=(True,), key="again_after")

    if view["decisions"] and not finished:
        d = view["decisions"][-1]
        r = d["resolution"]
        box = st.success if r["outcome"] == "success" else st.error
        box(f"**{event_title(d['event_id'])}: {action_label(d['action_id'])} "
            f"{'succeeded' if r['outcome'] == 'success' else 'failed'}**  \n"
            f"Draw {r['random_draw']:.3f} vs success chance {r['success_chance']:.2f} "
            f"(succeeds when draw < chance) · now {clock(d['after_state']['elapsed_seconds'])}")

s1, s2 = st.columns([3, 2], gap="large")
with s1:
    st.subheader("Team statistics")
    st.markdown(stats_table(state, before_state), unsafe_allow_html=True)
    if before_state:
        st.caption("Bold changes are since the previous step (event effects plus passive gold).")
with s2:
    st.subheader("Blue win probability")
    st.plotly_chart(build_probability_history(history), width="stretch",
                    config={"displayModeBar": False}, key=f"hist_{view['revision']}")

if view["decisions"]:
    st.subheader("Decisions" if finished else "Decisions so far")
    rows = []
    prev = view["history"]
    for i, d in enumerate(view["decisions"]):
        r = d["resolution"]
        rows.append({
            "Event": event_title(d["event_id"]), "Your call": action_label(d["action_id"]),
            "Chance": f"{r['success_chance']:.0%}", "Draw": f"{r['random_draw']:.3f}",
            "Result": "✓ success" if r["outcome"] == "success" else "✗ failure",
            "Clock": clock(d["after_state"]["elapsed_seconds"]),
            "Blue win": f"{prev[i]['p_blue']:.1%} → {prev[i + 1]['p_blue']:.1%}",
        })
    st.dataframe(rows, hide_index=True, width="stretch")
