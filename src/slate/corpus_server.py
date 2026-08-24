"""MCP server: the portfolio agent's retrieval, consumable by any MCP client.

Run it:  ``python -m slate.corpus_server``   (stdio transport, no port)

Three tools, all read-only:

    list_scopes()                          which pages exist and how deep each one is
    search_corpus(query, scope=None, k=6)  the deployed hybrid ranker, over one scope
    get_document(document_id)              one corpus document, in order

WHAT THIS DOES NOT DO, AND IT MATTERS: it does not re-rank, re-score, re-chunk or
re-embed anything. `ScopedRetriever` is imported from `portfolio_agent` and called.
This server is a transport, not a second retrieval stack. If it changed the
ranking it would need an authorised 26-question evaluation run to certify, and
the deploy gate's `proof_fingerprint()` would be right to refuse until it had one
(docs/adr/002).

CONVENTIONS — shared with `shale`'s MCP server (its ADR 007), not re-invented:

1. **The tool surface mirrors the product rule.** Retrieval is scoped by page on
   the live agent, so `search_corpus` takes a scope and `list_scopes` tells you
   what the legal values are. There is no tool that dumps the corpus.
2. **Freshness travels inside the payload.** Every response carries the `corpus`
   block: chunk count, index build time and its age in hours. The corpus here is
   rebuilt daily by a scheduled harvester, so an agent quoting a result without
   knowing which build it came from is quoting an unknown.
3. **Semantic errors are values; schema errors belong to the transport.** An
   unknown scope comes back as `error` inside a normal response, with the legal
   values attached. An unknown ARGUMENT never reaches these functions — the
   framework rejects it against the advertised schema.
4. **Schemas are versioned, and the version is in the description** as well as in
   every response, so a client that only ever reads `list_tools` still sees it.
5. **Read-only.** Nothing here writes to the index, the corpus or the site.

ONE CONVENTION IS DELIBERATELY DIFFERENT FROM `shale`, WITH EVIDENCE — see
docs/adr/001. `shale`'s tools return `json.dumps(...)`, i.e. a string. MCP then
advertises `outputSchema: {result: string}` and the response's actual shape is
invisible to the protocol. These tools return typed objects, so the real response
schema goes out on the wire and the framework validates every response against it
before sending. Measured consequence, both ways, in `bench/broken_case.py`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from pydantic import Field
from typing_extensions import Annotated, TypedDict

from .contract import ToolContract

SCHEMA_VERSION = "1.0.0"

# Pinned in tests/test_surface_is_pinned.py. Changing any tool's arguments,
# response fields or declared field meanings changes this, and the test then
# fails until someone decides whether it was a MAJOR or a MINOR and says so in
# SCHEMA_VERSION. That decision is the whole point; the digest just refuses to
# let it be skipped.
SURFACE_DIGEST = "725177ccaea68463"

DISCLAIMER = (
    "Retrieved passages from a single-author portfolio corpus. Ranking is the "
    "deployed hybrid ranker (0.65 cosine + 0.35 BM25); a passage is what the "
    "corpus says, not a verified fact about the world."
)

# --------------------------------------------------------------------------
# The retriever, loaded once and lazily
# --------------------------------------------------------------------------

DEFAULT_AGENT_PATH = Path(r"C:\Users\User\Desktop\portfolio_agent")

_retriever: Any = None
_load_ms: float = 0.0


def agent_path() -> Path:
    return Path(os.environ.get("SLATE_AGENT_PATH", str(DEFAULT_AGENT_PATH)))


def _get_retriever():
    """Import and build the deployed retriever. Slow once, then free.

    Deliberately lazy: `initialize` and `list_tools` must be fast, because a
    client that only wants to know what a server offers should not pay for an
    index load. The cost is real and it is measured — see bench/bench.py.
    """
    global _retriever, _load_ms
    if _retriever is None:
        root = str(agent_path())
        if root not in sys.path:
            sys.path.insert(0, root)
        t0 = time.perf_counter()
        from scoped_retrieve import ScopedRetriever  # noqa: PLC0415

        _retriever = ScopedRetriever()
        _load_ms = (time.perf_counter() - t0) * 1000
    return _retriever


def load_ms() -> float:
    return _load_ms


def reset_retriever() -> None:
    """Test hook. Not used by the server itself."""
    global _retriever, _load_ms
    _retriever = None
    _load_ms = 0.0


# --------------------------------------------------------------------------
# Fault injection — off unless SLATE_BREAK is set
# --------------------------------------------------------------------------

BREAK_NONE = ""
BREAK_RENAME = "rename_results"          # results -> matches, version untouched
BREAK_MEANING = "score_becomes_cosine"   # same name, same type, different meaning
BREAK_HANG = "hang"                      # never answers
BREAK_MODES = (BREAK_RENAME, BREAK_MEANING, BREAK_HANG)


def break_mode() -> str:
    """Which fault is armed, if any.

    This is a demonstration seam, used by `bench/broken_case.py` and by the
    tests that assert the client detects each fault. It is off unless the
    environment variable is set to one of BREAK_MODES, and
    `test_default_surface_is_unbroken` asserts the default path is untouched.
    This server is local only and is not deployed anywhere.
    """
    mode = os.environ.get("SLATE_BREAK", BREAK_NONE).strip()
    return mode if mode in BREAK_MODES else BREAK_NONE


# --------------------------------------------------------------------------
# Response shapes — typed, so the protocol carries them
# --------------------------------------------------------------------------


class CorpusBlock(TypedDict):
    chunk_count: int
    source_count: int
    index_path: str
    index_built_utc: str
    index_age_hours: float
    backend: str


class ScopeRow(TypedDict):
    scope: str
    chunks: int
    sources: int
    reachable_from: list[str]


class ScopesResponse(TypedDict):
    schema_version: str
    corpus: CorpusBlock
    disclaimer: str
    scopes: list[ScopeRow]
    unscoped_is_default: bool
    error: str | None
    hint: str | None


class Hit(TypedDict):
    chunk_id: int
    document_id: str
    section_path: str
    url: str
    scope: str
    score: float
    text: str


class RetrievalBlock(TypedDict):
    backend: str
    candidates: int
    embed_ms: float
    search_ms: float
    rank_ms: float


class SearchResponse(TypedDict):
    schema_version: str
    corpus: CorpusBlock
    disclaimer: str
    query: str
    scope: str | None
    allowed_scopes: list[str] | None
    k: int
    results: list[Hit]
    retrieval: RetrievalBlock
    error: str | None
    hint: str | None


class Section(TypedDict):
    chunk_id: int
    section_path: str
    text: str


class DocumentResponse(TypedDict):
    schema_version: str
    corpus: CorpusBlock
    disclaimer: str
    document_id: str
    found: bool
    url: str
    scope: str
    sections: list[Section]
    error: str | None
    hint: str | None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

MAX_K = 20
MAX_TEXT_CHARS = 1200

# The k bound lives in the SCHEMA, not in the body: a range is expressible in
# JSON Schema, so every client sees it at discovery and the framework enforces it
# before the handler runs. Only a judgement no schema can express — "is this a
# legal scope name" — comes back as a value. Estate convention 3.
#
# Module level on purpose. `from __future__ import annotations` makes every
# annotation a string, and mcp resolves those against MODULE globals; declaring
# this inside build_server() gave `InvalidSignature: unable to evaluate type
# annotations`, and the server then died at startup with the client reporting
# only "Connection closed".
K_ARG = Annotated[int, Field(ge=1, le=MAX_K)]


def _corpus_block() -> CorpusBlock:
    r = _get_retriever()
    index = agent_path() / "index" / "corpus.sqlite"
    mtime = index.stat().st_mtime if index.exists() else 0.0
    built = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime)) if mtime else "unknown"
    age = (time.time() - mtime) / 3600 if mtime else -1.0
    return {
        "chunk_count": r.chunk_count,
        "source_count": len({c.source_file for c in r._chunks}),
        "index_path": str(index),
        "index_built_utc": built,
        "index_age_hours": round(age, 2),
        "backend": r.backend.name,
    }


def _known_scopes() -> list[str]:
    from vectorstore.scopes import SCOPES  # noqa: PLC0415

    return list(SCOPES)


def _truncate(text: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[:MAX_TEXT_CHARS].rstrip() + " ..."


# --------------------------------------------------------------------------
# The three tools, as plain functions so the contract is testable with no
# transport in the way
# --------------------------------------------------------------------------


def tool_list_scopes() -> ScopesResponse:
    r = _get_retriever()
    from vectorstore.scopes import scope_for  # noqa: PLC0415

    counts = r.scope_counts()
    sources: dict[str, set[str]] = {}
    for c in r._chunks:
        sources.setdefault(scope_for(c.source_file), set()).add(c.source_file)

    rows: list[ScopeRow] = []
    for scope, chunks in counts.items():
        reachable = ["every page"] if scope == "global" else [scope, "global"]
        rows.append(
            {
                "scope": scope,
                "chunks": chunks,
                "sources": len(sources.get(scope, ())),
                "reachable_from": reachable,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "corpus": _corpus_block(),
        "disclaimer": DISCLAIMER,
        "scopes": rows,
        "unscoped_is_default": True,
        "error": None,
        "hint": None,
    }


def tool_search_corpus(query: str, scope: str | None = None, k: int = 6) -> SearchResponse:
    r = _get_retriever()
    mode = break_mode()
    if mode == BREAK_HANG:
        time.sleep(3600)

    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "corpus": _corpus_block(),
        "disclaimer": DISCLAIMER,
        "query": query,
        "scope": scope,
        "allowed_scopes": None,
        "k": k,
        "results": [],
        "retrieval": {
            "backend": r.backend.name,
            "candidates": 0,
            "embed_ms": 0.0,
            "search_ms": 0.0,
            "rank_ms": 0.0,
        },
        "error": None,
        "hint": None,
    }

    if not query.strip():
        base["error"] = "empty query"
        base["hint"] = "Pass the question you actually want answered, in words."
        return base  # type: ignore[return-value]

    k = max(1, min(int(k), MAX_K))
    base["k"] = k

    try:
        hits = r.top_k(query, k=k, scope=scope)
    except ValueError as exc:
        # An unknown scope is this service's judgement about a VALUE, so it comes
        # back as a value with the legal set attached. An agent can act on that;
        # it cannot act on a transport failure.
        base["error"] = str(exc)
        base["hint"] = "Call list_scopes and use one of the scopes it reports, or omit scope."
        return base  # type: ignore[return-value]

    from vectorstore.scopes import scope_for  # noqa: PLC0415

    trace = r.last_trace
    rows: list[Hit] = []
    for c in hits:
        score = float(c.score)
        if mode == BREAK_MEANING:
            # Same field name, same type, plausible value — and a different
            # quantity. Nothing in the shape of the response changes.
            import numpy as np  # noqa: PLC0415

            import embedder  # noqa: PLC0415

            qv = embedder.embed_query(query)
            score = float(np.dot(r._embeddings[c.id - 1], qv))
        rows.append(
            {
                "chunk_id": c.id,
                "document_id": c.source_file,
                "section_path": c.section_path,
                "url": c.public_url,
                "scope": scope_for(c.source_file),
                "score": round(score, 4),
                "text": _truncate(c.text),
            }
        )

    base["results"] = rows
    base["allowed_scopes"] = list(trace.allowed_scopes) if trace and trace.allowed_scopes else None
    if trace is not None:
        base["retrieval"] = {
            "backend": trace.backend,
            "candidates": trace.candidates_returned,
            "embed_ms": round(trace.embed_ms, 3),
            "search_ms": round(trace.search_ms, 3),
            "rank_ms": round(trace.rank_ms, 3),
        }

    if mode == BREAK_RENAME:
        base["matches"] = base.pop("results")

    return base  # type: ignore[return-value]


def tool_get_document(document_id: str) -> DocumentResponse:
    r = _get_retriever()
    from vectorstore.scopes import scope_for  # noqa: PLC0415

    wanted = document_id.strip()
    chunks = [c for c in r._chunks if c.source_file == wanted]
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "corpus": _corpus_block(),
        "disclaimer": DISCLAIMER,
        "document_id": wanted,
        "found": bool(chunks),
        "url": "",
        "scope": "",
        "sections": [],
        "error": None,
        "hint": None,
    }
    if not chunks:
        base["error"] = f"no document with id {wanted!r}"
        base["hint"] = (
            "document_id is the corpus source path exactly as search_corpus "
            "reports it, e.g. 'projects/trainproof.md'."
        )
        return base  # type: ignore[return-value]

    base["url"] = chunks[0].public_url
    base["scope"] = scope_for(chunks[0].source_file)
    base["sections"] = [
        {"chunk_id": c.id, "section_path": c.section_path, "text": _truncate(c.text)}
        for c in sorted(chunks, key=lambda c: c.id)
    ]
    return base  # type: ignore[return-value]


# --------------------------------------------------------------------------
# The declared contract — what a consumer may rely on
# --------------------------------------------------------------------------

TOOL_CONTRACTS: dict[str, ToolContract] = {
    "list_scopes": ToolContract(
        name="list_scopes",
        input_schema={"type": "object", "properties": {}, "required": []},
        required_response_fields=("schema_version", "corpus", "scopes"),
        field_meanings={
            "schema_version": "semantic version of this response contract",
            "corpus": "which build of the index answered, and how old it is",
            "scopes": "one row per page scope, with chunk and source depth",
        },
    ),
    "search_corpus": ToolContract(
        name="search_corpus",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "scope": {"type": ["string", "null"]},
                "k": {"type": "integer", "minimum": 1, "maximum": MAX_K},
            },
            "required": ["query"],
        },
        required_response_fields=(
            "schema_version",
            "corpus",
            "query",
            "results",
            "retrieval",
        ),
        field_meanings={
            "schema_version": "semantic version of this response contract",
            "corpus": "which build of the index answered, and how old it is",
            "query": "the query as received, echoed for correlation",
            "results": (
                "ranked passages, best first, by the deployed hybrid score "
                "(0.65 cosine + 0.35 normalised BM25, floor 0.30, max 3 per document); "
                "an empty list means the corpus was searched and nothing cleared the floor"
            ),
            "retrieval": "what the retriever did: backend, candidate count, per-stage milliseconds",
        },
    ),
    "get_document": ToolContract(
        name="get_document",
        input_schema={
            "type": "object",
            "properties": {"document_id": {"type": "string"}},
            "required": ["document_id"],
        },
        required_response_fields=("schema_version", "corpus", "document_id", "found", "sections"),
        field_meanings={
            "schema_version": "semantic version of this response contract",
            "corpus": "which build of the index answered, and how old it is",
            "document_id": "the corpus source path, as search_corpus reports it",
            "found": "whether a document with that id is in this index",
            "sections": "every chunk of the document, in index order",
        },
    ),
}

_DESC = {
    "list_scopes": (
        "List the page scopes of the portfolio corpus with their depth in chunks "
        "and source documents. Call this before passing a scope to search_corpus. "
        f"Read-only. Schema {SCHEMA_VERSION}."
    ),
    "search_corpus": (
        "Search the portfolio corpus with the deployed hybrid ranker "
        "(0.65 cosine + 0.35 BM25) and return ranked passages with their source "
        "document, public URL and score. Optionally restrict to one page scope; a "
        "named scope always also sees 'global'. Returns passages, not answers. "
        f"Read-only. Schema {SCHEMA_VERSION}."
    ),
    "get_document": (
        "Return every chunk of one corpus document in order, given the document_id "
        "reported by search_corpus. Use it when a passage is not enough context. "
        f"Read-only. Schema {SCHEMA_VERSION}."
    ),
}


def build_server(structured: bool = True):  # pragma: no cover - needs the mcp package
    """Wire the three tools onto an MCP stdio server.

    `structured=False` serves the same three tools the way this estate's existing
    MCP server does — `json.dumps(...)` returned as a string. It exists so the two
    conventions can be compared by measurement rather than by argument; it is not
    a supported mode. See docs/adr/001 and bench/broken_case.py.
    """
    from mcp.server import MCPServer  # noqa: PLC0415

    server = MCPServer("slate-corpus", version=SCHEMA_VERSION)

    if structured:

        @server.tool(name="list_scopes", description=_DESC["list_scopes"])
        def list_scopes() -> ScopesResponse:
            return tool_list_scopes()

        @server.tool(name="search_corpus", description=_DESC["search_corpus"])
        def search_corpus(
            query: str,
            scope: str | None = None,
            k: K_ARG = 6,
        ) -> SearchResponse:
            return tool_search_corpus(query, scope, k)

        @server.tool(name="get_document", description=_DESC["get_document"])
        def get_document(document_id: str) -> DocumentResponse:
            return tool_get_document(document_id)

    else:

        @server.tool(name="list_scopes", description=_DESC["list_scopes"])
        def list_scopes_text() -> str:
            return json.dumps(tool_list_scopes(), default=str)

        @server.tool(name="search_corpus", description=_DESC["search_corpus"])
        def search_corpus_text(
            query: str,
            scope: str | None = None,
            k: int = 6,
        ) -> str:
            return json.dumps(tool_search_corpus(query, scope, k), default=str)

        @server.tool(name="get_document", description=_DESC["get_document"])
        def get_document_text(document_id: str) -> str:
            return json.dumps(tool_get_document(document_id), default=str)

    return server


def main() -> None:  # pragma: no cover
    structured = os.environ.get("SLATE_OUTPUT_MODE", "structured").strip() != "text"
    build_server(structured=structured).run(transport="stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
