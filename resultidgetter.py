import requests
from bs4 import BeautifulSoup
import re

SEASON_ID = 258  # 2025 season
BASE_URL = "https://crosbyiom.play-cricket.com/Matches"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
}

def get_all_result_ids() -> list[int]:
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

if __name__ == "__main__":
    result_ids = get_all_result_ids()

    print(f"\n📦 Total unique result IDs for season {SEASON_ID}: {len(result_ids)}")
    print(result_ids)

    with open("result_ids_2025.txt", "w") as f:
        for rid in result_ids:
            f.write(f"{rid}\n")
