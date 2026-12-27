"""Create projects and API tokens for the testing backend."""

from __future__ import annotations

import argparse
import os
import sys

from .auth import hash_token, new_token
from .config import Settings
from .db import Base, make_engine, make_sessionmaker
from .models import Project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openskydive-backend-manage", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-project", help="create a project and print its API token once")
    create.add_argument("--id", required=True)
    create.add_argument("--name", default="")
    args = parser.parse_args(argv)

    if args.command == "create-project":
        if not args.id or len(args.id) > 64 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in args.id):
            print("project id must contain only letters, digits, '.', '_' or '-'", file=sys.stderr)
            return 2
        settings = Settings.from_env()
        engine = make_engine(settings.database_url)
        Base.metadata.create_all(engine)
        SessionLocal = make_sessionmaker(engine)
        token = new_token()
        with SessionLocal() as session:
            if session.get(Project, args.id) is not None:
                print(f"project {args.id!r} already exists", file=sys.stderr)
                return 1
            session.add(Project(id=args.id, name=args.name or args.id, token_hash=hash_token(token)))
            session.commit()
        print(token)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
