"""Fantasy game rules: gameweeks, team selection, locking and team scoring.

How a season works:
- The season is split into weekly gameweeks. Each has a deadline.
- A team can be changed freely until a deadline. At the deadline the current
  XI (and captain) is locked in for that gameweek.
- Each locked player scores the points from their matches played during that
  gameweek. The captain scores double.

Locking happens lazily: before a team is changed or scored, every gameweek
whose deadline has passed gets a copy of the team as it stood. That gives the
same result as locking at the exact deadline, because a team cannot change
after a deadline without first being locked.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models import (
    FantasyTeam,
    FantasyTeamPlayer,
    Gameweek,
    GameweekSelection,
    Match,
    Player,
    PlayerPerformance,
    User,
)
from app.names import split_team
from app.scoring import DEFAULT_COST, score_performance

TEAM_SIZE = 11
BUDGET = 100.0
MAX_PER_CLUB = 4
MIN_WOMENS = 2   # players who play women's cricket
MIN_JUNIORS = 2  # players who play junior cricket
CAPTAIN_MULTIPLIER = 2
LOCAL_TZ = ZoneInfo("Europe/Isle_of_Man")


class SelectionError(ValueError):
    """A team selection breaks the rules. The message is safe to show users."""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# --- Gameweeks --------------------------------------------------------------

def generate_gameweeks(db: Session, season: str, first_day: date, weeks: int) -> list[Gameweek]:
    """Create weekly gameweeks running Monday to Sunday.

    Each deadline is midnight at the start of the gameweek, Isle of Man time.
    Gameweeks that already exist for the season are left alone.
    """
    if first_day.weekday() != 0:
        raise ValueError("first_day must be a Monday")

    existing = {gw.number for gw in db.query(Gameweek).filter_by(season=season)}
    created = []
    for n in range(1, weeks + 1):
        if n in existing:
            continue
        start = first_day + timedelta(weeks=n - 1)
        gw = Gameweek(
            season=season,
            number=n,
            start_date=start,
            end_date=start + timedelta(days=6),
            deadline=deadline_for(start),
        )
        db.add(gw)
        created.append(gw)
    db.commit()
    return created


def deadline_for(start: date) -> datetime:
    """Midnight at the start of a gameweek's first day, Isle of Man time, as naive UTC."""
    local = datetime.combine(start, time(0, 0), tzinfo=LOCAL_TZ)
    return local.astimezone(UTC).replace(tzinfo=None)


def next_gameweek(db: Session, now: datetime) -> Gameweek | None:
    """The gameweek that changes made now will count for."""
    return (
        db.query(Gameweek)
        .filter(Gameweek.deadline > now)
        .order_by(Gameweek.deadline)
        .first()
    )


def locked_gameweeks(db: Session, now: datetime, season: str | None = None) -> list[Gameweek]:
    query = db.query(Gameweek).filter(Gameweek.deadline <= now)
    if season is not None:
        query = query.filter(Gameweek.season == season)
    return query.order_by(Gameweek.deadline).all()


def current_season(db: Session, now: datetime) -> str | None:
    """The season of the next deadline, or else of the most recent one."""
    gw = next_gameweek(db, now)
    if gw is None:
        gw = db.query(Gameweek).order_by(Gameweek.deadline.desc()).first()
    return gw.season if gw else None


# --- Selection --------------------------------------------------------------

def validate_selection(db: Session, player_ids: list[int], captain_id: int | None) -> list[Player]:
    """Check a proposed XI against the rules and return its players."""
    if len(player_ids) != TEAM_SIZE:
        raise SelectionError(f"A team must have exactly {TEAM_SIZE} players.")
    if len(set(player_ids)) != len(player_ids):
        raise SelectionError("A player can only be picked once.")
    if captain_id is None:
        raise SelectionError("Choose a captain.")
    if captain_id not in player_ids:
        raise SelectionError("The captain must be one of the selected players.")

    players = db.query(Player).filter(Player.id.in_(player_ids)).all()
    if len(players) != len(player_ids):
        raise SelectionError("One or more selected players do not exist.")

    total = sum(p.cost if p.cost is not None else DEFAULT_COST for p in players)
    if total > BUDGET + 1e-9:
        raise SelectionError(f"Team costs {total:.1f}, over the budget of {BUDGET:.0f}.")

    clubs = Counter(club_of(p) for p in players)
    for club, n in clubs.most_common():
        if club and n > MAX_PER_CLUB:
            raise SelectionError(f"You have {n} players from {club}. The most from one club is {MAX_PER_CLUB}.")

    womens = {p.id for p in players if p.is_womens}
    juniors = {p.id for p in players if p.is_junior}
    if len(womens) < MIN_WOMENS:
        raise SelectionError(f"Pick at least {_players_who(MIN_WOMENS)} women's cricket "
                             f"(you have {len(womens)}).")
    if len(juniors) < MIN_JUNIORS:
        raise SelectionError(f"Pick at least {_players_who(MIN_JUNIORS)} junior cricket "
                             f"(you have {len(juniors)}).")
    if len(womens | juniors) < MIN_WOMENS + MIN_JUNIORS:
        raise SelectionError("One player can't count as both a women's and a junior pick: "
                             "add another women's or junior player.")
    return players


