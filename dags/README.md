# Airflow DAGs

`rift_pipeline`: init_db → ingest → audit → export_dataset → train_bundle →
validate_bundle → publish_bundle, plus summarize (always runs). Task bodies are
in `rift_tasks.py` (listed in `.airflowignore`) and call A's ingestion/audit and
B's dataset export/training. A bundle is published only after validation, by an
atomic swap of `models/published.json`; failed validation leaves it unchanged.
Run status/duration/counts/errors: Airflow UI and `logs/pipeline_runs.jsonl`.
See [docs/member_d_week9.md](../docs/member_d_week9.md).
