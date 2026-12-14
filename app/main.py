from fastapi import FastAPI, Depends, HTTPException,APIRouter
from sqlalchemy.orm import Session
from app import models, schemas, crud, database, scoring
from app.routers import fantasy
from app.database import get_db
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi import Request
from fastapi.responses import HTMLResponse,RedirectResponse
from app.models import Player,FantasyTeam,FantasyTeamPlayer
from app.utils.player_cost import calculate_player_costs,update_total_points,update_player_costs

from fastapi import Form

models.Base.metadata.create_all(bind=database.engine)
router = APIRouter()
app = FastAPI()
app.include_router(fantasy.router)
# app.include_router(player_router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")
@app.get("/")
def read_root():
    return {"message": "Fantasy Cricket API is running"}

@app.post("/matches/")
def add_match(match: schemas.MatchCreate, db: Session = Depends(database.get_db)):
    return crud.create_match(db=db, match=match)

@app.get("/leaderboard")
def get_leaderboard(db: Session = Depends(database.get_db)):
    leaderboard = scoring.calculate_leaderboard(db)
    return {"leaderboard": leaderboard}

@app.get("/team-selection", response_class=HTMLResponse)
def team_selection(request: Request, db: Session = Depends(get_db)):
    players = db.query(Player).all()
    costs = calculate_player_costs(db)

    player_data = [
        {
            "id": p.id,
            "name": p.name,
            "team": p.team,
            "cost": p.cost if p.cost is not None else 6  # Default cost if missing
        }
        for p in players
    ]
    return templates.TemplateResponse("team_selection.html", {"request": request, "players": player_data})


@app.post("/submit-team")
def submit_team(
    team_name: str = Form(...),
    player_ids: list[int] = Form(...),
    db: Session = Depends(get_db)
):
    team = FantasyTeam(name=team_name)
    db.add(team)
    db.commit()
    db.refresh(team)

    for pid in player_ids:
        assoc = FantasyTeamPlayer(team_id=team.id, player_id=pid)
        db.add(assoc)

    db.commit()
    return RedirectResponse("/team-selection", status_code=303)

@app.post("/update-player-costs")
def update_costs(db: Session = Depends(get_db)):
    calculate_player_costs(db)
    update_total_points(db)
    update_player_costs(db)
    return {"message": "Player costs updated"}

@app.get("/players")
def get_players(db: Session = Depends(get_db)):
    players = db.query(Player).all()
    return {
        "players": [
            {
                "id": p.id,
                "name": p.name,
                "cost": p.cost if p.cost is not None else 6,
                "team": p.team,
                "total_points": p.total_points,
                "points_breakdown": p.points_breakdown
            }
            for p in players
        ]
    }
@app.get("/players/{player_id}")
def get_player(player_id: int, db: Session = Depends(get_db)):
    player = db.query(Player).filter(Player.id == player_id).first()
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    return {
        "id": player.id,
        "name": player.name,
        "team": player.team,
        "total_points": player.total_points,
        "cost": player.cost,
        "points_breakdown": player.points_breakdown
    }
