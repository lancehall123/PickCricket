import requests
import json
import time
from datetime import datetime, UTC
import re
import sys
import os
import gzip
from io import BytesIO
from bs4 import BeautifulSoup
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from collections import defaultdict

# App modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.models import Base, Match, Player, PlayerPerformance
from app.database import SessionLocal
from app.utils.player_cost import calculate_player_costs, update_player_costs

# Constants
DATABASE_URL = "sqlite:///./app/fantasy_cricket.db"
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

# DB setup
engine = create_engine(DATABASE_URL)
Base.metadata.create_all(bind=engine)
Session = sessionmaker(bind=engine)
session = Session()

def parse_date(ms_date_str):
    match = re.search(r"/Date\((\d+)", ms_date_str)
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
            "page": page
        }

        print(f"📄 Fetching page {page}...")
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
            print(f"⏹️ No more results on page {page}. Stopping.")
            break

        print(f"✅ Found {len(page_ids)} result IDs on page {page}")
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

def save_players_from_match(match_json):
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

def save_match_and_performances(match_json, result_id):
    match_id = match_json.get("match_id")
    if not match_id:
        print(f"[!] No match_id found in JSON. Skipping.")
        return

    date = parse_date(match_json.get("date1"))
    home_team = match_json.get("home_name", "")
    away_team = match_json.get("away_name", "")
    venue_name = match_json.get("venue_name", "")
    grade_name = match_json.get("grade_name", "")
    season_name = match_json.get("season_name", "")

    existing_match = session.query(Match).filter_by(id=match_id).first()
    if existing_match:
        print(f"↪️ Match {match_id} already exists in DB. Skipping insert.")
    else:
        print(f"💾 Saving match {match_id} to DB...")
        match = Match(
            id=match_id,
            result_id=result_id,
            match_date=date,
            home_team=home_team,
            away_team=away_team,
            venue=venue_name,
            grade=grade_name,
            season=season_name
        )
        session.add(match)
        session.commit()

    performance_map = defaultdict(lambda: {
        "batting_runs": 0,
        "batting_balls": 0,
        "batting_fours": 0,
        "batting_sixes": 0,
        "dismissal_text": None,
        "bowling_overs": 0.0,
        "bowling_runs": 0,
        "bowling_wickets": 0,
        "bowling_dotballs": 0,
        "fielding_catches": 0,
        "fielding_stumpings": 0,
        "fielding_runouts": 0,
        "team_name": "",
        "is_home": False
    })

    for team in match_json.get("MatchTeams", []):
        team_name = team.get("team_name", "")
        is_home = team.get("is_home", False)

        for innings in team.get("Innings", []):
            for perf in innings.get("PlayerPerfs", []):
                player_id = perf.get("player_id", 0)
                if not player_id:
                    continue

                perf_type = perf.get("__type", "")
                key = (match_id, player_id)
                p = performance_map[key]
                p["team_name"] = team_name
                p["is_home"] = is_home

                if "Batting" in perf_type:
                    p["batting_runs"] += perf.get("runs", 0) or 0
                    p["batting_balls"] += perf.get("balls", 0) or 0
                    p["batting_fours"] += perf.get("fours", 0) or 0
                    p["batting_sixes"] += perf.get("sixes", 0) or 0
                    p["dismissal_text"] = perf.get("dismissal_text", "") or None
                elif "Bowling" in perf_type:
                    p["bowling_overs"] += perf.get("overs", 0.0) or 0.0
                    p["bowling_runs"] += perf.get("runs", 0) or 0
                    p["bowling_wickets"] += perf.get("wickets", 0) or 0
                    p["bowling_dotballs"] += perf.get("dot_balls", 0) or 0
                elif "Fielding" in perf_type:
                    p["fielding_catches"] += perf.get("catches", 0) or 0
                    p["fielding_stumpings"] += perf.get("stumpings", 0) or 0
                    p["fielding_runouts"] += perf.get("runouts", 0) or 0

    for (match_id, player_id), values in performance_map.items():
        existing = session.query(PlayerPerformance).filter_by(match_id=match_id, player_id=player_id).first()
        if not existing:
            performance = PlayerPerformance(
                match_id=match_id,
                player_id=player_id,
                **values
            )
            session.add(performance)

    session.commit()


if __name__ == "__main__":
    if not HEADERS["X-IAS-API-REQUEST"]:
        sys.exit("Set PLAY_CRICKET_API_TOKEN (see .env.example) before running the loader.")

    result_ids = get_all_result_ids()
    print(f"\n📦 Total result IDs: {len(result_ids)}")

    for result_id in result_ids:
        match_id = get_match_id_from_result_id(result_id)
        if not match_id:
            continue

        print(f"\n🔄 Processing result ID {result_id} (match ID {match_id})")
        api_url = f"https://api.resultsvault.co.uk/rv/130000/matches/{match_id}/?apiid=1003&strmflg=3"

        try:
            res = requests.get(api_url, headers=HEADERS)
            res.raise_for_status()
            try:
                match_json = json.loads(gzip.decompress(res.content).decode("utf-8"))
            except (OSError, EOFError, gzip.BadGzipFile, json.JSONDecodeError):
                match_json = res.json()

            if match_json:
                save_players_from_match(match_json)
                save_match_and_performances(match_json, result_id)
                calculate_player_costs(session)
                update_player_costs(session)
                print(f"✅ Match {match_id} saved.")
            else:
                print(f"[!] Empty JSON for match {match_id}")

        except Exception as e:
            print(f"[!] Error processing match {match_id}: {e}")

        time.sleep(1)
