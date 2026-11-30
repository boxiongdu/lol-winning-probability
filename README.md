# Rift Decisions — LoL Winning Probability

Northwestern University · Topics in Data Engineering · Fall 2026

Rift Decisions collects Riot match data, stores and validates it in PostgreSQL,
trains opening and in-game winning-probability models, and uses those models in
an interactive strategy game. Pick five Blue champions, start at 00:00, make three
decisions, and see the updated state and probability on a map. Red's lineup is fixed.

**Use `dev` for the integrated project**, rather than the original scaffold on
`main`. Run commands from the repository root. Shell examples use macOS/Linux
Bash or Zsh.

## Choose a workflow

| Goal | Instructions | Required input |
| --- | --- | --- |
| Play the complete game | [Quick start](#1-quick-start-play-the-game) | Docker; model and assets are included |
| Reproduce the published experiment | [Exact reproduction](#3-reproduce-the-reported-results) | Original private dump, Python 3.11, PostgreSQL client |
| Inspect SQL or train from PostgreSQL | [Database workflow](#4-database-workflow) | Restored or collected historical data |
| Collect new Riot data | [Live collection](#5-collect-a-new-sample) | Riot key and PostgreSQL |
| Run the batch DAG | [Airflow](#6-run-the-batch-pipeline-with-airflow) | Restored or collected sample in PostgreSQL |
| Verify components | [Tests](#8-tests) | Development dependencies; PostgreSQL for integration tests |

Playing the game and running committed inference examples need neither a Riot
key nor the private historical database. **Retraining the reported experiment
requires A's original `rift_handoff.dump`, which is not distributed in Git.**
Request the handoff from Member A. The synthetic fixture tests ingestion plumbing;
it cannot reproduce the published results.

## 1. Quick start: play the game

Install Git and Docker Desktop (or Docker Engine with Compose v2), start Docker,
and clone the integrated branch:

```bash
git clone --branch dev https://github.com/boxiongdu/lol-winning-probability.git
cd lol-winning-probability
cp .env.example .env
docker compose up -d --build --wait db app
docker compose ps
```

Keep an existing `.env` instead of copying over it. Open **http://localhost:8501**.
The app applies database migrations on startup and uses the committed
`models/champion_v1/bundle.json` unless a validated pipeline run has published a
new default. No historical-data restore or training is necessary to play.
Initial image builds need internet; gameplay uses local models, assets, and PostgreSQL.

**Checkpoint:** select five champions, optionally set a seed under Advanced,
start at 00:00, make the dragon, mid-tower, and Baron decisions, then play out the
result. Reload the URL containing `?session=...` to resume. A finished game has
one session and five transitions: start, three decisions, finish. Replay requires
the same picks, seed, actions, and pinned versions.

To run Streamlit on the host, complete the Python setup below, then:

```bash
python -m pip install -r requirements-app.txt
docker compose up -d --wait db
python -m streamlit run app/streamlit_app.py
```

Stop without deleting data with `docker compose stop`. PostgreSQL uses a named
Docker volume. **Do not troubleshoot with `docker compose down -v`: it deletes
those volumes**, including collected data and saved games.

## 2. Python setup and configuration

Use **Python 3.11**, the reproduction baseline. Recreate an existing Python 3.14
virtual environment with 3.11 if pinned packages fail to install.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If not already created, copy `.env.example` to `.env`. On Windows PowerShell use
`py -3.11 -m venv .venv`, activate with `.venv\Scripts\Activate.ps1`, and copy with
`Copy-Item .env.example .env`. The binary backup/restore redirection examples in
this README assume Bash/Zsh; adapt them appropriately for your shell.

| Dependency file | Purpose |
| --- | --- |
| `requirements.txt` | Riot requests, environment configuration, PostgreSQL driver |
| `requirements-app.txt` | Streamlit and Plotly; install alongside core requirements |
| `requirements-champion.txt` | Pinned scientific stack for champion-model training |
| `requirements-dev.txt` | Core, training, app, and pytest dependencies |
| `docker/airflow.Dockerfile` | Separate Airflow 3.1.8 / Python 3.11 runtime |

The default local configuration is:

| Setting | Value / purpose |
| --- | --- |
| `DATABASE_URL` | `postgresql://rift:rift_local@localhost:5432/rift` for host commands |
| `RIOT_API_KEY` | Required only for live collection; keep private |
| `RIOT_REGION` | `americas`; this is a regional route, not `na1` |
| `RIOT_REQUEST_INTERVAL` | `1.3` seconds between request starts |
| `RIOT_QUEUE_ID` | `420`, ranked solo/duo |
| `TARGET_MATCH_COUNT` | Legacy manual-seed collector target; not the Challenger quota |

Compose creates **database `rift`, user `rift`**, with local password `rift_local`.
It does not create `rift_challenger`. To change the password before initialization,
set `POSTGRES_PASSWORD` and update the host connection URL consistently. Changing
environment variables does not reset credentials in an existing database volume.

The app and ingestion CLI load `.env`; exported variables take precedence.
The database modeling exporter reads the shell environment directly, so explicitly set:

```bash
export DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift'
```

Inside Compose, app/Airflow use `db:5432/rift` automatically. Changing the host
`DATABASE_URL` alone does not redirect these containers to another database.
On Linux, set `AIRFLOW_UID` in `.env` to the output of `id -u` before starting
Airflow, so the container can write artifacts and logs.

## 3. Reproduce the reported results

### 3.1 Frozen inputs

| Item | Published value |
| --- | --- |
| Sample ID | `4f67be78-4f12-4dc5-ae52-9a3760fcbf8b` |
| Selection SHA256 | `7b90cf36f24a4c707ec0edee77680d330dbe0518c58f3d6e96705534069c4896` |
| Original dump SHA256 | `5b143c532497d3862acf9597dc4218e1d425f6318402db1ef59851f1cce7d1d2` |
| Dataset | 2,443 unique matches; 65,244 positive nonterminal snapshots; 173 observed champions |
| Chronological match splits | 1,710 training / 367 validation / 366 test |
| Snapshot splits | 45,386 training / 9,853 validation / 10,005 test |
| Collection status | `partial`: two players missed their quota; all selected matches were ingested |

The sample came from 300 current NA Challenger-roster players with up to ten
eligible games randomly selected each. It contains 2,993 player-match selections,
with 550 overlapping selections removed. `sampling_runs` records provenance;
`sampling_matches` records the unique selected matches.

Put A's original archive outside the repository, for example `../rift_handoff.dump`.
A newly generated backup may contain the same sample but have a different archive
hash. Exact artifact provenance requires the original archive. Verify it:

```bash
python - <<'PY'
import hashlib
from pathlib import Path
h = hashlib.sha256()
with Path('../rift_handoff.dump').open('rb') as f:
    for block in iter(lambda: f.read(1024 * 1024), b''):
        h.update(block)
print(h.hexdigest())
assert h.hexdigest() == '5b143c532497d3862acf9597dc4218e1d425f6318402db1ef59851f1cce7d1d2', 'Confirm the archive with A'
PY
```

### 3.2 Export without restoring a database

Complete section 2, then install training dependencies and export:

```bash
python -m pip install -r requirements-champion.txt
pg_restore --version
python -m src.features.dump_dataset \
  --dump ../rift_handoff.dump \
  --sample-id 4f67be78-4f12-4dc5-ae52-9a3760fcbf8b \
  --output data/processed/challenger_2443.json
```

This needs a compatible PostgreSQL `pg_restore` client on PATH, but no running
database. It reads only required table data without executing archive SQL.
PostgreSQL 18.6 was used for the published archive extraction. If your client
reports `unsupported version ... in file header`, use a compatible newer client.
Pass `--pg-restore /absolute/path/to/pg_restore` if it is not on PATH.

**Checkpoint:** `eligible_matches = 2443`, `missing_normalized_ids = []`,
`exclusions = []`, and the selection/archive hashes above. Extraction holds
selected frames and events in memory; allow enough RAM for the archive.

### 3.3 Train into a new artifact directory

```bash
python -m src.modeling.train_champion \
  --dataset data/processed/challenger_2443.json \
  --output models/champion_reproduced
```

The output directory must not exist. Choose a new name for each rerun; the trainer
refuses to overwrite published artifacts.

Training fits L2 logistic regression for opening composition and in-game states.
Whole matches remain in chronological splits. Vocabulary and numeric scalers fit
training data only; validation log loss selects regularization. Test data is
reserved for final reporting. Training gives each snapshot one vote; primary
evaluation gives each match equal total weight.

| Artifact | Contents |
| --- | --- |
| `bundle.json` | Model coefficients, preprocessing, feature order, and versions |
| `encoder.json` | Champion vocabulary, training counts, unseen/sparse policies |
| `split_manifest.json` | Exact split IDs and chronological policy |
| `model_selection.json` | Candidate parameters and validation selection |
| `metrics.json` | Brier, log loss, calibration, coverage, time bands, comparisons |
| `heldout_predictions.jsonl` | Validation/test predictions |
| `provenance.json` | Source hashes, Git revision, environment |
| `checksums.json` | Artifact file hashes |

Compare the portable models and split membership to the committed release:

```bash
python - <<'PY'
import json
from pathlib import Path
original, rerun = Path('models/champion_v1'), Path('models/champion_reproduced')
for name in ('split_manifest.json', 'encoder.json', 'bundle.json'):
    same = json.loads((original / name).read_text()) == json.loads((rerun / name).read_text())
    print(name, 'MATCH' if same else 'DIFF: inspect inputs, dependencies, numeric environment')
PY
```

The recorded environment is CPython 3.11.13, NumPy 2.4.6, SciPy 1.17.1, and
scikit-learn 1.8.0. Different numeric environments may introduce floating-point
differences. `provenance.json` can differ because the checkout's Git revision
changed. PostgreSQL export omits the archive checksum from metadata, so its
**dataset/model IDs differ** from archive export even when historical records agree.

### 3.4 Expected evaluation and inference

Published **test** results, with equal total evaluation weight per match:

| Model | Brier score | Log loss |
| --- | ---: | ---: |
| Opening: training win-rate baseline | 0.248612 | 0.690370 |
| Opening: champion composition | 0.249056 | 0.691270 |
| In-game: validation-tuned statistics only | 0.182801 | 0.536010 |
| In-game: statistics + champions | 0.185394 | 0.542977 |

Lower is better. **Champion features did not demonstrate an improvement.** See
[the full report](reports/champion_v1.md) for calibration, confidence intervals,
patch coverage, and limitations. These are observational predictions, not causal
estimates of champion picks or actions.

Run committed inference without a database, Riot key, or scientific packages:

```bash
python -m src.modeling.example_champion
```

Expected `p_blue` is approximately `0.4748315812` at opening and `0.6745836757`
after the example event. Responses include `stage`, `model_version`, and
`coverage_warnings`. Opening uses composition at exactly 00:00; positive times use
statistics plus composition. The handover can jump; continuity is not promised.

Optional: recreate the calibration figure from committed evaluation bins:

```bash
python -m pip install matplotlib==3.10.8
python scripts/plot_champion_calibration.py
```

## 4. Database workflow

This is an alternative to direct archive export, for inspecting SQL, training
from PostgreSQL, or supplying Airflow.

### 4.1 Restore into an empty destination

```bash
docker compose up -d --wait db
docker compose exec db psql -U rift -d postgres -c '\l'
docker compose exec db psql -U rift -d rift -c '\dt'
```

**Only if `rift` has no project tables**, restore before `init-db` or app startup;
the dump already contains the schema:

```bash
docker compose exec -T db pg_restore \
  --exit-on-error --no-owner --no-privileges -U rift -d rift \
  < ../rift_handoff.dump
```

If `rift` already contains the collected sample, skip restoration. If it contains
other records you want to preserve, create a new database for host-side work:

```bash
docker compose exec db createdb -U rift rift_reproduction
docker compose exec -T db pg_restore \
  --exit-on-error --no-owner --no-privileges -U rift -d rift_reproduction \
  < ../rift_handoff.dump
export DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift_reproduction'
```

Create that database once, then reuse it. Substitute its name in SQL and backup
commands. Compose app/Airflow still target `rift` unless their `DATABASE_URL` is
explicitly changed in a Compose override. Never restore a full dump over existing
tables. If the container's PostgreSQL 16 client cannot read a newer archive, use
a compatible host `pg_restore` with the host connection URL, or use section 3.

For the standard `rift` destination:

```bash
export DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift'
python -m src.ingestion init-db
python -m src.ingestion status
docker compose exec db psql -U rift -d rift
```

`init-db` applies pending checksummed migrations without deleting existing data.
In `psql`, check this sample rather than total database counts:

```sql
SELECT sample_id, status, selection_sha256, metrics->>'accepted' AS accepted
FROM sampling_runs
WHERE sample_id = '4f67be78-4f12-4dc5-ae52-9a3760fcbf8b';

SELECT count(*) AS selected_matches,
       count(m.match_id) AS normalized_matches,
       count(*) FILTER (WHERE m.match_id IS NULL) AS missing_matches,
       sum(sm.source_players) AS player_match_selections
FROM sampling_matches sm
LEFT JOIN matches m USING (match_id)
WHERE sm.sample_id = '4f67be78-4f12-4dc5-ae52-9a3760fcbf8b';
```

**Checkpoint:** status `partial`, accepted `2443`; second query returns
`2443 / 2443 / 0 / 2993`. Exit with `\q`.

### 4.2 Audit, export, and train

Make sure `DATABASE_URL` is exported for your chosen database:

```bash
mkdir -p data/processed
python -m src.ingestion audit \
  --region americas \
  --sample-id 4f67be78-4f12-4dc5-ae52-9a3760fcbf8b \
  > data/processed/challenger_coverage.json
python -m src.features.champion_dataset \
  --sample-id 4f67be78-4f12-4dc5-ae52-9a3760fcbf8b \
  --output data/processed/challenger_db.json
```

The audit should show 2,443 eligible matches and 173 champions. The exporter uses
a read-only repeatable-read snapshot and sample membership to exclude unrelated
matches. Train as in section 3.3, using `challenger_db.json` and a fresh output
directory. See the provenance difference noted in section 3.3.

### 4.3 Make a new team handoff

An old dump does not contain new collection results. Back up the confirmed database
outside Git and check archive readability:

```bash
docker compose exec -T db pg_dump -U rift -d rift -Fc > ../rift_handoff_updated.dump
docker compose exec -T db pg_restore --list < ../rift_handoff_updated.dump
```

Archive listing is not a full restore test. Share the dump, sample ID, sampling
manifest, audit, collection output, and code commit privately. Raw responses and
manifests include player identities. Preserve the original published archive
separately for exact result reproduction.

## 5. Collect a new sample

A new API run creates **new data**, not the frozen experiment. Ladder membership,
retained histories, and API availability change. Same dates and seed alone cannot
recreate the original selection. [Riot API reference](https://developer.riotgames.com/apis#match-v5).

Use the Python setup, a running database, and a valid `RIOT_API_KEY` in `.env`.
Prefer a dedicated database for new experiments; collection does not erase older
records. No manual player IDs or seed file are needed for this command:

```bash
mkdir -p data/processed
python -m src.ingestion init-db
python -m src.ingestion collect-challenger \
  --platform na1 \
  --start-date 2026-11-01 \
  --end-date 2026-11-27 \
  --matches-per-player 10 \
  --sampling-seed 42 \
  --manifest data/raw/challenger_sample.json \
  > data/processed/challenger_collection.json
```

Dates illustrate the original scope; choose an available window for a new run.
Boundaries are UTC, end exclusive. `na1` is the platform host; Match-V5 uses the
`americas` regional route. The collector processes every roster player, retrieves
bounded solo/duo history, shuffles per player, selects eligible games, deduplicates
the union, downloads timelines, validates, and normalizes. Cached details are reused.

The default `--history-limit 1000` caps each player's candidate history; overflow
fails rather than silently sampling a truncated window. Scope is queue 420,
map 11, no early surrender, and duration at least 300 seconds.

`Sampling player 300/300` means selection finished. **Wait for downloading and
validation to finish and inspect the final JSON.** Thousands of requests at the
default 1.3-second spacing plus processing can take hours. Keep the machine awake
and database running. Resume with identical arguments, database, and manifest;
use a new manifest for changed options. Run one collector per API key/database.

| CLI exit code | Meaning |
| --- | --- |
| `0` | All roster quotas met and every selected match validated |
| `2` | Partial coverage; inspect shortfalls, accepted, failed, and incomplete counts |
| `1` | Fatal input, API, or database error |

Use the **new returned sample UUID** for audit, export, and Airflow. `sample_id`
identifies a dataset, not a player. `source_players` describes overlap; it is not
a modeling weight. Selection and cache checkpoints are retained after interruption.

For an ingestion-only smoke test, create a separate demo database once:

```bash
docker compose exec db createdb -U rift rift_demo
DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift_demo' \
  python -m src.ingestion load-fixture --directory data/sample
DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift_demo' \
  python -m src.ingestion status
```

Expected: 1 match, 2 raw responses, 10 participants, 210 participant frames, 4 events.
`DEMO_1` is synthetic, excluded from modeling, and does not register the Challenger
sample. `python -m src.ingestion rebuild` reparses cached pairs without API calls;
it processes the regional queue, so review scope filters before using a mixed
database. See [ingestion operations](src/ingestion/README.md) and
[Challenger sampling](docs/challenger_sampling.md) for details and legacy seed collection.

## 6. Run the batch pipeline with Airflow

Airflow handles batch data/model preparation. The app calls inference directly;
the DAG does not run on each game decision.

```mermaid
flowchart TD
    A["Initialize database"] --> B["Ingest or reuse database"]
    B --> C["Audit sample"]
    C --> D["Export dataset"]
    D --> E["Train candidate bundle"]
    E --> F{"Validation passes?"}
    F -->|Yes| G["Publish for new games"]
    F -->|No| H["Keep previous bundle"]
    G --> I["Record run summary"]
    H --> I
```

### 6.1 Start and trigger

Restore or collect real data in the Compose **`rift`** database and verify its
sample first (section 4). A game-only install has no historical sample.

```bash
docker compose up -d --build airflow
docker compose logs --tail=100 airflow
docker compose exec airflow airflow dags list
```

Open **http://localhost:8080**, wait for `rift_pipeline`, unpause, and trigger it.
The local loopback-bound UI is configured for all-admin access; keep it local.
CLI equivalent:

```bash
docker compose exec airflow airflow dags unpause rift_pipeline
docker compose exec airflow airflow dags trigger rift_pipeline \
  --conf '{"ingest_mode":"skip","sample_id":"4f67be78-4f12-4dc5-ae52-9a3760fcbf8b","min_matches":100}'
```

The DAG is manually triggered (`schedule=None`), with no catch-up and at most one
active run. A successful trigger only queues it; inspect task states to confirm
completion. `skip` reuses existing data, not skips the workflow. Substitute your
new sample UUID when using another collection.

### 6.2 Tasks and publication

| Task | Work |
| --- | --- |
| `init_db` | Apply database migrations |
| `ingest` | Modes: `skip`, `rebuild`, `collect`, `challenger`, `fixture` |
| `audit` | Coverage report; insufficient eligible data skips training downstream |
| `export_dataset` | B's sample-filtered modeling data |
| `train_bundle` | Train opening/in-game models into a candidate directory |
| `validate_bundle` | Checksums, loader, split isolation, catalog, game replay, validation scores |
| `publish_bundle` | Revalidate, preserve immutable bundle, atomically update model pointer |
| `summarize` | Record summary even after upstream failure/skips |

Most tasks default to one retry after two minutes. Ingestion, training, validation,
and publication disable task retries; ingestion already handles HTTP retries.

Gates use **validation**, not test, scores: opening log loss must not exceed the
training-win-rate baseline, and in-game log loss must beat that constant baseline
by at least 0.02. Passing does **not** prove champions beat statistics-only models;
that comparison is reported separately.

| Output | Location |
| --- | --- |
| Audit and dataset | `data/processed/pipeline/<sanitized-run-id>/` |
| Candidate artifacts/evaluation | `models/candidates/<sanitized-run-id>/` |
| Published bundle | `models/bundles/<in-game-model-id>/` |
| Pointer for new games | `models/published.json` |
| Previous pointer history | `models/published_history.jsonl` |
| Status, duration, counts, errors | Airflow UI and `logs/pipeline_runs.jsonl` |

**Checkpoint:** seven batch tasks succeed, summary records success, and the app
sidebar shows the publication. Failed validation leaves the old pointer unchanged.
Existing games keep their pinned versions.

For new data, collect with section 5 first, then run `ingest_mode=skip` with its
returned UUID. The DAG's `challenger` mode does not automatically replace the
configured `sample_id` with its new UUID. Do not leave the historical UUID selected
for a new sample. `fixture` alone cannot supply the full training pipeline.

## 7. Game and database design

The scenario in `configs/scenarios/three_events.json` starts at 00:00 after picks,
then advances to dragon, mid tower, and Baron. Action-success rates are fixed
scenario assumptions. Prior outcomes change cumulative gold, kills, objectives,
and time, affecting subsequent **winning predictions**, but not the configured
action-success rates. After three events the winner is sampled using the last
predicted Blue winning probability.

Champion picks, model/scenario/simulator/catalog versions, seeds, random draws,
and transitions support replay. The shared encoder uses +1 Blue, -1 Red, 0 absent.
Unseen champions contribute zero learned effect and return a warning; sparse
champions also generate warnings. Predictions can extrapolate on simulated states.

| Relations | Purpose |
| --- | --- |
| `raw_responses` | Original API JSONB, content hashes, fetch times |
| `matches`, `participants`, `participant_frames`, `events` | Validated historical records |
| `sampling_runs`, `sampling_matches` | Sampling provenance and membership |
| `collection_matches`, `ingestion_runs` | Collector queue and execution tracking |
| `match_compositions`, `team_frame_states` | Derived views |
| `game_sessions`, `game_transitions` | Simulated current state and ordered decision history |
| `schema_migrations` | Applied migration hashes and timestamps |

Historical and simulated records stay separate. Do not use user-played sessions
as historical training data. See [schema](docs/data_dictionary.md),
[model API](docs/member_b_champion_models.md), [game engine](docs/member_c_week9.md),
and [app/orchestration](docs/member_d_week9.md).

## 8. Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

PostgreSQL integration tests skip unless `TEST_DATABASE_URL` is set. Create a
separate test database once and enable them:

```bash
docker compose up -d --wait db
docker compose exec db createdb -U rift rift_test
export TEST_DATABASE_URL='postgresql://rift:rift_local@localhost:5432/rift_test'
python -m pytest -q
```

Tests create/drop isolated schemas and cover retries/resume, normalization,
migrations, sample selection, training/serving parity, leakage checks, replay,
session concurrency/idempotency, app journeys, and publication gates. No live Riot
key is required. GitHub Actions supplies PostgreSQL 16.6 and Python 3.11.

The Airflow import test skips when Airflow is absent; task functions still have
unit coverage. Run section 6 to verify the actual runtime. A passing ordinary
suite with skips does not prove database integration or the scheduler was exercised.

## 9. Troubleshooting and long-term reproduction

| Symptom | Check / remedy |
| --- | --- |
| Cannot connect to PostgreSQL | Start `db`; inspect `docker compose ps` and `docker compose logs db`; host uses `localhost`, containers use `db` |
| Database `rift_challenger` missing | Compose creates `rift`; list databases with the section 4 command |
| Export cannot find `DATABASE_URL` | Export it in the current shell; that exporter does not load `.env` |
| Port 5432 occupied | Resolve the other service or change the published port and host URL consistently |
| Python/pyarrow wheel failure | Recreate the venv with Python 3.11 and install the relevant pinned requirements |
| Riot 401/403 | Check key expiry/configuration; resume with identical options and manifest |
| Region rejects `na1` | Use `RIOT_REGION=americas`; `na1` is the platform |
| Collection looks quiet | Logs update per player; timeline work can be quiet. Wait for final JSON; identical reruns resume |
| Sample ID not found | Confirm database, backup, UUID; app startup creates no historical sample |
| Restore reports existing tables | Use existing sample or an empty destination; preserve collected records |
| Archive version unsupported | Use a compatible newer `pg_restore`; direct export supports an explicit path |
| Model output directory exists | Choose a fresh output directory |
| Airflow cannot write | On Linux set `AIRFLOW_UID` before container creation; check bind-mount permissions |
| Validation gate fails | Inspect the failing checks; keep publication blocked instead of weakening thresholds to force success |
| Saved game missing a model | Restore its exact pinned bundle; new models apply to new sessions |

Retain the exact source commit (`git rev-parse HEAD`), original dump/checksum,
sampling manifest, runtime/dependencies, model artifacts, and assets. API data,
image/package availability, and future patches can change; archive inputs and
environments rather than expecting future API calls to reproduce the same data.

This is a current Challenger-roster sample on one server, not all ranks or proof
that every participant was Challenger at match time. Repeated players can cross
match splits; patches, sparse combinations, and simulated states limit
interpretation. This is a simulation, not a live Riot feed or causal strategy test.

## Repository guide

| Path | Responsibility | Owner |
| --- | --- | --- |
| `src/ingestion/`, `src/storage/`, `sql/` | API ingestion, database, session persistence | A |
| `src/features/`, `src/modeling/`, `models/champion_v1/`, `reports/` | Features, artifacts, evaluation | B |
| `src/game/`, `configs/scenarios/` | Action outcomes, progression, replay | C |
| `app/`, `assets/`, `dags/`, `docker/` | Interactive map, app, orchestration | D |
| `data/sample/` | Committed synthetic test inputs | A |
| `data/raw/`, `data/processed/`, `logs/` | Private/generated outputs | A/B/D |
| `tests/`, `docs/` | Tests and component contracts | All |

`models/champion_v1` and champion metadata are committed; new generated models
remain local. Team branches are `feature/data-ingestion`, `feature/modeling`,
`feature/game-engine`, and `feature/interactive-map`. Integrate through `dev` and
retain a reviewed source snapshot for submission. Some Week 8 planning documents
are historical; executable Week 9 commands and current code take precedence.

## Attribution

Rift Decisions is not endorsed by Riot Games and does not reflect the views or
opinions of Riot Games or anyone officially involved in producing or managing
Riot Games properties. Riot Games and all associated properties are trademarks
or registered trademarks of Riot Games, Inc.
