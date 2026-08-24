"""Command line over the client — because a client nobody drives is a library.

    python -m slate.cli doctor
    python -m slate.cli scopes
    python -m slate.cli search "what is trainproof" --scope portfolio -k 5
    python -m slate.cli document projects/trainproof.md

Every command spawns the server, discovers its tools and goes through the same
`SlateClient` the tests and the benches use. There is no second code path that
knows the tool names in advance — if discovery stops finding a tool, the CLI
fails the same way an agent would.
"""

from __future__ import annotations

import argparse
import json
import sys

from .client import SlateClient, corpus_server_spec, run
from .contract import surface_digest
from .errors import SlateError
from .expectations import CORPUS_TOOLS, WRITTEN_AGAINST


async def _doctor(args) -> int:
    from . import corpus_server as server

    print(f"client written against schema {WRITTEN_AGAINST}")
    print(f"declared surface digest        {surface_digest(WRITTEN_AGAINST, CORPUS_TOOLS.values())}")
    print(f"server pins                    {server.SURFACE_DIGEST}")
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        print(f"\ntools discovered: {len(c.tools)}")
        for name in sorted(c.tools):
            tool = c.tools[name]
            shape = "typed" if tool.advertises_response_shape else "OPAQUE STRING"
            print(f"  {name:<16} schema {c.server_speaks(name)}  response: {shape}")
            print(f"    args: {sorted((tool.input_schema.get('properties') or {}))}")
        for w in c.warnings:
            print(f"\n  WARNING  {w}")
        payload = await c.call("list_scopes")
        corpus = payload["corpus"]
        print(
            f"\ncorpus: {corpus['chunk_count']} chunks from {corpus['source_count']} sources, "
            f"backend {corpus['backend']}"
        )
        print(f"index built {corpus['index_built_utc']} — {corpus['index_age_hours']} hours ago")
        if corpus["index_age_hours"] > 36:
            print("  ^ older than a daily rebuild. Not an error; know it before quoting it.")
    print("\ncontract OK")
    return 0


async def _scopes(args) -> int:
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        payload = await c.call("list_scopes")
    for row in payload["scopes"]:
        print(f"{row['scope']:<12} {row['chunks']:>5} chunks  {row['sources']:>4} sources")
    return 0


async def _search(args) -> int:
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        payload = await c.call(
            "search_corpus", {"query": args.query, "scope": args.scope, "k": args.k}
        )
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    corpus = payload["corpus"]
    print(f"{len(payload['results'])} passages · corpus {corpus['chunk_count']} chunks, "
          f"{corpus['index_age_hours']}h old · scope {payload['scope'] or 'all'}")
    for row in payload["results"]:
        print(f"\n  {row['score']:.3f}  {row['document_id']}  [{row['scope']}]")
        print(f"         {row['section_path'][:96]}")
        print(f"         {row['url']}")
    return 0


async def _document(args) -> int:
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        payload = await c.call("get_document", {"document_id": args.document_id})
    print(f"{payload['document_id']} · scope {payload['scope']} · "
          f"{len(payload['sections'])} sections\n{payload['url']}")
    for section in payload["sections"]:
        print(f"\n  [{section['chunk_id']}] {section['section_path']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="slate", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check the contract end to end and report the corpus age")
    sub.add_parser("scopes", help="list the corpus scopes and their depth")

    s = sub.add_parser("search", help="search the corpus over MCP")
    s.add_argument("query")
    s.add_argument("--scope", default=None)
    s.add_argument("-k", type=int, default=6)
    s.add_argument("--json", action="store_true")

    d = sub.add_parser("document", help="fetch one corpus document by id")
    d.add_argument("document_id")

    args = ap.parse_args(argv)
    handler = {
        "doctor": _doctor,
        "scopes": _scopes,
        "search": _search,
        "document": _document,
    }[args.command]

    try:
        return run(handler(args))
    except SlateError as exc:
        # The whole point of the taxonomy: the failure prints as one line that
        # says what happened and what to do, not as a traceback.
        print(f"\n{type(exc).__name__}: {exc.message}", file=sys.stderr)
        print(f"  -> {exc.remedy}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
