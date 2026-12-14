from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Player, FantasyTeam, FantasyTeamPlayer
from pydantic import BaseModel
from typing import List
from datetime import datetime

router = APIRouter()

class CreateFantasyTeamRequest(BaseModel):
    team_name: str
    player_ids: List[int]



@router.post("/fantasy_teams")
def create_fantasy_team(req: CreateFantasyTeamRequest, db: Session = Depends(get_db)):
    if len(req.player_ids) != 11:
        raise HTTPException(status_code=400, detail="A fantasy team must have exactly 11 players.")

    team = FantasyTeam(name=req.team_name, created_at=datetime.utcnow())
    db.add(team)
    db.commit()
    db.refresh(team)

    for pid in req.player_ids:
        db.add(FantasyTeamPlayer(team_id=team.id, player_id=pid))

    db.commit()
    return {"message": "Team created", "team_id": team.id}
