"""Create a platform admin, or grant or remove the role on an existing account.

Platform admins cannot be chosen at signup. Use this script for the first
one; after that, platform admins can create others from the platform
dashboard. It writes directly to the users database.

Usage:
    python scripts/make_platform_admin.py admin@example.com
    python scripts/make_platform_admin.py admin@example.com --username platform_admin
    python scripts/make_platform_admin.py admin@example.com --remove

If no account uses the email, the script asks for a password and creates a
platform-admin-only account with the given username (default: the part of
the email before the @). If the account exists, it adds the role and keeps
the account's other roles.

MONGO_URI defaults to the local Docker users database.
"""
import argparse
import os
import sys
from getpass import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo.errors import DuplicateKeyError  # noqa: E402

from users_svc.credentials import normalize_email  # noqa: E402
from users_svc.users_dao.MongoUsersDAO import MongoUsersDAO  # noqa: E402
from users_svc.users_svc import UsersService  # noqa: E402

LOCAL_USERS_DB = "mongodb://admin:password@localhost:27017/?authSource=admin"


def ask_password():
    password = getpass("Password for the new account: ")
    if getpass("Repeat password: ") != password:
        raise ValueError("Passwords do not match.")
    return password


def main(argv=None, dao=None):
    parser = argparse.ArgumentParser(description="Create a platform admin or change the role.")
    parser.add_argument("email", help="email address of the account")
    parser.add_argument("--username", help="username for a new account (default: the part before the @)")
    parser.add_argument("--remove", action="store_true", help="remove the role instead of granting it")
    args = parser.parse_args(argv)

    try:
        email = normalize_email(args.email)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1

    dao = dao or MongoUsersDAO(uri=os.getenv("MONGO_URI", LOCAL_USERS_DB))
    if dao.set_platform_admin(email, granted=not args.remove):
        print(f"{'Removed' if args.remove else 'Granted'} platform admin for {email}.")
        return 0
    if args.remove:
        print(f"No account found for {email}.", file=sys.stderr)
        return 1

    username = args.username or email.split("@")[0]
    try:
        UsersService(dao).create_platform_admin(email, username, ask_password())
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    except DuplicateKeyError:
        print(f"The username {username} is taken. Choose another with --username.", file=sys.stderr)
        return 1
    print(f"Created platform admin {username} ({email}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
