"""Grant or remove the platform admin role for an existing account.

Platform admins cannot be chosen at signup, so this script is the only way
to create one. It writes directly to the users database.

Usage:
    python scripts/make_platform_admin.py admin@example.com
    python scripts/make_platform_admin.py admin@example.com --remove

MONGO_URI defaults to the local Docker users database.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from users_svc.credentials import normalize_email  # noqa: E402
from users_svc.users_dao.MongoUsersDAO import MongoUsersDAO  # noqa: E402

LOCAL_USERS_DB = "mongodb://admin:password@localhost:27017/?authSource=admin"


def main(argv=None, dao=None):
    parser = argparse.ArgumentParser(description="Grant or remove the platform admin role.")
    parser.add_argument("email", help="email address of an existing account")
    parser.add_argument("--remove", action="store_true", help="remove the role instead of granting it")
    args = parser.parse_args(argv)

    try:
        email = normalize_email(args.email)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1

    dao = dao or MongoUsersDAO(uri=os.getenv("MONGO_URI", LOCAL_USERS_DB))
    if not dao.set_platform_admin(email, granted=not args.remove):
        print(f"No account found for {email}.", file=sys.stderr)
        return 1

    print(f"{'Removed' if args.remove else 'Granted'} platform admin for {email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
