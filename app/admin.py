"""Account administration from the server shell (for closed sign-up and forgotten passwords).

    python -m app.admin create-user doctor@clinic.com --name "Dr. Asha Rao"
    python -m app.admin reset-password doctor@clinic.com
    python -m app.admin list-users

In Docker:  docker compose -f deploy/docker-compose.prod.yml exec medscribe python -m app.admin ...
Passwords are prompted for (not echoed); resetting one signs that user out everywhere.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from .config import get_settings
from .security import hash_password
from .storage import Store

MIN_PASSWORD = 10


def ask_password() -> str:
    while True:
        first = getpass.getpass("New password (at least 10 characters): ")
        if len(first) < MIN_PASSWORD:
            print("Too short.", file=sys.stderr)
            continue
        if getpass.getpass("Repeat it: ") == first:
            return first
        print("The passwords did not match.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user")
    create.add_argument("email")
    create.add_argument("--name", default="")
    reset = sub.add_parser("reset-password")
    reset.add_argument("email")
    sub.add_parser("list-users")
    args = parser.parse_args(argv)

    store = Store(get_settings().database_path)
    if args.command == "list-users":
        rows = store._conn.execute("SELECT email, name, created_at FROM users ORDER BY created_at").fetchall()
        for r in rows:
            print(f"{r['created_at']}  {r['email']}  {r['name']}")
        print(f"{len(rows)} account(s)")
        return 0

    if args.command == "create-user":
        if store.user_credentials(args.email) is not None:
            print(f"An account for {args.email} already exists.", file=sys.stderr)
            return 1
        user = store.create_user(args.email, args.name, hash_password(ask_password()))
        if user is None:  # created concurrently
            print(f"An account for {args.email} already exists.", file=sys.stderr)
            return 1
        store.audit(user.id, "signup", detail="created by administrator")
        print(f"Created {user.email}")
        return 0

    found = store.user_credentials(args.email)
    if found is None:
        print(f"No account for {args.email}.", file=sys.stderr)
        return 1
    user = found[0]
    store.set_password(user.id, hash_password(ask_password()))
    store.delete_other_auth_sessions(user.id, keep_token_hash="")
    store.audit(user.id, "password_change", detail="reset by administrator")
    print(f"Password reset for {user.email}; they have been signed out everywhere.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
