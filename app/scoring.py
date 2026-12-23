"""Fantasy points scoring and player pricing.

This module holds the only copy of the scoring rules. Everything that needs
points (the leaderboard, player totals, player costs) goes through
`score_performance`, so the numbers always agree.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.models import Match, Player, PlayerPerformance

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
# Players need this many matches in the pricing season to be priced on form.
MIN_MATCHES_FOR_PRICE = 3
# Price for anyone with fewer matches, and for new players found mid-season.
# Mid-range on purpose, so an unknown player is not an obvious bargain.
NEW_PLAYER_COST = 7.5
DEFAULT_COST = NEW_PLAYER_COST  # used wherever a player has no price yet

# Dismissal texts on the scorecard that mean the batter batted and was not out.
# "rtn"/"rtno" are retired not out.
NOT_OUT_DISMISSALS = ("no", "not out", "rtn", "rtno")
# The results site's match format for pairs cricket.
PAIRS_FORMAT_ID = 4
DID_NOT_BAT = ("dnb", "")


@dataclass
class Score:
    points: int = 0
    details: list[str] = field(default_factory=list)
    # (section, points, detail) for each scoring line, e.g. ("Bowling", 60, "3 wickets (+20 each)").
    items: list[tuple[str, int, str]] = field(default_factory=list)
    section: str = ""

    def add(self, points: int, detail: str) -> None:
        self.points += points
        self.details.append(detail)
        self.items.append((self.section, points, detail))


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


def looks_like_pairs(batting: list[tuple[str | None, int | None]]) -> bool:
    """Guess from (dismissal text, runs) pairs whether a match was pairs cricket.

    In pairs cricket nobody is dismissed in the usual way: every batter retires
    when their overs are up ("rtn") or is not out, and being out costs runs, so
    scores can be negative. Normal matches have real dismissals, or at most a
    few not-out batters when no wickets fall.
    """
    batted = [(_dismissal_kind(d), (d or "").strip().lower(), r or 0) for d, r in batting]
    batted = [b for b in batted if b[0] != "dnb"]
    if not batted or any(kind == "out" for kind, _, _ in batted):
        return False
    retired = sum(1 for _, text, _ in batted if text.startswith("rtn"))
    return retired >= 6 or any(runs < 0 for _, _, runs in batted) or len(batted) >= 12


def backfill_pairs(bind) -> int:
    """Set Match.is_pairs where it is unknown, from the stored performances."""
    from sqlalchemy.orm import Session as _Session
    with _Session(bind=bind) as db:
        unknown = db.query(Match).filter(Match.is_pairs.is_(None)).all()
        for match in unknown:
            match.is_pairs = looks_like_pairs([(p.dismissal_text, p.batting_runs) for p in match.performances])
        db.commit()
        return len(unknown)


def score_performance(p: PlayerPerformance, pairs: bool | None = None) -> Score:
    """Score one player's batting, bowling and fielding in one match.

    `pairs` defaults to whether the performance's match was pairs cricket.
    """
    s = Score()
    if pairs is None:
        pairs = bool(p.match and p.match.is_pairs)

    # --- Batting ---
    s.section = "Batting"
    kind = _dismissal_kind(p.dismissal_text)
    if pairs and kind != "dnb":
        # Pairs cricket: runs as recorded (already less the runs lost for each
        # time out, so they can be negative) plus boundary bonuses. Everyone
        # bats a fixed number of overs, so ducks, not-outs, strike rate and
        # milestones don't apply.
        runs = p.batting_runs or 0
        fours = p.batting_fours or 0
        sixes = p.batting_sixes or 0
        if runs:
            s.add(runs * RUN, f"{runs} runs (pairs)")
        if fours:
            s.add(fours * FOUR_BONUS, f"{_plural(fours, 'four')} (+{FOUR_BONUS} each)")
        if sixes:
            s.add(sixes * SIX_BONUS, f"{_plural(sixes, 'six', 'sixes')} (+{SIX_BONUS} each)")
    elif kind != "dnb":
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
    s.section = "Bowling"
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
    s.section = "Fielding"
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


def latest_season(db: Session) -> str | None:
    """The most recent season with matches loaded."""
    row = (
        db.query(Match.season)
        .filter(Match.season.isnot(None), Match.season != "")
        .order_by(Match.match_date.desc())
        .first()
    )
    return row[0] if row else None


def _season_performances(db: Session, season: str | None):
    query = db.query(PlayerPerformance).join(Match, PlayerPerformance.match_id == Match.id)
    if season is not None:
        query = query.filter(Match.season == season)
    return query.all()


def player_leaderboard(db: Session, season: str | None = None) -> list[dict]:
    """Every player's points, match by match, best first.

    Defaults to the latest season loaded.
    """
    season = season or latest_season(db)
    players: dict[int, dict] = {}

    for p in _season_performances(db, season):
        if p.player_id is None:
            continue
        # Keyed by the player's id, not their name: several players share names like "K Hall".
        name = (p.player.display_name or p.player.name) if p.player else f"ID {p.player_id}"
        score = score_performance(p)
        entry = players.setdefault(p.player_id, {
            "id": p.player.id if p.player else None, "player": name,
            "team": p.player.team if p.player else None, "points": 0, "matches": []})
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


def _season_totals(db: Session, season: str | None):
    totals: dict[int, int] = defaultdict(int)
    matches: dict[int, int] = defaultdict(int)
    breakdowns: dict[int, list[str]] = defaultdict(list)
    for p in _season_performances(db, season):
        if p.player_id is None:
            continue
        score = score_performance(p)
        totals[p.player_id] += score.points
        matches[p.player_id] += 1
        if score.details:
            breakdowns[p.player_id].append(
                f"{p.match.match_date}: {score.points} pts ({', '.join(score.details)})"
            )
    return totals, matches, breakdowns


def recalculate_player_stats(db: Session, season: str | None = None) -> int:
    """Store each player's points and breakdown for a season.

    Defaults to the latest season loaded. Prices are left alone: they are set
    once per season with set_prices, so they do not move with hindsight.
    Returns the number of players updated.
    """
    season = season or latest_season(db)
    totals, _, breakdowns = _season_totals(db, season)

    players = db.query(Player).all()
    for player in players:
        pid = player.external_id
        player.total_points = totals.get(pid, 0)
        player.points_breakdown = "; ".join(breakdowns.get(pid, []))
    db.commit()
    refresh_display_names(db.get_bind())
    refresh_player_tags(db.get_bind())
    return len(players)


def set_prices(db: Session, based_on_season: str, fallback_season: str | None = None) -> dict:
    """Price every player from their average points per match in a season.

    Run this before a season starts, based on the previous season. Players
    with fewer than MIN_MATCHES_FOR_PRICE matches that season are priced on
    fallback_season (usually the season before) if they played enough then,
    and otherwise get NEW_PLAYER_COST. Prices set by hand are left alone.
    """
    def averages(season):
        totals, matches, _ = _season_totals(db, season)
        return {pid: totals[pid] / n for pid, n in matches.items() if n >= MIN_MATCHES_FOR_PRICE}

    main = averages(based_on_season)
    older = averages(fallback_season) if fallback_season else {}
    from_older = {pid: avg for pid, avg in older.items() if pid not in main}
    costs = scale_costs({**main, **from_older})

    players = db.query(Player).all()
    automatic = [p for p in players if not p.price_manual]
    for player in automatic:
        player.cost = costs.get(player.external_id, NEW_PLAYER_COST)
    db.commit()
    return {
        "based_on_season": based_on_season,
        "fallback_season": fallback_season,
        "players": len(players),
        "priced_on_form": sum(1 for p in automatic if p.external_id in main),
        "priced_on_fallback": sum(1 for p in automatic if p.external_id in from_older),
        "new_player_price": NEW_PLAYER_COST,
        "kept_manual": len(players) - len(automatic),
    }


MANUAL_PRICE_MIN = 1.0
MANUAL_PRICE_MAX = 50.0


def set_manual_price(db: Session, player: Player, price: float | None) -> None:
    """Fix a player's price by hand, or (price=None) hand it back to "Set prices"."""
    if price is None:
        player.price_manual = False
    else:
        if not MANUAL_PRICE_MIN <= price <= MANUAL_PRICE_MAX:
            raise ValueError(f"A price must be between {MANUAL_PRICE_MIN:.1f} and {MANUAL_PRICE_MAX:.1f}.")
        player.cost = round(price, 1)
        player.price_manual = True
    db.commit()


