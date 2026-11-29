"""Member D: champion-select validation and the Streamlit page driven end to end."""
import os
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import sql

from app.catalog import load_catalog, red_team_ids, validate_blue_picks
from src.storage.database import Database

APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")


def test_pick_validation():
    cat, red = load_catalog(), red_team_ids()
    assert validate_blue_picks([], red, cat) == ["Pick 5 more champions."]
    assert validate_blue_picks([103, 222, 24, 61], red, cat) == ["Pick 1 more champion."]
    assert "once" in " ".join(validate_blue_picks([103, 103, 24, 61, 412], red, cat))
    assert "Already on Red" in " ".join(validate_blue_picks([red[0], 222, 24, 61, 412], red, cat))
    assert "catalog" in " ".join(validate_blue_picks([999999, 222, 24, 61, 412], red, cat))
    assert validate_blue_picks([103, 222, 24, 61, 412, 1], red, cat) == ["Pick exactly 5 champions."]
    assert validate_blue_picks([103, 222, 24, 61, 412], red, cat) == []


@pytest.fixture
def app_db(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to drive the page against PostgreSQL")
    schema = "test_" + uuid4().hex
    with Database(url) as db:
        db.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    sep = "&" if "?" in url else "?"
    monkeypatch.setenv("DATABASE_URL", f"{url}{sep}options=-csearch_path%3D{schema}")
    yield
    with Database(url) as db:
        db.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def buttons(at, prefix):
    return [b for b in at.button if b.key and b.key.startswith(prefix)]


def test_page_journey_select_play_finish_reload(app_db):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    start = [b for b in at.button if b.label == "Start game"][0]
    assert start.disabled  # incomplete selection blocks the game
    at.multiselect(key="blue_picks").set_value([103, 222, 24]).run()
    assert [b for b in at.button if b.label == "Start game"][0].disabled
    at.multiselect(key="blue_picks").set_value([103, 222, 24, 61, 412]).run()
    [b for b in at.button if b.label == "Start game"][0].click().run()
    assert not at.exception
    session_id = at.query_params["session"][0] if isinstance(at.query_params["session"], list) else at.query_params["session"]
    assert "00:00" in " ".join(m.value for m in at.markdown)

    for expected in ("Event 1 of 3", "Event 2 of 3", "Event 3 of 3"):
        assert any(expected in s.value for s in at.subheader)
        buttons(at, "act_")[0].click().run()
        assert not at.exception
    buttons(at, "finish_")[0].click().run()
    assert not at.exception
    page = " ".join(m.value for m in at.markdown)
    assert "wins" in page and "32:00" in page
    assert any("Replay check" in s.value for s in at.success)

    reloaded = AppTest.from_file(APP, default_timeout=60)
    reloaded.query_params["session"] = session_id
    reloaded.run()
    assert not reloaded.exception
    assert "wins" in " ".join(m.value for m in reloaded.markdown)


def test_stale_double_click_is_ignored(app_db):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(APP, default_timeout=60).run()
    at.multiselect(key="blue_picks").set_value([103, 222, 24, 61, 412]).run()
    [b for b in at.button if b.label == "Start game"][0].click().run()
    first, second = buttons(at, "act_")[:2]
    first.click().run()
    # the second button of the already-resolved event no longer exists; the page moved on
    assert all(not b.key.startswith(second.key) for b in buttons(at, "act_"))
    assert any("Event 2 of 3" in s.value for s in at.subheader)
    assert len(at.session_state["view"]["decisions"]) == 1


def test_page_explains_unreachable_database(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none?connect_timeout=1")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert any("Can't reach the game database" in e.value for e in at.error)
