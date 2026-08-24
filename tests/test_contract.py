"""The contract machinery, with no transport and no corpus in the way."""

from __future__ import annotations

import pytest

from slate.contract import (
    ToolContract,
    parse_version,
    surface_digest,
    validate_arguments,
    verify_response,
    version_is_acceptable,
)


class TestVersions:
    def test_a_newer_minor_is_acceptable(self):
        assert version_is_acceptable("1.3.0", "1.2.0")

    def test_an_older_minor_is_not(self):
        # The client may depend on a field 1.2 added. Refusing is the safe read.
        assert not version_is_acceptable("1.1.0", "1.2.0")

    def test_a_different_major_is_never_acceptable(self):
        assert not version_is_acceptable("2.0.0", "1.9.9")
        assert not version_is_acceptable("0.9.0", "1.0.0")

    def test_a_non_version_is_an_error_not_a_false(self):
        with pytest.raises(ValueError):
            parse_version("v1.2")


class TestArgumentValidation:
    SCHEMA = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "scope": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "k": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["query"],
    }

    def test_a_good_call_has_no_problems(self):
        assert validate_arguments(self.SCHEMA, {"query": "x", "scope": None, "k": 6}) == []

    def test_a_missing_required_argument_is_named(self):
        problems = validate_arguments(self.SCHEMA, {"k": 3})
        assert any("query" in p for p in problems)

    def test_an_unknown_argument_lists_what_is_accepted(self):
        problems = validate_arguments(self.SCHEMA, {"query": "x", "wrong": 1})
        assert any("wrong" in p and "query" in p for p in problems)

    def test_a_range_is_enforced_from_the_advertised_schema(self):
        assert validate_arguments(self.SCHEMA, {"query": "x", "k": 999})
        assert validate_arguments(self.SCHEMA, {"query": "x", "k": 0})

    def test_anyof_accepts_either_branch(self):
        assert validate_arguments(self.SCHEMA, {"query": "x", "scope": "games"}) == []
        assert validate_arguments(self.SCHEMA, {"query": "x", "scope": None}) == []

    def test_anyof_still_rejects_a_type_in_neither_branch(self):
        # Without the anyOf branch this validator silently passed EVERY optional
        # argument, which is worse than having no validator: it is believed.
        problems = validate_arguments(self.SCHEMA, {"query": "x", "scope": 7})
        assert problems

    def test_a_bool_is_not_an_integer(self):
        # JSON Schema and Python disagree about this and the schema wins.
        assert validate_arguments(self.SCHEMA, {"query": "x", "k": True})


CONTRACT = ToolContract(
    name="t",
    input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
    required_response_fields=("schema_version", "results"),
    field_meanings={"schema_version": "version", "results": "ranked passages"},
)


class TestResponseVerification:
    def test_a_good_response_passes(self):
        assert verify_response({"schema_version": "1.0.0", "results": []}, CONTRACT, "1.0.0") == []

    def test_a_renamed_field_is_reported_with_its_declared_meaning(self):
        violations = verify_response(
            {"schema_version": "1.0.0", "matches": []}, CONTRACT, "1.0.0"
        )
        assert len(violations) == 1
        assert "results" in violations[0] and "ranked passages" in violations[0]

    def test_a_missing_version_is_reported_first(self):
        violations = verify_response({"results": []}, CONTRACT, "1.0.0")
        assert "schema_version" in violations[0]

    def test_a_wrong_major_short_circuits_the_field_check(self):
        # Fields being present says nothing when the major changed: they may be
        # present and mean something else. One violation, not two.
        violations = verify_response({"schema_version": "2.0.0", "results": []}, CONTRACT, "1.0.0")
        assert len(violations) == 1
        assert "2.0.0" in violations[0]

    def test_an_empty_result_list_is_not_a_violation(self):
        # "I looked and found nothing" is a legitimate answer and must not be
        # confused with a broken contract.
        assert verify_response({"schema_version": "1.0.0", "results": []}, CONTRACT, "1.0.0") == []


class TestSurfaceDigest:
    def test_the_digest_is_stable_across_dict_ordering(self):
        a = ToolContract("t", {"properties": {"a": {"type": "string"}, "b": {"type": "integer"}}},
                         ("x", "y"), {"x": "one", "y": "two"})
        b = ToolContract("t", {"properties": {"b": {"type": "integer"}, "a": {"type": "string"}}},
                         ("y", "x"), {"y": "two", "x": "one"})
        assert surface_digest("1.0.0", [a]) == surface_digest("1.0.0", [b])

    def test_renaming_a_response_field_changes_the_digest(self):
        a = ToolContract("t", {}, ("results",), {"results": "passages"})
        b = ToolContract("t", {}, ("matches",), {"matches": "passages"})
        assert surface_digest("1.0.0", [a]) != surface_digest("1.0.0", [b])

    def test_changing_only_a_declared_MEANING_changes_the_digest(self):
        # The point of hashing prose. A machine cannot see that `score` stopped
        # being a hybrid score; it can see that somebody wrote down that it did.
        a = ToolContract("t", {}, ("score",), {"score": "hybrid 0.65 cosine + 0.35 bm25"})
        b = ToolContract("t", {}, ("score",), {"score": "raw cosine"})
        assert surface_digest("1.0.0", [a]) != surface_digest("1.0.0", [b])

    def test_bumping_the_version_changes_the_digest(self):
        a = ToolContract("t", {}, ("results",), {"results": "passages"})
        assert surface_digest("1.0.0", [a]) != surface_digest("2.0.0", [a])