SECTIONS = ("Batting", "Bowling", "Fielding")


def _short_label(detail: str) -> str:
    """'3 wickets (+20 each)' -> '3 wickets': the points are shown separately."""
    return re.sub(r"\s*\([^()]*\)$", "", detail)


def player_breakdown(db: Session, player: Player, season: str | None) -> dict:
    """A player's points in a season, match by match and line by line."""
    query = (db.query(PlayerPerformance).join(Match, PlayerPerformance.match_id == Match.id)
             .filter(PlayerPerformance.player_id == player.external_id))
    if season:
        query = query.filter(Match.season == season)
    matches = []
    by_section = {name: 0 for name in SECTIONS}
    for perf in query.order_by(Match.match_date.desc(), Match.id.desc()).all():
        score = score_performance(perf)
        m = perf.match
        for section, pts, _ in score.items:
            by_section[section] = by_section.get(section, 0) + pts

        matches.append({
            "match_id": m.id,
            "result_id": m.result_id,
            "date": m.match_date,
            "grade": m.grade or "",
            "home": m.home_team or "",
            "away": m.away_team or "",
            "pairs": bool(m.is_pairs),
            "points": score.points,
            "lines": [{"section": sec, "points": pts, "label": _short_label(detail)}
                      for sec, pts, detail in score.items],
        })
    total = sum(m["points"] for m in matches)
    return {
        "season": season,
        "matches": matches,
        "total": total,
        "played": len(matches),
        "average": round(total / len(matches), 1) if matches else 0,
        "best": max((m["points"] for m in matches), default=0),
        "by_section": by_section,
    }


