from sqlalchemy import Column, Integer, String, Date, ForeignKey, Float, Boolean,DateTime
from sqlalchemy.orm import relationship
from datetime import datetime
from .database import Base


class Player(Base):
    __tablename__ = "players"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    external_id = Column(Integer, nullable=True)
    team = Column(String, nullable=True)
    profile_image_url = Column(String, nullable=True)
    cost = Column(Float, nullable=True)
    total_points = Column(Integer, nullable=True, default=0)
    points_breakdown = Column(String, nullable=True)
    performances = relationship("PlayerPerformance", back_populates="player")


class Match(Base):
    __tablename__ = "matches"

    id = Column(Integer, primary_key=True, index=True)
    result_id = Column(Integer, nullable=False, unique=True)
    match_date = Column(Date, nullable=False)
    home_team = Column(String, nullable=True)
    away_team = Column(String, nullable=True)
    venue = Column(String, nullable=True)
    grade = Column(String, nullable=True)
    season = Column(String, nullable=True)

    performances = relationship("PlayerPerformance", back_populates="match")


class PlayerPerformance(Base):
    __tablename__ = "performances"

    id = Column(Integer, primary_key=True, index=True)
    match_id = Column(Integer, ForeignKey("matches.id"), nullable=False)
    player_id = Column(Integer, ForeignKey("players.external_id"), nullable=True)
    team_name = Column(String)
    is_home = Column(Boolean)
    batting_runs = Column(Integer, nullable=True)
    batting_balls = Column(Integer, nullable=True)
    batting_fours = Column(Integer, nullable=True)
    batting_sixes = Column(Integer, nullable=True)
    dismissal_text = Column(String, nullable=True)
    bowling_overs = Column(Float, nullable=True)
    bowling_runs = Column(Integer, nullable=True)
    bowling_wickets = Column(Integer, nullable=True)
    bowling_dotballs = Column(Integer, nullable=True)
    fielding_catches = Column(Integer, nullable=True)
    fielding_stumpings = Column(Integer, nullable=True)
    fielding_runouts = Column(Integer, nullable=True)

    match = relationship("Match", back_populates="performances")
    player = relationship("Player", back_populates="performances")

class FantasyTeam(Base):
    __tablename__ = "fantasy_teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    players = relationship("FantasyTeamPlayer", back_populates="team")


class FantasyTeamPlayer(Base):
    __tablename__ = "fantasy_team_players"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("fantasy_teams.id"), nullable=False)
    player_id = Column(Integer, ForeignKey("players.id"), nullable=False)

    team = relationship("FantasyTeam", back_populates="players")
    player = relationship("Player")