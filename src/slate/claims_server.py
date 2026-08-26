"""MCP server over the claim layer: record a claim, compare two, list the taxonomy.

Run it:  ``python -m slate.claims_server``   (stdio transport, no port)

    claim_relations()                     the eight verdicts and when each applies
    record_claim(source_path, quote, ...) locate the quote or REFUSE, return a claim
    compare_claims(left, right)           the verdict, with both quotes and the reason

Why this is a server and not a library call. The claim layer decides what may be
compared and refuses a quote it cannot find. That is only worth anything if the
agent doing the reasoning has to go through it — a rule an agent can skip is not
a rule. Exposing it over MCP puts it in the request path, and `SlateClient` on the
other side validates the contract rather than trusting the reply.

Same conventions as `corpus_server` deliberately: `schema_version`, a `disclaimer`
that travels inside the payload, and `error` / `hint` on every response. One style
across every server in this estate, per the brief.

It judges NOTHING with a model. Every verdict below is deterministic, and the
reason is returned with it so a researcher can disagree with the specific step.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from slate.claims import Claim, Judgement, Modality, Polarity, Provenance, Relation, compare

SCHEMA_VERSION = "1.0.0"

DISCLAIMER = (
    "Verdicts are deterministic and structural, not a model's opinion. A verdict "
    "says whether two claims MAY be compared and what their recorded conditions "
    "imply; it is not a judgement about which is true."
)

RELATION_GUIDE = {
    Relation.SUPPORTS: "same claim, same recorded conditions, same polarity",
    Relation.CONTRADICTS: "same subject and object, every comparability axis recorded and equal, opposite polarity, nothing unrecorded that could explain it",
    Relation.QUALIFIES: "one side narrows or conditions the other; also a registered prediction paired with its result",
    Relation.DIFFERENT_SCOPE: "different population or domain — not a disagreement",
    Relation.DIFFERENT_CONDITION: "different dose, method, measurement or setup — not a disagreement",
    Relation.SUPERSEDES: "the same source withdrew its own earlier claim — a correction, never two papers disagreeing",
    Relation.INSUFFICIENT_INFORMATION: "opposed polarity, but an axis is NOT RECORDED on at least one side, so a contradiction cannot be established",
    Relation.NOT_COMPARABLE: "the claims are not about the same subject and object",
}


def _envelope(**payload: Any) -> dict:
    base = {"schema_version": SCHEMA_VERSION, "disclaimer": DISCLAIMER,
            "error": None, "hint": None}
    base.update(payload)
    return base


def tool_claim_relations() -> dict:
    """The taxonomy, so an agent can see the verdicts before it asks for one."""
    return _envelope(relations=[
        {"relation": r.value, "applies_when": RELATION_GUIDE[r]} for r in Relation
    ], note=(
        "CONTRADICTS is the narrowest verdict here, not the default. Most pairs "
        "that look like disagreement are DIFFERENT_CONDITION or "
        "INSUFFICIENT_INFORMATION, and reporting those as contradictions is the "
        "dominant failure of automated contradiction detection."
    ))


def _claim_from(spec: dict, source_text: str | None) -> Claim:
    prov = Provenance(
        source_id=spec["source_id"],
        quote=spec["quote"],
        section=spec.get("section"),
    )
    if source_text is not None:
        prov = prov.locate(source_text)  # raises if absent or ambiguous
    return Claim(
        subject=spec["subject"], predicate=spec["predicate"], object=spec["object"],
        provenance=prov,
        polarity=Polarity(spec.get("polarity", "asserts")),
        modality=Modality(spec.get("modality", "definite")),
        population=spec.get("population"), intervention=spec.get("intervention"),
        outcome_measure=spec.get("outcome_measure"), conditions=spec.get("conditions"),
        methodology=spec.get("methodology"), measurement=spec.get("measurement"),
        timeframe=spec.get("timeframe"), scope=spec.get("scope"),
        uncertainty=spec.get("uncertainty"),
    )


def tool_record_claim(source_path: str, quote: str, subject: str, predicate: str,
                      object: str, polarity: str = "asserts",
                      modality: str = "definite", **axes: Any) -> dict:
    """Locate the quote in the real file, or refuse.

    The refusal is the feature. A claim whose quote is not in its source is not
    a weak claim, it is a fabricated attribution, and storing it would poison
    every later comparison that rests on it.
    """
    p = Path(source_path)
    if not p.is_file():
        return _envelope(claim=None, error="source_not_found",
                         hint=f"no readable file at {source_path!r}")
    text = p.read_text(encoding="utf-8", errors="replace")
    spec = {"source_id": source_path, "quote": quote, "subject": subject,
            "predicate": predicate, "object": object, "polarity": polarity,
            "modality": modality, **{k: v for k, v in axes.items() if v is not None}}
    try:
        claim = _claim_from(spec, text)
    except (ValueError, KeyError) as e:
        return _envelope(claim=None, error="quote_not_anchored", hint=str(e))
    return _envelope(claim={
        "claim_id": claim.claim_id,
        "subject": claim.subject, "predicate": claim.predicate, "object": claim.object,
        "polarity": claim.polarity.value, "modality": claim.modality.value,
        "provenance": {"source_id": claim.provenance.source_id,
                       "quote": claim.provenance.quote,
                       "char_start": claim.provenance.char_start,
                       "char_end": claim.provenance.char_end,
                       "section": claim.provenance.section},
        "unrecorded_axes": list(claim.unrecorded_axes()),
    }, hint=("axes listed in unrecorded_axes are NOT RECORDED — the paper did not "
             "say. They are not 'not applicable', and an opposed pair with any of "
             "them unrecorded cannot be ruled a contradiction."))


def tool_compare_claims(left: dict, right: dict) -> dict:
    """Judge a pair. Offsets are not re-verified here; `record_claim` owns that."""
    try:
        a, b = _claim_from(left, None), _claim_from(right, None)
    except (ValueError, KeyError) as e:
        return _envelope(judgement=None, error="bad_claim", hint=str(e))
    j: Judgement = compare(a, b)
    return _envelope(judgement={
        "relation": j.relation.value,
        "is_contradiction": j.is_contradiction,
        "reason": j.reason,
        "left": {"claim_id": j.left_id, "quote": j.left_quote},
        "right": {"claim_id": j.right_id, "quote": j.right_quote},
        "disagreeing_axes": list(j.disagreeing_axes),
        "unrecorded_axes": list(j.unrecorded_axes),
    })


TOOLS = {
    "claim_relations": {"fn": tool_claim_relations,
                        "description": "The eight relation verdicts and when each applies. Call before compare_claims."},
    "record_claim": {"fn": tool_record_claim,
                     "description": "Anchor a claim to an exact quote in a real file. REFUSES if the quote is absent or ambiguous."},
    "compare_claims": {"fn": tool_compare_claims,
                       "description": "Deterministic verdict on two claims, with the reason and both quotes."},
}


def build_server():  # pragma: no cover - needs the mcp package
    # Same import and same convention as `corpus_server`, deliberately: one
    # protocol style across every server in this estate, per the brief.
    from mcp.server import MCPServer  # noqa: PLC0415

    server = MCPServer("slate-claims", version=SCHEMA_VERSION)

    @server.tool(name="claim_relations", description=TOOLS["claim_relations"]["description"])
    def claim_relations() -> str:
        return json.dumps(tool_claim_relations())

    @server.tool(name="record_claim", description=TOOLS["record_claim"]["description"])
    def record_claim(source_path: str, quote: str, subject: str, predicate: str,
                     object: str, polarity: str = "asserts", modality: str = "definite",
                     population: str | None = None, intervention: str | None = None,
                     outcome_measure: str | None = None, conditions: str | None = None,
                     methodology: str | None = None, measurement: str | None = None,
                     timeframe: str | None = None, scope: str | None = None,
                     uncertainty: str | None = None) -> str:
        return json.dumps(tool_record_claim(
            source_path, quote, subject, predicate, object, polarity, modality,
            population=population, intervention=intervention,
            outcome_measure=outcome_measure, conditions=conditions,
            methodology=methodology, measurement=measurement,
            timeframe=timeframe, scope=scope, uncertainty=uncertainty))

    @server.tool(name="compare_claims", description=TOOLS["compare_claims"]["description"])
    def compare_claims(left: dict, right: dict) -> str:
        return json.dumps(tool_compare_claims(left, right))

    return server


def main() -> None:  # pragma: no cover
    build_server().run()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
