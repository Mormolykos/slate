"""The three tools, called directly. No transport, no model, read-only."""

from __future__ import annotations

import pytest

from slate import corpus_server as server

AGENT = server.agent_path()

pytestmark = pytest.mark.skipif(
    not (AGENT / "index" / "corpus.sqlite").exists(),
    reason="portfolio_agent index not present on this machine",
)


@pytest.fixture(scope="module", autouse=True)
def _loaded():
    server._get_retriever()


class TestFreshnessTravelsWithThePayload:
    """Estate convention 2: a caller who forgets to ask must still be told.

    The corpus here is rebuilt by a scheduled harvester, so a passage quoted
    without knowing which build it came from is quoted from an unknown.
    """

    def test_every_tool_carries_the_corpus_block(self):
        for payload in (
            server.tool_list_scopes(),
            server.tool_search_corpus("trainproof", None, 3),
            server.tool_get_document("projects/trainproof.md"),
        ):
            block = payload["corpus"]
            assert block["chunk_count"] > 0
            assert block["index_built_utc"] != "unknown"
            assert block["index_age_hours"] >= 0

    def test_an_error_response_carries_it_too(self):
        payload = server.tool_search_corpus("anything", "not-a-scope", 3)
        assert payload["error"]
        assert payload["corpus"]["chunk_count"] > 0


class TestListScopes:
    def test_it_reports_every_scope_with_depth(self):
        rows = {r["scope"]: r for r in server.tool_list_scopes()["scopes"]}
        assert "global" in rows and "portfolio" in rows
        for row in rows.values():
            assert row["chunks"] > 0
            assert row["sources"] > 0

    def test_global_is_reachable_from_every_page(self):
        rows = {r["scope"]: r for r in server.tool_list_scopes()["scopes"]}
        assert rows["global"]["reachable_from"] == ["every page"]
        assert "global" in rows["research"]["reachable_from"]


class TestSearch:
    def test_it_returns_ranked_passages_with_provenance(self):
        payload = server.tool_search_corpus("what is trainproof", None, 5)
        assert payload["results"]
        scores = [r["score"] for r in payload["results"]]
        assert scores == sorted(scores, reverse=True)
        for row in payload["results"]:
            assert row["document_id"]
            assert row["url"]
            assert row["scope"]

    def test_a_named_scope_always_also_sees_global(self):
        payload = server.tool_search_corpus("why should I hire him", "games", 6)
        assert payload["allowed_scopes"] == ["games", "global"]

    def test_it_reports_what_the_retriever_did(self):
        payload = server.tool_search_corpus("what is trainproof", None, 3)
        block = payload["retrieval"]
        assert block["backend"]
        assert block["candidates"] > 0
        assert block["embed_ms"] >= 0

    def test_k_is_clamped_not_trusted(self):
        # The schema advertises the bound and the framework enforces it, but a
        # direct caller of the function is not going through the framework.
        assert server.tool_search_corpus("trainproof", None, 999)["k"] == server.MAX_K
        assert server.tool_search_corpus("trainproof", None, 0)["k"] == 1

    def test_long_passages_are_truncated_visibly(self):
        payload = server.tool_search_corpus("trainproof", None, 6)
        for row in payload["results"]:
            assert len(row["text"]) <= server.MAX_TEXT_CHARS + 4

    def test_an_empty_query_is_an_error_value_not_an_empty_result(self):
        payload = server.tool_search_corpus("   ", None, 3)
        assert payload["error"] == "empty query"
        assert payload["results"] == []

    def test_an_unknown_scope_returns_the_legal_values(self):
        payload = server.tool_search_corpus("anything", "not-a-scope", 3)
        assert "not-a-scope" in payload["error"]
        assert "global" in payload["error"]
        assert payload["hint"]


class TestNoResultIsNotAnError:
    """The estate's NOT MEASURED rule, at a protocol boundary.

    "I searched and nothing cleared the floor" and "I could not search" are
    different states. If they collapse into one, a consumer cannot tell an empty
    corpus from a broken call — which is the whole failure this repository is
    about, in miniature.
    """

    def test_a_hopeless_query_returns_empty_results_and_no_error(self):
        # Corpus-dependent by nature, and that is the point: if this starts
        # returning hits, the similarity floor's behaviour has changed and
        # somebody should know. Measured 2026-08-24 on the 961-chunk index.
        #
        # WORTH KNOWING, found writing this test: the floor rejects far less
        # than one would guess. 'zqxjkvwmb qqq' returns FIVE passages at 0.38,
        # '0000000' returns five at 0.53. Static embeddings map nonsense
        # somewhere, and 0.30 is below wherever that is. Reported, not fixed —
        # MIN_SIM belongs to the deployed ranker and moving it would change
        # answers and cost an authorised evaluation run.
        payload = server.tool_search_corpus("qqqqqqqqqq", None, 5)
        assert payload["results"] == []
        assert payload["error"] is None

    def test_a_refused_query_returns_an_error_and_empty_results(self):
        payload = server.tool_search_corpus("anything", "not-a-scope", 5)
        assert payload["results"] == []
        assert payload["error"] is not None


class TestGetDocument:
    def test_it_returns_every_chunk_in_index_order(self):
        hit = server.tool_search_corpus("what is trainproof", None, 1)["results"][0]
        doc = server.tool_get_document(hit["document_id"])
        assert doc["found"] is True
        ids = [s["chunk_id"] for s in doc["sections"]]
        assert ids == sorted(ids)
        assert hit["chunk_id"] in ids

    def test_a_missing_document_says_what_a_document_id_looks_like(self):
        doc = server.tool_get_document("nope.md")
        assert doc["found"] is False
        assert doc["sections"] == []
        assert "projects/" in doc["hint"]

    def test_the_id_round_trips_from_search(self):
        for row in server.tool_search_corpus("speaker drift", None, 4)["results"]:
            assert server.tool_get_document(row["document_id"])["found"] is True
