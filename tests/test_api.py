from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import game
from app.database import get_db
from app.main import app
from app.models import Match, Player, PlayerPerformance
from app.routers.fantasy import get_now
from tests.helpers import XI, add_runs, make_players

T0 = datetime(2025, 4, 20, 12, 0)


class Clock:
    def __init__(self, now):
        self.now = now


@pytest.fixture
def clock():
    return Clock(T0)


@pytest.fixture
def client(db, clock):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_now] = lambda: clock.now
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def season(db):
    make_players(db)
    return game.generate_gameweeks(db, "2025", date(2025, 4, 28), 3)


def create(client, name="Ducks", ids=XI, captain=1):
    return client.post("/teams", json={"name": name, "player_ids": ids, "captain_id": captain})


# --- Pages ---

def test_team_selection_does_not_change_costs(client, db):
    db.add_all([
        Player(name="A", external_id=1, cost=9.5, total_points=40),
        Match(id=10, result_id=100, match_date=date(2025, 5, 1)),
    ])
    db.commit()
    db.add(PlayerPerformance(match_id=10, player_id=1, batting_runs=80, batting_balls=50, dismissal_text="b X"))
    db.commit()

    assert client.get("/team-selection").status_code == 200

    db.expire_all()
    assert db.query(Player).one().cost == 9.5


def test_edit_page_needs_valid_token(client, season):
    res = create(client).json()
    assert client.get(f"/teams/{res['team_id']}/edit?token=wrong").status_code == 403
    assert client.get(res["edit_url"]).status_code == 200


def test_league_page_escapes_team_names(client, season):
    create(client, name="<script>alert(1)</script>")
    html = client.get("/league").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_players_default_cost(client, db):
    db.add(Player(name="B", external_id=2))
    db.commit()
    assert client.get("/players").json()["players"][0]["cost"] == 7.5


# --- Teams ---

def test_create_team_returns_edit_token(client, season):
    res = create(client)
    assert res.status_code == 201
    body = res.json()
    assert body["edit_token"] and body["edit_url"].endswith(body["edit_token"])


def test_invalid_team_is_rejected_with_reason(client, season):
    res = create(client, ids=XI[:10])
    assert res.status_code == 400
    assert "exactly 11" in res.json()["detail"]


def test_current_selection_only_visible_to_owner(client, season):
    body = create(client).json()
    url = f"/teams/{body['team_id']}"
    assert "current_selection" not in client.get(url).json()
    mine = client.get(url, headers={"X-Team-Token": body["edit_token"]}).json()
    assert len(mine["current_selection"]) == 11


def test_update_needs_token(client, season):
    body = create(client).json()
    url = f"/teams/{body['team_id']}/selection"
    new = {"player_ids": XI[:10] + [12], "captain_id": 12}
    assert client.put(url, json=new).status_code == 403
    assert client.put(url, json=new, headers={"X-Team-Token": "nope"}).status_code == 403
    res = client.put(url, json=new, headers={"X-Team-Token": body["edit_token"]})
    assert res.status_code == 200
    assert res.json()["applies_from"]["number"] == 1


def test_full_week_flow(client, clock, db, season):
    gw1 = season[0]
    body = create(client, captain=2).json()
    add_runs(db, 2, 30, date(2025, 4, 30), match_id=1)

    # After the deadline the manager changes captain; GW1 still uses the old one
    clock.now = gw1.deadline + timedelta(hours=1)
    client.put(f"/teams/{body['team_id']}/selection",
               json={"player_ids": XI, "captain_id": 3},
               headers={"X-Team-Token": body["edit_token"]})

    team = client.get(f"/teams/{body['team_id']}").json()
    assert team["total_points"] == 60
    assert team["gameweeks"][0]["number"] == 1

    standings = client.get("/standings").json()["standings"]
    assert standings[0]["points"] == 60
    assert "Ducks" in client.get("/league").text


def test_gameweeks_endpoint(client, clock, season):
    clock.now = season[0].deadline
    body = client.get("/gameweeks").json()
    assert body["next_gameweek"]["number"] == 2
    assert [g["locked"] for g in body["gameweeks"]] == [True, False, False]


# --- Admin ---

def test_admin_disabled_without_admin_token(client, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert client.post("/admin/recalculate").status_code == 403


def test_admin_rejects_wrong_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret-for-tests")
    assert client.post("/admin/recalculate", headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_admin_recalculate_and_generate(client, db, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret-for-tests")
    headers = {"X-Admin-Token": "s3cret-for-tests"}
    db.add(Player(name="C", external_id=3))
    db.commit()

    res = client.post("/admin/recalculate", headers=headers)
    assert res.status_code == 200 and "1 players" in res.json()["message"]

    res = client.post("/admin/prices", headers=headers, json={"based_on_season": "2025"})
    assert res.status_code == 200 and res.json()["players"] == 1

    res = client.post("/admin/gameweeks", headers=headers,
                      json={"season": "2026", "first_day": "2026-04-27", "weeks": 2})
    assert res.status_code == 201 and len(res.json()["created"]) == 2

    res = client.post("/admin/gameweeks", headers=headers,
                      json={"season": "2026", "first_day": "2026-04-28", "weeks": 1})
    assert res.status_code == 400


def test_admin_prices_needs_token(client, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert client.post("/admin/prices", json={"based_on_season": "2025"}).status_code == 403


def test_standings_by_season(client, clock, db):
    make_players(db)
    game.generate_gameweeks(db, "2025", date(2025, 4, 28), 1)
    game.generate_gameweeks(db, "2026", date(2026, 4, 27), 1)
    create(client)
    add_runs(db, 1, 10, date(2025, 4, 29), match_id=1)
    clock.now = datetime(2026, 4, 1)   # between seasons: next deadline is 2026

    assert client.get("/standings").json()["season"] == "2026"
    assert client.get("/standings").json()["standings"][0]["points"] == 0
    old = client.get("/standings?season=2025").json()
    assert old["season"] == "2025" and old["standings"][0]["points"] == 20  # captain
