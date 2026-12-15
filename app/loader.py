"""Load a season's match scorecards from Play-Cricket / ResultsVault.

Usage, from the repo root:

    python -m app.loader --season-id 258            # load new matches
    python -m app.loader --season-id 258 --refresh  # re-download every match
    python -m app.loader --offline                  # re-process saved scorecards

The ResultsVault API needs the token in PLAY_CRICKET_API_TOKEN (set in .env or
the environment; see .env.example). Every scorecard downloaded is saved under
data/scorecards/, so a change to the parsing can be applied with --offline
without downloading again or needing a token.

After loading, player points are recalculated for the seasons touched.
Player prices are not changed: set them with POST /admin/prices.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from sqlalchemy.orm import Session
from urllib3.util.retry import Retry

from app.database import SessionLocal, init_db
from app.models import Match, Player, PlayerPerformance
from app.scoring import (PAIRS_FORMAT_ID, balls_to_overs, looks_like_pairs, overs_to_balls,
                         recalculate_player_stats, refresh_display_names)

REPO_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = Path(os.environ.get("SCORECARD_DIR", REPO_ROOT / "data" / "scorecards"))

SITE_URL = "https://crosbyiom.play-cricket.com"
RESULTS_URL = f"{SITE_URL}/Matches"
MAPPING_URL = "https://api.resultsvault.co.uk/rv/mappings/4/12/{result_id}/?apiid=1003&sportid=1"
SCORECARD_URL = "https://api.resultsvault.co.uk/rv/130000/matches/{match_id}/?apiid=1003&strmflg=3"

TIMEOUT = 30          # seconds per request
DELAY = 1.0           # seconds between matches, to go easy on the site
MAX_PAGES = 50        # safety stop for the results listing


class TokenRejected(RuntimeError):
    """The API refused the token: it has expired or is wrong."""


# --- HTTP -------------------------------------------------------------------

class ResultsClient:
    """Talks to the results site. Swap for a fake in tests."""

    def __init__(self, token: str):
        self.session = requests.Session()
        retry = Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET"])
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": f"{SITE_URL}/",
            "Origin": SITE_URL,
        })
        self.api_headers = {"X-IAS-API-REQUEST": token}

    def _api_get(self, url: str) -> requests.Response:
        res = self.session.get(url, headers=self.api_headers, timeout=TIMEOUT)
        if res.status_code in (401, 403):
            raise TokenRejected(
                f"The results API refused the token (HTTP {res.status_code}). "
                "Copy a fresh X-IAS-API-REQUEST value into PLAY_CRICKET_API_TOKEN in .env "
                "(see the README) and run the loader again."
            )
        res.raise_for_status()
        return res

    def result_ids(self, season_id: int) -> list[int]:
        ids: set[int] = set()
        for page in range(1, MAX_PAGES + 1):
            params = {
                "tab": "Result", "selected_season_id": season_id, "seasonchange": "f",
                "season_id": season_id, "view_by": "year", "home_or_away": "both",
                "q[category_id]": "all", "q[gender_id]": "all", "team_id": "", "page": page,
            }
            res = self.session.get(RESULTS_URL, params=params, timeout=TIMEOUT)
            res.raise_for_status()
            found = {
                int(m.group(1))
                for a in BeautifulSoup(res.text, "html.parser").find_all("a", href=True)
                if (m := re.search(r"/website/results/(\d+)", a["href"]))
            }
            if not found:
                break
            ids |= found
        return sorted(ids)

    def match_id(self, result_id: int) -> int | None:
        return self._api_get(MAPPING_URL.format(result_id=result_id)).json().get("object_id1")

    def scorecard(self, match_id: int) -> dict:
        res = self._api_get(SCORECARD_URL.format(match_id=match_id))
        try:
            return json.loads(gzip.decompress(res.content).decode("utf-8"))
        except (OSError, EOFError, json.JSONDecodeError):
            return res.json()


# --- Parsing ----------------------------------------------------------------

def parse_date(ms_date_str):
    match = re.search(r"/Date\((\d+)", ms_date_str or "")
    if match:
        return datetime.fromtimestamp(int(match.group(1)) / 1000, UTC).date()
    return None


def _registered(player_id) -> bool:
    """Registered players have positive ids. Ad-hoc entries for unregistered
    players get small negative ids that are only unique within one match, so
    they are left out rather than merged with other people."""
    return isinstance(player_id, int) and player_id > 0


def parse_performances(match_json: dict) -> dict[int, dict]:
    """Combine a scorecard's batting, bowling and fielding rows per player.

    Returns {player_id: {column: value}} ready for PlayerPerformance.
    """
    perfs = defaultdict(lambda: {
        "batting_runs": 0, "batting_balls": 0, "batting_fours": 0, "batting_sixes": 0,
        "dismissal_text": None, "bowling_balls": 0, "bowling_runs": 0,
        "bowling_wickets": 0, "bowling_dotballs": 0, "fielding_catches": 0,
        "fielding_stumpings": 0, "fielding_runouts": 0, "team_name": "", "is_home": False,
    })

    # Each player's own side, from the team lists (which include bowlers and
    # fielders who did not bat).
    sides = {}
    for team in match_json.get("MatchTeams", []):
        for member in team.get("TeamMembers", []) or []:
            if _registered(member.get("player_id")):
                sides[member["player_id"]] = (team.get("team_name", ""), team.get("is_home", False))

    for team in match_json.get("MatchTeams", []):
        team_name = team.get("team_name", "")
        is_home = team.get("is_home", False)

        for innings in team.get("Innings", []):
            for perf in innings.get("PlayerPerfs", []):
                player_id = perf.get("player_id")
                if not _registered(player_id):
                    continue

                perf_type = perf.get("__type", "")
                p = perfs[player_id]

                # Batting rows sit under the player's own team; bowling and
                # fielding rows sit under the batting side's innings.
                if "Batting" in perf_type:
                    p["team_name"] = team_name
                    p["is_home"] = is_home
                    p["batting_runs"] += perf.get("runs") or 0
                    p["batting_balls"] += perf.get("balls") or 0
                    p["batting_fours"] += perf.get("fours") or 0
                    p["batting_sixes"] += perf.get("sixes") or 0
                    p["dismissal_text"] = perf.get("dismissal_text") or None
                elif "Bowling" in perf_type:
                    p["bowling_balls"] += overs_to_balls(perf.get("overs"))
                    p["bowling_runs"] += perf.get("runs") or 0
                    p["bowling_wickets"] += perf.get("wickets") or 0
                    p["bowling_dotballs"] += perf.get("dot_balls") or 0
                elif "Fielding" in perf_type:
                    p["fielding_catches"] += (perf.get("catches") or 0) + (perf.get("catches_wk") or 0)
                    p["fielding_stumpings"] += perf.get("stumpings") or 0
                    p["fielding_runouts"] += (perf.get("run_outs_a") or 0) + (perf.get("run_outs_u") or 0)

    result = {}
    for player_id, values in perfs.items():
        values = dict(values)
        if player_id in sides:
            values["team_name"], values["is_home"] = sides[player_id]
        values["bowling_overs"] = balls_to_overs(values.pop("bowling_balls"))
        result[player_id] = values
    return result


# --- Saving -----------------------------------------------------------------

def _full_name(member: dict) -> str | None:
    """A team-list entry's full name, e.g. "Kieran Hall", tidied."""
    name = member.get("player_name2") or " ".join(
        part for part in (member.get("f_name"), member.get("l_name")) if part)
    name = " ".join((name or "").split())
    return name or None


