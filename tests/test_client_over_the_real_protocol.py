"""Every failure the client claims to distinguish, over a real stdio transport.

These spawn `python -m slate.corpus_server` as a subprocess and drive it with the
real MCP client. They are the slowest tests here — each one pays a full index and
embedding-model load in a fresh process — and they are the only ones that prove
anything about the transport. Unit tests prove the tool functions work; they
prove nothing about whether the two programs can talk.

Every fault is armed through the documented seam (`SLATE_BREAK`), never by
editing a file, so the same commands reproduce them outside the suite.
"""

from __future__ import annotations

import asyncio

import pytest

from slate import corpus_server as server
from slate.client import ServerSpec, SlateClient, corpus_server_spec
from slate.errors import (
    ArgumentMismatch,
    CallTimeout,
    ContractViolation,
    ServerUnavailable,
    ToolFailed,
    ToolNotFound,
    ToolReportedError,
)
from slate.expectations import CORPUS_TOOLS

AGENT = server.agent_path()

pytestmark = pytest.mark.skipif(
    not (AGENT / "index" / "corpus.sqlite").exists(),
    reason="portfolio_agent index not present on this machine",
)


def run(coro):
    return asyncio.run(coro)


# -- the happy path ---------------------------------------------------------


def test_discovery_finds_the_tools_and_nothing_is_hardcoded():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            assert set(c.tools) == {"list_scopes", "search_corpus", "get_document"}
            # Every tool's arguments came from the server, not from this repo.
            assert set(c.tools["search_corpus"].input_schema["properties"]) == {
                "query",
                "scope",
                "k",
            }
            return c.warnings

    assert run(go()) == []


def test_a_typed_server_advertises_its_response_shape():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            for name, tool in c.tools.items():
                assert tool.advertises_response_shape, name
                assert "results" in tool.declared_response_fields() or name != "search_corpus"

    run(go())


def test_the_version_is_readable_from_the_description_alone():
    # Convention 4: a model choosing a tool reads descriptions, not payloads.
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            for name in c.tools:
                assert c.server_speaks(name) == server.SCHEMA_VERSION
                assert c.version_ok(name)

    run(go())


def test_a_real_search_comes_back_ranked_and_sourced():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            return await c.call("search_corpus", {"query": "what is trainproof", "k": 4})

    payload = run(go())
    assert payload["results"]
    assert payload["corpus"]["chunk_count"] > 0
    assert payload["schema_version"] == server.SCHEMA_VERSION


# -- the four boundaries ----------------------------------------------------


def test_a_server_that_cannot_start_is_a_transport_failure():
    spec = ServerSpec(name="nope", command="this-command-does-not-exist", args=())
    with pytest.raises(ServerUnavailable):
        run(_open(spec))


def test_an_unknown_tool_fails_before_any_call_is_sent():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            with pytest.raises(ToolNotFound):
                await c.call("delete_everything", {})

    run(go())


def test_a_bad_argument_never_leaves_this_process():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            with pytest.raises(ArgumentMismatch) as exc:
                await c.call("search_corpus", {"query": "x", "wrong_arg": 1})
            assert "wrong_arg" in str(exc.value)

    run(go())


def test_an_out_of_range_argument_is_caught_from_the_advertised_bound():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            with pytest.raises(ArgumentMismatch) as exc:
                await c.call("search_corpus", {"query": "x", "k": 999})
            assert "20" in str(exc.value)

    run(go())


def test_a_server_that_never_answers_is_a_deadline_not_a_bad_request():
    async def go():
        spec = corpus_server_spec(SLATE_BREAK=server.BREAK_HANG)
        async with SlateClient(spec, contracts=CORPUS_TOOLS, timeout=2.0) as c:
            with pytest.raises(CallTimeout):
                await c.call("search_corpus", {"query": "this will hang"})

    run(go())


def test_a_semantic_refusal_is_a_value_with_a_hint():
    async def go():
        async with SlateClient(corpus_server_spec(), contracts=CORPUS_TOOLS) as c:
            with pytest.raises(ToolReportedError) as exc:
                await c.call("search_corpus", {"query": "x", "scope": "not-a-scope"})
            assert exc.value.hint
            assert exc.value.payload["corpus"]["chunk_count"] > 0

    run(go())


# -- the planted fault, at each layer ---------------------------------------


def test_the_rename_is_caught_by_the_server_when_the_response_is_typed():
    async def go():
        spec = corpus_server_spec(SLATE_BREAK=server.BREAK_RENAME)
        async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
            with pytest.raises(ToolFailed) as exc:
                await c.call("search_corpus", {"query": "what is trainproof"})
            assert "results" in str(exc.value)

    run(go())


def test_the_rename_is_caught_by_the_client_when_the_response_is_a_string():
    """The estate's current MCP convention, met by a client that verifies.

    A `-> str` tool advertises `outputSchema: {result: string}`, so the framework
    has nothing to validate against and the broken payload goes out. The only
    thing standing between it and a wrong answer is this check.
    """

    async def go():
        spec = corpus_server_spec(
            SLATE_OUTPUT_MODE="text", SLATE_BREAK=server.BREAK_RENAME
        )
        async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
            assert c.warnings, "an opaque response schema must be reported at discovery"
            with pytest.raises(ContractViolation) as exc:
                await c.call("search_corpus", {"query": "what is trainproof"})
            assert "results" in str(exc.value)

    run(go())


def test_without_the_check_the_same_response_reads_as_no_results_found():
    """The failure this repository exists to make visible.

    Same broken server, verification off: valid JSON, is_error false, no
    exception anywhere, and the field the caller wants is simply absent. A
    consumer doing `payload.get("results", [])` gets an empty list and reports
    that the corpus knows nothing.
    """

    async def go():
        spec = corpus_server_spec(
            SLATE_OUTPUT_MODE="text", SLATE_BREAK=server.BREAK_RENAME
        )
        async with SlateClient(spec, contracts=CORPUS_TOOLS, verify=False) as c:
            return await c.call("search_corpus", {"query": "what is trainproof"}, verify=False)

    payload = run(go())
    assert payload["schema_version"] == "1.0.0"      # says nothing changed
    assert payload.get("results", []) == []          # and the answer is empty
    assert payload["matches"]                        # while the data is right there


def test_a_meaning_change_passes_every_check_and_that_is_the_honest_limit():
    """Stage 4 of bench/broken_case.py, as an assertion.

    `score` keeps its name, its type and a plausible value, and becomes a
    different quantity. Nothing here can see it. Recorded as a test so the limit
    is on the record rather than in a paragraph nobody reads.
    """

    async def go():
        spec = corpus_server_spec(SLATE_BREAK=server.BREAK_MEANING)
        async with SlateClient(spec, contracts=CORPUS_TOOLS) as c:
            return await c.call("search_corpus", {"query": "what is trainproof", "k": 3})

    payload = run(go())
    assert payload["schema_version"] == "1.0.0"
    assert payload["results"]
    # Every guard in this repository passed. Only the numbers moved.


async def _open(spec: ServerSpec):
    async with SlateClient(spec, contracts=CORPUS_TOOLS):
        return None
