"""HTML pages."""
from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app import auth, game, loader, scoring
from app import season as season_setup
from app.auth import current_user
from app.clock import get_now
from app.database import get_db
from app.names import initials, short_team
from app.models import FantasyTeam, Player, PlayerPerformance, User
from app.routers.api import current_picks, player_json, team_history
from app.scoring import latest_season, recalculate_player_stats, set_prices

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def _local_time(value: datetime | None) -> str:
    """Format a naive UTC datetime in Isle of Man time."""
    if value is None:
        return ""
    local = value.replace(tzinfo=UTC).astimezone(game.LOCAL_TZ)
    return local.strftime("%a %d %b, %H:%M")


def _iso_utc(value: datetime | None) -> str:
    """A naive UTC datetime as ISO 8601 with Z, for scripts on the page."""
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z") if value else ""


def _day_month(value: date | str | None) -> str:
    """28 Jul, from a date or an ISO date string."""
    if not value:
        return ""
    d = date.fromisoformat(value) if isinstance(value, str) else value
    return f"{d.day} {d:%b}"


def _long_date(value: date | None) -> str:
    """19 Apr 2027."""
    return f"{value.day} {value:%b %Y}" if value else ""


templates.env.filters["long_date"] = _long_date
templates.env.filters["local_time"] = _local_time
templates.env.filters["iso_utc"] = _iso_utc
templates.env.filters["day_month"] = _day_month
templates.env.filters["short_team"] = short_team
templates.env.filters["initials"] = initials


def render(request: Request, name: str, user: User | None, **context) -> HTMLResponse:
    flash = request.session.pop("flash", None)
    return templates.TemplateResponse(request, name, {
        "user": user,
        "csrf": auth.csrf_token(request),
        "flash": flash,
        **context,
    })


def flash(request: Request, message: str, kind: str = "ok", where: str = "") -> None:
    """Show a message on the next page: at the top, or inside the section `where`."""
    request.session["flash"] = {"message": message, "kind": kind, "where": where}


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def safe_next(url: str | None) -> str:
    """Only follow redirects to this site's own pages."""
    if url and url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return "/my-team"


def _login_required(request: Request, user: User | None) -> RedirectResponse | None:
    if user is None:
        return redirect(f"/login?next={request.url.path}")
    return None


# --- Home and public pages --------------------------------------------------

@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db), now=Depends(get_now),
         user: User | None = Depends(current_user)):
    season = game.current_season(db, now)
    table = game.standings(db, now, season)
    team = db.query(FantasyTeam).filter_by(user_id=user.id).first() if user else None
    my_row = next((row for row in table if team and row["team_id"] == team.id), None)
    return render(request, "home.html", user,
                  season=season, next_gameweek=game.next_gameweek(db, now),
                  top=table[:5], team=team, my_row=my_row, teams_count=len(table))


@router.get("/league", response_class=HTMLResponse)
def league(request: Request, season: str | None = None, db: Session = Depends(get_db),
           now=Depends(get_now), user: User | None = Depends(current_user)):
    season = season or game.current_season(db, now)
    table = game.standings(db, now, season)
    numbers = sorted({n for row in table for n in row["gameweeks"]})
    return render(request, "league.html", user, table=table, gameweek_numbers=numbers, season=season)


