from sqlalchemy import Column, Integer, String, Date, ForeignKey, Float, Boolean, DateTime, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from datetime import UTC, datetime
from .database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Player(Base):
    __tablename__ = "players"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)          # as on scorecards, e.g. "K Hall"
    full_name = Column(String, nullable=True)      # e.g. "Kieran Hall", from scorecard team lists
    # What the site shows: `name`, or something longer when several players share it.
    display_name = Column(String, nullable=True)
    # Play-Cricket's player id. Unique: performances refer to players by it.
    external_id = Column(Integer, nullable=True, unique=True)
    team = Column(String, nullable=True)
    profile_image_url = Column(String, nullable=True)
    cost = Column(Float, nullable=True)
    # Set by an admin by hand: "Set prices" leaves it alone until cleared.
    price_manual = Column(Boolean, nullable=False, default=False)
    # Played women's or junior cricket in the latest season they played.
    is_womens = Column(Boolean, nullable=False, default=False)
    is_junior = Column(Boolean, nullable=False, default=False)
    # "batter", "bowler" or "allrounder", from how they've scored. Null until they've played.
    role = Column(String, nullable=True)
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
    # Pairs cricket (softball, e.g. women's and some junior matches): batters bat a
    # fixed number of overs and lose runs each time they are out. Scored differently.
    is_pairs = Column(Boolean, nullable=True)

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

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, nullable=False, unique=True, index=True)  # stored lower-case
    display_name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    is_admin = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow)

    team = relationship("FantasyTeam", back_populates="user", uselist=False)


class FantasyTeam(Base):
    __tablename__ = "fantasy_teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    # When the current XI was picked (UTC). Gameweeks whose deadline came
    # before this never had this XI, so it is never locked into them.
    # Null for teams saved before this was recorded: created_at is used.
    selected_at = Column(DateTime, nullable=True)
    # Picks saved as they're made that don't yet form a legal XI, as JSON
    # {"player_ids": [...], "captain_id": n}. Null when the picks are the XI
    # below. Drafts never lock: the last complete XI plays meanwhile.
    draft = Column(Text, nullable=True)
    # One team per user. Nullable only for teams made before accounts existed.
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, unique=True)

    user = relationship("User", back_populates="team")

    # The team as it stands now: what will lock at the next deadline.
    players = relationship("FantasyTeamPlayer", back_populates="team", cascade="all, delete-orphan")


class FantasyTeamPlayer(Base):
    __tablename__ = "fantasy_team_players"

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("fantasy_teams.id"), nullable=False)
    player_id = Column(Integer, ForeignKey("players.id"), nullable=False)
    is_captain = Column(Boolean, nullable=False, default=False)

    team = relationship("FantasyTeam", back_populates="players")
    player = relationship("Player")


class Gameweek(Base):
    """A week of matches. Teams lock at the deadline and score for matches
    played between start_date and end_date (inclusive)."""
    __tablename__ = "gameweeks"
    __table_args__ = (UniqueConstraint("season", "number"),)

    id = Column(Integer, primary_key=True, index=True)
    season = Column(String, nullable=False)
    number = Column(Integer, nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    deadline = Column(DateTime, nullable=False)  # UTC, naive


class GameweekSelection(Base):
    """A team's locked XI for one gameweek, copied at the deadline."""
    __tablename__ = "gameweek_selections"
    __table_args__ = (UniqueConstraint("team_id", "gameweek_id", "player_id"),)

    id = Column(Integer, primary_key=True, index=True)
    team_id = Column(Integer, ForeignKey("fantasy_teams.id"), nullable=False, index=True)
    gameweek_id = Column(Integer, ForeignKey("gameweeks.id"), nullable=False, index=True)
    player_id = Column(Integer, ForeignKey("players.id"), nullable=False)
    is_captain = Column(Boolean, nullable=False, default=False)

    player = relationship("Player")
    gameweek = relationship("Gameweek")
