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

Then load a season (Play-Cricket season id; 2025 is 258):

```bash
python -m app.loader --season-id 258
```

- Matches already in the database are skipped, so re-run it during the season
  to pick up new results. Add `--refresh` to re-download everything, for
  example after scorecard corrections.
- Each scorecard is saved under `data/scorecards/` (not committed). After a
  change to how scorecards are read, `python -m app.loader --offline`
  re-processes them without going online or needing a token.
- If the token has expired the loader stops and says so. Copy a fresh one into
  `.env` and run it again; it carries on where it stopped.
- Set `PLAY_CRICKET_SEASON_ID` in `.env` to skip typing `--season-id`.

The data goes into `app/fantasy_cricket.db`, a local SQLite file that is not
committed. Loading recalculates player points but never changes prices.

## Starting a new season

1. Load last season's results, if they are not loaded already.
2. Set prices from last season's form:
   `POST /admin/prices` with `{"based_on_season": "2025"}`.
   Players with fewer than 3 matches that season, and anyone new, cost 7.5.
3. Create the gameweeks: `POST /admin/gameweeks` with
   `{"season": "2026", "first_day": "<first Monday>", "weeks": 20}`.
4. Open `/team-selection` to players.
5. During the season, run the loader with the new season's id after each
   round of matches. Prices stay fixed; points and the league table update.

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
- `GET /leaderboard?season=2025`: player points by match (default: latest season)
- `GET /gameweeks`: gameweeks, deadlines and which are locked
- `POST /teams`: create a team; returns a private edit token
- `GET /teams/{id}`: a team's locked gameweeks and points (send `X-Team-Token` to also see the current XI)
- `PUT /teams/{id}/selection`: change a team (needs `X-Team-Token`)
- `GET /standings?season=2025`: fantasy league table (default: current season)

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
- `POST /admin/prices` with `{"based_on_season": "2025"}`: set every player's price
  from that season's average points per match
- `POST /admin/recalculate` with optional `{"season": "2026"}`: recalculate
  player points (the loader does this for you)

## Scoring

All points rules and the player price range live at the top of
[app/scoring.py](app/scoring.py). After changing them, recalculate stored
points with `POST /admin/recalculate`.

Prices are set once per season with `POST /admin/prices`, from average points
per match in a chosen season, scaled from 6.0 to 15.0. They do not change
during the season.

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
