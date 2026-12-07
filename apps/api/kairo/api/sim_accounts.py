"""
Accounts for simulated users, created by an operator on the server.

    python -m kairo.api.sim_accounts create --count 20 > sim-accounts.json
    python -m kairo.api.sim_accounts list
    python -m kairo.api.sim_accounts delete            # shows what would go
    python -m kairo.api.sim_accounts delete --yes

A simulated user is an ordinary registered account whose email is
sim-NN@sim.invalid, so it can be told apart from real users by its email alone.
`create` marks the email verified (no mailbox exists to click a link) and opens
a session for each account. It prints one JSON object per account with the
session token, which the simulator sends as the `kairo_session` cookie; the
password is random and never shown, so the token is the only way in. Keep the
output file private and delete the accounts when the run is over.

Reads DATA_DIR like the API does, so run it where the API runs, e.g. in the
backend container: `bash deploy/oracle/dc.sh exec -T backend python -m kairo.api.sim_accounts ...`.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys

from kairo.api import account_data
from kairo.storage import identity
from kairo.storage.user_store import (
    User,
    create_session,
    create_user,
    delete_user,
    get_user_by_email,
    init_users_db,
    user_created_at,
    users_with_email_domain,
)

SIM_EMAIL_DOMAIN = "sim.invalid"
MAX_ACCOUNTS = 100


class SimAccountError(RuntimeError):
    """The request cannot be carried out; nothing was changed."""


def sim_email(number: int) -> str:
    return f"sim-{number:02d}@{SIM_EMAIL_DOMAIN}"


def create_sim_accounts(data_dir: str, count: int, first: int = 1) -> list[dict[str, str]]:
    """Create `count` verified sim accounts numbered from `first`, each with a fresh session.

    Refuses if any of the emails is already taken, so an account someone else
    registered under a sim address is never verified or handed a session.
    """
    if not 1 <= count <= MAX_ACCOUNTS:
        raise SimAccountError(f"count must be between 1 and {MAX_ACCOUNTS}")
    if first < 1:
        raise SimAccountError("first must be at least 1")
    init_users_db(data_dir)
    emails = [sim_email(n) for n in range(first, first + count)]
    taken = [email for email in emails if get_user_by_email(data_dir, email) is not None]
    if taken:
        raise SimAccountError(f"already registered: {', '.join(taken)}; delete them first or pick another --first")
    created = []
    for number, email in enumerate(emails, start=first):
        user = create_user(data_dir, email, secrets.token_urlsafe(32), f"Sim {number:02d}")
        identity.mark_email_verified(data_dir, user.id)
        created.append({"email": user.email, "user_id": user.id, "session_token": create_session(data_dir, user.id)})
    return created


def list_sim_accounts(data_dir: str) -> list[User]:
    init_users_db(data_dir)
    return users_with_email_domain(data_dir, SIM_EMAIL_DOMAIN)


def delete_sim_accounts(data_dir: str) -> list[User]:
    """Delete every sim account and everything it stored. Real accounts are never touched."""
    deleted = []
    for user in list_sim_accounts(data_dir):
        # Data first, the account last, as account deletion does: a failure leaves the account to retry.
        account_data.erase_account_data(data_dir, user.id)
        delete_user(data_dir, user.id)
        deleted.append(user)
    return deleted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kairo.api.sim_accounts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="create sim accounts and print their session tokens as JSON lines")
    create.add_argument("--count", type=int, required=True)
    create.add_argument("--first", type=int, default=1, help="number of the first account (default 1)")
    commands.add_parser("list", help="list the sim accounts")
    delete = commands.add_parser("delete", help="delete every sim account and its data")
    delete.add_argument("--yes", action="store_true", help="really delete; without it, only list what would go")
    args = parser.parse_args(argv)
    data_dir = os.environ.get("DATA_DIR", "./data")

    if args.command == "create":
        try:
            accounts = create_sim_accounts(data_dir, args.count, args.first)
        except SimAccountError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        for account in accounts:
            print(json.dumps(account))
        print(f"created {len(accounts)} sim accounts; the output holds their session tokens, keep it private",
              file=sys.stderr)
        return 0

    users = list_sim_accounts(data_dir)
    if args.command == "list" or not args.yes:
        for user in users:
            print(f"{user.email}  {user.id}  created {user_created_at(data_dir, user.id)}")
        if args.command == "delete":
            print(f"{len(users)} sim accounts would be deleted; add --yes to delete them", file=sys.stderr)
        return 0

    deleted = delete_sim_accounts(data_dir)
    print(f"deleted {len(deleted)} sim accounts and their data", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
