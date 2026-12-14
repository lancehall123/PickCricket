"""Load the season's match scorecards from Play-Cricket / ResultsVault.

Run from the repo root:
    python app/load_matches_shared_token.py

The API token is read from PLAY_CRICKET_API_TOKEN, either set in the
environment or in a .env file at the repo root (see .env.example).
"""
import gzip
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_ROOT)
load_dotenv(os.path.join(REPO_ROOT, ".env"))
from app.database import SessionLocal, engine
from app.models import Base, Match, Player, PlayerPerformance
from app.scoring import balls_to_overs, overs_to_balls, recalculate_player_stats

SEASON_ID = 258  # 2025 season
BASE_URL = "https://crosbyiom.play-cricket.com/Matches"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://crosbyiom.play-cricket.com/",
    "Origin": "https://crosbyiom.play-cricket.com",
    "sec-ch-ua": '"Not.A/Brand";v="8", "Chromium";v="138", "Google Chrome";v="138"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "X-IAS-API-REQUEST": os.environ.get("PLAY_CRICKET_API_TOKEN", ""),
}


def parse_date(ms_date_str):
    match = re.search(r"/Date\((\d+)", ms_date_str or "")
    if match:
        timestamp = int(match.group(1)) / 1000
        return datetime.fromtimestamp(timestamp, UTC).date()
    return None


def get_all_result_ids():
    page = 1
    result_ids = set()

    while True:
        params = {
            "tab": "Result",
            "selected_season_id": SEASON_ID,
            "seasonchange": "f",
            "season_id": SEASON_ID,
            "view_by": "year",
            "home_or_away": "both",
            "q[category_id]": "all",
            "q[gender_id]": "all",
            "team_id": "",
            "page": page,
        }

        print(f"Fetching results page {page}...")
        res = requests.get(BASE_URL, params=params, headers=HEADERS)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        result_links = soup.find_all("a", href=re.compile(r"/website/results/\d+"))
        page_ids = {
            int(match.group(1))
            for link in result_links
            if (match := re.search(r"/website/results/(\d+)", link["href"]))
        }

        if not page_ids:
            print(f"No more results on page {page}. Stopping.")
            break

        print(f"Found {len(page_ids)} result IDs on page {page}")
        result_ids.update(page_ids)
        page += 1

    return sorted(result_ids)


def get_match_id_from_result_id(result_id):
    url = f"https://api.resultsvault.co.uk/rv/mappings/4/12/{result_id}/?apiid=1003&sportid=1"
    try:
        res = requests.get(url, headers=HEADERS)
        res.raise_for_status()
        return res.json().get("object_id1")
    except Exception as e:
        print(f"[!] Error mapping result ID {result_id}: {e}")
        return None


def parse_performances(match_json):
    """Combine a scorecard's batting, bowling and fielding rows per player.

    Returns {player_id: {column: value}} ready for PlayerPerformance.
    """
    perfs = defaultdict(lambda: {
        "batting_runs": 0,
        "batting_balls": 0,
        "batting_fours": 0,
        "batting_sixes": 0,
        "dismissal_text": None,
        "bowling_balls": 0,
        "bowling_runs": 0,
        "bowling_wickets": 0,
        "bowling_dotballs": 0,
        "fielding_catches": 0,
        "fielding_stumpings": 0,
        "fielding_runouts": 0,
        "team_name": "",
        "is_home": False,
    })

    for team in match_json.get("MatchTeams", []):
        team_name = team.get("team_name", "")
        is_home = team.get("is_home", False)

        for innings in team.get("Innings", []):
            for perf in innings.get("PlayerPerfs", []):
                player_id = perf.get("player_id")
                if not player_id:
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
        values["bowling_overs"] = balls_to_overs(values.pop("bowling_balls"))
        result[player_id] = values
    return result


def save_players_from_match(session, match_json):
    for team in match_json.get("MatchTeams", []):
        team_name = team.get("team_name")
        for member in team.get("TeamMembers", []):
            external_id = member.get("player_id")
            name = member.get("player_name3") or member.get("player_name")
            profile_image_url = member.get("profile_image_url")

            if not external_id or not name:
                continue

            if not session.query(Player).filter_by(external_id=external_id).first():
                session.add(Player(name=name, external_id=external_id, team=team_name, profile_image_url=profile_image_url))
    session.commit()


def save_match_and_performances(session, match_json, result_id):
    match_id = match_json.get("match_id")
    if not match_id:
        print("[!] No match_id found in JSON. Skipping.")
        return

    if session.query(Match).filter_by(id=match_id).first():
        print(f"Match {match_id} already in DB; refreshing performances.")
    else:
        session.add(Match(
            id=match_id,
            result_id=result_id,
            match_date=parse_date(match_json.get("date1")),
            home_team=match_json.get("home_name", ""),
            away_team=match_json.get("away_name", ""),
            venue=match_json.get("venue_name", ""),
            grade=match_json.get("grade_name", ""),
            season=match_json.get("season_name", ""),
        ))
        session.commit()

    for player_id, values in parse_performances(match_json).items():
        existing = session.query(PlayerPerformance).filter_by(match_id=match_id, player_id=player_id).first()
        if existing:
            for column, value in values.items():
                setattr(existing, column, value)
        else:
            session.add(PlayerPerformance(match_id=match_id, player_id=player_id, **values))

    session.commit()


def fetch_match_json(match_id):
    api_url = f"https://api.resultsvault.co.uk/rv/130000/matches/{match_id}/?apiid=1003&strmflg=3"
    res = requests.get(api_url, headers=HEADERS)
    res.raise_for_status()
    try:
        return json.loads(gzip.decompress(res.content).decode("utf-8"))
    except (OSError, EOFError, gzip.BadGzipFile, json.JSONDecodeError):
        return res.json()


def main():
    if not HEADERS["X-IAS-API-REQUEST"]:
        sys.exit("Set PLAY_CRICKET_API_TOKEN in .env or the environment (see .env.example) before running the loader.")

    Base.metadata.create_all(bind=engine)
    session = SessionLocal()

    result_ids = get_all_result_ids()
    print(f"\nTotal result IDs: {len(result_ids)}")

    try:
        for result_id in result_ids:
            match_id = get_match_id_from_result_id(result_id)
            if not match_id:
                continue

            print(f"\nProcessing result ID {result_id} (match ID {match_id})")
            try:
                match_json = fetch_match_json(match_id)
                if match_json:
                    save_players_from_match(session, match_json)
                    save_match_and_performances(session, match_json, result_id)
                    print(f"Match {match_id} saved.")
                else:
                    print(f"[!] Empty JSON for match {match_id}")
            except Exception as e:
                session.rollback()
                print(f"[!] Error processing match {match_id}: {e}")

            time.sleep(1)

        updated = recalculate_player_stats(session)
        print(f"\nRecalculated points and costs for {updated} players.")
    finally:
        session.close()


if __name__ == "__main__":
    main()
