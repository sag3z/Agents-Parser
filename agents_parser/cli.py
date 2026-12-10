"""Command-line interface skeleton for Agents-Parser core."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .db import connect, init_db

_DB_PATH_HELP = "путь к SQLite БД (default: data/leads.db относительно текущего cwd)"
_NOT_IMPLEMENTED = "не реализовано в этой задаче"


def _add_db_path(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db-path", default="data/leads.db", help=_DB_PATH_HELP)


def _init_db(args: argparse.Namespace) -> int:
    path = Path(args.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        init_db(conn)
    finally:
        conn.close()
    print(args.db_path)
    return 0


def _not_implemented(args: argparse.Namespace) -> int:
    print(_NOT_IMPLEMENTED, file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agents_parser")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-db")
    _add_db_path(init_parser)
    init_parser.set_defaults(handler=_init_db)

    for command in ("collect", "parse", "extract", "score", "export"):
        command_parser = subparsers.add_parser(command)
        _add_db_path(command_parser)
        command_parser.set_defaults(handler=_not_implemented)

    return parser


def _configure_stdio_for_windows() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_for_windows()
    args = build_parser().parse_args(argv)
    return int(args.handler(args))
