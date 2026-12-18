# PickCricket

Fantasy cricket for Isle of Man club cricket. A FastAPI app that loads match
scorecards from Play-Cricket / ResultsVault, scores each player's performance,
and runs a weekly fantasy league: pick 11 players within a budget, choose a
captain, and score from their real matches.

## Setup

```bash
python -m venv venv
venv\Scripts\activate          # Windows (source venv/bin/activate elsewhere)
pip install -r requirements-dev.txt
copy .env.example .env         # then fill it in (cp on macOS/Linux)
```

Create your own account as an admin (you are asked for the password):

```bash
python -m app.manage create-user <username> --admin
```

## Load match data

> **Note (December 2026):** the results site now shows a browser check before
> its pages, so the online loader below can no longer fetch results. Add
> results from the **Add match results** section of the Admin page instead:
>
> - **Many at once:** with the browser's dev tools Network tab open and
>   *Preserve log* ticked, open each result page, then export the Network tab
>   as a HAR file and upload it. Every scorecard in the file is saved; nothing
>   else in the file is kept. HAR files can hold sign-in details, so delete
>   them afterwards.
> - **One at a time:** paste a single scorecard response.
>
> The loader's `--offline` mode still works for scorecards saved that way.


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

1. Load last season's results, if they are not loaded already, and back up
   the database (`python -m app.manage backup <file>`).
2. On the Admin page, use **Start a new season**: give the season's name and
   its first and last match dates, choose the season to price players on, and
   press Preview. It shows what will happen; press Start to do it. It:
   - creates weekly gameweeks covering the first to the last match week;
   - prices players on that season's form (players with fewer than 3 matches
     then are priced on the season before, and anyone else costs 7.5).
     Prices set by hand are kept;
   - clears every team's XI, so everyone picks again at the new prices. Team
     names, accounts and past scores are kept.
   It refuses while another season still has gameweeks to play.
3. Check prices, and adjust any by hand on the player's page.
4. Share the site and the sign-up code with your league.
5. During the season, run the loader with the new season's id after each
   round of matches. Prices stay fixed; points and the league table update.

## Run locally

```bash
uvicorn app.main:app --reload
```

Then open http://localhost:8000. Keep `COOKIE_SECURE=false` in `.env` for
local http, or signing in will not stick.

## How the game works

- The season is split into weekly gameweeks, Monday to Sunday. Each locks at
  midnight at the start of the Monday, Isle of Man time.
- Pick 11 players within a budget of 100 and choose a captain, who scores double.
- Change your team as often as you like before a deadline. At the deadline it
  locks for that gameweek, and later changes count from the next one.
- Each locked player scores the points from their matches that week.

Rules (team size, budget, captain multiplier) are at the top of
[app/game.py](app/game.py).

## Accounts

- People join at `/signup` with a username and password. Set `SIGNUP_CODE` to
  stop strangers joining. Each account has one team.
- Passwords are hashed with argon2. Sessions are signed cookies (`SECRET_KEY`),
  forms are protected against cross-site requests, and repeated failed sign-ins
  are blocked for 15 minutes.
- There is no email reset. Reset a forgotten password with
  `python -m app.manage reset-password <username>`.
- Admins see an Admin page for prices, gameweeks and points. Give someone admin
  rights with `python -m app.manage set-admin <username>`.

## Pages and API

Pages: `/` home, `/league` table, `/teams/<id>` a team's weeks, `/players`,
`/my-team` to pick or change your team, `/account`, `/admin`.

The JSON API lives under `/api` (interactive docs at `/docs`):

- `GET /api/players`, `/api/players/<id>`, `/api/leaderboard?season=`
- `GET /api/gameweeks`, `/api/standings?season=`, `/api/teams/<id>`
- `GET /api/me`; `POST /api/teams`; `PUT /api/teams/me` (signed in, with the
  `X-CSRF-Token` header)
- `POST /api/admin/prices`, `/api/admin/gameweeks`, `/api/admin/recalculate`:
  for a signed-in admin, or a script sending `X-Admin-Token` (needs `ADMIN_TOKEN`)

## Scoring

All points rules and the player price range live at the top of
[app/scoring.py](app/scoring.py). After changing them, recalculate stored
points on the Admin page.

Prices are set once per season on the Admin page, from average points
per match in a chosen season, scaled from 6.0 to 15.0. They do not change
during the season.

## Tests

```bash
pytest
```

Loader tests use an anonymised scorecard in `tests/fixtures/`.

## Deploy to Fly.io

The app runs on one machine with the SQLite database on a Fly volume, so data
survives deploys. Commands assume the [Fly CLI](https://fly.io/docs/flyctl/) and
that you are signed in (`fly auth login`).

First time:

```bash
fly apps create <app-name>          # then put the same name in fly.toml
fly volumes create pickcricket_data --region lhr --size 1
fly secrets set SECRET_KEY=<random> SIGNUP_CODE=<code for your league>
fly deploy --ha=false               # one machine: the volume belongs to it
                                    # add --local-only to build with your own Docker
                                    # if Fly's remote builder fails to push
fly ssh console --pty -C "setpriv --reuid=app --regid=app --init-groups python -m app.manage create-user <you> --admin"
```

Generate random values with
`python -c "import secrets; print(secrets.token_urlsafe(32))"`.

After that, `fly deploy` ships new versions. Keep the machine count at one
(`fly scale count 1`).

The live site is https://pickcricket.fly.dev (app `pickcricket`, region `lhr`).

Easier than the admin command above: sign up on the site with the sign-up
code, then give that account admin rights:

```bash
fly ssh console -C "setpriv --reuid=app --regid=app --init-groups python -m app.manage set-admin <username>"
```

Uploading a local database instead of loading on Fly (for example a copy made
with `python -m app.manage backup`): stream it to the volume, then copy it into
the live database as the app user and delete the upload.

```bash
fly ssh console -C "sh -c 'cat > /data/import.db'" < my-copy.db
fly ssh console -C "setpriv --reuid=app --regid=app --init-groups python -c \"import sqlite3; sqlite3.connect('/data/import.db').backup(sqlite3.connect('/data/fantasy_cricket.db'))\""
fly ssh console -C "rm /data/import.db"
```

On Windows, `fly ssh console` may print "The handle is invalid" at the end;
the command has still run.

Loading data on Fly: set the token as a secret, then run the loader on the
machine as the app user (so the files it writes stay owned by the app):

```bash
fly secrets set PLAY_CRICKET_API_TOKEN=<token>
fly ssh console -C "setpriv --reuid=app --regid=app --init-groups python -m app.loader --season-id <id>"
```

### Backups

Fly snapshots volumes daily and keeps them for a few days
(`fly volumes snapshots list <volume-id>`). For your own copy:

```bash
fly ssh console -C "setpriv --reuid=app --regid=app --init-groups python -m app.manage backup /data/backup.db"
fly ssh sftp get /data/backup.db
fly ssh console -C "rm /data/backup.db"
```
