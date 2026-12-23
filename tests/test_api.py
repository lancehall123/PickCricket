import re
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import auth, game
from app.clock import get_now
from app.database import get_db
from app.main import app
from app.models import Match, Player, PlayerPerformance, User
from tests.helpers import XI, add_runs, make_players

T0 = datetime(2025, 4, 20, 12, 0)
PASSWORD = "correct horse battery"


class Clock:
    def __init__(self, now):
        self.now = now


@pytest.fixture
def clock():
    return Clock(T0)


@pytest.fixture(autouse=True)
def fresh_throttle():
    auth.login_throttle.reset()


@pytest.fixture
def make_client(db, clock):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_now] = lambda: clock.now
    clients = []

    def _make():
        c = TestClient(app, base_url="https://testserver")
        clients.append(c)
        return c

    yield _make
    app.dependency_overrides.clear()


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def season(db):
    make_players(db)
    return game.generate_gameweeks(db, "2025", date(2025, 4, 28), 3)


def csrf_of(client, page="/login"):
    html = client.get(page).text
    m = re.search(r'name="csrf" value="([^"]+)"', html) or re.search(r'data-csrf="([^"]+)"', html)
    assert m, f"no CSRF token on {page}"
    return m.group(1)


def signup(client, username="sam", password=PASSWORD, **extra):
    data = {"username": username, "display_name": username.title(), "password": password,
            "password2": password, "csrf": csrf_of(client, "/signup"), **extra}
    return client.post("/signup", data=data, follow_redirects=False)


def login(client, username="sam", password=PASSWORD, next=""):
    data = {"username": username, "password": password, "next": next, "csrf": csrf_of(client)}
    return client.post("/login", data=data, follow_redirects=False)


def api_headers(client):
    return {"X-CSRF-Token": csrf_of(client, "/account")}


def create_team(client, name="Ducks", ids=XI, captain=1):
    return client.post("/api/teams", json={"name": name, "player_ids": ids, "captain_id": captain},
                       headers=api_headers(client))


# --- Sign up, sign in, sign out ---

def test_signup_logs_you_in(client, db):
    res = signup(client)
    assert res.status_code == 303 and res.headers["location"] == "/my-team"
    assert client.get("/api/me").json()["username"] == "sam"
    user = db.query(User).one()
    assert user.password_hash.startswith("$argon2") and PASSWORD not in user.password_hash


@pytest.mark.parametrize("username,password,password2,message", [
    ("sam", "short", "short", "at least 10"),
    ("sam", PASSWORD, PASSWORD + "x", "do not match"),
    ("a b", PASSWORD, PASSWORD, "Usernames are"),
])
def test_signup_validation(client, username, password, password2, message):
    data = {"username": username, "password": password, "password2": password2,
            "csrf": csrf_of(client, "/signup")}
    res = client.post("/signup", data=data)
    assert res.status_code == 400 and message in res.text


def test_usernames_are_case_insensitive_and_unique(client, make_client):
    signup(client, "Sam")
    res = signup(make_client(), "SAM")
    assert res.status_code == 400 and "taken" in res.text


def test_signup_code(client, make_client, monkeypatch):
    monkeypatch.setenv("SIGNUP_CODE", "nets-at-six")
    assert "Sign-up code" in client.get("/signup").text
    assert signup(client, signup_code="wrong").status_code == 400
    assert signup(make_client(), signup_code="nets-at-six").status_code == 303


def test_forms_need_csrf(client):
    res = client.post("/signup", data={"username": "sam", "password": PASSWORD, "password2": PASSWORD})
    assert res.status_code == 403


def test_login_and_logout(client, make_client):
    signup(client)
    other = make_client()
    assert login(other, password="wrong password!").status_code == 400
    res = login(other, next="/league")
    assert res.status_code == 303 and res.headers["location"] == "/league"

    other.post("/logout", data={"csrf": csrf_of(other, "/account")})
    assert other.get("/my-team", follow_redirects=False).headers["location"] == "/login?next=/my-team"


@pytest.mark.parametrize("target", ["//evil.example", "https://evil.example", "/\\evil.example"])
def test_login_does_not_redirect_off_site(client, make_client, target):
    signup(client)
    assert login(make_client(), next=target).headers["location"] == "/my-team"


def test_failed_logins_are_throttled(client, make_client):
    signup(client)
    other = make_client()
    for _ in range(5):
        assert login(other, password="wrong password!").status_code == 400
    assert login(other).status_code == 429   # right password, still blocked


