"""The load-bearing test: this server is a transport, not a second retriever.

`portfolio_agent`'s deploy gate hashes `retrieve.py`, `scoped_retrieve.py` and
`vectorstore/*.py` into a proof fingerprint, and refuses to ship a corpus the
authoritative evaluator has never scored at that fingerprint. The live agent is
deployed today at `VERIFIED 26/26`. If this track changed retrieval, that proof
would stop describing the running system and closing the gap would cost one
authorised 26-question evaluation run.

So the claim is: exposing retrieval over MCP changes no ranking. This asserts it
against the real 961-chunk index rather than stating it — chunk ids AND scores,
scoped and unscoped, across a spread of real questions.

These tests read the live index read-only. They make zero model calls.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from slate import corpus_server as server

AGENT = server.agent_path()
QUESTIONS = AGENT / "evals" / "questions.jsonl"

pytestmark = pytest.mark.skipif(
    not (AGENT / "index" / "corpus.sqlite").exists(),
    reason="portfolio_agent index not present on this machine",
)


def _questions(limit: int = 12) -> list[str]:
    if not QUESTIONS.exists():
        return ["what is trainproof", "how many parameters does the TTS model have"]
    out = []
    for line in QUESTIONS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line)["question"])
    return out[:limit]


@pytest.fixture(scope="module")
def retriever():
    return server._get_retriever()


def test_the_tool_returns_exactly_what_the_deployed_retriever_returns(retriever):
    for question in _questions():
        direct = retriever.top_k(question, k=6)
        payload = server.tool_search_corpus(question, None, 6)
        assert [c.id for c in direct] == [r["chunk_id"] for r in payload["results"]], question
        assert [round(float(c.score), 4) for c in direct] == [
            r["score"] for r in payload["results"]
        ], question


def test_scoped_retrieval_matches_too(retriever):
    for scope in ("portfolio", "research", "audiobooks", "datasets", "games"):
        question = "what did he build and what does it cost"
        direct = retriever.top_k(question, k=6, scope=scope)
        payload = server.tool_search_corpus(question, scope, 6)
        assert [c.id for c in direct] == [r["chunk_id"] for r in payload["results"]], scope


def test_the_server_imports_the_retriever_it_does_not_reimplement_it():
    """A grep-level guard on the claim in the module docstring.

    Anything that scores, weights or re-ranks in this file would make the
    portfolio agent's proof fingerprint a lie about the served system.
    """
    source = Path(server.__file__).read_text(encoding="utf-8")
    body = source.split('"""', 2)[-1]  # skip the module docstring
    for forbidden in ("COS_WEIGHT", "BM25_WEIGHT", "MIN_SIM", "argpartition", "bm25.get_scores"):
        assert forbidden not in body, f"{forbidden} appears in the transport layer"


def test_no_break_mode_is_armed_by_default(monkeypatch):
    monkeypatch.delenv("SLATE_BREAK", raising=False)
    assert server.break_mode() == server.BREAK_NONE


def test_an_unrecognised_break_value_is_ignored(monkeypatch):
    monkeypatch.setenv("SLATE_BREAK", "something-else")
    assert server.break_mode() == server.BREAK_NONE


def test_the_fault_seam_is_off_unless_explicitly_armed(monkeypatch, retriever):
    monkeypatch.delenv("SLATE_BREAK", raising=False)
    payload = server.tool_search_corpus("what is trainproof", None, 3)
    assert "results" in payload and "matches" not in payload
    direct = retriever.top_k("what is trainproof", k=3)
    assert [c.id for c in direct] == [r["chunk_id"] for r in payload["results"]]
