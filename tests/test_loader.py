import json
from pathlib import Path

import pytest

from app.loader import parse_performances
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


# --- Loading a season (with a fake results site) ---

import copy  # noqa: E402

from app import loader  # noqa: E402
from app.models import Match, Player, PlayerPerformance  # noqa: E402


class FakeClient:
    """Stands in for the results site: result id N maps to match id N."""

    def __init__(self, scorecards, reject_after=None, broken=()):
        self.scorecards = scorecards          # {result_id: scorecard json}
        self.reject_after = reject_after      # raise TokenRejected after this many scorecards
        self.broken = set(broken)
        self.fetched = []

    def result_ids(self, season_id):
        return sorted(self.scorecards)

    def match_id(self, result_id):
        return result_id

    def scorecard(self, match_id):
        if self.reject_after is not None and len(self.fetched) >= self.reject_after:
            raise loader.TokenRejected("token expired")
        self.fetched.append(match_id)
        if match_id in self.broken:
            raise ValueError("bad scorecard")
        return self.scorecards[match_id]


def _cards(match_json, ids):
    cards = {}
    for i in ids:
        card = copy.deepcopy(match_json)
        card["match_id"] = i
        cards[i] = card
    return cards


def _load(db, client, tmp_path, **kw):
    return loader.load_season(db, client, 258, cache_dir=tmp_path, delay=0, log=lambda *_: None, **kw)


def test_load_season_saves_matches_and_caches(db, match_json, tmp_path):
    summary = _load(db, FakeClient(_cards(match_json, [1, 2])), tmp_path)
    assert (summary.found, summary.loaded, summary.skipped) == (2, 2, 0)
    assert db.query(Match).count() == 2
    assert db.query(Player).count() == 22
    assert db.query(PlayerPerformance).count() == 44
    assert summary.seasons == {match_json["season_name"]}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["1.json", "2.json"]


def test_second_run_only_fetches_new_results(db, match_json, tmp_path):
    _load(db, FakeClient(_cards(match_json, [1, 2])), tmp_path)
    client = FakeClient(_cards(match_json, [1, 2, 3]))
    summary = _load(db, client, tmp_path)
    assert client.fetched == [3]
    assert (summary.loaded, summary.skipped) == (1, 2)


def test_refresh_refetches_and_updates(db, match_json, tmp_path):
    _load(db, FakeClient(_cards(match_json, [1])), tmp_path)
    cards = _cards(match_json, [1])
    batter = next(p for p in cards[1]["MatchTeams"][0]["Innings"][0]["PlayerPerfs"]
                  if p["__type"].startswith("Batting") and p["runs"])
    batter["runs"] += 100   # a scorecard correction
    client = FakeClient(cards)
    _load(db, client, tmp_path, refresh=True)
    assert client.fetched == [1]
    perf = db.query(PlayerPerformance).filter_by(match_id=1, player_id=batter["player_id"]).one()
    assert perf.batting_runs == batter["runs"]
    assert db.query(PlayerPerformance).count() == 22   # updated, not duplicated


def test_expired_token_stops_the_run_but_keeps_earlier_matches(db, match_json, tmp_path):
    with pytest.raises(loader.TokenRejected):
        _load(db, FakeClient(_cards(match_json, [1, 2, 3]), reject_after=1), tmp_path)
    assert [m.id for m in db.query(Match)] == [1]


def test_one_bad_scorecard_does_not_stop_the_run(db, match_json, tmp_path):
    summary = _load(db, FakeClient(_cards(match_json, [1, 2, 3]), broken=[2]), tmp_path)
    assert summary.failed == [2] and summary.loaded == 2
    assert sorted(m.id for m in db.query(Match)) == [1, 3]


def test_player_team_follows_latest_match(db, match_json, tmp_path):
    _load(db, FakeClient(_cards(match_json, [1])), tmp_path)
    cards = _cards(match_json, [2])
    team = cards[2]["MatchTeams"][0]
    team["team_name"] = "New Club"
    _load(db, FakeClient(cards), tmp_path)
    moved = team["TeamMembers"][0]["player_id"]
    assert db.query(Player).filter_by(external_id=moved).one().team == "New Club"


def test_offline_reprocesses_cached_scorecards(db, match_json, tmp_path):
    _load(db, FakeClient(_cards(match_json, [1, 2])), tmp_path)
    db.query(PlayerPerformance).delete()
    db.commit()
    summary = loader.load_from_cache(db, tmp_path, log=lambda *_: None)
    assert summary.loaded == 2
    assert db.query(PlayerPerformance).count() == 44


class _Response:
    def __init__(self, status):
        self.status_code = status

    def raise_for_status(self):
        raise AssertionError("should not get here")