def test_change_password(client, make_client):
    signup(client)
    data = {"current": PASSWORD, "new": "a new long password", "new2": "a new long password",
            "csrf": csrf_of(client, "/account")}
    assert client.post("/account/password", data=data, follow_redirects=False).status_code == 303
    assert login(make_client()).status_code == 400
    assert login(make_client(), password="a new long password").status_code == 303


def test_session_cookie_flags(client):
    res = signup(client)
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie


def test_security_headers(client):
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"


# --- Pages ---

def test_public_pages_render(client, season):
    for page in ["/", "/league", "/players", "/login", "/signup"]:
        assert client.get(page).status_code == 200, page


def test_my_team_requires_login(client):
    res = client.get("/my-team", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].startswith("/login")


def test_html_and_api_errors(client):
    page = client.get("/teams/999")
    assert page.status_code == 404 and "Not found" in page.text
    assert client.get("/api/teams/999").json()["detail"] == "Team not found"


def test_my_team_page_does_not_change_costs(client, db):
    signup(client)
    db.add_all([
        Player(name="A", external_id=1, cost=9.5, total_points=40),
        Match(id=10, result_id=100, match_date=date(2025, 5, 1)),
    ])
    db.commit()
    db.add(PlayerPerformance(match_id=10, player_id=1, batting_runs=80, batting_balls=50, dismissal_text="b X"))
    db.commit()
    assert client.get("/my-team").status_code == 200
    db.expire_all()
    assert db.query(Player).one().cost == 9.5


def test_names_are_escaped(client, db, season):
    db.get(Player, 1).name = "</script><script>alert(1)</script>"
    db.commit()
    signup(client)
    create_team(client, name="<b>Bold</b>")
    for page in ["/", "/league", "/my-team"]:
        html = client.get(page).text
        assert "<b>Bold</b>" not in html and "<script>alert(1)" not in html, page


# --- Teams via the API ---

def test_create_team_needs_login_and_csrf(client, season):
    body = {"name": "Ducks", "player_ids": XI, "captain_id": 1}
    assert client.post("/api/teams", json=body).status_code == 401
    signup(client)
    assert client.post("/api/teams", json=body).status_code == 403
    assert create_team(client).status_code == 201
    assert create_team(client).status_code == 400   # one team each


def test_invalid_team_is_rejected_with_reason(client, season):
    signup(client)
    res = create_team(client, ids=XI[:10])
    assert res.status_code == 400 and "exactly 11" in res.json()["detail"]


def test_update_and_rename(client, season):
    signup(client)
    create_team(client)
    res = client.put("/api/teams/me", headers=api_headers(client),
                     json={"name": "Drakes", "player_ids": XI[:10] + [12], "captain_id": 12})
    assert res.status_code == 200 and res.json()["applies_from"]["number"] == 1
    assert "Drakes" in client.get("/my-team").text


def test_bad_update_changes_nothing(client, season):
    signup(client)
    create_team(client)
    res = client.put("/api/teams/me", headers=api_headers(client),
                     json={"name": "", "player_ids": XI, "captain_id": 1})
    assert res.status_code == 400
    assert "Ducks" in client.get("/my-team").text


def test_current_selection_only_visible_to_owner(client, make_client, season):
    signup(client)
    team_id = create_team(client).json()["team_id"]
    assert len(client.get(f"/api/teams/{team_id}").json()["current_selection"]) == 11
    other = make_client()
    signup(other, "alex")
    assert "current_selection" not in other.get(f"/api/teams/{team_id}").json()
    assert "current_selection" not in make_client().get(f"/api/teams/{team_id}").json()


def test_full_week_flow(client, clock, db, season):
    gw1 = season[0]
    signup(client)
    team_id = create_team(client, captain=2).json()["team_id"]
    add_runs(db, 2, 30, date(2025, 4, 30), match_id=1)

    clock.now = gw1.deadline + timedelta(hours=1)
    client.put("/api/teams/me", headers=api_headers(client), json={"player_ids": XI, "captain_id": 3})

    assert client.get(f"/api/teams/{team_id}").json()["total_points"] == 60
    assert client.get("/api/standings").json()["standings"][0]["points"] == 60
    page = client.get(f"/teams/{team_id}").text
    assert "Gameweek 1" in page and "60 pts" in page
    assert "Ducks" in client.get("/league").text


