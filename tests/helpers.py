from datetime import date

from app.models import Match, Player, PlayerPerformance


def make_players(db, n=15, cost=8.0):
    """n players with ids 1..n and external ids 101..100+n.

    They are spread over five clubs (so any 11 of them meet the club limit),
    players 1 and 4 play women's cricket, players 2 and 5 junior cricket.
    """
    players = [Player(id=i, name=f"Player {i}", external_id=100 + i,
                      team=f"Club{'ABCDE'[i % 5]} CC 1st XI", cost=cost,
                      is_womens=i in (1, 4), is_junior=i in (2, 5))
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


def make_user(db, username, is_admin=False):
    """A user without a real password hash (fast; can't log in)."""
    from app.models import User
    user = User(username=username, display_name=username.title(), password_hash="x", is_admin=is_admin)
    db.add(user)
    db.commit()
    return user


def new_team(db, name, ids, captain, now):
    """Create a team for a fresh user named after the team."""
    from app import game
    import re
    username = re.sub(r"[^a-z0-9]", "", name.lower()) or "user"
    from app.models import User
    while db.query(User).filter_by(username=username).first():
        username += "x"
    return game.create_team(db, make_user(db, username), name, ids, captain, now)
