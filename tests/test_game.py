from datetime import date, datetime, timedelta

import pytest

from app import game
from app.models import GameweekSelection, Player
from tests.helpers import XI, add_runs, make_players, make_user, new_team

T0 = datetime(2025, 4, 20, 12, 0)            # before the season
GW1_START = date(2025, 4, 28)                 # a Monday


@pytest.fixture
def season(db):
    make_players(db)
    return game.generate_gameweeks(db, "2025", GW1_START, 3)


# --- Gameweeks ---

def test_gameweeks_run_monday_to_sunday(season):
    gw1, gw2, gw3 = season
    assert (gw1.start_date, gw1.end_date) == (date(2025, 4, 28), date(2025, 5, 4))
    assert gw2.start_date == date(2025, 5, 5)
    assert gw3.number == 3


def test_deadline_is_local_midnight_in_utc(season):
    # Midnight BST on 28 April is 23:00 UTC the day before
    assert season[0].deadline == datetime(2025, 4, 27, 23, 0)


def test_deadline_in_winter_is_gmt(db):
    gw, = game.generate_gameweeks(db, "test", date(2025, 1, 6), 1)
    assert gw.deadline == datetime(2025, 1, 6, 0, 0)


def test_generate_is_idempotent(db, season):
    assert game.generate_gameweeks(db, "2025", GW1_START, 4)[0].number == 4
    assert game.generate_gameweeks(db, "2025", GW1_START, 4) == []


def test_first_day_must_be_monday(db):
    with pytest.raises(ValueError):
        game.generate_gameweeks(db, "2025", date(2025, 4, 29), 1)


def test_next_gameweek(db, season):
    assert game.next_gameweek(db, T0).number == 1
    assert game.next_gameweek(db, season[0].deadline).number == 2
    assert game.next_gameweek(db, season[2].deadline) is None


# --- Selection rules ---

@pytest.mark.parametrize("ids,captain,message", [
    (XI[:10], 1, "exactly 11"),
    (XI[:10] + [1], 1, "only be picked once"),
    (XI, None, "Choose a captain"),
    (XI, 12, "must be one of"),
    (XI[:10] + [999], 1, "do not exist"),
])
def test_invalid_selections(db, season, ids, captain, message):
    with pytest.raises(game.SelectionError, match=message):
        game.validate_selection(db, ids, captain)


def test_budget_is_enforced(db, season):
    db.get(Player, 1).cost = 25.0   # 25 + 10 * 8 = 105
    db.commit()
    with pytest.raises(game.SelectionError, match="over the budget"):
        game.validate_selection(db, XI, 1)


def test_exactly_on_budget_is_allowed(db, season):
    db.get(Player, 1).cost = 20.0   # 20 + 10 * 8 = 100
    db.commit()
    assert len(game.validate_selection(db, XI, 1)) == 11


def test_team_name_required(db, season):
    with pytest.raises(game.SelectionError, match="name"):
        new_team(db, "   ", XI, 1, T0)


# --- One team per user ---

def test_one_team_per_user(db, season):
    user = make_user(db, "sam")
    game.create_team(db, user, "First", XI, 1, T0)
    with pytest.raises(game.SelectionError, match="already have a team"):
        game.create_team(db, user, "Second", XI, 1, T0)


def test_team_name_whitespace_is_tidied(db, season):
    assert new_team(db, "  Big   Hitters ", XI, 1, T0).name == "Big Hitters"


# --- Locking ---

def _locked_ids(db, team, gw):
    rows = db.query(GameweekSelection).filter_by(team_id=team.id, gameweek_id=gw.id).all()
    return sorted(r.player_id for r in rows), next((r.player_id for r in rows if r.is_captain), None)


def test_changes_after_deadline_do_not_alter_locked_week(db, season):
    gw1, gw2, _ = season
    team = new_team(db, "Ducks", XI, 1, T0)

    # GW1 deadline passes, then the manager swaps player 11 for 12 and changes captain
    after_gw1 = gw1.deadline + timedelta(hours=1)
    new_xi = XI[:10] + [12]
    game.update_selection(db, team, new_xi, 2, after_gw1)

    assert _locked_ids(db, team, gw1) == (XI, 1)
    assert _locked_ids(db, team, gw2) == ([], None)   # not locked yet

    game.lock_past_gameweeks(db, team, gw2.deadline)
    assert _locked_ids(db, team, gw2) == (sorted(new_xi), 2)


