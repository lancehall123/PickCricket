from app.models import Player, PlayerPerformance
from sqlalchemy.orm import Session
from collections import defaultdict
from fastapi import Depends
from app.database import get_db
def update_player_costs(db: Session = Depends(get_db)):
    print("🔄 Calculating player costs...")

    player_scores = defaultdict(lambda: {"points": 0, "details": []})

    # Step 1: Get all performances
    performances = db.query(PlayerPerformance).all()

    for p in performances:
        name = p.player.name if p.player else f"ID {p.player_id}"
        key = p.player.external_id if p.player else None
        if not key:
            continue

        score = 0
        details = []

        # Batting
        if p.batting_runs is not None:
            runs = p.batting_runs or 0
            balls = p.batting_balls or 0
            fours = p.batting_fours or 0
            sixes = p.batting_sixes or 0

            score += runs
            if fours: score += fours * 2; details.append(f"{fours} fours (+2 each)")
            if sixes: score += sixes * 4; details.append(f"{sixes} sixes (+4 each)")
            if runs >= 100:
                score += 30; details.append("century bonus (+30)")
            elif runs >= 50:
                score += 10; details.append("half-century bonus (+10)")

            if runs == 0 and balls > 0:
                if balls == 1:
                    score -= 5; details.append("first-ball duck (-5)")
                elif balls <= 3:
                    score -= 2; details.append("duck (≤3 balls, -2)")
                else:
                    score -= 8; details.append("long duck (≥4 balls, -8)")

            if balls >= 10:
                sr = (runs / balls) * 100
                if sr >= 150:
                    score += 8; details.append(f"SR {sr:.1f} (150+, +8)")
                elif sr >= 100:
                    score += 4; details.append(f"SR {sr:.1f} (100+, +4)")
                elif sr < 50:
                    score -= 4; details.append(f"SR {sr:.1f} (<50, -4)")

            if not p.dismissal_text or p.dismissal_text.lower() in ("no", "not out"):
                score += 5; details.append("not out bonus (+5)")

        # Bowling
        if p.bowling_wickets is not None:
            wickets = p.bowling_wickets or 0
            overs = p.bowling_overs or 0.0
            runs_conceded = p.bowling_runs or 0
            dot_balls = p.bowling_dotballs or 0

            score += wickets * 20
            score += dot_balls; details.append(f"{dot_balls} dot balls (+1 each)")
            if wickets >= 5:
                score += 20; details.append("5-wicket haul (+20)")
            elif wickets >= 3:
                score += 10; details.append("3-wicket haul (+10)")

            if overs >= 2:
                econ = runs_conceded / overs if overs else 0
                if econ <= 4:
                    score += 10; details.append(f"econ {econ:.2f} (≤4.0, +10)")
                elif econ <= 5:
                    score += 6; details.append(f"econ {econ:.2f} (≤5.0, +6)")
                elif econ <= 6:
                    score += 3; details.append(f"econ {econ:.2f} (≤6.0, +3)")
                elif econ >= 9:
                    score -= 6; details.append(f"econ {econ:.2f} (≥9.0, -6)")

        # Fielding
        catches = p.fielding_catches or 0
        stumpings = p.fielding_stumpings or 0
        runouts = p.fielding_runouts or 0

        score += catches * 10
        score += stumpings * 15
        score += runouts * 10

        if catches: details.append(f"{catches} catches (+10 each)")
        if stumpings: details.append(f"{stumpings} stumpings (+15 each)")
        if runouts: details.append(f"{runouts} runouts (+10 each)")

        player_scores[key]["points"] += score
        player_scores[key]["details"].extend(details)

    # Step 2: Store scores and costs
    for pid, data in player_scores.items():
        player = db.query(Player).filter(Player.external_id == pid).first()
        if player:
            player.total_points = data["points"]
            player.cost = max(6, round(data["points"] / 50, 1))  # Adjust scaling
            player.points_breakdown = "; ".join(data["details"])

    db.commit()
    print("✅ Player costs and breakdowns saved.")
    return {"message": "Player costs and breakdowns updated."}
def calculate_player_costs(db: Session):
    print("🔄 Calculating player costs...")

    points_by_player = defaultdict(int)

    for perf in db.query(PlayerPerformance).all():
        pid = perf.player_id
        points = 0
        points += (perf.batting_runs or 0)
        points += (perf.batting_fours or 0) * 2
        points += (perf.batting_sixes or 0) * 4
        points += (perf.bowling_wickets or 0) * 20
        points += (perf.bowling_dotballs or 0) * 2
        points += (perf.fielding_runouts or 0) * 10
        points += (perf.fielding_stumpings or 0) * 15
        points += (perf.fielding_catches or 0) * 10
        points_by_player[pid] += points

    if not points_by_player:
        print("⚠️ No player performances found.")
        return

    max_points = max(points_by_player.values())

    for pid, total_points in points_by_player.items():
        player = db.query(Player).filter(Player.external_id == pid).first()
        if player:
            cost = round(6 + 9 * (total_points / max_points), 2)  # Scale to 6–15
            print(f"→ {player.name}: {total_points} pts → cost {cost}")
            player.cost = cost

    db.commit()
    return print("✅ Player costs saved.")
    


def update_total_points(db: Session):
    players = db.query(PlayerPerformance).all()
    totals = defaultdict(int)

    for p in players:
        pid = p.player_id
        score = 0

        # Basic scoring logic
        score += (p.batting_runs or 0)
        score += (p.batting_fours or 0) * 2
        score += (p.batting_sixes or 0) * 4
        score += (p.bowling_wickets or 0) * 20
        score += (p.fielding_catches or 0) * 10
        score += (p.fielding_stumpings or 0) * 15
        score += (p.fielding_runouts or 0) * 10

        totals[pid] += score

    for pid, points in totals.items():
        player = db.query(Player).filter(Player.external_id == pid).first()
        if player:
            player.total_points = points

    db.commit()
