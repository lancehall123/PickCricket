"""Fantasy points scoring and player pricing.

This module holds the only copy of the scoring rules. Everything that needs
points (the leaderboard, player totals, player costs) goes through
`score_performance`, so the numbers always agree.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models import Player, PlayerPerformance

# --- Points table -----------------------------------------------------------
# Change the game's rules here and nowhere else.

RUN = 1
FOUR_BONUS = 2
SIX_BONUS = 4
HALF_CENTURY_BONUS = 10
CENTURY_BONUS = 30
NOT_OUT_BONUS = 5

DUCK_FIRST_BALL = -5    # out first ball
DUCK_SHORT = -2         # out for 0 within 2-3 balls
DUCK_LONG = -8          # out for 0 after 4+ balls

STRIKE_RATE_MIN_BALLS = 10
STRIKE_RATE_BANDS = [   # (minimum strike rate, points); first match wins
    (150, 8),
    (100, 4),
]
STRIKE_RATE_SLOW = (50, -4)  # below this strike rate

WICKET = 20
THREE_WICKET_BONUS = 10
FIVE_WICKET_BONUS = 20
DOT_BALL = 1

ECONOMY_MIN_BALLS = 12  # 2 overs
ECONOMY_BANDS = [       # (maximum runs per over, points); first match wins
    (4.0, 10),
    (5.0, 6),
    (6.0, 3),
]
ECONOMY_EXPENSIVE = (9.0, -6)  # this many runs per over or more

CATCH = 10
STUMPING = 15
RUN_OUT = 10

# --- Pricing ----------------------------------------------------------------

MIN_COST = 6.0
MAX_COST = 15.0
DEFAULT_COST = MIN_COST  # players with no performances yet

# Dismissal texts on the scorecard that mean the batter batted and was not out.
NOT_OUT_DISMISSALS = ("no", "not out", "rtno")
DID_NOT_BAT = ("dnb", "")


@dataclass
class Score:
    points: int = 0
    details: list[str] = field(default_factory=list)

    def add(self, points: int, detail: str) -> None:
        self.points += points
        self.details.append(detail)


def overs_to_balls(overs: float | None) -> int:
    """Convert cricket overs notation (3.4 = 3 overs and 4 balls) to balls."""
    if not overs:
        return 0
    whole = int(overs)
    part = round((overs - whole) * 10)
    return whole * 6 + part


def balls_to_overs(balls: int) -> float:
    """Convert balls back to cricket overs notation."""
    return balls // 6 + (balls % 6) / 10


def _dismissal_kind(text: str | None) -> str:
    """Return 'dnb', 'not_out' or 'out' for a scorecard dismissal text."""
    t = (text or "").strip().lower()
    if t in DID_NOT_BAT:
        return "dnb"
    # Not-out texts can carry a name in brackets, e.g. "rtno (A Player)".
    if t.split(" ")[0] in NOT_OUT_DISMISSALS or t == "not out":
        return "not_out"
    return "out"


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def score_performance(p: PlayerPerformance) -> Score:
    """Score one player's batting, bowling and fielding in one match."""
    s = Score()

    # --- Batting ---
    kind = _dismissal_kind(p.dismissal_text)
    if kind != "dnb":
        runs = p.batting_runs or 0
        balls = p.batting_balls or 0
        fours = p.batting_fours or 0
        sixes = p.batting_sixes or 0

        if runs:
            s.add(runs * RUN, f"{runs} runs")
        if fours:
            s.add(fours * FOUR_BONUS, f"{_plural(fours, 'four')} (+{FOUR_BONUS} each)")
        if sixes:
            s.add(sixes * SIX_BONUS, f"{_plural(sixes, 'six', 'sixes')} (+{SIX_BONUS} each)")

        if runs >= 100:
            s.add(CENTURY_BONUS, f"century (+{CENTURY_BONUS})")
        elif runs >= 50:
            s.add(HALF_CENTURY_BONUS, f"half-century (+{HALF_CENTURY_BONUS})")

        if kind == "out" and runs == 0 and balls > 0:
            if balls == 1:
                s.add(DUCK_FIRST_BALL, f"first-ball duck ({DUCK_FIRST_BALL})")
            elif balls <= 3:
                s.add(DUCK_SHORT, f"duck ({DUCK_SHORT})")
            else:
                s.add(DUCK_LONG, f"duck after {balls} balls ({DUCK_LONG})")

        if balls >= STRIKE_RATE_MIN_BALLS:
            sr = runs / balls * 100
            for minimum, pts in STRIKE_RATE_BANDS:
                if sr >= minimum:
                    s.add(pts, f"strike rate {sr:.1f} (+{pts})")
                    break
            else:
                slow, pts = STRIKE_RATE_SLOW
                if sr < slow:
                    s.add(pts, f"strike rate {sr:.1f} ({pts})")

        if kind == "not_out":
            s.add(NOT_OUT_BONUS, f"not out (+{NOT_OUT_BONUS})")

    # --- Bowling ---
    balls_bowled = overs_to_balls(p.bowling_overs)
    wickets = p.bowling_wickets or 0
    if balls_bowled or wickets:
        dots = p.bowling_dotballs or 0
        conceded = p.bowling_runs or 0

        if wickets:
            s.add(wickets * WICKET, f"{_plural(wickets, 'wicket')} (+{WICKET} each)")
        if wickets >= 5:
            s.add(FIVE_WICKET_BONUS, f"5-wicket haul (+{FIVE_WICKET_BONUS})")
        elif wickets >= 3:
            s.add(THREE_WICKET_BONUS, f"3-wicket haul (+{THREE_WICKET_BONUS})")
        if dots:
            s.add(dots * DOT_BALL, f"{_plural(dots, 'dot ball')} (+{DOT_BALL} each)")

        if balls_bowled >= ECONOMY_MIN_BALLS:
            econ = conceded / (balls_bowled / 6)
            for maximum, pts in ECONOMY_BANDS:
                if econ <= maximum:
                    s.add(pts, f"economy {econ:.2f} (+{pts})")
                    break
            else:
                expensive, pts = ECONOMY_EXPENSIVE
                if econ >= expensive:
                    s.add(pts, f"economy {econ:.2f} ({pts})")

    # --- Fielding ---
    catches = p.fielding_catches or 0
    stumpings = p.fielding_stumpings or 0
    run_outs = p.fielding_runouts or 0
    if catches:
        s.add(catches * CATCH, f"{_plural(catches, 'catch', 'catches')} (+{CATCH} each)")
    if stumpings:
        s.add(stumpings * STUMPING, f"{_plural(stumpings, 'stumping')} (+{STUMPING} each)")
    if run_outs:
        s.add(run_outs * RUN_OUT, f"{_plural(run_outs, 'run out')} (+{RUN_OUT} each)")

    return s


