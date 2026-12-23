from datetime import date

import pytest

from app.models import Match, Player, PlayerPerformance
from app.scoring import (
    NEW_PLAYER_COST,
    balls_to_overs,
    latest_season,
    overs_to_balls,
    player_leaderboard,
    recalculate_player_stats,
    scale_costs,
    set_prices,
    score_performance,
)


def perf(**kw):
    """A performance where the player did not bat, bowl or field unless told."""
    values = dict(
        batting_runs=0, batting_balls=0, batting_fours=0, batting_sixes=0,
        dismissal_text="dnb", bowling_overs=0.0, bowling_runs=0,
        bowling_wickets=0, bowling_dotballs=0, fielding_catches=0,
        fielding_stumpings=0, fielding_runouts=0,
    )
    values.update(kw)
    return PlayerPerformance(**values)


def bat(runs, balls, dismissal="b Bowler", fours=0, sixes=0):
    return perf(batting_runs=runs, batting_balls=balls, batting_fours=fours,
                batting_sixes=sixes, dismissal_text=dismissal)


def points(p):
    return score_performance(p).points


# --- Overs notation ---

@pytest.mark.parametrize("overs,balls", [(None, 0), (0, 0), (4, 24), (3.5, 23), (1.3, 9), (0.1, 1)])
def test_overs_to_balls(overs, balls):
    assert overs_to_balls(overs) == balls


@pytest.mark.parametrize("balls", [0, 1, 6, 23, 60])
def test_balls_round_trip(balls):
    assert overs_to_balls(balls_to_overs(balls)) == balls


# --- Batting ---

def test_did_not_bat_scores_nothing():
    s = score_performance(perf())
    assert s.points == 0 and s.details == []


def test_missing_dismissal_counts_as_did_not_bat():
    assert points(perf(dismissal_text=None)) == 0


def test_half_century_with_boundaries():
    # 54 runs + 6 fours (12) + 1 six (4) + fifty (10) + SR 135 (4)
    assert points(bat(54, 40, fours=6, sixes=1)) == 84


def test_century_with_fast_strike_rate():
    # 100 runs + century (30) + SR 166.7 (8)
    assert points(bat(100, 60)) == 138


def test_first_ball_duck():
    assert points(bat(0, 1)) == -5


def test_short_duck():
    assert points(bat(0, 3)) == -2


def test_long_duck():
    assert points(bat(0, 5)) == -8


def test_not_out_without_scoring_is_not_a_duck():
    assert points(bat(0, 3, dismissal="no")) == 5


def test_slow_strike_rate_penalty():
    # 10 runs, SR 40 (-4)
    assert points(bat(10, 25)) == 6


def test_strike_rate_needs_ten_balls():
    assert points(bat(2, 9)) == 2


@pytest.mark.parametrize("text", ["no", "not out", "rtno", "rtno (A Player)", "NO"])
def test_not_out_variants_get_bonus(text):
    assert points(bat(4, 5, dismissal=text)) == 9


def test_run_out_is_out():
    assert points(bat(4, 5, dismissal="ro (A Fielder)")) == 4


# --- Bowling ---

def test_three_wickets_and_tight_economy():
    # 3 wkts (60) + haul (10) + 8 dots (8) + econ 3.82 over 3.4 overs (10)
    p = perf(bowling_overs=3.4, bowling_runs=14, bowling_wickets=3, bowling_dotballs=8)
    assert points(p) == 88


def test_five_wicket_haul():
    # 5 wkts (100) + haul (20) + econ 5.0 (6)
    assert points(perf(bowling_overs=6, bowling_runs=30, bowling_wickets=5)) == 126


def test_economy_needs_two_overs():
    # 1.5 overs is 11 balls: no economy points
    assert points(perf(bowling_overs=1.5, bowling_runs=20, bowling_wickets=1)) == 20


