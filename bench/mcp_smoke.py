"""Prove the client and the server really speak MCP, not just Python.

    .venv\\Scripts\\python.exe bench\\mcp_smoke.py

Unit tests call the tool functions directly, which proves the tools work and
proves nothing at all about the transport. This spawns `python -m
slate.corpus_server` as a subprocess and drives it with the real client:
initialize, list_tools, call_tool, and every failure path the client claims to
distinguish.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from slate.client import SlateClient, corpus_server_spec, run  # noqa: E402
from slate.errors import (  # noqa: E402
    ArgumentMismatch,
    CallTimeout,
    ToolFailed,
    ToolReportedError,
)
from slate.expectations import CORPUS_TOOLS  # noqa: E402


async def main() -> int:
    async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
        print(f"tools advertised : {sorted(c.tools)}")
        assert set(c.tools) == {"list_scopes", "search_corpus", "get_document"}

        for name in c.tools:
            assert c.version_ok(name), f"{name} does not advertise a version this client accepts"
        print("every description carries an acceptable schema version  OK")

        for name, tool in c.tools.items():
            assert tool.advertises_response_shape, name
        print("every tool advertises its RESPONSE shape, not just a string  OK")
        assert not c.warnings, c.warnings

        scopes = await c.call("list_scopes")
        rows = {r["scope"]: r["chunks"] for r in scopes["scopes"]}
        print(f"list_scopes      -> {rows}")
        print(f"                    corpus built {scopes['corpus']['index_built_utc']}, "
              f"{scopes['corpus']['index_age_hours']}h old, "
              f"{scopes['corpus']['chunk_count']} chunks")

        hits = await c.call("search_corpus", {"query": "what is trainproof", "k": 3})
        print(f"search_corpus    -> {len(hits['results'])} hits, "
              f"backend={hits['retrieval']['backend']}, "
              f"top={hits['results'][0]['document_id']} @ {hits['results'][0]['score']}")

        scoped = await c.call("search_corpus", {"query": "what can I buy", "scope": "datasets", "k": 3})
        print(f"scoped search    -> allowed={scoped['allowed_scopes']}, "
              f"docs={[r['document_id'] for r in scoped['results']]}")

        doc = await c.call("get_document", {"document_id": hits["results"][0]["document_id"]})
        print(f"get_document     -> found={doc['found']}, {len(doc['sections'])} sections, "
              f"url={doc['url']}")

        # 1. A semantic error is a VALUE: the response is well formed and says
        #    what to do instead. The client raises a distinct error for it.
        try:
            await c.call("search_corpus", {"query": "anything", "scope": "not-a-scope"})
            raise AssertionError("expected a semantic error")
        except ToolReportedError as exc:
            print(f"bad scope        -> value error: {exc.message}")
            print(f"                    hint: {exc.hint}")

        # 2. A missing document is NOT an error the transport should carry either.
        try:
            await c.call("get_document", {"document_id": "projects/does-not-exist.md"})
            raise AssertionError("expected a semantic error")
        except ToolReportedError as exc:
            print(f"missing document -> value error: {exc.message}")

        # 3. An unknown ARGUMENT never leaves this process: the client checks it
        #    against the schema the server advertised.
        try:
            await c.call("search_corpus", {"wrong_arg": 1})
            raise AssertionError("expected a local argument failure")
        except ArgumentMismatch as exc:
            print(f"unknown argument -> caught locally, no round trip: {exc.message}")

        # 4. An out-of-range k is in the SCHEMA, so the framework rejects it
        #    server-side and it comes back as a protocol error.
        try:
            await c.call("search_corpus", {"query": "x", "k": 999}, verify=False)
            raise AssertionError("expected a schema rejection")
        except ArgumentMismatch as exc:
            print(f"k out of range   -> caught locally from the advertised bound: {exc.message}")
        except ToolFailed as exc:
            print(f"k out of range   -> framework rejected it: {exc.message[:90]}")

    # 5. A server that never answers is a deadline problem, not a bad request.
    spec = corpus_server_spec(SLATE_BREAK="hang")
    async with SlateClient(spec, contracts=CORPUS_TOOLS, timeout=2.0) as c:
        try:
            await c.call("search_corpus", {"query": "this will hang"})
            raise AssertionError("expected a timeout")
        except CallTimeout as exc:
            print(f"hanging server   -> {exc.message}")

    print("\nall protocol paths exercised  OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main()))
