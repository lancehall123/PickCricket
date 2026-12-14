import pytest
from sqlalchemy.orm import sessionmaker

from app import auth, manage
from app.models import User


@pytest.fixture
def cli(db, monkeypatch):
    """Run the manage command against the test database with scripted passwords."""
    monkeypatch.setattr(manage, "init_db", lambda: None)
    monkeypatch.setattr(manage, "SessionLocal", sessionmaker(bind=db.get_bind()))
    answers = []
    monkeypatch.setattr(manage.getpass, "getpass", lambda prompt="": answers.pop(0))

    def run(*args, passwords=()):
        answers[:] = list(passwords)
        return manage.main(list(args))
    return run


def test_create_admin_and_log_in(cli, db):
    assert cli("create-user", "Lee", "--admin", passwords=["a long password", "a long password"]) == 0
    user = db.query(User).one()
    assert user.username == "lee" and user.is_admin
    assert auth.authenticate(db, "lee", "a long password") is not None


def test_mismatched_passwords(cli, db):
    assert cli("create-user", "lee", passwords=["a long password", "different one!"]) == 1
    assert db.query(User).count() == 0


def test_reset_password(cli, db):
    cli("create-user", "lee", passwords=["a long password"] * 2)
    assert cli("reset-password", "LEE", passwords=["another password"] * 2) == 0
    db.expire_all()
    assert auth.authenticate(db, "lee", "another password") is not None
    assert auth.authenticate(db, "lee", "a long password") is None


def test_set_admin_and_unknown_user(cli, db):
    cli("create-user", "lee", passwords=["a long password"] * 2)
    assert cli("set-admin", "lee") == 0
    db.expire_all()
    assert db.query(User).one().is_admin
    assert cli("set-admin", "nobody") == 1


def test_backup(tmp_path, monkeypatch):
    import sqlite3
    source = tmp_path / "live.db"
    with sqlite3.connect(source) as conn:
        conn.execute("create table t (x)")
        conn.execute("insert into t values (42)")
    monkeypatch.setattr(manage, "SQLALCHEMY_DATABASE_URL", f"sqlite:///{source}")
    target = tmp_path / "copy.db"
    assert manage.main(["backup", str(target)]) == 0
    with sqlite3.connect(target) as conn:
        assert conn.execute("select x from t").fetchone() == (42,)
    assert manage.main(["backup", str(target)]) == 1   # won't overwrite
