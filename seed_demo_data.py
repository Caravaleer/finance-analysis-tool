"""Seed a local Axiom account with 12 months of realistic transactions.

Usage:
    python seed_demo_data.py --username alice --password 'correct-horse-battery'

This creates an ordinary (non-sandbox) account you can sign into from the UI.
The hosted "Try the demo" button does not need this script: it provisions a
fresh sandbox per visitor through POST /api/v1/auth/demo.
"""

from __future__ import annotations

import argparse

from sqlalchemy import delete, select

from api.auth import DEMO_USERNAME_PREFIX, hash_password, seed_demo_transactions
from api.models import SessionLocal, Transaction, TransactionFingerprint, User, init_db

DEFAULT_USERNAME = "axiom_local"
DEFAULT_PASSWORD = "axiom-local-password"


def seed_user(username: str, password: str, *, reset: bool = True) -> int:
    """Create or locate ``username`` and add 12 months of seeded transactions."""
    if username.lower().startswith(DEMO_USERNAME_PREFIX):
        raise SystemExit(f"Usernames starting with '{DEMO_USERNAME_PREFIX}' are reserved for sandboxes.")

    init_db()
    with SessionLocal() as db:
        user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if user is None:
            user = User(username=username, password=hash_password(password))
            db.add(user)
            db.flush()
            print(f"Created user '{username}' (id={user.id}).")

        if reset:
            db.execute(delete(TransactionFingerprint).where(TransactionFingerprint.user_id == user.id))
            db.execute(delete(Transaction).where(Transaction.user_id == user.id))

        count = seed_demo_transactions(db, user.id)
        db.commit()
        print(f"Seeded {count} transactions across 12 months for '{username}'.")
        return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed an Axiom account with demo ledger data.")
    parser.add_argument("--username", default=DEFAULT_USERNAME, help=f"default: {DEFAULT_USERNAME}")
    parser.add_argument("--password", default=DEFAULT_PASSWORD, help="used only when creating the user")
    parser.add_argument("--no-reset", action="store_true", help="append instead of replacing existing rows")
    args = parser.parse_args()
    seed_user(args.username, args.password, reset=not args.no_reset)


if __name__ == "__main__":
    main()
