"""JSON API, under /api. Browser pages use it for team changes."""
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.names import split_team
from app import game
from app.auth import current_user, require_user
from app.clock import get_now
from app.database import get_db
from app.models import FantasyTeam, Gameweek, Player, User
from app.scoring import (DEFAULT_COST, latest_season, player_breakdown, player_leaderboard, player_seasons,
                         recalculate_player_stats, set_prices)
from app.security import require_admin

router = APIRouter(prefix="/api")
admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


class Selection(BaseModel):
    player_ids: list[int]
    captain_id: int | None = None


class CreateTeam(Selection):
    name: str = Field(max_length=50)


class UpdateTeam(Selection):
    name: str | None = Field(default=None, max_length=50)


class Recalculate(BaseModel):
    season: str | None = None


class SetPrices(BaseModel):
    based_on_season: str


class GenerateGameweeks(BaseModel):
    season: str
    first_day: date
    weeks: int = Field(ge=1, le=52)


def player_json(p: Player) -> dict:
    return {
        "id": p.id,
        "name": p.display_name or p.name,
        "short_name": p.name,
        "team": p.team,
        "club": split_team(p.team)[0],
        "side": split_team(p.team)[1],
        "cost": p.cost if p.cost is not None else DEFAULT_COST,
        "total_points": p.total_points or 0,
        "womens": bool(p.is_womens),
        "junior": bool(p.is_junior),
        "role": p.role,
    }


def gameweek_json(gw: Gameweek, now: datetime) -> dict:
    return {
        "id": gw.id,
        "season": gw.season,
        "number": gw.number,
        "start_date": gw.start_date.isoformat(),
        "end_date": gw.end_date.isoformat(),
        "deadline_utc": gw.deadline.isoformat() + "Z",
        "locked": gw.deadline <= now,
    }


def current_picks(team: FantasyTeam) -> list[dict]:
    return [{**player_json(tp.player), "is_captain": tp.is_captain} for tp in team.players]


def team_history(db: Session, team: FantasyTeam, now: datetime) -> list[dict]:
    game.lock_past_gameweeks(db, team, now)
    weeks = []
    for gw in game.locked_gameweeks(db, now):
        picks = game.team_gameweek_breakdown(db, team.id, gw)
        if picks:
            weeks.append({
                **gameweek_json(gw, now),
                "points": sum(p.points for p in picks),
                "players": [p.__dict__ for p in picks],
            })
    return weeks


def _my_team(db: Session, user: User) -> FantasyTeam:
    team = db.query(FantasyTeam).filter_by(user_id=user.id).first()
    if team is None:
        raise HTTPException(status_code=404, detail="You have not made a team yet.")
    return team


# --- Public -----------------------------------------------------------------

@router.get("/players")
def list_players(db: Session = Depends(get_db)):
    players = db.query(Player).order_by(Player.name).all()
    return {"players": [{**player_json(p), "points_breakdown": p.points_breakdown} for p in players]}


@router.get("/players/{player_id}")
def get_player(player_id: int, season: str | None = None, db: Session = Depends(get_db)):
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    seasons = player_seasons(db, player)
    season = season if season in seasons else (seasons[0] if seasons else None)
    breakdown = player_breakdown(db, player, season)
    for m in breakdown["matches"]:
        m["date"] = m["date"].isoformat() if m["date"] else None
    return {**player_json(player), "points_breakdown": player.points_breakdown,
            "seasons": seasons, **breakdown}


@router.get("/leaderboard")
def get_leaderboard(season: str | None = None, db: Session = Depends(get_db)):
    season = season or latest_season(db)
    return {"season": season, "leaderboard": player_leaderboard(db, season)}


@router.get("/gameweeks")
def list_gameweeks(season: str | None = None, db: Session = Depends(get_db),
                   now: datetime = Depends(get_now)):
    query = db.query(Gameweek)
    if season:
        query = query.filter(Gameweek.season == season)
    gws = query.order_by(Gameweek.deadline).all()
    upcoming = game.next_gameweek(db, now)
    return {
        "next_gameweek": gameweek_json(upcoming, now) if upcoming else None,
        "gameweeks": [gameweek_json(gw, now) for gw in gws],
    }


