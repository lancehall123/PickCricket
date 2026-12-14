"""JSON API for the fantasy game: gameweeks, teams and standings."""
from datetime import date, datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import game
from app.database import get_db
from app.models import FantasyTeam, Gameweek, GameweekSelection
from app.scoring import recalculate_player_stats, set_prices
from app.security import require_admin

router = APIRouter()
admin = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def get_now() -> datetime:
    """Current UTC time; replaced in tests."""
    return game.utcnow()


class Selection(BaseModel):
    player_ids: list[int]
    captain_id: int | None = None


class CreateTeam(Selection):
    name: str = Field(max_length=50)


class Recalculate(BaseModel):
    season: str | None = None


class SetPrices(BaseModel):
    based_on_season: str


class GenerateGameweeks(BaseModel):
    season: str
    first_day: date
    weeks: int = Field(ge=1, le=52)


def _gameweek_json(gw: Gameweek, now: datetime) -> dict:
    return {
        "id": gw.id,
        "season": gw.season,
        "number": gw.number,
        "start_date": gw.start_date.isoformat(),
        "end_date": gw.end_date.isoformat(),
        "deadline_utc": gw.deadline.isoformat() + "Z",
        "locked": gw.deadline <= now,
    }


def _get_team(db: Session, team_id: int) -> FantasyTeam:
    team = db.get(FantasyTeam, team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    return team


def _current_picks(team: FantasyTeam) -> list[dict]:
    return [
        {"player_id": tp.player_id, "name": tp.player.name, "cost": tp.player.cost,
         "is_captain": tp.is_captain}
        for tp in team.players
    ]


@router.get("/gameweeks")
def list_gameweeks(season: str | None = None, db: Session = Depends(get_db),
                   now: datetime = Depends(get_now)):
    query = db.query(Gameweek)
    if season:
        query = query.filter(Gameweek.season == season)
    gws = query.order_by(Gameweek.deadline).all()
    upcoming = game.next_gameweek(db, now)
    return {
        "next_gameweek": _gameweek_json(upcoming, now) if upcoming else None,
        "gameweeks": [_gameweek_json(gw, now) for gw in gws],
    }


@router.post("/teams", status_code=201)
def create_team(req: CreateTeam, db: Session = Depends(get_db), now: datetime = Depends(get_now)):
    try:
        team, token = game.create_team(db, req.name, req.player_ids, req.captain_id, now)
    except game.SelectionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "team_id": team.id,
        "edit_token": token,
        "edit_url": f"/teams/{team.id}/edit?token={token}",
        "message": "Team created. Keep the edit link: it is the only way to change your team.",
    }


@router.get("/teams/{team_id}")
def get_team(team_id: int, db: Session = Depends(get_db), now: datetime = Depends(get_now),
             x_team_token: str | None = Header(default=None)):
    """A team's locked gameweeks. The unlocked XI is shown only to its owner."""
    team = _get_team(db, team_id)
    game.lock_past_gameweeks(db, team, now)

    weeks = []
    for gw in game.locked_gameweeks(db, now):
        picks = game.team_gameweek_breakdown(db, team.id, gw)
        if picks:
            weeks.append({
                **_gameweek_json(gw, now),
                "points": sum(p.points for p in picks),
                "players": [p.__dict__ for p in picks],
            })

    result = {
        "team_id": team.id,
        "name": team.name,
        "total_points": sum(w["points"] for w in weeks),
        "gameweeks": weeks,
    }
    if game.check_edit_token(team, x_team_token):
        result["current_selection"] = _current_picks(team)
    return result


@router.put("/teams/{team_id}/selection")
def update_team(team_id: int, req: Selection, db: Session = Depends(get_db),
                now: datetime = Depends(get_now), x_team_token: str | None = Header(default=None)):
    team = _get_team(db, team_id)
    if not game.check_edit_token(team, x_team_token):
        raise HTTPException(status_code=403, detail="Invalid or missing team token.")
    try:
        game.update_selection(db, team, req.player_ids, req.captain_id, now)
    except game.SelectionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    upcoming = game.next_gameweek(db, now)
    return {
        "message": "Team updated.",
        "applies_from": _gameweek_json(upcoming, now) if upcoming else None,
        "current_selection": _current_picks(team),
    }


@router.get("/standings")
def get_standings(season: str | None = None, db: Session = Depends(get_db),
                  now: datetime = Depends(get_now)):
    season = season or game.current_season(db, now)
    return {"season": season, "standings": game.standings(db, now, season)}


@admin.post("/gameweeks", status_code=201)
def generate_gameweeks(req: GenerateGameweeks, db: Session = Depends(get_db),
                       now: datetime = Depends(get_now)):
    try:
        created = game.generate_gameweeks(db, req.season, req.first_day, req.weeks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"created": [_gameweek_json(gw, now) for gw in created]}


@admin.post("/recalculate")
def recalculate(req: Recalculate | None = None, db: Session = Depends(get_db)):
    """Recalculate player points for a season (default: the latest loaded)."""
    updated = recalculate_player_stats(db, season=req.season if req else None)
    return {"message": f"Points updated for {updated} players"}


@admin.post("/prices")
def prices(req: SetPrices, db: Session = Depends(get_db)):
    """Set every player's price from a season's form. Run before a season starts."""
    return set_prices(db, req.based_on_season)
