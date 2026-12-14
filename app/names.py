"""Shorter, friendlier club and team names for display."""
from __future__ import annotations

import re

_CLUB = re.compile(r"^(.*?\bCC)\b[\s,]*(.*)$")


def split_team(team: str | None) -> tuple[str, str]:
    """Split a results-site team name into (club, side).

    "Crosby CC, Isle of Man T20 2nd XI" -> ("Crosby CC", "T20 2nd XI")
    """
    if not team:
        return "", ""
    text = " ".join(team.replace(", Isle of Man", "").split())
    m = _CLUB.match(text)
    if not m:
        return text, ""
    return m.group(1), m.group(2)


def short_team(team: str | None) -> str:
    club, side = split_team(team)
    return f"{club} {side}".strip()


def initials(name: str | None) -> str:
    parts = [p for p in (name or "").split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"
