import json
from pathlib import Path

import pytest

from app.load_matches_shared_token import parse_performances
from app.scoring import _dismissal_kind

FIXTURE = Path(__file__).parent / "fixtures" / "match_sample.json"


@pytest.fixture(scope="module")
def match_json():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def perfs(match_json):
    return parse_performances(match_json)


def test_one_entry_per_player(match_json, perfs):
    members = {m["player_id"] for t in match_json["MatchTeams"] for m in t["TeamMembers"]}
    assert set(perfs) == members


def test_team_comes_from_batting_card(match_json, perfs):
    for team in match_json["MatchTeams"]:
        for member in team["TeamMembers"]:
            assert perfs[member["player_id"]]["team_name"] == team["team_name"]


def test_keeper_catches_and_stumpings_are_counted(perfs):
    keeper = [p for p in perfs.values() if p["fielding_stumpings"]]
    assert len(keeper) == 1
    assert keeper[0]["fielding_catches"] == 2  # both were catches_wk


def test_fielding_matches_dismissals(perfs):
    caught = sum(1 for p in perfs.values() if (p["dismissal_text"] or "").startswith("c "))
    stumped = sum(1 for p in perfs.values() if (p["dismissal_text"] or "").startswith("st "))
    assert sum(p["fielding_catches"] for p in perfs.values()) == caught
    assert sum(p["fielding_stumpings"] for p in perfs.values()) == stumped


def test_bowler_wickets_match_dismissals(perfs):
    outs = sum(1 for p in perfs.values() if _dismissal_kind(p["dismissal_text"]) == "out")
    assert sum(p["bowling_wickets"] for p in perfs.values()) == outs


def test_overs_kept_in_cricket_notation(match_json, perfs):
    for team in match_json["MatchTeams"]:
        for innings in team["Innings"]:
            for row in innings["PlayerPerfs"]:
                if row["__type"].startswith("Bowling"):
                    assert perfs[row["player_id"]]["bowling_overs"] == row["overs"]


def test_did_not_bat_has_no_batting_numbers(perfs):
    for p in perfs.values():
        if p["dismissal_text"] == "dnb":
            assert p["batting_runs"] == p["batting_balls"] == 0
