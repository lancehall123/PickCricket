"""Account admin from the command line.

    python -m app.manage create-user <username> [--admin]
    python -m app.manage reset-password <username>
    python -m app.manage set-admin <username> [--remove]
    python -m app.manage backup <file>

Passwords are typed at a hidden prompt, never passed as arguments (which
would end up in shell history and process lists).
"""
import argparse
import getpass
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from app import auth  # noqa: E402
from app.database import SQLALCHEMY_DATABASE_URL, SessionLocal, init_db  # noqa: E402
from app.models import User  # noqa: E402


def _ask_password() -> str:
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Same again: "):
        raise auth.AccountError("The passwords do not match.")
    return first


def _get_user(db, username: str) -> User:
    user = db.query(User).filter_by(username=auth.normalise_username(username)).first()
    if user is None:
        raise auth.AccountError(f"No user called {username!r}.")
    return user


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Manage PickCricket accounts.")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user", help="Create an account")
    create.add_argument("username")
    create.add_argument("--display-name")
    create.add_argument("--admin", action="store_true", help="Make the account an admin")
    reset = sub.add_parser("reset-password", help="Set a new password for an account")
    reset.add_argument("username")
    admin = sub.add_parser("set-admin", help="Give or remove admin rights")
    admin.add_argument("username")
    admin.add_argument("--remove", action="store_true")
    backup = sub.add_parser("backup", help="Copy the SQLite database safely while the app runs")
    backup.add_argument("file")
    repair = sub.add_parser("repair-results",
                            help="Fix match result numbers from the saved scorecards")
    repair.add_argument("--dry-run", action="store_true", help="Only show what would change")
    sub.add_parser("fill-names", help="Fill in players' full names from the saved scorecards")
    args = parser.parse_args(argv)

    if args.command == "backup":
        return _backup(args.file)

    init_db()
    db = SessionLocal()
    try:
        if args.command == "create-user":
            user = auth.create_user(db, args.username, _ask_password(), args.display_name, is_admin=args.admin)
            print(f"Created {user.username}{' (admin)' if user.is_admin else ''}.")
        elif args.command == "reset-password":
            user = _get_user(db, args.username)
            auth.set_password(db, user, _ask_password())
            print(f"Password reset for {user.username}.")
        elif args.command == "repair-results":
            from app.loader import repair_result_ids
            changes = repair_result_ids(db, dry_run=args.dry_run)
            for line in changes:
                print(line)
            print(f"{len(changes)} change(s){' would be made' if args.dry_run else ' made'}.")
        elif args.command == "fill-names":
            from app.loader import fill_full_names
            print(f"Full names updated for {fill_full_names(db)} player(s).")
        elif args.command == "set-admin":
            user = _get_user(db, args.username)
            user.is_admin = not args.remove
            db.commit()
            print(f"{user.username} is {'now' if user.is_admin else 'no longer'} an admin.")
        return 0
    except auth.AccountError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        db.close()


def _backup(target: str) -> int:
    prefix = "sqlite:///"
    if not SQLALCHEMY_DATABASE_URL.startswith(prefix):
        print("Backups only work for SQLite databases.", file=sys.stderr)
        return 1
    source_path = SQLALCHEMY_DATABASE_URL[len(prefix):]
    if Path(target).exists():
        print(f"{target} already exists; choose a new file name.", file=sys.stderr)
        return 1
    with sqlite3.connect(source_path) as source, sqlite3.connect(target) as dest:
        source.backup(dest)
    print(f"Backed up {source_path} to {target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
