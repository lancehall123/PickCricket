"""Starting a new season: gameweeks, prices and fresh teams in one step.

plan_season() checks the organiser's choices and says what will happen;
start_season() then does it:
- every team's XI is cleared (names and accounts are kept), so everyone picks
  again at the new prices. Past gameweeks are locked first, so history stays.
- players are priced on last season's form, or the season before's for
  players who played too little last season. Prices set by hand are kept.
- weekly gameweeks are created covering the first to the last match date.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app import game
from app.models import FantasyTeam, FantasyTeamPlayer, Gameweek, Match
from app.scoring import set_prices

MAX_WEEKS = 40


@dataclass
class SeasonPlan:
    season: str
    first_match: date
    last_match: date
    first_monday: date
    last_sunday: date
    weeks: int
    first_deadline: datetime  # naive UTC
    price_from: str | None
    price_fallback: str | None
    teams_to_clear: int


def loaded_seasons(db: Session) -> list[str]:
    """Seasons with matches loaded, newest first."""
    return sorted({s for (s,) in db.query(Match.season).distinct() if s}, reverse=True)


def suggested_season(db: Session, today: date) -> str:
    """The next season's name: the year after the latest season loaded, and
    at least this year (next year from September, once a season is ending)."""
    years = [int(s) for s in loaded_seasons(db) if s.isdigit()]
    upcoming = today.year + (1 if today.month >= 9 else 0)
    return str(max([upcoming] + [y + 1 for y in years]))


def plan_season(db: Session, season: str, first_match: date, last_match: date,
                price_from: str | None, now: datetime) -> SeasonPlan:
    """Check a new season's settings. Raises ValueError with a message to show."""
    season = " ".join((season or "").split())
    if not season or len(season) > 20:
        raise ValueError("Give the season a name of up to 20 characters, e.g. 2027.")
    if db.query(Gameweek).filter_by(season=season).first():
        raise ValueError(f"Season {season} has already been started.")
    if last_match < first_match:
        raise ValueError("The last match date must be on or after the first.")

    first_monday = first_match - timedelta(days=first_match.weekday())
    last_sunday = last_match + timedelta(days=6 - last_match.weekday())
    weeks = (last_sunday - first_monday).days // 7 + 1
    if weeks > MAX_WEEKS:
        raise ValueError(f"That's {weeks} weeks. A season can be at most {MAX_WEEKS}.")

    first_deadline = game.deadline_for(first_monday)
    if first_deadline <= now:
        raise ValueError("The first deadline (the Monday of the first match week) has already "
                         "passed. Choose a later first match date.")

    unfinished = (db.query(Gameweek).filter(Gameweek.deadline > now)
                  .order_by(Gameweek.deadline.desc()).first())
    if unfinished:
        end = unfinished.end_date
        raise ValueError(f"Season {unfinished.season} still has gameweeks to play, until "
                         f"{end.day} {end:%b %Y}. Start the new season once it has finished.")

    clash = (db.query(Gameweek).filter(Gameweek.end_date >= first_monday)
             .order_by(Gameweek.start_date).first())
    if clash:
        raise ValueError(f"Season {clash.season} has gameweeks running until "
                         f"{clash.end_date.day} {clash.end_date:%b %Y}, "
                         "which overlaps. Start the new season after that.")

    seasons = loaded_seasons(db)
    price_from = (price_from or "").strip() or None
    if price_from and price_from not in seasons:
        raise ValueError(f"There are no matches loaded for {price_from} to price players on.")
    fallback = None
    if price_from:
        older = [s for s in seasons if s < price_from]
        fallback = older[0] if older else None

    teams_to_clear = (db.query(FantasyTeam)
                      .filter(FantasyTeam.players.any(FantasyTeamPlayer.id.isnot(None))).count())
    return SeasonPlan(season, first_match, last_match, first_monday, last_sunday, weeks,
                      first_deadline, price_from, fallback, teams_to_clear)


def start_season(db: Session, plan: SeasonPlan, now: datetime) -> dict:
    """Do what plan_season() described. Returns counts for a message."""
    cleared = 0
    for team in db.query(FantasyTeam).all():
        game.lock_past_gameweeks(db, team, now)  # keep last season's history
        if team.players:
            cleared += 1
        team.players = []
        team.draft = None
        team.selected_at = now
    db.commit()

    prices = set_prices(db, plan.price_from, plan.price_fallback) if plan.price_from else None
    gameweeks = game.generate_gameweeks(db, plan.season, plan.first_monday, plan.weeks)
    return {"season": plan.season, "gameweeks": len(gameweeks), "teams_cleared": cleared,
            "prices": prices}
