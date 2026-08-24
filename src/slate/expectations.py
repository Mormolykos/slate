"""What the client was written against — a COPY, on purpose.

This file duplicates the contract declared in `corpus_server.py`. That is not an
oversight and it must not be "fixed" by importing the server.

The hazard this whole track is about is a contract between two programs that do
not share a build. `PROTOCOL.md` records the live example in this estate: the Web
Control result-file contract is *"cross-repo, no compile-time warning on either
side; both sides change together or not at all."* If the client imported the
server's declaration, the two could never disagree — and the demonstration would
be worthless, because a real consumer is a different process, usually a different
machine, frequently a different release.

So the client holds its own copy, and `tests/test_both_sides_agree.py` asserts
the two are identical TODAY. That test is the thing the estate's cross-repo
contract does not have: the compile-time warning, retrofitted as a test.

`WRITTEN_AGAINST` is the schema version this client understands. A server
advertising a different MAJOR is refused rather than guessed at.
"""

from __future__ import annotations

from .contract import ToolContract

WRITTEN_AGAINST = "1.0.0"

MAX_K = 20

CORPUS_TOOLS: dict[str, ToolContract] = {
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