def test_expensive_bowling_penalty():
    # 5 dots (5) + econ 10.0 (-6)
    assert points(perf(bowling_overs=4, bowling_runs=40, bowling_dotballs=5)) == -1


def test_middle_economy_band():
    # econ 5.5 -> +3
    assert points(perf(bowling_overs=4, bowling_runs=22)) == 3


def test_ordinary_economy_scores_nothing():
    # econ 7.0 -> 0
    assert points(perf(bowling_overs=4, bowling_runs=28)) == 0


# --- Fielding ---

def test_fielding():
    # 2 catches (20) + 1 stumping (15) + 1 run out (10)
    p = perf(fielding_catches=2, fielding_stumpings=1, fielding_runouts=1)
    assert points(p) == 45


def test_all_round_game_adds_up():
    p = perf(batting_runs=30, batting_balls=20, dismissal_text="c Fielder b Bowler",
             bowling_overs=4, bowling_runs=15, bowling_wickets=2, fielding_catches=1)
    # bat: 30 + SR 150 (8) = 38; bowl: 40 + econ 3.75 (10) = 50; field: 10
    assert points(p) == 98


# --- Costs ---

def test_scale_costs_spreads_between_min_and_max():
    assert scale_costs({1: 0, 2: 50, 3: 100}) == {1: 6.0, 2: 10.5, 3: 15.0}


def test_scale_costs_all_equal():
    assert scale_costs({1: 20, 2: 20}) == {1: 6.0, 2: 6.0}


def test_scale_costs_empty():
    assert scale_costs({}) == {}


# --- Database ---

def _seed(db):
    """Star: 74 pts in 3 matches of 2025. Steady: 20 a match in 3 matches.
    Newcomer: one 2025 match. Everyone has a 2024 match worth 6 pts."""
    db.add_all([
        Player(name="Star", external_id=1),
        Player(name="Steady", external_id=2),
        Player(name="Newcomer", external_id=3),
        Match(id=1, result_id=1, match_date=date(2024, 6, 1), season="2024"),
    ] + [
        Match(id=10 + i, result_id=100 + i, match_date=date(2025, 5, 1 + 7 * i), season="2025")
        for i in range(3)
    ])
    db.commit()
    rows = []
    for pid in (1, 2, 3):
        rows.append(PlayerPerformance(match_id=1, player_id=pid, batting_runs=6, batting_balls=6, dismissal_text="b X"))
    for i in range(3):
        rows.append(PlayerPerformance(match_id=10 + i, player_id=1, batting_runs=60, batting_balls=60, dismissal_text="b X"))
        rows.append(PlayerPerformance(match_id=10 + i, player_id=2, batting_runs=20, batting_balls=30, dismissal_text="b X"))
    rows.append(PlayerPerformance(match_id=10, player_id=3, batting_runs=99, batting_balls=50, dismissal_text="b X"))
    db.add_all(rows)
    db.commit()


def _players(db):
    return [db.query(Player).filter_by(external_id=i).one() for i in (1, 2, 3)]


def test_latest_season(db):
    _seed(db)
    assert latest_season(db) == "2025"


def test_recalculate_counts_only_one_season(db):
    _seed(db)
    assert recalculate_player_stats(db) == 3        # defaults to 2025
    star, steady, newcomer = _players(db)
    assert star.total_points == 3 * 74              # 60 + fifty 10 + SR 100 4
    assert steady.total_points == 3 * 20
    assert newcomer.total_points == 99 + 10 + 8     # 99 + fifty + SR 198
    assert "2025-05-01: 74 pts" in star.points_breakdown

    recalculate_player_stats(db, season="2024")
    assert _players(db)[0].total_points == 6


def test_recalculate_leaves_prices_alone(db):
    _seed(db)
    _players(db)[0].cost = 9.9
    db.commit()
    recalculate_player_stats(db)
    assert _players(db)[0].cost == 9.9


