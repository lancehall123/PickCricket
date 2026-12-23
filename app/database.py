import os

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

# Set DATABASE_URL in production (e.g. sqlite:////data/fantasy_cricket.db on a
# Fly volume). Locally it defaults to a file in the app folder.
SQLALCHEMY_DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./app/fantasy_cricket.db")

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False} if SQLALCHEMY_DATABASE_URL.startswith("sqlite") else {},
)


def _sqlite_pragmas(dbapi_connection, _record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")      # readers do not block the writer
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


if engine.dialect.name == "sqlite":
    event.listen(engine, "connect", _sqlite_pragmas)


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Columns added after the first release. create_all() makes new tables but
# never alters existing ones, so add these by hand if they are missing.
# (Worth replacing with Alembic once the schema changes more often.)
_ADDED_COLUMNS = {
    "fantasy_team_players": {"is_captain": "BOOLEAN NOT NULL DEFAULT 0"},
    "fantasy_teams": {"user_id": "INTEGER REFERENCES users(id)", "selected_at": "DATETIME",
                      "draft": "TEXT"},
    "matches": {"is_pairs": "BOOLEAN"},
    "players": {"full_name": "VARCHAR", "display_name": "VARCHAR",
                "price_manual": "BOOLEAN NOT NULL DEFAULT 0",
                "is_womens": "BOOLEAN NOT NULL DEFAULT 0",
                "is_junior": "BOOLEAN NOT NULL DEFAULT 0",
                "role": "VARCHAR"},
}


def init_db(bind=engine):
    from app import models  # noqa: F401  (register the tables)

    Base.metadata.create_all(bind=bind)
    inspector = inspect(bind)
    with bind.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_fantasy_teams_user_id ON fantasy_teams (user_id)"
        ))
        # Performances reference players.external_id. SQLite only allows a
        # foreign key to point at a unique column, so make it unique on
        # databases created before it was declared unique.
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_players_external_id_unique ON players (external_id)"
        ))

    # Work out which older matches were pairs cricket, from their scorecards.
    from app.scoring import backfill_pairs, refresh_display_names, refresh_player_tags
    backfill_pairs(bind)
    refresh_display_names(bind)
    refresh_player_tags(bind)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
