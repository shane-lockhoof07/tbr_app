"""Admin bootstrap, run inside the API container.

    python -m app.cli create-admin --username alice --display-name "Alice"

Prompts for the password (or reads TBR_ADMIN_PASSWORD, for scripted setups).
There are no default credentials: until this runs, nobody can sign in.

If migration 0002 created the placeholder owner of the pre-existing books,
this claims that account (renames it and sets the password) rather than
creating a second admin, so those books land in the new admin's library.
"""

import argparse
import asyncio
import getpass
import os
import re
import sys

from sqlalchemy import select

from app.auth import passwords
from app.db import SessionLocal
from app.models.user import Role, User
from app.schemas_auth import USERNAME_PATTERN

PLACEHOLDER_USERNAME = "owner"


def _read_password() -> str:
    env = os.environ.get("TBR_ADMIN_PASSWORD")
    if env:
        return env
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    return first


async def create_admin(username: str, display_name: str) -> str:
    username = username.strip().lower()
    if not re.match(USERNAME_PATTERN, username):
        sys.exit("Username: 2-64 chars, lower-case letters, digits, . _ -")

    password = _read_password()
    try:
        password_hash = passwords.hash_password(password)
    except passwords.WeakPassword as exc:
        sys.exit(str(exc))

    async with SessionLocal() as session:
        taken = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        placeholder = (
            await session.execute(
                select(User).where(
                    User.username == PLACEHOLDER_USERNAME, User.password_hash.is_(None)
                )
            )
        ).scalar_one_or_none()

        if taken is not None and taken is not placeholder:
            sys.exit(f"User {username!r} already exists.")

        if placeholder is not None:
            placeholder.username = username
            placeholder.display_name = display_name
            placeholder.password_hash = password_hash
            placeholder.role = Role.admin.value
            placeholder.is_active = True
            outcome = f"Claimed the existing library as admin {username!r}."
        else:
            session.add(
                User(
                    username=username,
                    display_name=display_name,
                    password_hash=password_hash,
                    role=Role.admin.value,
                )
            )
            outcome = f"Created admin {username!r}."

        from app import audit

        audit.record(session, "user.bootstrap_admin", detail={"username": username})
        await session.commit()
    return outcome


async def reencrypt() -> str:
    """Rotate stored secrets onto the newest master key (see app/crypto.py)."""
    from app import crypto
    from app.models.ai import AIProvider, ImmichConnection
    from app.models.library import ReaderConnection

    current = crypto.current_version()
    moved = 0
    async with SessionLocal() as session:
        rows = [
            *(await session.execute(select(AIProvider))).scalars(),
            *(await session.execute(select(ImmichConnection))).scalars(),
            *(await session.execute(select(ReaderConnection))).scalars(),
        ]
        for row in rows:
            token = row.api_key_ciphertext
            if token and crypto.version_of(token) != current:
                plain = crypto.decrypt(token, context=row.key_context())
                row.api_key_ciphertext = crypto.encrypt(plain, context=row.key_context())
                moved += 1
        from app import audit

        audit.record(session, "crypto.reencrypted", detail={"rows": moved, "to_version": current})
        await session.commit()
    return f"Re-encrypted {moved} secret(s) with master key {current}."


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create the first admin (or claim the migrated library)")
    p.add_argument("--username", required=True)
    p.add_argument("--display-name", required=True)
    sub.add_parser("new-master-key", help="print a fresh key for TBR_MASTER_KEYS")
    sub.add_parser(
        "reencrypt", help="re-encrypt every stored secret with the newest master key"
    )
    args = parser.parse_args()

    if args.command == "create-admin":
        print(asyncio.run(create_admin(args.username, args.display_name)))
    elif args.command == "new-master-key":
        from app import crypto

        print(crypto.new_key_b64())
    elif args.command == "reencrypt":
        print(asyncio.run(reencrypt()))


if __name__ == "__main__":
    main()