def player_seasons(db: Session, player: Player) -> list[str]:
    rows = (db.query(Match.season).join(PlayerPerformance, PlayerPerformance.match_id == Match.id)
            .filter(PlayerPerformance.player_id == player.external_id, Match.season.isnot(None))
            .distinct().all())
    return sorted((r[0] for r in rows if r[0]), reverse=True)


def _norm(name: str | None) -> str:
    return " ".join((name or "").split()).lower()


def display_names(players: list[Player]) -> dict[int, str]:
    """What to call each player: their scorecard name, unless others share it.

    Players who share a name ("K Hall") are shown by full name ("Kieran Hall")
    where that tells them apart, otherwise by name and side ("K Hall (Peel CC
    1st XI)"), numbered as a last resort.
    """
    from app.names import short_team

    groups: dict[str, list[Player]] = defaultdict(list)
    for p in players:
        groups[_norm(p.name)].append(p)
    out: dict[int, str] = {}
    for group in groups.values():
        if len(group) == 1:
            out[group[0].id] = group[0].name
            continue
        full_counts = defaultdict(int)
        for p in group:
            full_counts[_norm(p.full_name)] += 1
        labels = {}
        for p in group:
            if p.full_name and full_counts[_norm(p.full_name)] == 1:
                labels[p.id] = p.full_name
            else:
                side = short_team(p.team)
                labels[p.id] = f"{p.name} ({side})" if side else p.name
        seen = defaultdict(int)
        counts = defaultdict(int)
        for label in labels.values():
            counts[_norm(label)] += 1
        for p in sorted(group, key=lambda p: p.id):
            label = labels[p.id]
            if counts[_norm(label)] > 1:
                seen[_norm(label)] += 1
                label = f"{label} {seen[_norm(label)]}"
            out[p.id] = label
    return out


_WOMENS_GRADE = re.compile(r"\bwom[ae]n|\bladies\b|\bgirls\b", re.I)
_JUNIOR_GRADE = re.compile(r"\bunder\s*\d+|\bu\s?\d{2}\b|\bjunior|\bcolts\b|\byouth\b", re.I)


def grade_kind(grade: str | None) -> str | None:
    """'womens', 'junior' or None (open-age men's and mixed cricket)."""
    if grade and _WOMENS_GRADE.search(grade):
        return "womens"
    if grade and _JUNIOR_GRADE.search(grade):
        return "junior"
    return None


