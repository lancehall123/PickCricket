from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

SQLALCHEMY_DATABASE_URL = "sqlite:///./app/fantasy_cricket.db"

engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Columns added after the first release. create_all() makes new tables but
# never alters existing ones, so add these by hand if they are missing.
# (Worth replacing with Alembic once the schema changes more often.)
_ADDED_COLUMNS = {
    "fantasy_teams": {"edit_token_hash": "VARCHAR"},
    "fantasy_team_players": {"is_captain": "BOOLEAN NOT NULL DEFAULT 0"},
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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
