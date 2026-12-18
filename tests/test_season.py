"""Starting a new season: planning, team clearing, prices and gameweeks."""
from datetime import date, datetime, timedelta

import pytest

from app import game, season as season_setup
from app.models import Gameweek, GameweekSelection, Match, Player, PlayerPerformance
from app.scoring import NEW_PLAYER_COST, set_prices
from tests.helpers import XI, add_runs, make_players, new_team

NOW = datetime(2026, 12, 18, 12, 0)


def _add_season_match(db, season, player_id, runs, on, match_id):
    add_runs(db, player_id, runs, on, match_id)
    db.get(Match, match_id).season = season
    db.commit()


def test_plan_covers_whole_weeks(db):
    plan = season_setup.plan_season(db, "2027", date(2027, 4, 21), date(2027, 9, 11), None, NOW)
    assert plan.first_monday == date(2027, 4, 19)          # Wednesday -> its Monday
    assert plan.last_sunday == date(2027, 9, 12)           # Saturday -> its Sunday
    assert plan.weeks == 21
    assert plan.first_deadline == game.deadline_for(date(2027, 4, 19))


@pytest.mark.parametrize("season,first,last,message", [
    ("", date(2027, 4, 19), date(2027, 9, 1), "Give the season a name"),
    ("2027", date(2027, 9, 1), date(2027, 4, 19), "on or after the first"),
    ("2027", date(2026, 12, 1), date(2027, 4, 1), "already passed"),
    ("2027", date(2027, 1, 4), date(2027, 12, 31), "at most"),
])
def test_plan_rejects_bad_settings(db, season, first, last, message):
    with pytest.raises(ValueError, match=message):
        season_setup.plan_season(db, season, first, last, None, NOW)


def test_plan_rejects_started_or_overlapping_season(db):
    game.generate_gameweeks(db, "2027", date(2027, 4, 19), 3)
    with pytest.raises(ValueError, match="already been started"):
        season_setup.plan_season(db, "2027", date(2027, 5, 1), date(2027, 6, 1), None, NOW)
    with pytest.raises(ValueError, match="2027 still has gameweeks to play"):
        season_setup.plan_season(db, "2027b", date(2027, 5, 1), date(2027, 6, 1), None, NOW)


def test_plan_needs_matches_to_price_on(db):
    with pytest.raises(ValueError, match="no matches loaded for 2026"):
        season_setup.plan_season(db, "2027", date(2027, 4, 19), date(2027, 9, 1), "2026", NOW)


def test_plan_falls_back_to_the_season_before(db):
    make_players(db)
    _add_season_match(db, "2025", 1, 10, date(2025, 5, 1), 1)
    _add_season_match(db, "2026", 1, 10, date(2026, 5, 1), 2)
    plan = season_setup.plan_season(db, "2027", date(2027, 4, 19), date(2027, 9, 1), "2026", NOW)
    assert (plan.price_from, plan.price_fallback) == ("2026", "2025")


def test_prices_fall_back_to_the_season_before(db):
    make_players(db)
    mid = 0
    # Player 1: plenty of 2026 matches. Player 2: only 2025. Player 3: neither.
    for runs, pid, season, year in [(30, 1, "2026", 2026), (5, 2, "2025", 2025), (20, 4, "2026", 2026)]:
        for k in range(3):
            mid += 1
            _add_season_match(db, season, pid, runs, date(year, 5, 1 + k), mid)
    r = set_prices(db, "2026", "2025")
    assert (r["priced_on_form"], r["priced_on_fallback"]) == (2, 1)
    costs = {p.id: p.cost for p in db.query(Player)}
    assert costs[1] > costs[4] > costs[2]          # all scaled together
    assert costs[3] == NEW_PLAYER_COST


def test_start_season_clears_teams_but_keeps_history(db):
    make_players(db)
    old = game.generate_gameweeks(db, "2026", date(2026, 5, 4), 2)
    team = new_team(db, "Ducks", XI, 1, datetime(2026, 5, 1))
    add_runs(db, 1, 10, date(2026, 5, 6), 1)

    plan = season_setup.plan_season(db, "2027", date(2027, 4, 21), date(2027, 5, 1), None, NOW)
    assert plan.teams_to_clear == 1
    r = season_setup.start_season(db, plan, NOW)
    assert (r["gameweeks"], r["teams_cleared"]) == (2, 1)

    db.refresh(team)
    assert team.players == [] and team.name == "Ducks"
    # Last season's weeks were locked before clearing, so the history stands.
    assert db.query(GameweekSelection).filter_by(gameweek_id=old[0].id).count() == 11
    assert [row["points"] for row in game.standings(db, NOW, "2026")] == [20]   # captain x2
    assert db.query(Gameweek).filter_by(season="2027").count() == 2
    assert game.current_season(db, NOW) == "2027"


def test_team_picked_late_does_not_score_weeks_it_missed(db):
    """A cleared team that picks after a deadline gets nothing for that week,
    and is not given the later picks for it either."""
    make_players(db)
    team = new_team(db, "Ducks", XI, 1, datetime(2026, 5, 1))
    plan = season_setup.plan_season(db, "2027", date(2027, 4, 19), date(2027, 5, 9), None, NOW)
    season_setup.start_season(db, plan, NOW)
    gw1, gw2, gw3 = db.query(Gameweek).filter_by(season="2027").order_by(Gameweek.number).all()
    add_runs(db, 1, 10, gw1.start_date + timedelta(days=2), 1)

    during_gw1 = gw1.deadline + timedelta(days=3)
    game.update_selection(db, team, XI, 1, during_gw1)
    after_gw2 = gw3.deadline + timedelta(hours=1)
    game.lock_past_gameweeks(db, team, after_gw2)

    locked = {gw_id for (gw_id,) in db.query(GameweekSelection.gameweek_id).filter_by(team_id=team.id)}
    assert gw1.id not in locked and {gw2.id, gw3.id} <= locked
    assert [row["points"] for row in game.standings(db, after_gw2, "2027")] == [0]


def test_plan_refuses_while_a_season_is_still_running(db):
    game.generate_gameweeks(db, "2026", date(2026, 12, 14), 3)      # runs into January
    with pytest.raises(ValueError, match="2026 still has gameweeks to play"):
        season_setup.plan_season(db, "2027", date(2027, 4, 19), date(2027, 9, 1), None, NOW)


@pytest.mark.parametrize("today,seasons,expected", [
    (date(2026, 12, 18), ["2025", "2026"], "2027"),
    (date(2026, 12, 18), ["2025"], "2027"),
    (date(2027, 3, 1), ["2026"], "2027"),
    (date(2027, 3, 1), [], "2027"),
])
def test_suggested_season(db, today, seasons, expected):
    for i, s in enumerate(seasons, 1):
        db.add(Match(id=i, result_id=i, match_date=date(int(s), 6, 1), season=s))
    db.commit()
    assert season_setup.suggested_season(db, today) == expected