def test_set_prices_from_a_season(db):
    _seed(db)
    result = set_prices(db, "2025")
    star, steady, newcomer = _players(db)
    assert star.cost == 15.0 and steady.cost == 6.0
    # Only one 2025 match: priced as a new player despite a big score
    assert newcomer.cost == NEW_PLAYER_COST
    assert result["priced_on_form"] == 2


def test_set_prices_with_no_data_gives_everyone_new_player_price(db):
    _seed(db)
    set_prices(db, "1999")
    assert {p.cost for p in _players(db)} == {NEW_PLAYER_COST}


def test_player_leaderboard_matches_stored_totals(db):
    _seed(db)
    recalculate_player_stats(db)
    board = player_leaderboard(db)

    assert [e["player"] for e in board] == ["Star", "Newcomer", "Steady"]
    for entry in board:
        stored = db.query(Player).filter_by(name=entry["player"]).one().total_points
        assert entry["points"] == stored == sum(m["points"] for m in entry["matches"])


# --- Pairs (softball) cricket ---

from app.scoring import looks_like_pairs, score_performance, backfill_pairs  # noqa: E402


def test_pairs_batting_is_runs_and_boundaries_only():
    # Retired after their overs on 0 from 12 balls: no duck, no slow strike-rate penalty.
    assert score_performance(perf(batting_runs=0, batting_balls=12, dismissal_text="rtn"), pairs=True).points == 0
    # Negative runs (lost for being out) count against the batter.
    assert score_performance(perf(batting_runs=-7, batting_balls=11, dismissal_text="rtn"), pairs=True).points == -7
    # Last pair not out: no not-out bonus; fast scoring: no strike-rate bonus.
    s = score_performance(perf(batting_runs=20, batting_balls=12, batting_fours=3, dismissal_text="no"), pairs=True)
    assert s.points == 20 + 3 * 2


def test_pairs_bowling_and_fielding_score_as_normal():
    p = perf(bowling_overs=3, bowling_runs=10, bowling_wickets=2, bowling_dotballs=9, fielding_catches=1)
    assert score_performance(p, pairs=True).points == score_performance(p, pairs=False).points


def test_retired_in_a_normal_match_is_not_out():
    s = score_performance(perf(batting_runs=0, batting_balls=6, dismissal_text="rtn"), pairs=False)
    assert all("duck" not in d for d in s.details)


def test_pairs_is_taken_from_the_match():
    m = Match(id=1, result_id=1, match_date=date(2026, 5, 1), is_pairs=True)
    p = perf(batting_runs=0, batting_balls=12, dismissal_text="rtn")
    p.match = m
    assert score_performance(p).points == 0


@pytest.mark.parametrize("batting,expected", [
    ([("rtn", 3)] * 14 + [("no", 5)] * 4, True),                 # typical pairs innings
    ([("no", 4), ("no", -3)] + [("dnb", None)] * 9, True),       # negative runs
    ([("no", 40)] * 20, True),                                   # many batters, nobody out
    ([("b Smith", 10), ("rtn", 3)] * 6, False),                  # real dismissals
    ([("no", 60), ("no", 45)] + [("dnb", None)] * 9, False),      # normal match, no wickets
    ([], False),
])
def test_looks_like_pairs(batting, expected):
    assert looks_like_pairs(batting) is expected


def test_backfill_marks_only_unknown_matches(db):
    db.add_all([Match(id=1, result_id=1, match_date=date(2025, 5, 1)),
                Match(id=2, result_id=2, match_date=date(2025, 5, 1)),
                Match(id=3, result_id=3, match_date=date(2025, 5, 1), is_pairs=False)])
    db.add(Player(id=1, name="A", external_id=11))
    db.flush()
    for i in range(8):
        db.add(PlayerPerformance(match_id=1, player_id=11 if i == 0 else None, dismissal_text="rtn", batting_runs=2))
        db.add(PlayerPerformance(match_id=3, player_id=None, dismissal_text="rtn", batting_runs=2))
    db.add(PlayerPerformance(match_id=2, player_id=None, dismissal_text="c X b Y", batting_runs=20))
    db.commit()
    assert backfill_pairs(db.get_bind()) == 2
    db.expire_all()
    assert [db.get(Match, i).is_pairs for i in (1, 2, 3)] == [True, False, False]


