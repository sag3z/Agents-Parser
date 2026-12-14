"""Command line for review of public Telegram evidence."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

from .classifier import classify
from .evaluation import evaluate
from .sources import CollectionStopped, PublicReader, telegram_reader, username
from .storage import export, open_store, pending, store_batch


DB = Path("data/agent_finder/v2.sqlite3")
QUERIES = Path(__file__).with_name("queries.json")
LABELED = Path("tests/fixtures/labeled_posts.jsonl")


def _bounded(maximum: int):
    def parse(raw: str):
        value = int(raw)
        if not 1 <= value <= maximum:
            raise argparse.ArgumentTypeError(f"ожидалось число от 1 до {maximum}")
        return value
    return parse


def _queries(args):
    if args.query:
        if args.language:
            raise ValueError("--language применяется к набору --geo, а не к ручному запросу.")
        queries = [query.strip() for query in args.query]
    else:
        pack = json.loads(QUERIES.read_text(encoding="utf-8"))
        if args.geo:
            if args.geo not in pack:
                raise ValueError("Неизвестный --geo. См. agent_finder/queries.json.")
            languages = pack[args.geo]
            if args.language:
                if args.language not in languages:
                    raise ValueError("Для этого --geo нет указанного --language.")
                languages = {args.language: languages[args.language]}
            queries = [query for group in languages.values() for query in group]
        else:
            if args.language:
                raise ValueError("--language требует --geo.")
            queries = [next(iter(pack[geo].values()))[0] for geo in pack["priority"]]
    if any(not query or len(query) > 100 for query in queries):
        raise ValueError("Запрос должен содержать от 1 до 100 символов.")
    return list(dict.fromkeys(queries))[:args.query_limit]


async def _search(args):
    queries = _queries(args)
    sources, posts = set(), set()
    with open_store(args.db) as conn:
        async with telegram_reader() as reader:
            for query in queries:
                batch = await reader.search(query, args.results)
                store_batch(conn, batch, via="search")
                sources.update(batch.discoveries)
                posts.update((row.source, row.post_id) for row in batch.observations)
    return {"queries": len(queries), "sources": len(sources), "posts": len(posts)}


def _crawl_names(args, conn):
    seeds = list(args.source)
    if args.seed_file:
        seeds.extend(line for line in args.seed_file.read_text(encoding="utf-8-sig").splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))
    if not seeds:
        return [] if args.seed_file else pending(conn, args.limit)
    names = [username(seed) for seed in seeds]
    if None in names:
        raise ValueError("Источники должны быть публичными @username или ссылками t.me.")
    return list(dict.fromkeys(names))[:args.limit]


async def _crawl(args):
    totals = {"public": 0, "unknown": 0, "observations": 0}
    with open_store(args.db) as conn:
        names = _crawl_names(args, conn)
        if not names:
            return totals

        def persist(name, batch):
            store_batch(conn, batch, source=name, via="crawl")
            totals[batch.status] += 1
            totals["observations"] += len(batch.observations)

        if args.backend == "public":
            reader = PublicReader()
            for name in names:
                persist(name, reader.read(name, args.posts))
        else:
            async with telegram_reader() as reader:
                for name in names:
                    persist(name, await reader.read(name, args.posts))
    return totals


def _parser():
    parser = argparse.ArgumentParser(prog="python -m agent_finder")
    sub = parser.add_subparsers(dest="command", required=True)
    search = sub.add_parser("search", help="найти публичные сообщения и каналы через Telegram API")
    group = search.add_mutually_exclusive_group()
    group.add_argument("--query", action="append")
    group.add_argument("--geo", type=str.upper, help="без --geo и --query используется порядок приоритетных рынков")
    search.add_argument("--language")
    search.add_argument("--query-limit", type=_bounded(5), default=3)
    search.add_argument("--results", type=_bounded(30), default=10, help="лимит на каждый API-запрос")
    crawl = sub.add_parser("crawl", help="прочитать очередь либо заданные публичные источники")
    crawl.add_argument("source", nargs="*")
    crawl.add_argument("--seed-file", type=Path)
    crawl.add_argument("--backend", choices=("public", "telegram"), default="public")
    crawl.add_argument("--limit", type=_bounded(10), default=5)
    crawl.add_argument("--posts", type=_bounded(50), default=20)
    classify_cmd = sub.add_parser("classify", help="оценить текст локально")
    classify_cmd.add_argument("text", nargs="?", help="если не задан, читается stdin")
    export_cmd = sub.add_parser("export", help="выгрузить кандидатов и рекрутёров отдельно")
    export_cmd.add_argument("--out", type=Path, default=DB.parent / "export")
    evaluate_cmd = sub.add_parser("eval", help="оценить precision/recall на размеченном JSONL")
    evaluate_cmd.add_argument("dataset", type=Path, nargs="?", default=LABELED)
    for command in (search, crawl, export_cmd):
        command.add_argument("--db", type=Path, default=DB)
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "classify":
            result = asdict(classify(args.text if args.text is not None else sys.stdin.read()))
        elif args.command == "eval":
            result = evaluate(args.dataset)
        elif args.command == "export":
            if not args.db.is_file():
                raise ValueError("База не найдена; сначала выполните search или crawl.")
            with open_store(args.db) as conn:
                result = export(conn, args.out)
        elif args.command == "search":
            result = asyncio.run(_search(args))
        else:
            result = asyncio.run(_crawl(args))
    except CollectionStopped as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2 if args.command == "eval" else None))
    return 0
