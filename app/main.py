import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from app import game  # noqa: E402
from app.database import get_db, init_db  # noqa: E402
from app.models import FantasyTeam, Player  # noqa: E402
from app.routers import fantasy  # noqa: E402
from app.routers.fantasy import get_now  # noqa: E402
from app.scoring import DEFAULT_COST, latest_season, player_leaderboard  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PickCricket", lifespan=lifespan)
app.include_router(fantasy.router)
app.include_router(fantasy.admin)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")


def _player_json(p: Player) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "team": p.team,
        "cost": p.cost if p.cost is not None else DEFAULT_COST,
        "total_points": p.total_points or 0,
    }


@app.get("/")
def read_root():
    return {"message": "Fantasy Cricket API is running"}


@app.get("/leaderboard")
def get_leaderboard(season: str | None = None, db: Session = Depends(get_db)):
    season = season or latest_season(db)
    return {"season": season, "leaderboard": player_leaderboard(db, season)}


@app.get("/players")
def get_players(db: Session = Depends(get_db)):
    players = db.query(Player).order_by(Player.name).all()
    return {"players": [{**_player_json(p), "points_breakdown": p.points_breakdown} for p in players]}


@app.get("/players/{player_id}")
def get_player(player_id: int, db: Session = Depends(get_db)):
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    return {**_player_json(player), "points_breakdown": player.points_breakdown}


def _selection_page(request: Request, db: Session, now, team=None, token=None):
    players = db.query(Player).order_by(Player.name).all()
    upcoming = game.next_gameweek(db, now)
    current = {}
    if team is not None:
        current = {tp.player_id: tp.is_captain for tp in team.players}
    return templates.TemplateResponse(request, "team_selection.html", {
        "players": [_player_json(p) for p in players],
        "team": team,
        "token": token,
        "selected": current,
        "budget": game.BUDGET,
        "team_size": game.TEAM_SIZE,
        "next_gameweek": upcoming,
    })


@app.get("/team-selection", response_class=HTMLResponse)
def team_selection(request: Request, db: Session = Depends(get_db), now=Depends(get_now)):
    return _selection_page(request, db, now)


@app.get("/teams/{team_id}/edit", response_class=HTMLResponse)
def edit_team_page(team_id: int, request: Request, token: str = "",
                   db: Session = Depends(get_db), now=Depends(get_now)):
    team = db.get(FantasyTeam, team_id)
    if not team or not game.check_edit_token(team, token):
        raise HTTPException(status_code=403, detail="Invalid edit link.")
    return _selection_page(request, db, now, team=team, token=token)


@app.get("/league", response_class=HTMLResponse)
def league_page(request: Request, season: str | None = None,
                db: Session = Depends(get_db), now=Depends(get_now)):
    season = season or game.current_season(db, now)
    table = game.standings(db, now, season)
    numbers = sorted({n for row in table for n in row["gameweeks"]})
    return templates.TemplateResponse(request, "league.html", {
        "table": table, "gameweek_numbers": numbers, "season": season,
    })