def fill_full_names(db: Session, cache_dir: Path | None = None) -> int:
    """Fill in players' full names from saved scorecards. Returns how many changed."""
    changed = 0
    for path in sorted((cache_dir or CACHE_DIR).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for team in data.get("MatchTeams", []) or []:
            for member in team.get("TeamMembers", []) or []:
                full = _full_name(member)
                if not full or not _registered(member.get("player_id")):
                    continue
                player = db.query(Player).filter_by(external_id=member["player_id"]).first()
                if player and player.full_name != full:
                    player.full_name = full
                    changed += 1
    db.commit()
    refresh_display_names(db.get_bind())
    return changed


def save_scorecard(db: Session, match_json: dict, result_id: int) -> str | None:
    """Insert or update a match, its players and their performances.

    Returns the match's season name, or None if the scorecard has no match id.
    """
    match_id = match_json.get("match_id")
    if not match_id:
        return None

    match = db.get(Match, match_id)
    if match is None:
        match = Match(id=match_id, result_id=result_id)
        db.add(match)
    elif result_id and match.result_id != result_id:
        # The newer number wins: callers check no other match already has it.
        match.result_id = result_id
    match.match_date = parse_date(match_json.get("date1"))
    match.home_team = match_json.get("home_name", "")
    match.away_team = match_json.get("away_name", "")
    match.venue = match_json.get("venue_name", "")
    match.grade = match_json.get("grade_name", "")
    match.season = str(match_json.get("season_name", "") or "")
    fmt = match_json.get("match_format_id")
    if isinstance(fmt, int):
        match.is_pairs = fmt == PAIRS_FORMAT_ID
    else:
        match.is_pairs = looks_like_pairs([(v.get("dismissal_text"), v.get("batting_runs"))
                                           for v in parse_performances(match_json).values()])

    for team in match_json.get("MatchTeams", []):
        team_name = team.get("team_name")
        for member in team.get("TeamMembers", []):
            external_id = member.get("player_id")
            name = member.get("player_name3") or member.get("player_name")
            if not _registered(external_id) or not name:
                continue
            full_name = _full_name(member)
            player = db.query(Player).filter_by(external_id=external_id).first()
            if player is None:
                db.add(Player(name=name, full_name=full_name, external_id=external_id, team=team_name,
                              profile_image_url=member.get("profile_image_url")))
            else:
                if team_name:
                    player.team = team_name  # follow players who move club
                if full_name:
                    player.full_name = full_name
    db.flush()

    for player_id, values in parse_performances(match_json).items():
        existing = db.query(PlayerPerformance).filter_by(match_id=match_id, player_id=player_id).first()
        if existing:
            for column, value in values.items():
                setattr(existing, column, value)
        else:
            db.add(PlayerPerformance(match_id=match_id, player_id=player_id, **values))

    db.commit()
    return match.season


def _cache_path(cache_dir: Path, result_id: int) -> Path:
    return cache_dir / f"{result_id}.json"


class ScorecardError(ValueError):
    """Pasted scorecard data cannot be used. The message is safe to show users."""


MAX_PASTE_BYTES = 2_000_000


def parse_result_ref(text: str) -> int:
    """Accept a result link (.../website/results/7668878) or just the number."""
    text = (text or "").strip()
    match = re.search(r"/results/(\d+)", text) or re.fullmatch(r"(\d+)", text)
    if not match:
        raise ScorecardError("Paste the result's link (it ends in /results/ and a number) or just the number.")
    return int(match.group(1))


def check_scorecard(data) -> dict:
    """Make sure pasted JSON is a full match scorecard, not some other response."""
    if not isinstance(data, dict):
        raise ScorecardError("That is not a scorecard. Copy the response of the "
                             "api.resultsvault.co.uk/rv/130000/matches/... request.")
    if "object_id1" in data and "MatchTeams" not in data:
        raise ScorecardError("That is the match-number lookup, not the scorecard. Copy the "
                             "response of the request whose address contains /matches/ instead.")
    teams = data.get("MatchTeams")
    if not data.get("match_id") or not isinstance(teams, list) or len(teams) != 2:
        raise ScorecardError("That does not look like a full scorecard (no match id or teams). Copy the "
                             "response of the api.resultsvault.co.uk/rv/130000/matches/... request.")
    for team in teams:
        if not isinstance(team, dict) or not isinstance(team.get("Innings", []), list) \
                or not isinstance(team.get("TeamMembers", []), list):
            raise ScorecardError("The scorecard's teams are not in the expected format.")
    if not parse_date(data.get("date1")):
        raise ScorecardError("The scorecard has no match date.")
    return data


def result_id_of(data: dict, result_ref: str = "") -> int:
    """The results-site result number: from the link if given, else from the scorecard itself."""
    from_data = data.get("external_match_id")
    from_data = from_data if isinstance(from_data, int) and from_data > 0 else None
    if (result_ref or "").strip():
        result_id = parse_result_ref(result_ref)
        if from_data and from_data != result_id:
            raise ScorecardError(f"The link is for result {result_id} but the scorecard is for result "
                                 f"{from_data}. Check they are for the same game.")
        return result_id
    if from_data:
        return from_data
    raise ScorecardError("This scorecard does not say which result it is. Paste the result's link as well.")


def _save_checked(db: Session, data: dict, result_id: int, cache_dir: Path) -> dict:
    """Save one checked scorecard (no points recalculation). Returns a short summary."""
    clash = db.query(Match).filter(Match.result_id == result_id, Match.id != data["match_id"]).first()
    if clash:
        raise ScorecardError(f"Result {result_id} is already saved for a different match. "
                             "Check that the link and the scorecard are for the same game.")
    already = db.get(Match, data["match_id"]) is not None
    try:
        season = save_scorecard(db, data, result_id)
    except Exception:
        db.rollback()
        raise ScorecardError("The scorecard could not be read. Check you copied the whole response.")

    cache_dir.mkdir(parents=True, exist_ok=True)
    _cache_path(cache_dir, result_id).write_text(json.dumps(data), encoding="utf-8")
    return {
        "result_id": result_id,
        "match_id": data["match_id"],
        "home": data.get("home_name", ""),
        "away": data.get("away_name", ""),
        "date": parse_date(data.get("date1")),
        "season": season,
        "players": len(parse_performances(data)),
        "updated": already,
    }


def import_pasted_scorecard(db: Session, text: str, result_ref: str = "",
                            cache_dir: Path | None = None) -> dict:
    """Save a scorecard pasted from the browser. Returns a short summary."""
    if len(text.encode("utf-8")) > MAX_PASTE_BYTES:
        raise ScorecardError("That is far too large to be one scorecard.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise ScorecardError("That is not valid scorecard data. Copy the whole response "
                             "(it starts with { and ends with }).")
    data = check_scorecard(data)
    summary = _save_checked(db, data, result_id_of(data, result_ref), cache_dir or CACHE_DIR)
    recalculate_player_stats(db, season=summary["season"])
    return summary


def repair_result_ids(db: Session, cache_dir: Path | None = None, dry_run: bool = False) -> list[str]:
    """Set each match's result number from its saved scorecard, and tidy the saved files.

    Early pasted scorecards took the result number from a typed link, which was
    sometimes the match's internal id or a typo. Every scorecard carries its
    own result number (external_match_id), so use that.
    """
    cache_dir = cache_dir or CACHE_DIR
    changes: list[str] = []
    by_match: dict[int, tuple[int, Path]] = {}
    stale: list[Path] = []
    for path in sorted(cache_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rid, mid = data.get("external_match_id"), data.get("match_id")
        if not (isinstance(rid, int) and rid > 0 and mid):
            continue
        by_match[mid] = (rid, path)
        if path.stem != str(rid):
            stale.append(path)

    for mid, (rid, path) in by_match.items():
        match = db.get(Match, mid)
        if match is None or match.result_id == rid:
            continue
        holder = db.query(Match).filter(Match.result_id == rid, Match.id != mid).first()
        if holder is not None:
            changes.append(f"match {mid}: wanted result {rid}, but match {holder.id} has it; left alone")
            continue
        changes.append(f"match {mid}: result {match.result_id} -> {rid}")
        if not dry_run:
            match.result_id = rid
            db.flush()

    for path in stale:
        data = json.loads(path.read_text(encoding="utf-8"))
        target = _cache_path(cache_dir, data["external_match_id"])
        if target.exists():
            changes.append(f"remove duplicate file {path.name} (same scorecard as {target.name})")
            if not dry_run:
                path.unlink()
        else:
            changes.append(f"rename file {path.name} -> {target.name}")
            if not dry_run:
                path.rename(target)
    if not dry_run:
        db.commit()
    return changes


# --- Importing many scorecards from a browser HAR file ---------------------

MAX_HAR_BYTES = 150_000_000
_HAR_SCORECARD_URL = re.compile(rb'"url"\s*:\s*"https?://api\.resultsvault\.co\.uk/rv/\d+/matches/\d+')
_HAR_CONTENT = re.compile(rb'"content"\s*:\s*\{')


@dataclass
class HarImport:
    saved: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    not_scorecards: int = 0
    # Scorecard requests the browser recorded without their data, by result number where known.
    missing: list[int | None] = field(default_factory=list)


_HAR_PAGE = [
    re.compile(rb'"id"\s*:\s*"([^"]{1,40})"\s*,\s*"title"\s*:\s*"[^"]*?/results/(\d+)'),
    re.compile(rb'"title"\s*:\s*"[^"]*?/results/(\d+)[^"]*"\s*,\s*"id"\s*:\s*"([^"]{1,40})"'),
]
_HAR_PAGEREF = re.compile(rb'"pageref"\s*:\s*"([^"]{1,40})"')


def _har_pages(raw: bytes) -> dict[bytes, int]:
    """Map the HAR's page ids to the result number in each page's address."""
    head = raw[:raw.find(b'"entries"') if b'"entries"' in raw else 5_000_000]
    pages = {m.group(1): int(m.group(2)) for m in _HAR_PAGE[0].finditer(head)}
    pages.update({m.group(2): int(m.group(1)) for m in _HAR_PAGE[1].finditer(head)})
    return pages


def _har_bodies(raw: bytes):
    """Yield (response body or None, result number if known) for each scorecard request in a HAR file.

    HAR files hold every request the page made and can be large, so this scans
    for scorecard requests instead of loading the whole file as JSON. Nothing
    else in the file (headers, cookies, other responses) is kept.
    """
    pages = _har_pages(raw)
    starts = [m.start() for m in _HAR_SCORECARD_URL.finditer(raw)]
    decoder = json.JSONDecoder()
    previous_end = 0
    for i, at in enumerate(starts):
        stop = starts[i + 1] if i + 1 < len(starts) else len(raw)
        refs = list(_HAR_PAGEREF.finditer(raw, max(previous_end, at - 4000), at))
        result_hint = pages.get(refs[-1].group(1)) if refs else None
        previous_end = at
        text = None
        content = _HAR_CONTENT.search(raw, at, stop)
        if content:
            chunk = raw[content.end() - 1:stop].decode("utf-8", errors="replace")
            try:
                obj, _ = decoder.raw_decode(chunk)
            except json.JSONDecodeError:
                obj = None
            body = obj.get("text") if isinstance(obj, dict) else None
            if isinstance(body, str) and body:
                if obj.get("encoding") == "base64":
                    try:
                        body = base64.b64decode(body).decode("utf-8")
                    except (ValueError, UnicodeDecodeError):
                        body = None
                text = body or None
        yield text, result_hint


def import_har(db: Session, raw: bytes, cache_dir: Path | None = None) -> HarImport:
    """Save every match scorecard found in a browser HAR export."""
    if len(raw) > MAX_HAR_BYTES:
        raise ScorecardError(f"That file is over {MAX_HAR_BYTES // 1_000_000} MB. "
                             "Export fewer pages at a time.")
    if not raw.lstrip().startswith(b"{") or b'"log"' not in raw[:2000]:
        raise ScorecardError("That is not a HAR file. In the Network tab, use Export HAR "
                             "(the download arrow) and upload the .har file it saves.")
    result = HarImport()
    seen: set[int] = set()
    seasons: set[str] = set()
    found: set[int] = set()
    missing: list[int | None] = []
    for text, hint in _har_bodies(raw):
        if text is None:
            missing.append(hint)
            continue
        try:
            data = check_scorecard(json.loads(text))
        except (json.JSONDecodeError, ScorecardError):
            result.not_scorecards += 1
            continue
        if hint and not data.get("external_match_id"):
            data["external_match_id"] = hint
        try:
            result_id = result_id_of(data)
            found.add(result_id)
            if result_id in seen:
                continue
            seen.add(result_id)
            summary = _save_checked(db, data, result_id, cache_dir or CACHE_DIR)
        except ScorecardError as e:
            result.problems.append(f"{data.get('home_name', '?')} v {data.get('away_name', '?')}: {e}")
            continue
        result.saved.append(summary)
        seasons.add(summary["season"])
    # A page visited twice may have data the first time and none the second: only
    # report results that never came with their data.
    seen_missing: set[int] = set()
    for hint in missing:
        if hint is None:
            result.missing.append(None)
        elif hint not in found and hint not in seen_missing:
            seen_missing.add(hint)
            result.missing.append(hint)
    for season in sorted(seasons):
        recalculate_player_stats(db, season=season)
    return result


@dataclass
class LoadSummary:
    found: int = 0
    loaded: int = 0
    skipped: int = 0
    failed: list[int] = field(default_factory=list)
    seasons: set[str] = field(default_factory=set)


def load_season(db: Session, client, season_id: int, *, refresh: bool = False,
                cache_dir: Path = CACHE_DIR, delay: float = DELAY, log=print) -> LoadSummary:
    """Download and save a season's results. Already-loaded results are skipped
    unless refresh is set. Raises TokenRejected if the token stops working."""
    summary = LoadSummary()
    result_ids = client.result_ids(season_id)
    summary.found = len(result_ids)
    known = {rid for (rid,) in db.query(Match.result_id)}
    cache_dir.mkdir(parents=True, exist_ok=True)

    for result_id in result_ids:
        if result_id in known and not refresh:
            summary.skipped += 1
            continue
        try:
            match_id = client.match_id(result_id)
            if not match_id:
                log(f"[!] No match found for result {result_id}")
                summary.failed.append(result_id)
                continue
            scorecard = client.scorecard(match_id)
            _cache_path(cache_dir, result_id).write_text(json.dumps(scorecard), encoding="utf-8")
            season = save_scorecard(db, scorecard, result_id)
            if season is None:
                summary.failed.append(result_id)
                continue
            summary.loaded += 1
            summary.seasons.add(season)
            log(f"Loaded result {result_id} (match {match_id})")
        except TokenRejected:
            db.rollback()
            raise
        except Exception as e:  # one bad scorecard should not stop the run
            db.rollback()
            summary.failed.append(result_id)
            log(f"[!] Result {result_id} failed: {e}")
        if delay:
            time.sleep(delay)
    return summary


def load_from_cache(db: Session, cache_dir: Path = CACHE_DIR, log=print) -> LoadSummary:
    """Re-process every saved scorecard without going online."""
    summary = LoadSummary()
    files = sorted(cache_dir.glob("*.json")) if cache_dir.exists() else []
    summary.found = len(files)
    for path in files:
        try:
            season = save_scorecard(db, json.loads(path.read_text(encoding="utf-8")), int(path.stem))
            if season is None:
                summary.failed.append(int(path.stem))
            else:
                summary.loaded += 1
                summary.seasons.add(season)
        except Exception as e:
            db.rollback()
            summary.failed.append(int(path.stem))
            log(f"[!] {path.name} failed: {e}")
    return summary


# --- Command line -----------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Load match scorecards into the database.")
    parser.add_argument("--season-id", type=int, default=os.environ.get("PLAY_CRICKET_SEASON_ID"),
                        help="Play-Cricket season id (2025 is 258). Defaults to PLAY_CRICKET_SEASON_ID.")
    parser.add_argument("--refresh", action="store_true",
                        help="Download matches already in the database again (picks up corrections).")
    parser.add_argument("--offline", action="store_true",
                        help="Re-process saved scorecards in data/scorecards without going online.")
    args = parser.parse_args(argv)

    init_db()
    db = SessionLocal()
    try:
        if args.offline:
            summary = load_from_cache(db)
        else:
            if not args.season_id:
                parser.error("give --season-id or set PLAY_CRICKET_SEASON_ID")
            token = os.environ.get("PLAY_CRICKET_API_TOKEN", "")
            if not token:
                print("Set PLAY_CRICKET_API_TOKEN in .env or the environment (see .env.example).")
                return 2
            try:
                summary = load_season(db, ResultsClient(token), int(args.season_id), refresh=args.refresh)
            except TokenRejected as e:
                print(f"\n{e}")
                return 2

        for season in sorted(summary.seasons):
            recalculate_player_stats(db, season=season)

        print(f"\nResults found: {summary.found}, loaded: {summary.loaded}, "
              f"already loaded: {summary.skipped}, failed: {len(summary.failed)}")
        if summary.failed:
            print("Failed result ids: " + ", ".join(map(str, summary.failed)))
        if summary.seasons:
            print(f"Player points recalculated for season(s): {', '.join(sorted(summary.seasons))}")
        return 1 if summary.failed else 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