@router.get("/teams/{team_id}", response_class=HTMLResponse)
def team_page(team_id: int, request: Request, db: Session = Depends(get_db),
              now=Depends(get_now), user: User | None = Depends(current_user)):
    team = db.get(FantasyTeam, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    weeks = list(reversed(team_history(db, team, now)))
    return render(request, "team.html", user, team=team, weeks=weeks,
                  total=sum(w["points"] for w in weeks), is_mine=bool(user and team.user_id == user.id))


@router.get("/players", response_class=HTMLResponse)
def players_page(request: Request, db: Session = Depends(get_db),
                 user: User | None = Depends(current_user)):
    players = db.query(Player).order_by(Player.total_points.desc(), Player.name).all()
    return render(request, "players.html", user, players=[player_json(p) for p in players],
                  season=latest_season(db))


@router.get("/rules", response_class=HTMLResponse)
def rules_page(request: Request, user: User | None = Depends(current_user)):
    """How the game works and how points are scored, built from the live rules."""
    example = PlayerPerformance(
        batting_runs=54, batting_balls=38, batting_fours=6, batting_sixes=1,
        dismissal_text="c Fielder b Bowler",
        bowling_overs=4, bowling_runs=22, bowling_wickets=3, bowling_dotballs=11,
        fielding_catches=1,
    )
    return render(request, "rules.html", user, s=scoring, game=game,
                  example=scoring.score_performance(example))


@router.get("/players/{player_id}", response_class=HTMLResponse)
def player_page(player_id: int, request: Request, season: str | None = None,
                db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found")
    seasons = scoring.player_seasons(db, player)
    if season not in seasons:
        season = seasons[0] if seasons else None
    return render(request, "player.html", user, player=player, info=player_json(player), roles=scoring.ROLES,
                  seasons=seasons, b=scoring.player_breakdown(db, player, season),
                  price_min=scoring.MANUAL_PRICE_MIN, price_max=scoring.MANUAL_PRICE_MAX)


# --- My team ----------------------------------------------------------------

@router.get("/my-team", response_class=HTMLResponse)
def my_team(request: Request, db: Session = Depends(get_db), now=Depends(get_now),
            user: User | None = Depends(current_user)):
    if (r := _login_required(request, user)):
        return r
    team = db.query(FantasyTeam).filter_by(user_id=user.id).first()
    players = db.query(Player).order_by(Player.total_points.desc(), Player.name).all()
    draft = game.draft_picks(team)
    if draft:
        ids, captain = draft
        selected = {pid: pid == captain for pid in ids}
    else:
        selected = {tp["id"]: tp["is_captain"] for tp in current_picks(team)} if team else {}
    return render(request, "my_team.html", user,
                  team=team,
                  picker={
                      "players": [player_json(p) for p in players],
                      "selected": selected,
                      "teamName": team.name if team else "",
                      "defaultName": game.default_team_name(user),
                      "hasTeam": team is not None,
                      "hasXI": bool(team and team.players),
                      "isDraft": bool(draft),
                      "budget": game.BUDGET,
                      "teamSize": game.TEAM_SIZE,
                      "maxPerClub": game.MAX_PER_CLUB,
                      "minWomens": game.MIN_WOMENS,
                      "minJuniors": game.MIN_JUNIORS,
                  },
                  next_gameweek=game.next_gameweek(db, now),
                  budget=game.BUDGET, team_size=game.TEAM_SIZE)


# --- Accounts ---------------------------------------------------------------

@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, user: User | None = Depends(current_user)):
    if user:
        return redirect("/my-team")
    return render(request, "signup.html", user, needs_code=not auth.signup_code_ok(None), form={})


@router.post("/signup", response_class=HTMLResponse)
def signup(request: Request, username: str = Form(""), display_name: str = Form(""),
           password: str = Form(""), password2: str = Form(""), signup_code: str = Form(""),
           csrf: str = Form(""), db: Session = Depends(get_db)):
    auth.check_csrf(request, csrf)
    form = {"username": username, "display_name": display_name}
    needs_code = not auth.signup_code_ok(None)
    try:
        if not auth.signup_code_ok(signup_code):
            raise auth.AccountError("That sign-up code is not right. Ask the league organiser for it.")
        if password != password2:
            raise auth.AccountError("The two passwords do not match.")
        user = auth.create_user(db, username, password, display_name)
    except auth.AccountError as e:
        response = render(request, "signup.html", None, needs_code=needs_code, form=form, error=str(e))
        response.status_code = 400
        return response
    auth.log_in(request, user)
    flash(request, f"Welcome, {user.display_name}. Now pick your team.")
    return redirect("/my-team")


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", user: User | None = Depends(current_user)):
    if user:
        return redirect(safe_next(next))
    return render(request, "login.html", user, next=safe_next(next), form={})


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, username: str = Form(""), password: str = Form(""),
          next: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    auth.check_csrf(request, csrf)
    ip = request.client.host if request.client else "unknown"
    keys = (f"user:{auth.normalise_username(username)}", f"ip:{ip}")

    def fail(message: str, status: int):
        response = render(request, "login.html", None, next=safe_next(next),
                          form={"username": username}, error=message)
        response.status_code = status
        return response

    if auth.login_throttle.blocked(*keys):
        return fail("Too many failed attempts. Wait 15 minutes and try again.", 429)
    user = auth.authenticate(db, username, password)
    if user is None:
        auth.login_throttle.fail(*keys)
        return fail("Wrong username or password.", 400)
    auth.login_throttle.clear(keys[0])
    auth.log_in(request, user)
    return redirect(safe_next(next))


@router.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    auth.check_csrf(request, csrf)
    auth.log_out(request)
    return redirect("/")


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request, user: User | None = Depends(current_user)):
    if (r := _login_required(request, user)):
        return r
    return render(request, "account.html", user)


