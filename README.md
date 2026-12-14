# PickCricket

Fantasy cricket for Isle of Man club cricket. A FastAPI app that loads match
scorecards from Play-Cricket / ResultsVault, scores each player's performance
and lets you pick an 11-player team within a budget.

## Setup

```bash
python -m venv venv
venv\Scripts\activate          # Windows (source venv/bin/activate elsewhere)
pip install -r requirements-dev.txt
```

## Load match data

The loader needs the `X-IAS-API-REQUEST` header value used by the results site.
Copy it from your browser's dev tools and set it as an environment variable
(see `.env.example`):

```powershell
$env:PLAY_CRICKET_API_TOKEN = "<token>"
python app/load_matches_shared_token.py
```

This creates or updates `app/fantasy_cricket.db`, a local SQLite file that is
not committed.

## Run locally

```bash
uvicorn app.main:app --reload
```

- `GET /players`, `GET /players/{id}`: players with cost and points
- `GET /leaderboard`: player points by match
- `GET /team-selection`: pick a team
- `POST /update-player-costs`: recalculate points and costs
- `POST /fantasy_teams`: create a team (JSON)

## Scoring

All points rules and the player price range live at the top of
[app/scoring.py](app/scoring.py). After changing them, recalculate stored
totals and costs with `POST /update-player-costs`.

Player cost is based on average points per match, scaled from 6.0 to 15.0.

## Tests

```bash
pytest
```

Loader tests use an anonymised scorecard in `tests/fixtures/`.

## Deploy to Fly.io

```bash
fly launch
```

Note: SQLite on Fly needs a persistent volume, otherwise data is lost on each deploy.