def test_changes_before_deadline_replace_the_team(db, season):
    gw1 = season[0]
    team = new_team(db, "Ducks", XI, 1, T0)
    game.update_selection(db, team, XI[:10] + [12], 3, T0 + timedelta(days=1))
    game.lock_past_gameweeks(db, team, gw1.deadline)
    assert _locked_ids(db, team, gw1) == (sorted(XI[:10] + [12]), 3)


def test_late_joiner_does_not_get_earlier_weeks(db, season):
    gw1, gw2, _ = season
    team = new_team(db, "Late", XI, 1, gw1.deadline + timedelta(days=1))
    game.lock_past_gameweeks(db, team, gw2.deadline)
    assert _locked_ids(db, team, gw1) == ([], None)
    assert _locked_ids(db, team, gw2)[0] == XI


def test_locking_twice_does_not_duplicate(db, season):
    team = new_team(db, "Ducks", XI, 1, T0)
    game.lock_past_gameweeks(db, team, season[0].deadline)
    game.lock_past_gameweeks(db, team, season[0].deadline)
    assert db.query(GameweekSelection).count() == 11


# --- Scoring ---

def test_team_scores_only_its_players_in_the_gameweek(db, season):
    gw1, gw2, _ = season
    team = new_team(db, "Ducks", XI, 1, T0)

    add_runs(db, 2, 30, date(2025, 4, 30), match_id=1)   # in GW1, in team
    add_runs(db, 12, 40, date(2025, 4, 30), match_id=1)  # in GW1, not in team
    add_runs(db, 3, 20, date(2025, 5, 6), match_id=2)    # in GW2
    add_runs(db, 4, 50, date(2025, 4, 26), match_id=3)   # before the season

    table = game.standings(db, gw1.deadline + timedelta(days=7) - timedelta(hours=1))
    assert table[0]["gameweeks"] == {1: 30}

    table = game.standings(db, gw2.deadline + timedelta(days=6))
    assert table[0]["gameweeks"] == {1: 30, 2: 20}
    assert table[0]["points"] == 50


def test_captain_scores_double(db, season):
    gw1 = season[0]
    team = new_team(db, "Ducks", XI, 5, T0)
    add_runs(db, 5, 25, date(2025, 5, 1), match_id=1)
    add_runs(db, 6, 10, date(2025, 5, 1), match_id=1)

    game.lock_past_gameweeks(db, team, gw1.deadline)
    breakdown = game.team_gameweek_breakdown(db, team.id, gw1)
    points = {p.player_id: p.points for p in breakdown}
    assert points[5] == 50 and points[6] == 10


def test_player_with_two_matches_in_a_week(db, season):
    gw1 = season[0]
    new_team(db, "Ducks", XI, 1, T0)
    add_runs(db, 2, 10, date(2025, 4, 29), match_id=1)
    add_runs(db, 2, 15, date(2025, 5, 3), match_id=2)
    assert game.standings(db, gw1.deadline)[0]["gameweeks"] == {1: 25}


def test_standings_rank_and_ties(db, season):
    gw1 = season[0]
    new_team(db, "Bats", XI, 1, T0)
    new_team(db, "Avocets", XI, 1, T0)
    new_team(db, "Crows", [12] + [p for p in XI if p != 3], 12, T0)
    add_runs(db, 12, 30, date(2025, 4, 29), match_id=1)

    table = game.standings(db, gw1.deadline)
    assert [(r["rank"], r["name"], r["points"]) for r in table] == [
        (1, "Crows", 60), (2, "Avocets", 0), (2, "Bats", 0),
    ]


def test_no_gameweeks_means_no_points(db):
    make_players(db)
    new_team(db, "Ducks", XI, 1, T0)
    assert game.standings(db, T0)[0]["points"] == 0


# --- Team rules: club limit, women's and junior players ---

def _club(db, ids, club):
    for pid in ids:
        db.get(Player, pid).team = f"{club} CC, Isle of Man 1st XI"
    db.commit()


