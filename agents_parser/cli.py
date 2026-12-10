"""Command-line interface for the Agents-Parser pipeline."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import channel, collect, extract, score
from . import export as export_module
from .db import connect, init_db
from .export import ExportError

_DB_PATH_HELP = "путь к SQLite БД (default: data/leads.db относительно текущего cwd)"
_REQUIRED_TABLES = {"sources", "posts", "leads", "lead_hits", "fetch_log", "blocked_hosts"}


def _add_db_path(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db-path", default="data/leads.db", help=_DB_PATH_HELP)


def _init_db(args: argparse.Namespace) -> int:
    path = Path(args.db_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(path)
        try:
            init_db(conn)
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as exc:
        print(f"Ошибка init-db для БД {path}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"db_path": str(path.resolve()), "initialized": True}, ensure_ascii=False))
    return 0


def _document_module_db_paths(subparsers_action) -> None:
    for command_parser in subparsers_action.choices.values():
        for action in command_parser._actions:
            if action.dest == "db_path":
                action.help = _DB_PATH_HELP


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agents_parser")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-db")
    _add_db_path(init_parser)
    init_parser.set_defaults(handler=_init_db)

    collect.register(subparsers)
    channel.register(subparsers)
    extract.register(subparsers)
    score.register(subparsers)
    export_module.register(subparsers)
    _document_module_db_paths(subparsers)
    return parser


def _configure_stdio_for_windows() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _validate_positive_integers(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    for attribute, flag in (("limit", "--limit"), ("max_pages", "--max-pages")):
        value = getattr(args, attribute, None)
        if value is not None and value <= 0:
            parser.error(f"{flag} должен быть положительным целым числом")


def _database_problem(db_path: str) -> str | None:
    path = Path(db_path)
    if not path.exists():
        return f"БД не найдена: {path}. Сначала выполните init-db --db-path {path}"
    if not path.is_file():
        return f"Путь БД не является файлом: {path}"
    try:
        conn = sqlite3.connect(str(path), timeout=5.0)
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return f"БД {path} не открывается как SQLite: {exc}"
    missing = sorted(_REQUIRED_TABLES - {row[0] for row in rows})
    if missing:
        return f"БД {path} не содержит схему agents_parser; отсутствуют таблицы: {', '.join(missing)}"
    return None


def _seed_file_problem(args: argparse.Namespace) -> str | None:
    if args.command != "collect" or args.seed_file is None:
        return None
    seed_file = Path(args.seed_file)
    if not seed_file.is_file():
        return f"seed-file не найден или не является файлом: {seed_file}"
    return None


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_for_windows()
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_positive_integers(parser, args)

    if args.command != "init-db":
        problem = _database_problem(args.db_path)
        if problem is not None:
            print(problem, file=sys.stderr)
            return 3 if args.command == "export" else 2
        problem = _seed_file_problem(args)
        if problem is not None:
            print(problem, file=sys.stderr)
            return 2

    try:
        return int(args.handler(args))
    except ExportError as exc:
        print(f"Ошибка export: {exc}", file=sys.stderr)
        return 3
    except (OSError, sqlite3.Error) as exc:
        print(f"Ошибка команды {args.command}: {exc}", file=sys.stderr)
        return 3 if args.command == "export" else 2