@router.post("/account/password", response_class=HTMLResponse)
def change_password(request: Request, current: str = Form(""), new: str = Form(""),
                    new2: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db),
                    user: User | None = Depends(current_user)):
    if (r := _login_required(request, user)):
        return r
    auth.check_csrf(request, csrf)
    try:
        if auth.authenticate(db, user.username, current) is None:
            raise auth.AccountError("Your current password is not right.")
        if new != new2:
            raise auth.AccountError("The two new passwords do not match.")
        auth.set_password(db, user, new)
    except auth.AccountError as e:
        response = render(request, "account.html", user, error=str(e))
        response.status_code = 400
        return response
    auth.log_in(request, user)   # fresh session after a password change
    flash(request, "Password changed.")
    return redirect("/account")


# --- Admin ------------------------------------------------------------------

def _admin_only(user: User | None) -> None:
    if user is None or not user.is_admin:
        raise HTTPException(status_code=403, detail="Admins only.")


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, db: Session = Depends(get_db), now=Depends(get_now),
               user: User | None = Depends(current_user)):
    if (r := _login_required(request, user)):
        return r
    _admin_only(user)
    return render(request, "admin.html", user, **_admin_context(db, now))


def _admin_context(db: Session, now: datetime, **extra) -> dict:
    from app.models import Gameweek, Match
    seasons = season_setup.loaded_seasons(db)
    gameweeks = db.query(Gameweek).order_by(Gameweek.deadline.desc()).limit(60).all()
    recent = db.query(Match).order_by(Match.match_date.desc(), Match.id.desc()).limit(10).all()
    manual = (db.query(Player).filter(Player.price_manual.is_(True))
              .order_by(Player.cost.desc(), Player.name).all())
    new_season = {"season": season_setup.suggested_season(db, now.date()),
                  "first_match": "", "last_match": "", "price_from": seasons[0] if seasons else ""}
    return dict(seasons=seasons, gameweeks=gameweeks, now=now, recent=recent, manual_prices=manual,
                players=db.query(Player).count(), teams=db.query(FantasyTeam).count(),
                users=db.query(User).count(), new_season=new_season, plan=None) | extra