def test_leaderboard_keeps_players_with_the_same_name_apart(db):
    from app.scoring import player_leaderboard
    db.add_all([Player(id=1, name="K Hall", external_id=101, team="Crosby CC 1st XI"),
                Player(id=2, name="K Hall", external_id=102, team="Peel CC 1st XI"),
                Match(id=1, result_id=1, match_date=date(2026, 5, 1), season="2026")])
    db.add_all([PlayerPerformance(match_id=1, player_id=101, batting_runs=30, batting_balls=30, dismissal_text="b X"),
                PlayerPerformance(match_id=1, player_id=102, batting_runs=5, batting_balls=5, dismissal_text="b X")])
    db.commit()
    board = player_leaderboard(db, "2026")
    assert [(e["id"], e["player"]) for e in board] == [(1, "K Hall"), (2, "K Hall")]


def _p(id, name, full=None, team=None):
    return Player(id=id, name=name, full_name=full, team=team, external_id=1000 + id)


def test_display_names_only_change_for_shared_names():
    from app.scoring import display_names
    names = display_names([
        _p(1, "K Hall", "Kieran Hall", "Crosby CC, Isle of Man 1st XI"),
        _p(2, "K Hall", "Keith Hall", "Crosby CC, Isle of Man 1st XI"),
        _p(3, "J Smith", "John Smith"),
    ])
    assert names == {1: "Kieran Hall", 2: "Keith Hall", 3: "J Smith"}


def test_display_names_fall_back_to_side_then_numbers():
    from app.scoring import display_names
    names = display_names([
        _p(1, "K Hall", None, "Crosby CC, Isle of Man 1st XI"),
        _p(2, "K Hall", None, "Peel CC, Isle of Man 2nd XI"),
        _p(3, "A Bee", "Alex Bee", "Peel CC, Isle of Man 1st XI"),
        _p(4, "A Bee", "Alex Bee", "Peel CC, Isle of Man 1st XI"),   # same full name and side
    ])
    assert names[1] == "K Hall (Crosby CC 1st XI)" and names[2] == "K Hall (Peel CC 2nd XI)"
    assert {names[3], names[4]} == {"A Bee (Peel CC 1st XI) 1", "A Bee (Peel CC 1st XI) 2"}


def test_recalculating_refreshes_display_names(db):
    db.add_all([_p(1, "K Hall", "Kieran Hall"), _p(2, "K Hall", "Keith Hall")])
    db.commit()
    recalculate_player_stats(db)
    db.expire_all()
    assert sorted(p.display_name for p in db.query(Player)) == ["Keith Hall", "Kieran Hall"]


# --- Women's and junior tags, prices set by hand ---

from app.scoring import (grade_kind, refresh_player_tags, set_manual_price,  # noqa: E402
                         MANUAL_PRICE_MAX)


@pytest.mark.parametrize("grade, kind", [
    ("Women's Division", "womens"), ("Womens Division 1", "womens"), ("Girls U13", "womens"),
    ("Under 11", "junior"), ("Under 15 B", "junior"), ("U13 Hardball", "junior"),
    ("Midweek Premier", None), ("T20 Weekend Division Three", None), ("Blincoe Cup", None), (None, None),
])
def test_grade_kind(grade, kind):
    assert grade_kind(grade) == kind


def _played(db, pid, match_id, season, grade):
    db.add(Match(id=match_id, result_id=match_id, match_date=date(int(season), 6, 1),
                 season=season, grade=grade))
    db.add(PlayerPerformance(match_id=match_id, player_id=pid, batting_runs=1))
    db.commit()


