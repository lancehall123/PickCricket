from sqlalchemy.orm import Session
from app.models import PlayerPerformance, Player
from collections import defaultdict
import os

def calculate_leaderboard(db: Session):
    from collections import defaultdict

    all_perfs = db.query(PlayerPerformance).all()
    grouped_scores = defaultdict(lambda: defaultdict(lambda: {"points": 0, "details": "", "date": ""}))

    for p in all_perfs:
        name = p.player.name if p.player else f"ID {p.player_id}"
        match_id = p.match_id
        match_date = str(p.match.match_date) if p.match and p.match.match_date else ""

        score = 0
        details = []

        # --- Batting ---
        if p.batting_runs is not None and p.batting_balls is not None:
            runs = p.batting_runs or 0
            balls = p.batting_balls or 0
            fours = p.batting_fours or 0
            sixes = p.batting_sixes or 0

            score += runs
            if runs: details.append(f"{runs} runs")
            if fours: score += fours * 2; details.append(f"{fours} fours (+2 each)")
            if sixes: score += sixes * 4; details.append(f"{sixes} sixes (+4 each)")

            if runs >= 100:
                score += 30; details.append("century bonus (+30)")
            elif runs >= 50:
                score += 10; details.append("half-century bonus (+10)")

            if runs == 0 and balls > 0:
                if balls == 1: score -= 5; details.append("first-ball duck (-5)")
                elif balls <= 3: score -= 2; details.append("duck (≤3 balls, -2)")
                else: score -= 8; details.append("long duck (≥4 balls, -8)")

            if balls >= 10:
                sr = (runs / balls) * 100
                if sr >= 150: score += 8; details.append(f"SR {sr:.1f} (150+, +8)")
                elif sr >= 100: score += 4; details.append(f"SR {sr:.1f} (100+, +4)")
                elif sr < 50: score -= 4; details.append(f"SR {sr:.1f} (<50, -4)")

            if not p.dismissal_text or p.dismissal_text.lower() in ("no", "not out"):
                score += 5; details.append("not out bonus (+5)")

        # --- Bowling ---
        if p.bowling_wickets is not None or p.bowling_overs:
            wickets = p.bowling_wickets or 0
            overs = p.bowling_overs or 0.0
            dotballs = p.bowling_dotballs or 0
            runs_conceded = p.bowling_runs or 0
            if p.bowling_dotballs:
                score += dotballs * 2; details.append(f"{dotballs} dot balls")
            if wickets:
                score += wickets * 20; details.append(f"{wickets} wickets (+20 each)")

            if wickets >= 5: score += 20; details.append("5-wicket haul (+20)")
            elif wickets >= 3: score += 10; details.append("3-wicket haul (+10)")

            if overs >= 2:
                econ = runs_conceded / overs if overs > 0 else 0
                if econ <= 4: score += 10; details.append(f"econ {econ:.2f} (≤4.0, +10)")
                elif econ <= 5: score += 6; details.append(f"econ {econ:.2f} (≤5.0, +6)")
                elif econ <= 6: score += 3; details.append(f"econ {econ:.2f} (≤6.0, +3)")
                elif econ >= 9: score -= 6; details.append(f"econ {econ:.2f} (≥9.0, -6)")

        # --- Fielding ---
        if p.fielding_catches: score += p.fielding_catches * 10; details.append(f"{p.fielding_catches} catches (+10 each)")
        if p.fielding_stumpings: score += p.fielding_stumpings * 15; details.append(f"{p.fielding_stumpings} stumpings (+15 each)")
        if p.fielding_runouts: score += p.fielding_runouts * 10; details.append(f"{p.fielding_runouts} runouts (+10 each)")

        # Accumulate per-player per-match
        grouped_scores[name][match_id]["points"] += score
        grouped_scores[name][match_id]["details"] += "; " + "; ".join(details)
        grouped_scores[name][match_id]["date"] = match_date

    # Final leaderboard format
    leaderboard = []
    for name, matches in grouped_scores.items():
        total_points = sum(m["points"] for m in matches.values())
        match_entries = [
            {
                "match_id": mid,
                "date": m["date"],
                "points": m["points"],
                "details": m["details"].strip("; ")
            }
            for mid, m in matches.items()
        ]

        leaderboard.append({
            "player": name,
            "points": total_points,
            "matches": match_entries
        })

    return sorted(leaderboard, key=lambda x: x["points"], reverse=True)
def calculate_player_costs(db: Session):
    from app.models import Player, PlayerPerformance
    from collections import defaultdict

    # Total fantasy points and match counts per player
    player_stats = defaultdict(lambda: {"points": 0, "matches": 0})

    for p in db.query(PlayerPerformance).all():
        pid = p.player_id
        points = 0

        # Basic scoring rules — same as your leaderboard
        if p.batting_runs: points += p.batting_runs
        if p.batting_fours: points += p.batting_fours * 2
        if p.batting_sixes: points += p.batting_sixes * 4
        if p.bowling_wickets: points += p.bowling_wickets * 20
        if p.bowling_dotballs: points -= p.bowling_dotballs * 2
        if p.fielding_catches: points += p.fielding_catches * 10
        if p.fielding_stumpings: points += p.fielding_stumpings * 15
        if p.fielding_runouts: points += p.fielding_runouts * 10

        player_stats[pid]["points"] += points
        player_stats[pid]["matches"] += 1

    # Normalize to 6–15 cost range
    avg_points = {
        pid: stats["points"] / stats["matches"]
        for pid, stats in player_stats.items() if stats["matches"] > 0
    }

    if not avg_points:
        return

    min_avg = min(avg_points.values())
    max_avg = max(avg_points.values())

    def scale(val):
        return round(6 + (val - min_avg) / (max_avg - min_avg) * (15 - 6), 1)

    # Apply cost to each player (you can also store it in DB later)
    player_costs = {
        pid: scale(avg)
        for pid, avg in avg_points.items()
    }

    return player_costs
