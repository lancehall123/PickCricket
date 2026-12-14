import os
import sys
import requests
import json
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# Token for the X-IAS-API-REQUEST header; see .env.example
X_IAS_API_TOKEN = os.environ.get("PLAY_CRICKET_API_TOKEN", "")

# Common headers without accept-encoding
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://crosbyiom.play-cricket.com/",
    "Origin": "https://crosbyiom.play-cricket.com",
    "X-IAS-API-REQUEST": X_IAS_API_TOKEN
}

def get_match_id_from_result_id(result_id: int) -> int | None:
    url = f"https://api.resultsvault.co.uk/rv/mappings/4/12/{result_id}/?apiid=1003&sportid=1"
    response = requests.get(url, headers=HEADERS)
    
    if response.status_code != 200:
        print(f"[!] Failed to fetch match ID from result ID {result_id}: {response.status_code}")
        return None

    data = response.json()
    match_id = data.get("object_id1")
    if match_id:
        print(f"✅ Mapped result ID {result_id} → match ID {match_id}")
    else:
        print(f"[!] No match ID found in mapping response for result ID {result_id}")
    return match_id

def get_match_data(match_id: int):
    url = f"https://api.resultsvault.co.uk/rv/130000/matches/{match_id}/?apiid=1003&strmflg=3"
    response = requests.get(url, headers=HEADERS)

    if response.status_code != 200:
        print(f"[!] Failed to fetch match data for match ID {match_id}: {response.status_code}")
        return

    data = response.json()
    print(f"✅ Retrieved match data for match ID {match_id}")
    
    # Save JSON to file named after match_id
    with open(f"{match_id}.json", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"📁 Saved match data to {match_id}.json")

if __name__ == "__main__":
    if not X_IAS_API_TOKEN:
        sys.exit("Set PLAY_CRICKET_API_TOKEN in .env or the environment (see .env.example) first.")
    result_id = 6770217
    match_id = get_match_id_from_result_id(result_id)
    if match_id:
        get_match_data(match_id)