@router.post("/admin/season", response_class=HTMLResponse)
def admin_season(request: Request, season: str = Form(""), first_match: str = Form(""),
                 last_match: str = Form(""), price_from: str = Form(""), action: str = Form("preview"),
                 csrf: str = Form(""), db: Session = Depends(get_db), now=Depends(get_now),
                 user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    form = {"season": season, "first_match": first_match, "last_match": last_match,
            "price_from": price_from}
    try:
        try:
            first, last = date.fromisoformat(first_match), date.fromisoformat(last_match)
        except ValueError:
            raise ValueError("Give the first and last match dates.") from None
        plan = season_setup.plan_season(db, season, first, last, price_from, now)
    except ValueError as e:
        flash(request, str(e), "error")
        return render(request, "admin.html", user, **_admin_context(db, now, new_season=form))
    if action != "start":
        return render(request, "admin.html", user, **_admin_context(db, now, new_season=form, plan=plan))

    r = season_setup.start_season(db, plan, now)
    msg = f"Season {r['season']} started: {r['gameweeks']} gameweeks created"
    if r["prices"]:
        msg += f", players priced on {r['prices']['based_on_season']} form"
    msg += f", and {r['teams_cleared']} team{'s' if r['teams_cleared'] != 1 else ''} cleared to pick again."
    flash(request, msg)
    return redirect("/admin")


@router.post("/admin/gameweeks")
def admin_gameweeks(request: Request, season: str = Form(""), first_day: str = Form(""),
                    weeks: int = Form(0), csrf: str = Form(""), db: Session = Depends(get_db),
                    user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    try:
        if not season.strip() or not 1 <= weeks <= 52:
            raise ValueError("Give a season and between 1 and 52 weeks.")
        created = game.generate_gameweeks(db, season.strip(), date.fromisoformat(first_day), weeks)
        flash(request, f"Created {len(created)} gameweeks for {season.strip()}.")
    except ValueError as e:
        flash(request, str(e), "error")
    return redirect("/admin")


@router.post("/admin/prices")
def admin_prices(request: Request, based_on_season: str = Form(""), csrf: str = Form(""),
                 db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    r = set_prices(db, based_on_season)
    kept = (f" {r['kept_manual']} price{'s' if r['kept_manual'] != 1 else ''} set by hand "
            "left as they were." if r["kept_manual"] else "")
    flash(request, f"Prices set from {r['based_on_season']}: {r['priced_on_form']} players priced on "
                   f"form, the rest at {r['new_player_price']}.{kept}")
    return redirect("/admin")


@router.post("/admin/players/{player_id}/price")
def admin_player_price(player_id: int, request: Request, price: str = Form(""),
                       action: str = Form("set"), csrf: str = Form(""),
                       db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found")
    name = player.display_name or player.name
    try:
        if action == "clear":
            scoring.set_manual_price(db, player, None)
            flash(request, f"{name}'s price will be set automatically next time you set prices.")
        else:
            try:
                value = float(price)
            except ValueError:
                raise ValueError("Enter a price, e.g. 8.5.") from None
            if value != value:  # NaN
                raise ValueError("Enter a price, e.g. 8.5.")
            scoring.set_manual_price(db, player, value)
            flash(request, f"{name} now costs {player.cost:.1f}.")
    except ValueError as e:
        flash(request, str(e), "error")
    return redirect(f"/players/{player_id}")


@router.post("/admin/scorecard")
def admin_scorecard(request: Request, result: str = Form(""), scorecard: str = Form(""),
                    csrf: str = Form(""), db: Session = Depends(get_db),
                    user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    try:
        r = loader.import_pasted_scorecard(db, scorecard, result)
    except loader.ScorecardError as e:
        flash(request, str(e), "error", where="scorecard")
        return redirect("/admin#scorecard")
    action = "Updated" if r["updated"] else "Saved"
    flash(request, f"{action} {r['home']} v {r['away']} on {r['date']:%d %b %Y} "
                   f"(season {r['season']}, {r['players']} players). Points updated.", where="scorecard")
    return redirect("/admin#scorecard")


@router.post("/admin/har")
def admin_har(request: Request, har: UploadFile = File(...), csrf: str = Form(""),
              db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    raw = har.file.read(loader.MAX_HAR_BYTES + 1)
    try:
        r = loader.import_har(db, raw)
    except loader.ScorecardError as e:
        flash(request, str(e), "error", where="scorecard")
        return redirect("/admin#scorecard")
    finally:
        del raw
    if not r.saved and not r.problems and not r.missing:
        flash(request, "No match scorecards were found in that file. With the Network tab open and "
                       "Preserve log ticked, open each result page and wait for its scorecard to load "
                       "before exporting.", "error", where="scorecard")
        return redirect("/admin#scorecard")
    new = sum(1 for m in r.saved if not m["updated"])
    parts = [f"Saved {len(r.saved)} match{'es' if len(r.saved) != 1 else ''} "
             f"({new} new, {len(r.saved) - new} updated)."
             + (" Points updated." if r.saved else "")]
    if r.missing:
        known = [str(n) for n in r.missing if n]
        unknown = len(r.missing) - len(known)
        which = ", ".join(known[:15]) + (" …" if len(known) > 15 else "")
        parts.append(f"{len(r.missing)} scorecard{'s were' if len(r.missing) != 1 else ' was'} in the file "
                     "without its data"
                     + (f" (results {which}" + (f", plus {unknown} unknown" if unknown else "") + ")"
                        if known else "")
                     + ". Your browser didn't keep it. Tick Disable cache in the Network tab, open "
                       "those results again and upload a new file.")
    if r.problems:
        parts.append(f"{len(r.problems)} could not be saved: " + "; ".join(r.problems[:3])
                     + (" …" if len(r.problems) > 3 else ""))
    flash(request, " ".join(parts), "ok" if r.saved and not (r.missing or r.problems) else "error",
          where="scorecard")
    return redirect("/admin#scorecard")


@router.post("/admin/recalculate")
def admin_recalculate(request: Request, season: str = Form(""), csrf: str = Form(""),
                      db: Session = Depends(get_db), user: User | None = Depends(current_user)):
    _admin_only(user)
    auth.check_csrf(request, csrf)
    n = recalculate_player_stats(db, season=season or None)
    flash(request, f"Points recalculated for {n} players.")
    return redirect("/admin")
