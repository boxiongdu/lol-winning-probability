# Interactive application

Member D: champion select, the three-event game, recap, resume and retries.

```bash
python -m pip install -r requirements.txt -r requirements-app.txt
docker compose up -d --wait db
streamlit run app/streamlit_app.py
```

| File | Role |
| --- | --- |
| `streamlit_app.py` | Page: renders one committed snapshot; clicks become operations |
| `controller.py` | Calls C's service with A's store and B's pinned predictor; retries and reconciliation |
| `bundles.py` | Published bundle for new games; exact pinned bundle for saved games |
| `catalog.py` | Versioned champion names and pick validation |
| `labels.py` | Display text for C's scenario IDs (no rules) |
| `map_view.py` | Plotly map and probability chart |

See [docs/member_d_week9.md](../docs/member_d_week9.md).
