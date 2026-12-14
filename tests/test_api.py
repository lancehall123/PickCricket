import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from datetime import date

from app.models import Match, Player, PlayerPerformance


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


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


def test_players_default_cost(client, db):
    db.add(Player(name="B", external_id=2))
    db.commit()
    assert client.get("/players").json()["players"][0]["cost"] == 6.0


def test_update_player_costs(client, db):
    db.add(Player(name="C", external_id=3))
    db.commit()
    res = client.post("/update-player-costs")
    assert res.status_code == 200
    assert "1 players" in res.json()["message"]
