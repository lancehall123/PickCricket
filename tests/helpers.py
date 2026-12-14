from datetime import date

from app.models import Match, Player, PlayerPerformance


def make_players(db, n=15, cost=8.0):
    """n players with ids 1..n and external ids 101..100+n."""
    players = [Player(id=i, name=f"Player {i}", external_id=100 + i, team="Club", cost=cost)
               for i in range(1, n + 1)]
    db.add_all(players)
    db.commit()
    return players


def add_runs(db, player_id, runs, on, match_id):
    """Give player `player_id` an innings of `runs` (out, 1 run a ball... capped
    under 10 balls so no strike-rate points) in a match on date `on`."""
    if db.get(Match, match_id) is None:
        db.add(Match(id=match_id, result_id=match_id, match_date=on))
        db.commit()
    db.add(PlayerPerformance(match_id=match_id, player_id=100 + player_id,
                             batting_runs=runs, batting_balls=min(runs, 9) or 1,
                             dismissal_text="b X"))
    db.commit()


XI = list(range(1, 12))