def player_tags(db: Session) -> dict[int, tuple[bool, bool]]:
    """(is_womens, is_junior) by player external id.

    Taken from the matches of the latest season each player played in, so
    a junior who has moved up to open-age cricket stops counting as one.
    """
    rows = (db.query(PlayerPerformance.player_id, Match.season, Match.grade)
            .join(Match, PlayerPerformance.match_id == Match.id).all())
    latest: dict[int, str] = {}
    for pid, season, _ in rows:
        if season and (pid not in latest or season > latest[pid]):
            latest[pid] = season
    tags: dict[int, list[bool]] = {}
    for pid, season, grade in rows:
        if season != latest.get(pid):
            continue
        kind = grade_kind(grade)
        t = tags.setdefault(pid, [False, False])
        t[0] |= kind == "womens"
        t[1] |= kind == "junior"
    return {pid: (w, j) for pid, (w, j) in tags.items()}


# Roles. A player who bowled in fewer than ROLE_MIN_BOWLED of their matches
# is a batter. Otherwise it depends on how their batting and bowling points
# compare: under ROLE_SHARE of them from batting is a bowler, over
# 1 - ROLE_SHARE a batter, and in between an all-rounder. Points are counted
# per match with bad days as 0, so one duck or expensive spell doesn't swing it.
ROLES = {"batter": "Batter", "bowler": "Bowler", "allrounder": "All-rounder"}
ROLE_MIN_BOWLED = 0.3
ROLE_SHARE = 0.3


def player_roles(db: Session) -> dict[int, str]:
    """Role by player external id, from all their matches.

    Pairs (softball) matches only count for players who've played no other
    cricket, as everyone bats and bowls in them.
    """
    stats: dict[int, dict[bool, list[int]]] = defaultdict(dict)  # pid -> is_pairs -> [m, bowled, bat, bowl]
    rows = (db.query(PlayerPerformance, Match.is_pairs)
            .join(Match, PlayerPerformance.match_id == Match.id).all())
    for perf, is_pairs in rows:
        if perf.player_id is None:
            continue
        s = stats[perf.player_id].setdefault(bool(is_pairs), [0, 0, 0, 0])
        s[0] += 1
        s[1] += (perf.bowling_overs or 0) > 0
        sections: dict[str, int] = defaultdict(int)
        for section, points, _ in score_performance(perf).items:
            sections[section] += points
        s[2] += max(0, sections["Batting"])
        s[3] += max(0, sections["Bowling"])
    roles = {}
    for pid, by_kind in stats.items():
        matches, bowled, bat, bowl = by_kind.get(False) or by_kind[True]
        if bowled < ROLE_MIN_BOWLED * matches:
            roles[pid] = "batter"
            continue
        share = bat / (bat + bowl) if bat + bowl else 0.5
        roles[pid] = ("bowler" if share < ROLE_SHARE else
                      "batter" if share > 1 - ROLE_SHARE else "allrounder")
    return roles


def refresh_player_tags(bind) -> int:
    """Store every player's women's and junior tags and role. Returns how many changed."""
    from sqlalchemy.orm import Session as _Session
    with _Session(bind=bind) as db:
        tags = player_tags(db)
        roles = player_roles(db)
        changed = 0
        for p in db.query(Player).all():
            if p.external_id not in tags:
                continue  # no matches: nothing to go on, keep what it has
            w, j = tags[p.external_id]
            role = roles.get(p.external_id, p.role)
            if bool(p.is_womens) != w or bool(p.is_junior) != j or p.role != role:
                p.is_womens, p.is_junior, p.role = w, j, role
                changed += 1
        db.commit()
        return changed


def refresh_display_names(bind) -> int:
    """Store every player's display name. Returns how many changed."""
    from sqlalchemy.orm import Session as _Session
    with _Session(bind=bind) as db:
        players = db.query(Player).all()
        names = display_names(players)
        changed = 0
        for p in players:
            if p.display_name != names[p.id]:
                p.display_name = names[p.id]
                changed += 1
        db.commit()
        return changed