def test_at_most_four_from_one_club(db, season):
    _club(db, [3, 4, 5, 6], "Peel")
    game.validate_selection(db, XI, 1)          # four is fine
    _club(db, [7], "Peel")
    with pytest.raises(game.SelectionError, match="5 players from Peel CC"):
        game.validate_selection(db, XI, 1)


def test_club_counts_across_its_teams(db, season):
    _club(db, [3, 4, 5, 6], "Peel")
    db.get(Player, 7).team = "Peel CC, Isle of Man Womens 1st XI"
    db.commit()
    with pytest.raises(game.SelectionError, match="Peel CC"):
        game.validate_selection(db, XI, 1)


def test_needs_a_womens_player(db, season):
    db.get(Player, 1).is_womens = False
    db.commit()
    with pytest.raises(game.SelectionError, match="women's cricket"):
        game.validate_selection(db, XI, 1)


def test_needs_a_junior_player(db, season):
    db.get(Player, 2).is_junior = False
    db.commit()
    with pytest.raises(game.SelectionError, match="junior cricket"):
        game.validate_selection(db, XI, 1)


def test_one_player_cannot_fill_both_places(db, season):
    p1, p2 = db.get(Player, 1), db.get(Player, 2)
    p1.is_junior, p2.is_junior = True, False      # player 1 is a junior who plays women's cricket
    db.commit()
    with pytest.raises(game.SelectionError, match="can't count as both"):
        game.validate_selection(db, XI, 1)
    p2.is_womens = True                            # now someone else covers one of them
    db.commit()
    game.validate_selection(db, XI, 1)


# --- Saving as you go ---

def test_save_picks_creates_a_team_and_keeps_drafts(db):
    make_players(db)
    user = make_user(db, "kelso")
    now = datetime(2025, 4, 20, 12, 0)
    r = game.save_picks(db, user, [1, 2], None, now)
    assert not r.complete and not r.has_xi and r.problem == "Pick 9 more players."
    assert r.team.name == "Kelso's XI" and r.team.players == []
    assert game.draft_picks(r.team) == ([1, 2], None)

    r = game.save_picks(db, user, XI, None, now)
    assert r.problem == "Choose a captain."
    r = game.save_picks(db, user, XI, 1, now, name="Ducks")
    assert r.complete and r.has_xi and r.team.name == "Ducks"
    assert game.draft_picks(r.team) is None and len(r.team.players) == 11


def test_unfinished_changes_leave_the_last_complete_xi_playing(db):
    make_players(db)
    gws = game.generate_gameweeks(db, "2025", date(2025, 4, 28), 2)
    user = make_user(db, "kelso")
    game.save_picks(db, user, XI, 1, datetime(2025, 4, 20))
    r = game.save_picks(db, user, XI[:10], 1, datetime(2025, 4, 22))       # removed one, not replaced
    assert not r.complete and r.has_xi and r.problem == "Pick 1 more player."

    game.lock_past_gameweeks(db, r.team, gws[0].deadline + timedelta(hours=1))
    locked = db.query(GameweekSelection).filter_by(team_id=r.team.id, gameweek_id=gws[0].id).count()
    assert locked == 11                                                     # the complete XI played


def test_save_picks_rule_problems_are_explained(db):
    make_players(db)
    user = make_user(db, "kelso")
    no_womens = [2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13]
    r = game.save_picks(db, user, no_womens, 2, datetime(2025, 4, 20))
    assert not r.complete and "women's cricket" in r.problem


@pytest.mark.parametrize("ids,message", [
    (list(range(1, 13)), "at most 11"),
    ([1, 1], "only be picked once"),
    ([1, 999], "do not exist"),
])
def test_save_picks_refuses_nonsense(db, ids, message):
    make_players(db)
    with pytest.raises(game.SelectionError, match=message):
        game.save_picks(db, make_user(db, "kelso"), ids, None, datetime(2025, 4, 20))


def test_blank_name_on_an_existing_team_is_refused(db):
    make_players(db)
    user = make_user(db, "kelso")
    game.save_picks(db, user, [1], None, datetime(2025, 4, 20))
    with pytest.raises(game.SelectionError, match="Give your team a name"):
        game.save_picks(db, user, [1, 2], None, datetime(2025, 4, 20), name="  ")
