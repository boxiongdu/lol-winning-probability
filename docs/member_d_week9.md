# Member D — Week 9: complete game and validated pipeline

## Status
A user can pick five champions, start, play all three events, see the simulated
winner and a recap, reload at any point and continue, all without editing files.
Every transition goes through C's service, is saved through A's `SessionStore`,
and is predicted by B's `ChampionPredictor` with the bundle pinned at game start.
The Airflow DAG runs A's data tasks and B's training, and publishes a bundle only
after it passes validation.

## Fresh install (no Riot key, no internet after install)

**With Docker** (Docker Desktop running):
```bash
git clone https://github.com/boxiongdu/lol-winning-probability.git
cd lol-winning-probability && git switch feature/interactive-map
cp .env.example .env                 # Linux: also set AIRFLOW_UID=$(id -u)
docker compose up -d --build --wait db app
```
Open http://localhost:8501. Add Airflow later with `docker compose up -d --build`
(UI at http://localhost:8080).

**Without Docker for the app** (Python 3.11, PostgreSQL from Docker or a local install):
```bash
python3.11 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-app.txt
cp .env.example .env                 # DATABASE_URL must point at your PostgreSQL
docker compose up -d --wait db       # or use your own PostgreSQL
streamlit run app/streamlit_app.py
```
The app applies A's migrations itself on first start. It needs only the committed
`models/champion_v1` bundle and `assets/`, so it runs offline. If the database is
not running, the page says so and shows the command to start it.

## The journey
1. **Champion select.** Search and pick five Blue champions. Red is the fixed
   `assets/red_team.json` composition (Jayce, Lee Sin, Syndra, Jhin, Nautilus).
   Red's champions are not offered, the list allows at most five, and **Start** is
   disabled until the selection is valid. An optional seed is under *Advanced*.
2. **00:00.** Clock, both lineups, map, statistics and the opening probability.
3. **Three events** (dragon, mid tower, Baron). Each shows its window, text, both
   actions with their success chance and effects. Clicking one sends it to C's
   `play_event`. The map, clock, stats, probability bar and history chart then
   all render from the **same committed row**.
4. **Play out the game** calls C's `finish_session`. The recap shows the winner,
   the ending draw against Blue's final probability, all decisions, and a
   **replay check** (C's `replay_game` with the pinned versions must reproduce it).
5. **New game** or **Same champions** returns to champion select.

The game ID is kept in the address bar (`?session=…`): reloading, or opening the
link in another tab, resumes the saved game. The sidebar also has *Resume a saved game*.

## Persistence and retries (`app/controller.py`)
- Every click becomes an **operation** with a session ID and transition ID created
  *before* anything is sent. The page keeps it until it is confirmed saved.
- After any failure the controller first asks A's store whether that transition ID
  was committed (a reply can be lost after the commit). If it was, the game moves on.
  If the database is unreachable, the page shows **Retry** (same IDs, so it cannot
  apply twice) and **Discard and reload**. While a move is unconfirmed, the action
  buttons are disabled and the screen keeps showing the last saved state.
- Duplicate clicks: buttons are keyed by revision and ignored if stale. A second
  request for the same event is refused by C (wrong next event) and by A (revision).
  Two tabs clicking at once: exactly one wins and the other reloads.
- **Pinned versions.** At start the session records B's four model IDs, the
  scenario, simulator and champion catalog versions. Later moves load the bundle
  with exactly those IDs (`app/bundles.py`). Newly published models apply to new
  games only. If a saved game's bundle is missing, the page names it.

## Champion metadata
`assets/champions/ddragon-16.23.1.json` maps Riot's numeric champion key (the
`championId` A stores and B encodes) to the display name. It was taken from Riot
Data Dragon 16.23.1, which covers the 16.21–16.23 training patches, and names all
173 champions in B's vocabulary (tested). The catalog version is saved with each
game. To update it, add a new file and change `CURRENT_CATALOG` in `app/catalog.py`.
Existing games keep their own catalog.

## Pipeline (`dags/rift_pipeline.py`)
`init_db → ingest → audit → export_dataset → train_bundle → validate_bundle → publish_bundle`,
plus `summarize`, which always runs.

| Task | Calls | Records |
| --- | --- | --- |
| init_db, ingest | A's CLI (`init-db`, `status`/`rebuild`/`collect`/`collect-challenger`/`load-fixture`) | DB counts, run metrics |
| audit | A's `champion_audit(sample_id)`; skips the rest below `min_matches` | eligible matches, champions, warnings |
| export_dataset | B's `champion_dataset.extract` | matches, dataset SHA-256 |
| train_bundle | B's `train_champion.publish` into `models/candidates/<run>/` | versions, split counts |
| validate_bundle | D's gate (below) | validation metrics, smoke game |
| publish_bundle | re-validate, copy to `models/bundles/<in_game_id>/`, swap `models/published.json` atomically | new + previous bundle |

**Gate**: all files match `checksums.json`; B's loader accepts the bundle; no match is
in two splits; every model champion has a catalog name; a full three-event game
runs through C's `replay_game` with A's prediction checks. On **validation** metrics
(test is reserved for reporting under B's protocol), in-game log loss must beat the
win-rate baseline by `min_in_game_gain` (0.02), and opening must not be worse than
the baseline. B's champion_v1 passes: in-game 0.515 vs 0.692, opening 0.6914 vs 0.6923.
If any check fails, publish does not run and the published bundle is unchanged.

Each task appends status, duration, counts and errors to
`logs/pipeline_runs.jsonl`; the app sidebar shows the last run and the published
bundle. Airflow's UI shows the same per task.

**Training on A's data**: restore Brody's dump into the compose database, then
trigger `rift_pipeline` with the defaults (`ingest_mode=skip`, `sample_id`
`4f67be78-4f12-4dc5-ae52-9a3760fcbf8b`, which is A's 2,443-match sample):
```bash
docker compose up -d --wait db
pg_restore --no-owner --dbname=postgresql://rift:rift_local@localhost:5432/rift rift_handoff.dump
docker compose up -d --build airflow     # then Trigger in the UI, or:
docker compose exec airflow airflow dags trigger rift_pipeline
```

## How it was verified
- `pytest`: 190 passed with `TEST_DATABASE_URL` (1 skip = Airflow DAG shape, which passes
  under Airflow). Mine: `test_app_journey.py` (full three-event session on PostgreSQL,
  same seed → same game, reload/resume mid-game, restart, failure before commit,
  lost reply after commit, lost reply plus failed check then retry, lost start reply,
  partial start, duplicate submission, stale second click, two tabs at once,
  invalid requests, database down, model published mid-session, missing bundle,
  catalog coverage), `test_app_ui.py` (page journey select → finish → reload,
  validation blocks start, stale double click, database down page),
  `test_dag_tasks.py` (ingest modes, gate failures, publish/keep pointer, run log).
- Browser (headless Chrome) from a **fresh copy** of the shipped files, new venv,
  empty database: full journey, then reload. Exactly 5 transitions were saved.
  A second run stopped PostgreSQL mid-game: the page showed Retry with buttons
  disabled; after restart, Retry saved the move once.
- Airflow 3.1.8 `dags test` against PostgreSQL 16 with 300 synthetic matches
  registered as a sample: all 7 tasks succeeded and the bundle was published.
  On signal-free synthetic data, validate failed ("in-game … not at least 0.02
  below baseline"), publish did not run, and `published.json` was byte-identical.
- Not run here: building/starting the Docker images (Docker Hub is blocked in my
  environment) and training on the real 2,443-match dump (it's on Google Drive).
  Compose config validates and the Airflow image's dependencies resolve.

Backup demo: `docs/demo/rift_decisions_demo.mp4` (34 s, the full journey plus reload).

## Notes for teammates
- **A:** `SessionStore` worked end to end, including concurrent clicks and retries.
  There is no "list sessions" call, so resume is by game ID/URL. A small
  `recent_sessions(limit)` would allow a "continue last game" button.
- **B:** `train_champion.publish` hashes `src/features` relative to the working
  directory, so the DAG runs it from the repo root; using `ROOT`-relative paths
  would remove that dependency. Note the validation-gate margin above: C is chosen on
  validation, so a near-constant model can tie the baseline there.
- **C:** first run of your service with A's PostgreSQL store and B's real bundle
  (the item your doc listed as pending): all good, replay matches. Event titles and
  text live in `app/labels.py`; if you add `title`/`text` to the scenario JSON I
  will read them from there instead.
- **Merging:** this branch already contains merges of `feature/data-ingestion`,
  `feature/modeling` and `feature/game-engine`, because the app depends on them.
  Merge those three PRs into `dev` first; then this PR shows only D's changes.
