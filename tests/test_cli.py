"""The CLI, because a client nobody drives is a library.

Two things worth asserting: the commands go through the same discovery path as
everything else, and a failure prints as one actionable line rather than a
traceback — which is the whole reason the error taxonomy exists.
"""

from __future__ import annotations

import pytest

from slate import corpus_server as server
from slate.cli import main

AGENT = server.agent_path()

needs_index = pytest.mark.skipif(
    not (AGENT / "index" / "corpus.sqlite").exists(),
    reason="portfolio_agent index not present on this machine",
)


@needs_index
def test_doctor_reports_the_contract_and_the_corpus_age(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "contract OK" in out
    assert server.SURFACE_DIGEST in out
    assert "index built" in out


@needs_index
def test_search_goes_through_discovery_and_prints_provenance(capsys):
    assert main(["search", "what is trainproof", "-k", "3"]) == 0
    out = capsys.readouterr().out
    assert "passages" in out
    assert "https://" in out


@needs_index
def test_a_refusal_prints_one_line_and_a_remedy_not_a_traceback(capsys):
    assert main(["search", "anything", "--scope", "not-a-scope"]) == 2
    err = capsys.readouterr().err
    assert "ToolReportedError" in err
    assert "->" in err
    assert "Traceback" not in err
