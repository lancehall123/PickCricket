from datetime import datetime

from app.game import utcnow


def get_now() -> datetime:
    """Current UTC time as a dependency, so tests can replace it."""
    return utcnow()
