"""Structured scientific claims, and the relations between them.

The step that is missing between "retrieved some text" and "these two papers
disagree". Without it, contradiction detection is a model asked to compare two
sentences, which is exactly the thing that manufactures false disagreement:
two results can differ because the populations differ, the dose differs, the
measurement differs, or the definition differs, and none of those is a
contradiction.

So a Claim is not a sentence. It is a sentence plus the conditions under which
it was asserted, and two claims are only comparable when those conditions line
up. `Relation.DIFFERENT_CONDITION` exists so that "they disagree" is not the
default answer when the truth is "they measured different things".

Nothing here calls a model. This module decides what may be compared and
records why; judging the pair is a separate step, and it is given only claims
this module has already ruled comparable.

Provenance is mandatory and quote-anchored, following the rule the state layer
already enforces: the author supplies the exact passage, the system locates it,
and a claim whose quote cannot be found in its source is refused rather than
stored. A claim that cannot be pointed at is not evidence.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum


class Polarity(str, Enum):
    """What the claim asserts about the relationship it names."""

    ASSERTS = "asserts"          # X increases Y
    DENIES = "denies"            # X does not increase Y
    WITHDRAWN = "withdrawn"      # asserted earlier, retracted by the same author
    UNDETERMINED = "undetermined"


class Modality(str, Enum):
    """How strongly it is asserted. A hedge is not a weaker fact, it is a
    different claim, and treating 'may increase' as 'increases' is how a
    literature review invents a consensus that nobody stated."""

    DEFINITE = "definite"        # "X increases Y"
    HEDGED = "hedged"            # "X may increase Y", "suggests"
    PREDICTED = "predicted"      # a registered prediction, not yet a result
    NEGATIVE_RESULT = "negative_result"


class Relation(str, Enum):
    """The verdict on a pair. Deliberately not binary.

    Most published pairs that look like disagreement are DIFFERENT_SCOPE or
    DIFFERENT_CONDITION. Collapsing those into CONTRADICTS is the dominant
    failure mode of automated contradiction detection, so they are first-class
    outcomes here rather than an afterthought.
    """

    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    QUALIFIES = "qualifies"                    # narrows or conditions the other
    DIFFERENT_SCOPE = "different_scope"        # different population/domain
    DIFFERENT_CONDITION = "different_condition"  # different dose/method/setup
    SUPERSEDES = "supersedes"                  # same author, later, withdraws earlier
    INSUFFICIENT_INFORMATION = "insufficient_information"
    NOT_COMPARABLE = "not_comparable"          # the axes do not line up at all


@dataclass(frozen=True)
class Provenance:
    """Where the claim came from, precisely enough to re-find it.

    `quote` is the load-bearing field. `locate()` refuses a quote that is not
    present in the source text, which is what stops a claim being attributed to
    a paper that never said it.
    """

    source_id: str          # document id, DOI, or file path
    quote: str              # the exact sentence, as published
    char_start: int | None = None
    char_end: int | None = None
    section: str | None = None

    def locate(self, source_text: str) -> "Provenance":
        """Return a copy with offsets filled in, or raise.

        Whitespace is normalised on both sides before matching because a PDF
        extraction breaks lines where the original did not; anything beyond
        that is treated as a different sentence, deliberately.
        """
        norm = re.sub(r"\s+", " ", source_text)
        needle = re.sub(r"\s+", " ", self.quote).strip()
        if not needle:
            raise ValueError("empty quote: a claim must cite the text it rests on")
        first = norm.find(needle)
        if first == -1:
            raise ValueError(
                f"quote not found in {self.source_id!r} — refusing to attribute a "
                f"claim to a source that does not contain it: {needle[:80]!r}"
            )
        if norm.find(needle, first + 1) != -1:
            raise ValueError(
                f"quote is ambiguous in {self.source_id!r}: it occurs more than "
                f"once, so the offset would be a guess"
            )
        return Provenance(self.source_id, self.quote, first, first + len(needle),
                          self.section)


@dataclass(frozen=True)
class Claim:
    """One assertion, with the conditions that decide what it may be compared to.

    Every dimension below is optional and defaults to None, and None means
    NOT_RECORDED — the paper did not say — never "does not apply". The
    comparability rules treat an unknown axis as a reason to withhold a verdict,
    not as a match.
    """

    subject: str                 # what is being acted on
    predicate: str               # the relationship asserted
    object: str                  # what it acts on / the outcome
    provenance: Provenance
    polarity: Polarity = Polarity.ASSERTS
    modality: Modality = Modality.DEFINITE

    # Comparability axes. None == NOT_RECORDED, never "not applicable".
    population: str | None = None
    intervention: str | None = None
    outcome_measure: str | None = None
    conditions: str | None = None
    methodology: str | None = None
    measurement: str | None = None
    timeframe: str | None = None
    scope: str | None = None
    uncertainty: str | None = None

    extra: dict[str, str] = field(default_factory=dict)

    @property
    def claim_id(self) -> str:
        """Stable id over the assertion and its source, not its wording."""
        h = hashlib.sha256()
        for part in (self.subject, self.predicate, self.object,
                     self.provenance.source_id, self.provenance.quote):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()[:16]

    # The axes that must agree before two claims may be judged at all.
    COMPARABILITY_AXES = ("population", "intervention", "outcome_measure",
                          "conditions", "methodology", "measurement")

    def unrecorded_axes(self) -> tuple[str, ...]:
        return tuple(a for a in self.COMPARABILITY_AXES if getattr(self, a) is None)


@dataclass(frozen=True)
class Judgement:
    """The verdict on a pair, and the reason, which is the point.

    A verdict with no reason cannot be argued with, and the whole purpose of
    this layer is that a researcher can ask "why do you say these two papers
    disagree" and get the two quotes plus the axis that made them comparable.
    """

    relation: Relation
    reason: str
    left_id: str
    right_id: str
    left_quote: str
    right_quote: str
    disagreeing_axes: tuple[str, ...] = ()
    unrecorded_axes: tuple[str, ...] = ()

    @property
    def is_contradiction(self) -> bool:
        return self.relation is Relation.CONTRADICTS


def compare(left: Claim, right: Claim) -> Judgement:
    """Decide the relation between two claims WITHOUT a model.

    This is deliberately conservative and deterministic. It never returns
    CONTRADICTS on the strength of opposite polarity alone: two opposite
    findings under different conditions are not a contradiction, and saying so
    is the error that makes automated contradiction detection untrustworthy.

    A model may later be asked to judge a pair, but only a pair this function
    has already ruled comparable. Narrowing what the model is allowed to
    consider is the safety property; the model is not the arbiter of whether
    two things may be compared.
    """
    def q(c: Claim) -> str:
        return c.provenance.quote

    # Same assertion, same source, one withdrawn: supersession, not conflict.
    # This is the shape a self-correcting author produces and it must never be
    # reported as two papers disagreeing.
    if (left.provenance.source_id == right.provenance.source_id
            and Polarity.WITHDRAWN in (left.polarity, right.polarity)):
        withdrawn, standing = ((left, right) if left.polarity is Polarity.WITHDRAWN
                               else (right, left))
        return Judgement(
            Relation.SUPERSEDES,
            "same source withdraws its own earlier claim — a correction, not a "
            "disagreement between papers",
            withdrawn.claim_id, standing.claim_id, q(withdrawn), q(standing),
        )

    # Do they even assert the same thing? All three parts of the triple must
    # line up, the predicate included. Comparing on subject and object alone
    # treats "X improves with Y" and "X is insufficient for Y" as the same
    # assertion, and then reads their opposite polarity as a contradiction —
    # which is a sentence about a different relationship, not a disagreement.
    # Differently worded predicates for the same relationship land here too and
    # are refused; under-reporting a comparison is the cheap error, and
    # asserting a contradiction that is not one is the expensive one.
    if (left.subject.lower() != right.subject.lower()
            or left.object.lower() != right.object.lower()):
        return Judgement(
            Relation.NOT_COMPARABLE,
            f"different subject/object: {left.subject}->{left.object} vs "
            f"{right.subject}->{right.object}",
            left.claim_id, right.claim_id, q(left), q(right),
        )
    if left.predicate.strip().lower() != right.predicate.strip().lower():
        return Judgement(
            Relation.NOT_COMPARABLE,
            f"same subject and object, but a different relationship is asserted: "
            f"{left.predicate!r} vs {right.predicate!r} — two claims about the "
            f"same pair of things are not thereby about the same question",
            left.claim_id, right.claim_id, q(left), q(right),
        )

    # Axes that are recorded on BOTH sides and disagree. An axis recorded on one
    # side only proves nothing either way, so it is counted as unrecorded.
    disagreeing, unrecorded = [], []
    for axis in Claim.COMPARABILITY_AXES:
        a, b = getattr(left, axis), getattr(right, axis)
        if a is None or b is None:
            unrecorded.append(axis)
        elif a.strip().lower() != b.strip().lower():
            disagreeing.append(axis)

    if disagreeing:
        return Judgement(
            Relation.DIFFERENT_CONDITION,
            "the claims differ on " + ", ".join(disagreeing)
            + " — a different result under different conditions is not a contradiction",
            left.claim_id, right.claim_id, q(left), q(right),
            tuple(disagreeing), tuple(unrecorded),
        )

    # A registered prediction is not a finding. Comparing them as equals turns
    # every pre-registration into a self-contradiction.
    if Modality.PREDICTED in (left.modality, right.modality) \
            and left.modality is not right.modality:
        return Judgement(
            Relation.QUALIFIES,
            "one side is a registered prediction and the other is a result — "
            "the pair records whether the prediction held, not a disagreement",
            left.claim_id, right.claim_id, q(left), q(right),
            (), tuple(unrecorded),
        )

    opposed = ({left.polarity, right.polarity} == {Polarity.ASSERTS, Polarity.DENIES})

    if opposed and unrecorded:
        return Judgement(
            Relation.INSUFFICIENT_INFORMATION,
            "polarities are opposed, but " + ", ".join(unrecorded)
            + " are NOT RECORDED on at least one side, so the pair cannot be "
              "ruled a contradiction rather than a difference in setup",
            left.claim_id, right.claim_id, q(left), q(right),
            (), tuple(unrecorded),
        )

    if opposed:
        return Judgement(
            Relation.CONTRADICTS,
            "same subject, object and every recorded comparability axis; "
            "opposite polarity; nothing left unrecorded that could explain it",
            left.claim_id, right.claim_id, q(left), q(right),
            (), (),
        )

    if left.polarity is right.polarity:
        return Judgement(
            Relation.SUPPORTS, "same claim, same recorded conditions, same polarity",
            left.claim_id, right.claim_id, q(left), q(right), (), tuple(unrecorded),
        )

    return Judgement(
        Relation.INSUFFICIENT_INFORMATION,
        "polarity of at least one side is undetermined",
        left.claim_id, right.claim_id, q(left), q(right), (), tuple(unrecorded),
    )