def _players_who(n: int) -> str:
    return "1 player who plays" if n == 1 else f"{n} players who play"


def club_of(player: Player) -> str:
    return split_team(player.team)[0]


def lock_past_gameweeks(db: Session, team: FantasyTeam, now: datetime) -> None:
    """Copy the team's current XI into every passed gameweek not yet locked.

    Gameweeks whose deadline came before the current XI was picked are
    skipped: the team didn't exist then, or was empty (e.g. cleared for a new
    season), so it has nothing to lock for them.
    """
    done = {
        gw_id
        for (gw_id,) in db.query(GameweekSelection.gameweek_id).filter_by(team_id=team.id).distinct()
    }
    picked = team.selected_at or team.created_at
    for gw in locked_gameweeks(db, now):
        if gw.id in done or gw.deadline <= picked:
            continue
        for tp in team.players:
            db.add(GameweekSelection(
                team_id=team.id, gameweek_id=gw.id,
                player_id=tp.player_id, is_captain=tp.is_captain,
            ))
    db.commit()


def clean_team_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise SelectionError("Give your team a name.")
    if len(name) > 50:
        raise SelectionError("Team names can be at most 50 characters.")
    return name


def create_team(db: Session, user: User, name: str, player_ids: list[int],
                captain_id: int | None, now: datetime) -> FantasyTeam:
    """Create the user's team. Each user has one."""
    if db.query(FantasyTeam).filter_by(user_id=user.id).first():
        raise SelectionError("You already have a team.")
    name = clean_team_name(name)
    validate_selection(db, player_ids, captain_id)

    team = FantasyTeam(name=name, created_at=now, selected_at=now, user_id=user.id)
    team.players = [
        FantasyTeamPlayer(player_id=pid, is_captain=(pid == captain_id)) for pid in player_ids
    ]
    db.add(team)
    db.commit()
    db.refresh(team)
    return team


def rename_team(db: Session, team: FantasyTeam, name: str) -> None:
    team.name = clean_team_name(name)
    db.commit()


def update_selection(db: Session, team: FantasyTeam, player_ids: list[int],
                     captain_id: int | None, now: datetime) -> None:
    """Change the team for the next deadline, locking past gameweeks first."""
    validate_selection(db, player_ids, captain_id)
    lock_past_gameweeks(db, team, now)
    team.players = [
        FantasyTeamPlayer(player_id=pid, is_captain=(pid == captain_id)) for pid in player_ids
    ]
    team.selected_at = now
    db.commit()


def default_team_name(user: User) -> str:
    return f"{user.display_name}'s XI"[:50]


@dataclass
class SaveResult:
    team: FantasyTeam
    complete: bool          # the picks are a legal XI, and are now the team in play
    problem: str | None     # why not, when they aren't
    has_xi: bool            # the team has a complete XI in play (this one or an earlier one)


def draft_picks(team: FantasyTeam) -> tuple[list[int], int | None] | None:
    if not team or not team.draft:
        return None
    d = json.loads(team.draft)
    return d.get("player_ids", []), d.get("captain_id")


def _draft_problem(player_ids: list[int], captain_id: int | None, error: SelectionError) -> str:
    missing = TEAM_SIZE - len(player_ids)
    if missing > 0:
        return f"Pick {missing} more player{'s' if missing != 1 else ''}."
    if captain_id is None:
        return "Choose a captain."
    return str(error)