@router.get("/teams/{team_id}")
def get_team(team_id: int, db: Session = Depends(get_db), now: datetime = Depends(get_now),
             user: User | None = Depends(current_user)):
    """A team's locked gameweeks. The unlocked XI is shown only to its owner."""
    team = db.get(FantasyTeam, team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    weeks = team_history(db, team, now)
    result = {
        "team_id": team.id,
        "name": team.name,
        "manager": team.user.display_name if team.user else None,
        "total_points": sum(w["points"] for w in weeks),
        "gameweeks": weeks,
    }
    if user is not None and team.user_id == user.id:
        result["current_selection"] = current_picks(team)
    return result


@router.get("/standings")
def get_standings(season: str | None = None, db: Session = Depends(get_db),
                  now: datetime = Depends(get_now)):
    season = season or game.current_season(db, now)
    return {"season": season, "standings": game.standings(db, now, season)}


# --- Signed in --------------------------------------------------------------

@router.get("/me")
def me(user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    team = db.query(FantasyTeam).filter_by(user_id=user.id).first()
    return {"username": user.username, "display_name": user.display_name,
            "is_admin": user.is_admin, "team_id": team.id if team else None}


@router.post("/teams", status_code=201)
def create_team(req: CreateTeam, user: User = Depends(require_user),
                db: Session = Depends(get_db), now: datetime = Depends(get_now)):
    try:
        team = game.create_team(db, user, req.name, req.player_ids, req.captain_id, now)
    except game.SelectionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"team_id": team.id, "message": "Team created."}


@router.put("/teams/me")
def update_my_team(req: UpdateTeam, user: User = Depends(require_user),
                   db: Session = Depends(get_db), now: datetime = Depends(get_now)):
    team = _my_team(db, user)
    try:
        if req.name is not None:
            game.clean_team_name(req.name)   # validate before changing anything
        game.update_selection(db, team, req.player_ids, req.captain_id, now)
        if req.name is not None:
            game.rename_team(db, team, req.name)
    except game.SelectionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    upcoming = game.next_gameweek(db, now)
    return {
        "message": "Team saved.",
        "applies_from": gameweek_json(upcoming, now) if upcoming else None,
        "current_selection": current_picks(team),
    }


@router.put("/teams/me/picks")
def save_my_picks(req: UpdateTeam, user: User = Depends(require_user),
                  db: Session = Depends(get_db), now: datetime = Depends(get_now)):
    """Save picks as they're made (the team picker calls this after every change).

    Creates the team if needed. Picks that aren't yet a legal XI are kept as
    a draft; the last legal XI plays until they are.
    """
    try:
        r = game.save_picks(db, user, req.player_ids, req.captain_id, now, req.name)
    except game.SelectionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    upcoming = game.next_gameweek(db, now)
    return {
        "team_id": r.team.id,
        "name": r.team.name,
        "complete": r.complete,
        "problem": r.problem,
        "has_xi": r.has_xi,
        "applies_from": gameweek_json(upcoming, now) if upcoming else None,
    }


# --- Admin ------------------------------------------------------------------

@admin.post("/gameweeks", status_code=201)
def generate_gameweeks(req: GenerateGameweeks, db: Session = Depends(get_db),
                       now: datetime = Depends(get_now)):
    try:
        created = game.generate_gameweeks(db, req.season, req.first_day, req.weeks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"created": [gameweek_json(gw, now) for gw in created]}


@admin.post("/recalculate")
def recalculate(req: Recalculate | None = None, db: Session = Depends(get_db)):
    """Recalculate player points for a season (default: the latest loaded)."""
    updated = recalculate_player_stats(db, season=req.season if req else None)
    return {"message": f"Points updated for {updated} players"}


@admin.post("/prices")
def prices(req: SetPrices, db: Session = Depends(get_db)):
    """Set every player's price from a season's form. Run before a season starts."""
    return set_prices(db, req.based_on_season)
