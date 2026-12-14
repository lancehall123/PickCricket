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

The loader needs the `X-IAS-API-REQUEST` header value the results site sends
from your browser. To get it:

1. Open the results on the Play-Cricket site in Chrome or Edge.
2. Press F12, go to the **Network** tab and filter by `resultsvault`.
3. Open a match scorecard, click one of the `api.resultsvault.co.uk/rv/...`
   requests and copy the `X-IAS-API-REQUEST` value under **Request Headers**.

Copy `.env.example` to `.env` (git ignores it) and paste the value in:

```
PLAY_CRICKET_API_TOKEN=<value>
```

Then run:

```bash
python app/load_matches_shared_token.py
```

The token expires from time to time. If requests start failing with 401 or
403, copy a fresh one into `.env`.

This creates or updates `app/fantasy_cricket.db`, a local SQLite file that is
not committed.

## Run locally

```bash
uvicorn app.main:app --reload
```

Pages:

- `/team-selection`: create a team
- `/teams/{id}/edit?token=...`: change a team (the private link shown on creation)
- `/league`: league table

JSON API (interactive docs at `/docs`):

- `GET /players`, `GET /players/{id}`: players with cost and points
- `GET /leaderboard`: player points by match
- `GET /gameweeks`: gameweeks, deadlines and which are locked
- `POST /teams`: create a team; returns a private edit token
- `GET /teams/{id}`: a team's locked gameweeks and points (send `X-Team-Token` to also see the current XI)
- `PUT /teams/{id}/selection`: change a team (needs `X-Team-Token`)
- `GET /standings`: fantasy league table

## How the game works

- The season is split into weekly gameweeks, Monday to Sunday. Each locks at
  midnight at the start of the Monday, Isle of Man time.
- Pick 11 players within a budget of 100 and choose a captain, who scores double.
- Change your team as often as you like before a deadline. At the deadline it
  locks for that gameweek, and later changes count from the next one.
- Each locked player scores the points from their matches that week.

Rules (team size, budget, captain multiplier) are at the top of
[app/game.py](app/game.py).

## Admin

Admin endpoints need `ADMIN_TOKEN` set in `.env` and the same value sent in an
`X-Admin-Token` header. Without `ADMIN_TOKEN` they are switched off.

- `POST /admin/gameweeks` with `{"season": "2026", "first_day": "2026-04-27", "weeks": 20}`:
  create the season's gameweeks (`first_day` must be a Monday)
- `POST /admin/recalculate`: recalculate player points and costs

## Scoring

All points rules and the player price range live at the top of
[app/scoring.py](app/scoring.py). After changing them, recalculate stored
totals and costs with `POST /admin/recalculate`.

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