def player_leaderboard(db: Session) -> list[dict]:
    """Every player's points, match by match, best first."""
    players: dict[str, dict] = {}

    for p in db.query(PlayerPerformance).all():
        name = p.player.name if p.player else f"ID {p.player_id}"
        score = score_performance(p)
        entry = players.setdefault(name, {"player": name, "points": 0, "matches": []})
        entry["points"] += score.points
        entry["matches"].append({
            "match_id": p.match_id,
            "date": str(p.match.match_date) if p.match and p.match.match_date else "",
            "points": score.points,
            "details": "; ".join(score.details),
        })

    return sorted(players.values(), key=lambda e: e["points"], reverse=True)


def scale_costs(avg_points: dict[int, float]) -> dict[int, float]:
    """Map each player's average points per match onto MIN_COST..MAX_COST."""
    if not avg_points:
        return {}
    lo, hi = min(avg_points.values()), max(avg_points.values())
    if hi == lo:
        return {pid: MIN_COST for pid in avg_points}
    return {
        pid: round(MIN_COST + (avg - lo) / (hi - lo) * (MAX_COST - MIN_COST), 1)
        for pid, avg in avg_points.items()
    }


def recalculate_player_stats(db: Session) -> int:
    """Store total points, a points breakdown and a cost on every player.

    Cost is based on average points per match, so a player is not priced up
    just for having played more games. Returns the number of players updated.
    """
    totals: dict[int, int] = defaultdict(int)
    matches: dict[int, int] = defaultdict(int)
    breakdowns: dict[int, list[str]] = defaultdict(list)

    for p in db.query(PlayerPerformance).all():
        if p.player_id is None:
            continue
        score = score_performance(p)
        totals[p.player_id] += score.points
        matches[p.player_id] += 1
        if score.details:
            date = p.match.match_date if p.match else ""
            breakdowns[p.player_id].append(f"{date}: {score.points} pts ({', '.join(score.details)})")

    costs = scale_costs({pid: totals[pid] / matches[pid] for pid in totals})

    updated = 0
    for player in db.query(Player).all():
        pid = player.external_id
        player.total_points = totals.get(pid, 0)
        player.points_breakdown = "; ".join(breakdowns.get(pid, []))
        player.cost = costs.get(pid, DEFAULT_COST)
        updated += 1

    db.commit()
    return updated