def test_standings_by_season(client, clock, db):
    make_players(db)
    game.generate_gameweeks(db, "2025", date(2025, 4, 28), 1)
    game.generate_gameweeks(db, "2026", date(2026, 4, 27), 1)
    signup(client)
    create_team(client)
    add_runs(db, 1, 10, date(2025, 4, 29), match_id=1)
    clock.now = datetime(2026, 4, 1)

    assert client.get("/api/standings").json()["season"] == "2026"
    old = client.get("/api/standings?season=2025").json()
    assert old["season"] == "2025" and old["standings"][0]["points"] == 20


def test_gameweeks_endpoint(client, clock, season):
    clock.now = season[0].deadline
    body = client.get("/api/gameweeks").json()
    assert body["next_gameweek"]["number"] == 2
    assert [g["locked"] for g in body["gameweeks"]] == [True, False, False]


# --- Admin ---

def _make_admin(db, client, username="boss"):
    signup(client, username)
    db.query(User).filter_by(username=username).one().is_admin = True
    db.commit()


def test_admin_api_with_token(client, db, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret-for-tests")
    headers = {"X-Admin-Token": "s3cret-for-tests"}
    db.add(Player(name="C", external_id=3))
    db.commit()
    assert client.post("/api/admin/recalculate", headers=headers).status_code == 200
    res = client.post("/api/admin/prices", headers=headers, json={"based_on_season": "2025"})
    assert res.status_code == 200 and res.json()["players"] == 1
    res = client.post("/api/admin/gameweeks", headers=headers,
                      json={"season": "2026", "first_day": "2026-04-27", "weeks": 2})
    assert res.status_code == 201 and len(res.json()["created"]) == 2
    assert client.post("/api/admin/recalculate", headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_admin_api_off_without_token(client, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert client.post("/api/admin/recalculate", headers={"X-Admin-Token": ""}).status_code == 403


def test_admin_api_with_admin_session(client, db, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    _make_admin(db, client)
    assert client.post("/api/admin/recalculate").status_code == 403          # no CSRF
    assert client.post("/api/admin/recalculate", headers=api_headers(client)).status_code == 200


def test_non_admin_cannot_use_admin(client, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    signup(client)
    assert client.get("/admin").status_code == 403
    assert client.post("/api/admin/recalculate", headers=api_headers(client)).status_code == 403
    res = client.post("/admin/gameweeks", data={"season": "2026", "first_day": "2026-04-27",
                                                "weeks": 2, "csrf": csrf_of(client, "/account")})
    assert res.status_code == 403


def test_admin_page_forms(client, db):
    _make_admin(db, client)
    assert client.get("/admin").status_code == 200
    token = csrf_of(client, "/admin")
    res = client.post("/admin/gameweeks", data={"season": "2026", "first_day": "2026-04-27",
                                                "weeks": 3, "csrf": token})
    assert res.status_code == 200 and "Created 3 gameweeks" in res.text
    res = client.post("/admin/gameweeks", data={"season": "2026", "first_day": "2026-04-28",
                                                "weeks": 3, "csrf": token})
    assert "must be a Monday" in res.text


def test_admin_scorecard_paste(client, db, tmp_path, monkeypatch):
    import json as _json
    from pathlib import Path
    from app import loader
    monkeypatch.setattr(loader, "CACHE_DIR", tmp_path)
    fixture = (Path(__file__).parent / "fixtures" / "match_sample.json").read_text(encoding="utf-8")
    _make_admin(db, client)
    token = csrf_of(client, "/admin")

    res = client.post("/admin/scorecard", data={"result": "7668878", "scorecard": fixture, "csrf": token})
    assert res.status_code == 200 and "Saved Home CC v Away CC" in res.text
    assert "Latest matches" in res.text and "7668878" in res.text

    res = client.post("/admin/scorecard", data={"result": "7668878", "scorecard": '{"object_id1": 1}', "csrf": token})
    assert "match-number lookup" in res.text


def test_non_admin_cannot_paste_scorecards(client, monkeypatch):
    signup(client)
    res = client.post("/admin/scorecard", data={"result": "1", "scorecard": "{}", "csrf": csrf_of(client, "/account")})
    assert res.status_code == 403


def test_scorecard_message_shows_beside_the_form(client, db, tmp_path, monkeypatch):
    from pathlib import Path
    from app import loader
    monkeypatch.setattr(loader, "CACHE_DIR", tmp_path)
    fixture = (Path(__file__).parent / "fixtures" / "match_sample.json").read_text(encoding="utf-8")
    _make_admin(db, client)
    res = client.post("/admin/scorecard", data={"result": "7668878", "scorecard": fixture,
                                                "csrf": csrf_of(client, "/admin")})
    html = res.text
    form_at = html.index('id="scorecard"')
    message_at = html.index("Saved Home CC v Away CC")
    assert message_at > form_at          # inside the form, where the page scrolls to
    assert html.count("Saved Home CC v Away CC") == 1


def test_rules_page_shows_the_live_scoring_values(client):
    from app import scoring
    html = client.get("/rules").text
    assert "How scoring works" in html
    assert f"+{scoring.WICKET}" in html and f"+{scoring.CATCH}" in html
    example = scoring.score_performance(scoring.PlayerPerformance(
        batting_runs=54, batting_balls=38, batting_fours=6, batting_sixes=1,
        dismissal_text="c Fielder b Bowler", bowling_overs=4, bowling_runs=22,
        bowling_wickets=3, bowling_dotballs=11, fielding_catches=1))
    assert f"<b>{example.points}</b>" in html


def _har_with(scorecard: dict) -> bytes:
    import json
    url = "https://api.resultsvault.co.uk/rv/130000/matches/1/?apiid=1003&strmflg=3"
    return json.dumps({"log": {"entries": [{"request": {"url": url},
                                             "response": {"content": {"text": json.dumps(scorecard)}}}]}}).encode()


def test_admin_har_upload(client, db, tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from app import loader
    monkeypatch.setattr(loader, "CACHE_DIR", tmp_path)
    data = json.loads((Path(__file__).parent / "fixtures" / "match_sample.json").read_text(encoding="utf-8"))
    data["external_match_id"] = 7668878
    _make_admin(db, client)
    res = client.post("/admin/har", data={"csrf": csrf_of(client, "/admin")},
                      files={"har": ("results.har", _har_with(data), "application/json")})
    assert res.status_code == 200 and "Saved 1 match (1 new, 0 updated)" in res.text
    assert "7668878" in res.text
    res = client.post("/admin/har", data={"csrf": csrf_of(client, "/admin")},
                      files={"har": ("notes.txt", b"hello", "text/plain")})
    assert "not a HAR file" in res.text


def test_non_admin_cannot_upload_har(client):
    signup(client)
    res = client.post("/admin/har", data={"csrf": csrf_of(client, "/account")},
                      files={"har": ("x.har", b"{}", "application/json")})
    assert res.status_code == 403


def test_admin_paste_without_link(client, db, tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from app import loader
    monkeypatch.setattr(loader, "CACHE_DIR", tmp_path)
    data = json.loads((Path(__file__).parent / "fixtures" / "match_sample.json").read_text(encoding="utf-8"))
    data["external_match_id"] = 7668878
    _make_admin(db, client)
    res = client.post("/admin/scorecard", data={"result": "", "scorecard": json.dumps(data),
                                                "csrf": csrf_of(client, "/admin")})
    assert "Saved Home CC v Away CC" in res.text


def test_admin_har_upload_lists_results_without_data(client, db, tmp_path, monkeypatch):
    import json
    from app import loader
    monkeypatch.setattr(loader, "CACHE_DIR", tmp_path)
    url = "https://api.resultsvault.co.uk/rv/130000/matches/9/?apiid=1003"
    raw = json.dumps({"log": {
        "pages": [{"id": "page_1", "title": "https://crosbyiom.play-cricket.com/website/results/7700001"}],
        "entries": [{"pageref": "page_1", "request": {"url": url}, "response": {"content": {"size": 0}}}]}}).encode()
    _make_admin(db, client)
    res = client.post("/admin/har", data={"csrf": csrf_of(client, "/admin")},
                      files={"har": ("r.har", raw, "application/json")})
    assert "1 scorecard was in the file without its data (results 7700001)" in res.text
    assert "Disable cache" in res.text


def test_rules_page_explains_pairs(client):
    assert "Pairs (softball) matches" in client.get("/rules").text


def _player_with_matches(db):
    from datetime import date as d
    db.add(Player(id=50, name="A Allrounder", external_id=5050, team="Crosby CC, Isle of Man 1st XI", cost=9.5))
    db.add_all([
        Match(id=500, result_id=9500, match_date=d(2026, 5, 20), home_team="Crosby CC, Isle of Man 1st XI",
              away_team="Peel CC, Isle of Man 1st XI", grade="Midweek Premier", season="2026", is_pairs=False),
        Match(id=501, result_id=9501, match_date=d(2026, 5, 23), home_team="Peel CC, Isle of Man Womens 1st XI",
              away_team="Crosby CC, Isle of Man Womens 1st XI", grade="Women's Division", season="2026", is_pairs=True),
        Match(id=502, result_id=9502, match_date=d(2025, 6, 1), home_team="X CC", away_team="Y CC",
              grade="Midweek Premier", season="2025", is_pairs=False),
    ])
    db.add_all([
        PlayerPerformance(match_id=500, player_id=5050, team_name="Crosby CC, Isle of Man 1st XI",
                          batting_runs=54, batting_balls=38, batting_fours=6, batting_sixes=1, dismissal_text="c X b Y",
                          bowling_overs=4, bowling_runs=22, bowling_wickets=3, bowling_dotballs=11, fielding_catches=1),
        PlayerPerformance(match_id=501, player_id=5050, team_name="Crosby CC, Isle of Man Womens 1st XI",
                          batting_runs=0, batting_balls=12, dismissal_text="rtn"),
        PlayerPerformance(match_id=502, player_id=5050, team_name="X CC", batting_runs=10, batting_balls=10,
                          dismissal_text="b Z"),
    ])
    db.commit()


def test_player_page_breaks_down_points(client, db):
    _player_with_matches(db)
    html = client.get("/players/50").text
    assert "A Allrounder" in html and "Crosby CC · 1st XI" in html
    assert "<b>178</b>" in html                      # 2026 total: 178 + 0
    assert "Crosby CC 1st XI v Peel CC 1st XI" in html and "Pairs" in html
    assert "3 wickets" in html and "+60" in html and "(+20 each)" not in html
    assert "Played, but didn" in html                # the pairs 0 off 12: no duck penalty
    assert 'href="?season=2025"' in html
    assert "<b>14</b>" in client.get("/players/50?season=2025").text   # 10 runs + strike rate 100 (+4)


def test_player_page_404(client):
    assert client.get("/players/9999").status_code == 404


def test_player_api_includes_breakdown(client, db):
    _player_with_matches(db)
    body = client.get("/api/players/50?season=2026").json()
    assert body["seasons"] == ["2026", "2025"] and body["total"] == 178 and body["played"] == 2
    assert body["by_section"]["Bowling"] > 0
    first = body["matches"][0]
    assert first["date"] == "2026-05-23" and first["pairs"] is True


def test_players_with_the_same_name_are_told_apart_on_pages(client, db):
    from app.scoring import refresh_display_names
    db.add_all([Player(id=71, name="K Hall", full_name="Kieran Hall", external_id=7101, team="Crosby CC 1st XI"),
                Player(id=72, name="K Hall", full_name="Keith Hall", external_id=7102, team="Crosby CC 1st XI")])
    db.commit()
    refresh_display_names(db.get_bind())
    db.expire_all()
    names = {p["id"]: p["name"] for p in client.get("/api/players").json()["players"]}
    assert names[71] == "Kieran Hall" and names[72] == "Keith Hall"
    assert "<h1>Keith Hall</h1>" in client.get("/players/72").text


# --- Admin price box and team-rule data ---

def test_admin_can_set_a_price_on_the_player_page(client, db):
    _player_with_matches(db)
    _make_admin(db, client)
    page = client.get("/players/50").text
    assert 'action="/admin/players/50/price"' in page
    token = csrf_of(client, "/players/50")
    res = client.post("/admin/players/50/price", data={"price": "11.25", "action": "set", "csrf": token},
                      follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/players/50"
    db.expire_all()
    player = db.get(Player, 50)
    assert player.cost == 11.2 and player.price_manual
    assert "A Allrounder now costs 11.2" in client.get("/players/50").text
    assert "A Allrounder" in client.get("/admin").text       # listed under prices set by hand

    client.post("/admin/players/50/price", data={"action": "clear", "csrf": token})
    db.expire_all()
    assert not db.get(Player, 50).price_manual


def test_bad_price_is_refused(client, db):
    _player_with_matches(db)
    _make_admin(db, client)
    token = csrf_of(client, "/players/50")
    for bad in ("", "abc", "nan", "0", "999"):
        client.post("/admin/players/50/price", data={"price": bad, "action": "set", "csrf": token})
        db.expire_all()
        assert db.get(Player, 50).cost == 9.5 and not db.get(Player, 50).price_manual


def test_only_admins_can_set_prices(client, db):
    _player_with_matches(db)
    assert client.post("/admin/players/50/price", data={"price": "5", "csrf": "x"}).status_code == 403
    signup(client)
    assert 'action="/admin/players/50/price"' not in client.get("/players/50").text
    token = csrf_of(client, "/players/50")
    assert client.post("/admin/players/50/price",
                       data={"price": "5", "action": "set", "csrf": token}).status_code == 403
    db.expire_all()
    assert db.get(Player, 50).cost == 9.5


def test_player_data_carries_tags(client, db):
    _player_with_matches(db)
    from app.scoring import refresh_player_tags
    refresh_player_tags(db.get_bind())
    p = client.get("/api/players/50").json()
    assert p["womens"] is True and p["junior"] is False


def test_team_rules_on_rules_page(client):
    html = client.get("/rules").text
    assert 'id="team-rules"' in html and "same club" in html and "junior cricket" in html


def test_admin_new_season_preview_then_start(client, db, clock):
    from app.models import Gameweek
    make_players(db)
    clock.now = datetime(2026, 12, 18, 12, 0)
    _make_admin(db, client)
    page = client.get("/admin").text
    assert "Start a new season" in page and 'value="2027"' in page
    token = csrf_of(client, "/admin")
    form = {"season": "2027", "first_match": "2027-04-21", "last_match": "2027-09-11",
            "price_from": "", "csrf": token}
    res = client.post("/admin/season", data=form)
    assert res.status_code == 200
    assert "21 weekly gameweeks" in res.text and "19 Apr 2027" in res.text and "Start 2027" in res.text
    assert db.query(Gameweek).count() == 0                     # preview changes nothing

    res = client.post("/admin/season", data={**form, "action": "start"})
    assert "Season 2027 started: 21 gameweeks created" in res.text
    assert db.query(Gameweek).filter_by(season="2027").count() == 21

    res = client.post("/admin/season", data={**form, "action": "start"})
    assert "already been started" in res.text
    assert db.query(Gameweek).count() == 21


def test_admin_new_season_bad_dates(client, db, clock):
    clock.now = datetime(2026, 12, 18, 12, 0)
    _make_admin(db, client)
    res = client.post("/admin/season", data={"season": "2027", "first_match": "", "last_match": "",
                                             "csrf": csrf_of(client, "/admin")})
    assert "Give the first and last match dates" in res.text


def test_only_admins_start_seasons(client, db):
    signup(client)
    res = client.post("/admin/season", data={"season": "2027", "first_match": "2027-04-21",
                                             "last_match": "2027-09-11", "action": "start",
                                             "csrf": csrf_of(client, "/account")})
    assert res.status_code == 403


def test_my_team_prompts_after_season_clear(client, db, clock, season):
    from app import season as season_setup
    signup(client)
    create_team(client)
    clock.now = datetime(2025, 6, 1, 12, 0)          # the 2025 gameweeks are over
    plan = season_setup.plan_season(db, "2026", date(2026, 4, 20), date(2026, 5, 1), None, clock.now)
    season_setup.start_season(db, plan, clock.now)
    assert "A new season is starting" in client.get("/my-team").text


def test_picks_save_as_you_go(client, db, season):
    signup(client)
    res = client.put("/api/teams/me/picks", headers=api_headers(client), json={"player_ids": [1, 2]})
    assert res.status_code == 200
    body = res.json()
    assert body["complete"] is False and body["problem"] == "Pick 9 more players."
    page = client.get("/my-team").text
    assert "Changes save as you make them" in page and '"isDraft": true' in page

    res = client.put("/api/teams/me/picks", headers=api_headers(client),
                     json={"player_ids": XI, "captain_id": 1, "name": "Ducks"})
    assert res.json()["complete"] is True and res.json()["applies_from"]["number"] == 1
    team_id = client.get("/api/me").json()["team_id"]
    assert client.get(f"/api/teams/{team_id}").json()["name"] == "Ducks"
    assert '"isDraft": false' in client.get("/my-team").text


def test_picks_need_sign_in_and_csrf(client):
    assert client.put("/api/teams/me/picks", json={"player_ids": []}).status_code == 401
    signup(client)
    assert client.put("/api/teams/me/picks", json={"player_ids": []}).status_code == 403