@pytest.mark.parametrize("status", [401, 403])
def test_client_turns_auth_errors_into_token_rejected(monkeypatch, status):
    client = loader.ResultsClient("old-token")
    monkeypatch.setattr(client.session, "get", lambda *a, **kw: _Response(status))
    with pytest.raises(loader.TokenRejected, match="fresh"):
        client.match_id(123)


def test_main_without_token_exits_cleanly(monkeypatch, capsys):
    monkeypatch.setattr(loader, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.setattr(loader, "init_db", lambda: None)
    monkeypatch.delenv("PLAY_CRICKET_API_TOKEN", raising=False)
    assert loader.main(["--season-id", "258"]) == 2
    assert "PLAY_CRICKET_API_TOKEN" in capsys.readouterr().out


# --- Pasting a scorecard from the browser ---

def _paste(db, match_json, tmp_path, result="https://crosbyiom.play-cricket.com/website/results/7668878", text=None):
    return loader.import_pasted_scorecard(db, text if text is not None else json.dumps(match_json),
                                          result, cache_dir=tmp_path)


def test_paste_saves_match_and_updates_points(db, match_json, tmp_path):
    r = _paste(db, match_json, tmp_path)
    assert (r["result_id"], r["match_id"], r["players"], r["updated"]) == (7668878, 1, 22, False)
    assert db.get(Match, 1).result_id == 7668878
    assert (tmp_path / "7668878.json").exists()
    assert db.query(Player).filter(Player.total_points != 0).count() > 0


def test_pasting_again_updates_not_duplicates(db, match_json, tmp_path):
    _paste(db, match_json, tmp_path)
    r = _paste(db, match_json, tmp_path, result="7668878")
    assert r["updated"] is True
    assert db.query(PlayerPerformance).count() == 22


@pytest.mark.parametrize("ref", ["7668878", " https://x.play-cricket.com/website/results/7668878?tab=1 "])
def test_result_ref_formats(ref):
    assert loader.parse_result_ref(ref) == 7668878


@pytest.mark.parametrize("ref", ["", "abc", "https://example.com/teams/12"])
def test_bad_result_ref(ref):
    with pytest.raises(loader.ScorecardError):
        loader.parse_result_ref(ref)


@pytest.mark.parametrize("text,message", [
    ("not json", "not valid"),
    ("[1, 2]", "not a scorecard"),
    ('{"object_id1": 123}', "match-number lookup"),
    ('{"match_id": 5}', "full scorecard"),
])
def test_wrong_paste_gives_a_helpful_error(db, match_json, tmp_path, text, message):
    with pytest.raises(loader.ScorecardError, match=message):
        _paste(db, match_json, tmp_path, text=text)
    assert db.query(Match).count() == 0


def test_result_id_clash_is_refused(db, match_json, tmp_path):
    _paste(db, match_json, tmp_path)
    other = copy.deepcopy(match_json)
    other["match_id"] = 2
    with pytest.raises(loader.ScorecardError, match="different match"):
        _paste(db, other, tmp_path)


def test_ad_hoc_players_are_left_out(db, match_json, tmp_path):
    card = copy.deepcopy(match_json)
    team = card["MatchTeams"][1]
    team["TeamMembers"].append({"player_id": -101, "player_name3": "A Guest"})
    team["Innings"][0]["PlayerPerfs"].append({
        "__type": "Batting:http://api.resultsvault.com", "player_id": -101,
        "runs": 12, "balls": 10, "fours": 1, "sixes": 0, "dismissal_text": "b Bowler",
    })
    _paste(db, card, tmp_path)
    assert db.query(Player).filter(Player.external_id < 0).count() == 0
    assert db.query(PlayerPerformance).filter(PlayerPerformance.player_id < 0).count() == 0
    assert db.query(PlayerPerformance).count() == 22


# --- Result number taken from the scorecard itself ---

def _numbered(match_json, result_id=7668878, match_id=1):
    data = copy.deepcopy(match_json)
    data["external_match_id"] = result_id
    data["match_id"] = match_id
    return data


def test_paste_without_link_uses_the_scorecards_own_result_number(db, match_json, tmp_path):
    r = loader.import_pasted_scorecard(db, json.dumps(_numbered(match_json)), "", cache_dir=tmp_path)
    assert r["result_id"] == 7668878


def test_paste_without_link_or_number_asks_for_the_link(db, match_json, tmp_path):
    with pytest.raises(loader.ScorecardError, match="link"):
        loader.import_pasted_scorecard(db, json.dumps(match_json), "", cache_dir=tmp_path)


def test_link_and_scorecard_for_different_games_is_refused(db, match_json, tmp_path):
    with pytest.raises(loader.ScorecardError, match="same game"):
        loader.import_pasted_scorecard(db, json.dumps(_numbered(match_json)), "1234", cache_dir=tmp_path)
    assert db.query(Match).count() == 0


# --- HAR upload ---

def _entry(url, body, base64_body=False):
    import base64
    content = {"size": len(body), "mimeType": "application/json"}
    if base64_body:
        content.update(text=base64.b64encode(body.encode()).decode(), encoding="base64")
    else:
        content["text"] = body
    return {"request": {"method": "GET", "url": url,
                        "headers": [{"name": "X-Secret-Header", "value": "do-not-keep"}]},
            "response": {"status": 200, "content": content}}


def _har(*entries):
    return json.dumps({"log": {"version": "1.2", "entries": list(entries)}}, indent=2).encode()


SC_URL = "https://api.resultsvault.co.uk/rv/130000/matches/{}/?apiid=1003&strmflg=3"


def test_har_import_saves_every_scorecard_once(db, match_json, tmp_path):
    a, b = _numbered(match_json, 7668878, 1), _numbered(match_json, 7668879, 2)
    raw = _har(
        _entry("https://crosbyiom.play-cricket.com/website/results/7668878", "<html>page</html>"),
        _entry("https://api.resultsvault.co.uk/rv/mappings/4/12/7668878/?apiid=1003", '{"object_id1": 1}'),
        _entry(SC_URL.format(1), json.dumps(a)),
        _entry(SC_URL.format(2), json.dumps(b), base64_body=True),
        _entry(SC_URL.format(1), json.dumps(a)),                 # visited twice
        _entry(SC_URL.format(3), '{"match_id": 3}'),            # partial response
    )
    r = loader.import_har(db, raw, cache_dir=tmp_path)
    assert sorted(m["result_id"] for m in r.saved) == [7668878, 7668879]
    assert r.problems == [] and r.not_scorecards == 1
    assert db.query(Match).count() == 2
    cached = " ".join(f.read_text(encoding="utf-8") for f in tmp_path.iterdir())
    assert "do-not-keep" not in cached            # nothing but the scorecards is kept
    assert db.query(Player).filter(Player.total_points != 0).count() > 0


def test_har_scorecard_without_result_number_is_reported(db, match_json, tmp_path):
    r = loader.import_har(db, _har(_entry(SC_URL.format(1), json.dumps(match_json))), cache_dir=tmp_path)
    assert r.saved == [] and len(r.problems) == 1 and "link" in r.problems[0]


@pytest.mark.parametrize("raw", [b"not a har", b"[1,2,3]", b'{"something": "else"}'])
def test_non_har_file_is_refused(db, tmp_path, raw):
    with pytest.raises(loader.ScorecardError, match="not a HAR file"):
        loader.import_har(db, raw, cache_dir=tmp_path)


def test_har_with_no_scorecards_saves_nothing(db, tmp_path):
    r = loader.import_har(db, _har(_entry("https://example.com/", "hi")), cache_dir=tmp_path)
    assert (r.saved, r.problems, r.not_scorecards) == ([], [], 0)


def _chrome_har(pages, entries):
    """A HAR laid out like Chrome's: pages first, entries tagged with a pageref."""
    return json.dumps({"log": {"version": "1.2", "creator": {"name": "WebInspector"},
                               "pages": [{"startedDateTime": "2026-05-23T10:00:00Z", "id": pid,
                                          "title": f"https://crosbyiom.play-cricket.com/website/results/{rid}",
                                          "pageTimings": {}} for pid, rid in pages],
                               "entries": entries}}, indent=2).encode()


def _tagged(pageref, url, body=None):
    content = {"size": 0, "mimeType": "application/json"}
    if body is not None:
        content["text"] = body
    return {"_initiator": {"type": "script", "stack": {"callFrames": [{"url": "x.js"}] * 30}},
            "pageref": pageref, "request": {"method": "GET", "url": url},
            "response": {"status": 200, "content": content}}


def test_har_reports_results_that_came_without_data(db, match_json, tmp_path):
    a = _numbered(match_json, 7668878, 1)
    raw = _chrome_har(
        [("page_1", 7668878), ("page_2", 7668880), ("page_3", 7668881), ("page_4", 7668878)],
        [_tagged("page_1", SC_URL.format(1), json.dumps(a)),
         _tagged("page_2", SC_URL.format(2)),                 # no data kept
         _tagged("page_3", SC_URL.format(3)),                 # no data kept
         _tagged("page_4", SC_URL.format(1))])                # revisit without data: already saved
    r = loader.import_har(db, raw, cache_dir=tmp_path)
    assert [m["result_id"] for m in r.saved] == [7668878]
    assert r.missing == [7668880, 7668881]


def test_har_page_address_supplies_a_missing_result_number(db, match_json, tmp_path):
    raw = _chrome_har([("page_1", 7668878)], [_tagged("page_1", SC_URL.format(1), json.dumps(match_json))])
    r = loader.import_har(db, raw, cache_dir=tmp_path)
    assert [m["result_id"] for m in r.saved] == [7668878] and r.problems == []


@pytest.mark.parametrize("fmt,expected", [(4, True), (2, False)])
def test_saving_records_pairs_from_the_match_format(db, match_json, tmp_path, fmt, expected):
    data = _numbered(match_json)
    data["match_format_id"] = fmt
    loader.import_pasted_scorecard(db, json.dumps(data), "", cache_dir=tmp_path)
    assert db.get(Match, 1).is_pairs is expected


def test_saving_again_corrects_a_wrong_result_number(db, match_json, tmp_path):
    loader.import_pasted_scorecard(db, json.dumps(match_json), "1", cache_dir=tmp_path)   # typed wrong number
    assert db.get(Match, 1).result_id == 1
    loader.import_har(db, _har(_entry(SC_URL.format(1), json.dumps(_numbered(match_json)))), cache_dir=tmp_path)
    assert db.get(Match, 1).result_id == 7668878


def test_repair_result_ids_from_saved_scorecards(db, match_json, tmp_path):
    good = _numbered(match_json, 7668878, 1)
    db.add(Match(id=1, result_id=1, match_date=__import__("datetime").date(2026, 5, 23)))
    db.commit()
    (tmp_path / "1.json").write_text(json.dumps(good), encoding="utf-8")          # saved under the wrong number
    assert loader.repair_result_ids(db, cache_dir=tmp_path, dry_run=True) == [
        "match 1: result 1 -> 7668878", "rename file 1.json -> 7668878.json"]
    assert db.get(Match, 1).result_id == 1 and (tmp_path / "1.json").exists()   # dry run changed nothing
    loader.repair_result_ids(db, cache_dir=tmp_path)
    db.expire_all()
    assert db.get(Match, 1).result_id == 7668878
    assert sorted(f.name for f in tmp_path.iterdir()) == ["7668878.json"]
    assert loader.repair_result_ids(db, cache_dir=tmp_path) == []                  # nothing left to do


def test_repair_removes_duplicate_files_and_respects_other_matches(db, match_json, tmp_path):
    from datetime import date
    db.add_all([Match(id=1, result_id=1, match_date=date(2026, 5, 23)),
                Match(id=2, result_id=7668878, match_date=date(2026, 5, 23))])
    db.commit()
    (tmp_path / "1.json").write_text(json.dumps(_numbered(match_json, 7668878, 1)), encoding="utf-8")
    (tmp_path / "7668878.json").write_text(json.dumps(_numbered(match_json, 7668878, 1)), encoding="utf-8")
    changes = loader.repair_result_ids(db, cache_dir=tmp_path)
    assert "left alone" in changes[0] and db.get(Match, 1).result_id == 1
    assert "remove duplicate file 1.json" in changes[1]


def test_bowlers_who_did_not_bat_get_their_own_team(match_json):
    data = copy.deepcopy(match_json)
    home, away = data["MatchTeams"]
    # A home bowler appears in the away team's innings and has no batting row.
    member = home["TeamMembers"][0]
    for team in data["MatchTeams"]:
        for inn in team["Innings"]:
            inn["PlayerPerfs"] = [p for p in inn["PlayerPerfs"]
                                  if not (p["player_id"] == member["player_id"] and p["__type"].startswith("Batting"))]
    perfs = parse_performances(data)
    if member["player_id"] in perfs:
        assert perfs[member["player_id"]]["team_name"] == home["team_name"]
    for pid, values in perfs.items():
        own = next(t["team_name"] for t in data["MatchTeams"] if any(m["player_id"] == pid for m in t["TeamMembers"]))
        assert values["team_name"] == own


def test_full_names_are_saved_and_filled_from_saved_scorecards(db, match_json, tmp_path):
    data = _numbered(match_json)
    member = data["MatchTeams"][0]["TeamMembers"][0]
    member["player_name2"] = "  Kieran   Hall "
    loader.import_pasted_scorecard(db, json.dumps(data), "", cache_dir=tmp_path)
    player = db.query(Player).filter_by(external_id=member["player_id"]).one()
    assert player.full_name == "Kieran Hall"
    player.full_name = None
    db.commit()
    assert loader.fill_full_names(db, cache_dir=tmp_path) >= 1
    db.expire_all()
    assert db.query(Player).filter_by(external_id=member["player_id"]).one().full_name == "Kieran Hall"
