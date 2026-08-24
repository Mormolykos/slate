"""The compile-time warning this estate's cross-repo contracts do not have.

`PROTOCOL.md` describes the Web Control to orchestrator result-file contract as
*"cross-repo, no compile-time warning on either side; both sides change together
or not at all."* That is a rule enforced by memory, and memory is what fails.

`expectations.py` is deliberately a COPY of the server's declaration rather than
an import, because a real consumer is a different process and usually a different
repository. These tests are what stops the copy from rotting: change one side and
this file goes red, naming the tool and the field.

They are cheap — no transport, no corpus, no model — so they run on every
invocation of the suite, which is the only reason a guard like this survives.
"""

from __future__ import annotations

from slate import corpus_server as server
from slate.contract import surface_digest
from slate.expectations import CORPUS_TOOLS, WRITTEN_AGAINST


def test_the_client_and_the_server_declare_the_same_tools():
    assert set(CORPUS_TOOLS) == set(server.TOOL_CONTRACTS)


def test_every_tool_declaration_is_identical_on_both_sides():
    for name, expected in CORPUS_TOOLS.items():
        assert expected.canonical() == server.TOOL_CONTRACTS[name].canonical(), name


def test_the_client_was_written_against_the_version_the_server_serves():
    assert WRITTEN_AGAINST == server.SCHEMA_VERSION


def test_the_surface_matches_its_pin():
    """The build-time half of the fix.

    If this fails, someone changed a tool's arguments, its response fields or
    the declared meaning of one of them. That is not automatically wrong — it is
    a decision. Decide whether it is a MAJOR (a field changed name, type or
    meaning) or a MINOR (a field was added), set SCHEMA_VERSION accordingly, then
    update SURFACE_DIGEST to the value printed below.

    The digest cannot tell you which it was. It can only refuse to let the
    question go unasked.
    """
    actual = surface_digest(server.SCHEMA_VERSION, server.TOOL_CONTRACTS.values())
    assert actual == server.SURFACE_DIGEST, (
        f"tool surface changed: pinned {server.SURFACE_DIGEST}, now {actual}. "
        "Decide MAJOR or MINOR, set SCHEMA_VERSION, then update SURFACE_DIGEST."
    )


def test_every_required_response_field_has_a_declared_meaning():
    # A required field with no stated meaning cannot be re-meaninged detectably,
    # and gives a consumer nothing to check its own reading against.
    for name, contract in server.TOOL_CONTRACTS.items():
        for field in contract.required_response_fields:
            assert contract.field_meanings.get(field), f"{name}.{field}"