def test_tags_come_from_latest_season(db):
    db.add_all([Player(id=1, name="A", external_id=11), Player(id=2, name="B", external_id=12),
                Player(id=3, name="C", external_id=13, is_junior=True)])
    db.commit()
    _played(db, 11, 1, "2026", "Women's Division")
    _played(db, 11, 2, "2026", "Midweek Division One")    # plays both: still a women's player
    _played(db, 12, 3, "2025", "Under 15")
    _played(db, 12, 4, "2026", "Midweek Premier")          # moved up: no longer a junior
    refresh_player_tags(db.get_bind())
    db.expire_all()
    a, b, c = (db.get(Player, i) for i in (1, 2, 3))
    assert (a.is_womens, a.is_junior) == (True, False)
    assert (b.is_womens, b.is_junior) == (False, False)
    assert c.is_junior                                      # no matches: left as it was


def test_manual_price_survives_set_prices(db):
    _seed(db)
    star, steady, newcomer = _players(db)
    set_manual_price(db, newcomer, 12.34)
    assert newcomer.cost == 12.3 and newcomer.price_manual
    result = set_prices(db, "2025")
    assert newcomer.cost == 12.3 and result["kept_manual"] == 1
    set_manual_price(db, newcomer, None)                    # back to automatic
    set_prices(db, "2025")
    assert newcomer.cost == NEW_PLAYER_COST and not newcomer.price_manual


@pytest.mark.parametrize("price", [0.0, -5.0, MANUAL_PRICE_MAX + 0.1, float("inf")])
def test_manual_price_out_of_range(db, price):
    _seed(db)
    player = _players(db)[0]
    before = player.cost
    with pytest.raises(ValueError):
        set_manual_price(db, player, price)
    assert player.cost == before and not player.price_manual


# --- Roles ---

from app.scoring import player_roles  # noqa: E402


def _innings(db, pid, mid, runs=0, overs=0.0, wickets=0, pairs=False, conceded=None):
    if not db.query(Player).filter_by(external_id=pid).first():
        db.add(Player(name=f"P{pid}", external_id=pid))
    if db.get(Match, mid) is None:
        db.add(Match(id=mid, result_id=mid, match_date=date(2026, 5, 1 + mid % 28), season="2026",
                     grade="Midweek Division One", is_pairs=pairs))
    db.add(PlayerPerformance(match_id=mid, player_id=pid, batting_runs=runs, batting_balls=max(runs, 1),
                             dismissal_text="b X", bowling_overs=overs or None,
                             bowling_runs=(conceded if conceded is not None else int(overs * 6)) if overs else None,
                             bowling_wickets=wickets if overs else None))
    db.commit()


def test_roles(db):
    for m in range(1, 5):
        _innings(db, 1, m, runs=40)                              # never bowls
        _innings(db, 2, m, runs=2, overs=4, wickets=2)           # bowls, bats a little
        _innings(db, 3, m, runs=35, overs=4, wickets=2)          # does both
        _innings(db, 4, m, runs=30, overs=1 if m == 1 else 0)    # bowled once in 4: a batter
    roles = player_roles(db)
    assert (roles[1], roles[2], roles[3], roles[4]) == ("batter", "bowler", "allrounder", "batter")


def test_roles_ignore_pairs_unless_thats_all_they_play(db):
    for m in range(1, 4):
        _innings(db, 1, m, runs=40)                              # a batter in normal cricket...
        _innings(db, 1, 10 + m, runs=5, overs=2, wickets=3, pairs=True)   # ...who bowls in softball
        _innings(db, 2, 10 + m, runs=5, overs=2, wickets=3, pairs=True)   # only plays softball
    roles = player_roles(db)
    assert roles[1] == "batter" and roles[2] == "bowler"


def test_roles_are_stored(db):
    for m in range(1, 4):
        _innings(db, 11, m, runs=1, overs=4, wickets=3)
    refresh_player_tags(db.get_bind())
    db.expire_all()
    assert db.query(Player).filter_by(external_id=11).one().role == "bowler"