def save_picks(db: Session, user: User, player_ids: list[int], captain_id: int | None,
               now: datetime, name: str | None = None) -> SaveResult:
    """Save picks as they're made, creating the user's team if needed.

    A legal XI becomes the team in play at once. Anything else is kept as a
    draft, and the last legal XI (if any) carries on playing until the draft
    is finished.
    """
    if len(player_ids) > TEAM_SIZE:
        raise SelectionError(f"A team can have at most {TEAM_SIZE} players.")
    if len(set(player_ids)) != len(player_ids):
        raise SelectionError("A player can only be picked once.")
    if captain_id is not None and captain_id not in player_ids:
        captain_id = None
    if player_ids and db.query(Player).filter(Player.id.in_(player_ids)).count() != len(player_ids):
        raise SelectionError("One or more selected players do not exist.")

    team = db.query(FantasyTeam).filter_by(user_id=user.id).first()
    new_name = clean_team_name(name) if name is not None and (team or name.strip()) else None
    if team is None:
        team = FantasyTeam(name=new_name or default_team_name(user), created_at=now,
                           selected_at=now, user_id=user.id)
        db.add(team)
        db.flush()
    elif new_name:
        team.name = new_name

    try:
        validate_selection(db, player_ids, captain_id)
    except SelectionError as e:
        team.draft = json.dumps({"player_ids": player_ids, "captain_id": captain_id})
        db.commit()
        return SaveResult(team, False, _draft_problem(player_ids, captain_id, e), bool(team.players))
    update_selection(db, team, player_ids, captain_id, now)
    team.draft = None
    db.commit()
    return SaveResult(team, True, None, True)


# --- Scoring ----------------------------------------------------------------

@dataclass
class PlayerWeek:
    player_id: int
    name: str
    is_captain: bool
    points: int  # after the captain multiplier


def _points_by_player(db: Session, gw: Gameweek) -> dict[int, int]:
    """Fantasy points per player (keyed by Player.id) for a gameweek's matches."""
    rows = (
        db.query(PlayerPerformance, Player.id)
        .join(Match, PlayerPerformance.match_id == Match.id)
        .join(Player, PlayerPerformance.player_id == Player.external_id)
        .filter(Match.match_date >= gw.start_date, Match.match_date <= gw.end_date)
        .all()
    )
    totals: dict[int, int] = defaultdict(int)
    for perf, player_id in rows:
        totals[player_id] += score_performance(perf).points
    return totals


def team_gameweek_breakdown(db: Session, team_id: int, gw: Gameweek,
                            points: dict[int, int] | None = None) -> list[PlayerWeek]:
    if points is None:
        points = _points_by_player(db, gw)
    picks = db.query(GameweekSelection).filter_by(team_id=team_id, gameweek_id=gw.id).all()
    out = []
    for pick in picks:
        base = points.get(pick.player_id, 0)
        out.append(PlayerWeek(
            player_id=pick.player_id,
            name=pick.player.display_name or pick.player.name,
            is_captain=pick.is_captain,
            points=base * CAPTAIN_MULTIPLIER if pick.is_captain else base,
        ))
    return sorted(out, key=lambda p: -p.points)


def standings(db: Session, now: datetime, season: str | None = None) -> list[dict]:
    """All teams ranked by total points over a season's locked gameweeks.

    Defaults to the current season.
    """
    teams = db.query(FantasyTeam).all()
    for team in teams:
        lock_past_gameweeks(db, team, now)

    season = season or current_season(db, now)
    gameweeks = locked_gameweeks(db, now, season)
    weekly: dict[int, dict[int, int]] = defaultdict(dict)  # team -> gw number -> points
    for gw in gameweeks:
        points = _points_by_player(db, gw)
        for team in teams:
            breakdown = team_gameweek_breakdown(db, team.id, gw, points)
            if breakdown:
                weekly[team.id][gw.number] = sum(p.points for p in breakdown)

    table = [
        {
            "team_id": team.id,
            "name": team.name,
            "manager": team.user.display_name if team.user else None,
            "points": sum(weekly[team.id].values()),
            "gameweeks": weekly[team.id],
        }
        for team in teams
    ]
    table.sort(key=lambda row: (-row["points"], row["name"].lower()))
    rank = 0
    for i, row in enumerate(table):
        if i == 0 or row["points"] != table[i - 1]["points"]:
            rank = i + 1
        row["rank"] = rank
    return table
