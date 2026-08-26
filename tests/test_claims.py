"""The claim layer: what may be compared, and what it refuses to call a conflict.

No transport, no corpus, no model. Every verdict below is a pure function of two
dataclasses, which is the property that makes the layer arguable: a researcher
who disagrees with a verdict can point at the step that produced it.

Two tests here are regressions from a real run over five of this estate's own
papers on 2026-08-25, which returned two contradictions and both were wrong.
They are named after what actually happened.
"""

from __future__ import annotations

import pytest

from slate.claims import (
    Claim,
    Modality,
    Polarity,
    Provenance,
    Relation,
    compare,
)

SOURCE = (
    "Section 6.3. Registered prediction: downward deviation carries a larger "
    "coefficient than upward, in at least two of three encoders. We therefore "
    "withdraw the direction claim, because that conclusion is an artefact of "
    "which correction is applied."
)


def prov(quote: str, source_id: str = "paper.md") -> Provenance:
    return Provenance(source_id=source_id, quote=quote)


def claim(**over) -> Claim:
    """A fully specified claim. Tests unset axes explicitly rather than relying
    on the default, so that a test about NOT_RECORDED says so in its own body."""
    spec = dict(
        subject="pitch deviation", predicate="increases", object="displacement",
        provenance=prov("We therefore withdraw the direction claim"),
        population="four speakers", intervention="pitch manipulation",
        outcome_measure="cosine displacement", conditions="single session",
        methodology="linear model with speaker fixed effects",
        measurement="semitones from modal baseline",
    )
    spec.update(over)
    return Claim(**spec)


class TestProvenanceAnchoring:
    """A claim whose quote is not in its source is not a weak claim. It is a
    fabricated attribution, and it poisons every comparison that rests on it."""

    def test_a_present_quote_gets_offsets_that_point_at_it(self):
        p = prov("withdraw the direction claim").locate(SOURCE)
        assert p.char_start is not None
        assert SOURCE[p.char_start:p.char_end] == "withdraw the direction claim"

    def test_a_quote_broken_across_lines_still_anchors(self):
        # A PDF extraction breaks lines where the original did not. Anything
        # beyond whitespace is treated as a different sentence, deliberately.
        wrapped = "withdraw   the\n  direction\tclaim"
        assert prov(wrapped).locate(SOURCE).char_start is not None

    def test_an_absent_quote_is_refused_and_the_refusal_names_the_source(self):
        with pytest.raises(ValueError, match="paper.md"):
            prov("downward pitch deviation costs more than upward").locate(SOURCE)

    def test_an_ambiguous_quote_is_refused_rather_than_guessed(self):
        # Two occurrences means the offset would be a coin flip, and an offset
        # nobody can trust is worse than no offset.
        with pytest.raises(ValueError, match="more than once"):
            prov("the").locate("the cat sat on the mat")

    def test_an_empty_quote_is_refused(self):
        with pytest.raises(ValueError, match="empty quote"):
            prov("   ").locate(SOURCE)

    def test_locate_does_not_mutate_the_original(self):
        original = prov("withdraw the direction claim")
        original.locate(SOURCE)
        assert original.char_start is None


class TestClaimIdentity:
    def test_the_id_is_stable_across_equal_claims(self):
        assert claim().claim_id == claim().claim_id

    def test_the_same_sentence_in_a_different_source_is_a_different_claim(self):
        # Two papers asserting the same thing are two pieces of evidence, not one.
        other = claim(provenance=prov("We therefore withdraw the direction claim",
                                      source_id="other.md"))
        assert claim().claim_id != other.claim_id

    def test_recording_more_conditions_does_not_change_the_id(self):
        # The id names the assertion and where it came from. Filling in an axis
        # later is a better record of the same claim, not a new one.
        assert claim(timeframe="2026").claim_id == claim().claim_id

    def test_unrecorded_axes_are_listed_by_name(self):
        c = claim(population=None, methodology=None)
        assert set(c.unrecorded_axes()) == {"population", "methodology"}


class TestWhatIsNotComparable:
    def test_different_objects_are_not_a_disagreement(self):
        j = compare(claim(), claim(object="word error rate"))
        assert j.relation is Relation.NOT_COMPARABLE

    def test_the_same_pair_of_things_under_a_different_predicate_is_not_comparable(self):
        """REGRESSION, 2026-08-25.

        The comparator decided comparability from subject and object alone and
        ignored the predicate. So `discrimination improves-with window-length`
        and `discrimination insufficient-for window-length` — two sentences one
        paragraph apart in the same document, both true — were ruled a
        CONTRADICTS. Two claims about the same pair of things are not thereby
        about the same question.
        """
        improves = claim(subject="discrimination", predicate="improves with",
                         object="window length")
        insufficient = claim(subject="discrimination", predicate="is insufficient for",
                             object="window length", polarity=Polarity.DENIES)
        j = compare(improves, insufficient)
        assert j.relation is Relation.NOT_COMPARABLE
        assert not j.is_contradiction
        assert "different relationship" in j.reason

    def test_a_predicate_worded_differently_is_refused_rather_than_assumed_equal(self):
        # "increases" and "raises" may well be the same relationship. Deciding
        # that needs a model, and the model is not the arbiter of comparability
        # here. Under-reporting a comparison is the cheap error.
        j = compare(claim(predicate="increases"), claim(predicate="raises"))
        assert j.relation is Relation.NOT_COMPARABLE


class TestWhenDisagreementIsNotContradiction:
    def test_a_different_measurement_is_reported_as_such_and_names_the_axis(self):
        j = compare(claim(), claim(measurement="hertz from mean F0",
                                   polarity=Polarity.DENIES))
        assert j.relation is Relation.DIFFERENT_CONDITION
        assert j.disagreeing_axes == ("measurement",)

    def test_every_disagreeing_axis_is_reported_not_just_the_first(self):
        j = compare(claim(), claim(population="forty speakers",
                                   methodology="mixed effects model"))
        assert set(j.disagreeing_axes) == {"population", "methodology"}

    def test_opposed_polarity_with_an_unrecorded_axis_withholds_the_verdict(self):
        # The dominant failure of automated contradiction detection: two papers
        # that never said what they measured, called a conflict anyway.
        j = compare(claim(conditions=None), claim(polarity=Polarity.DENIES))
        assert j.relation is Relation.INSUFFICIENT_INFORMATION
        assert "conditions" in j.unrecorded_axes
        assert not j.is_contradiction

    def test_an_axis_recorded_on_one_side_only_counts_as_unrecorded(self):
        # It proves nothing either way, so it cannot license a contradiction.
        j = compare(claim(measurement=None), claim(polarity=Polarity.DENIES))
        assert j.relation is Relation.INSUFFICIENT_INFORMATION

    def test_a_registered_prediction_against_its_result_is_not_a_contradiction(self):
        # Otherwise every honest pre-registration contradicts its own paper,
        # and the practice that most deserves credit scores worst.
        predicted = claim(modality=Modality.PREDICTED,
                          provenance=prov("downward deviation carries a larger "
                                          "coefficient than upward"))
        result = claim(polarity=Polarity.DENIES)
        j = compare(predicted, result)
        assert j.relation is Relation.QUALIFIES
        assert not j.is_contradiction

    def test_two_predictions_are_compared_as_claims_not_as_a_prediction_pair(self):
        j = compare(claim(modality=Modality.PREDICTED),
                    claim(modality=Modality.PREDICTED, polarity=Polarity.DENIES))
        assert j.relation is Relation.CONTRADICTS


class TestSelfCorrection:
    def test_a_source_withdrawing_its_own_claim_is_a_correction(self):
        withdrawn = claim(polarity=Polarity.WITHDRAWN,
                          provenance=prov("downward deviation carries a larger "
                                          "coefficient than upward"))
        standing = claim(polarity=Polarity.DENIES)
        j = compare(withdrawn, standing)
        assert j.relation is Relation.SUPERSEDES
        assert not j.is_contradiction

    def test_the_withdrawn_side_is_reported_first_whichever_way_it_is_passed(self):
        # The reader needs to know which one was retracted, not argument order.
        withdrawn = claim(polarity=Polarity.WITHDRAWN,
                          provenance=prov("downward deviation carries a larger "
                                          "coefficient than upward"))
        standing = claim(polarity=Polarity.DENIES)
        assert compare(standing, withdrawn).left_id == withdrawn.claim_id

    def test_a_withdrawal_in_a_different_source_is_not_a_supersession(self):
        # One paper cannot retract another's claim. That is a disagreement
        # between authors, and it has to be judged as one.
        withdrawn = claim(polarity=Polarity.WITHDRAWN,
                          provenance=prov("We therefore withdraw the direction claim",
                                          source_id="mine.md"))
        standing = claim(provenance=prov("We therefore withdraw the direction claim",
                                         source_id="theirs.md"))
        assert compare(withdrawn, standing).relation is not Relation.SUPERSEDES


class TestTheNarrowestVerdict:
    def test_contradicts_needs_every_axis_recorded_equal_and_opposed(self):
        j = compare(claim(), claim(polarity=Polarity.DENIES))
        assert j.relation is Relation.CONTRADICTS
        assert j.is_contradiction
        assert j.unrecorded_axes == ()

    def test_a_contradiction_carries_both_quotes_so_it_can_be_argued_with(self):
        j = compare(claim(), claim(polarity=Polarity.DENIES,
                                   provenance=prov("withdraw the direction claim")))
        assert j.left_quote and j.right_quote
        assert j.left_quote != j.right_quote

    def test_the_same_polarity_under_the_same_conditions_supports(self):
        assert compare(claim(), claim()).relation is Relation.SUPPORTS

    def test_an_undetermined_polarity_never_yields_a_verdict_on_agreement(self):
        j = compare(claim(), claim(polarity=Polarity.UNDETERMINED))
        assert j.relation is Relation.INSUFFICIENT_INFORMATION


class TestHonestLimits:
    """Asserted as tests rather than written as caveats, so they fail loudly if
    someone later believes the layer does more than it does."""

    def test_a_narrowing_claim_is_not_recognised_as_a_narrowing(self):
        """REGRESSION, 2026-08-25, and still a limit.

        "vocal variation degrades speaker recognition" against "the systems are
        not disturbed by shouting or disguise alone" is a narrowing: shouting and
        disguise are a subset of vocal variation. The correct verdict is
        QUALIFIES. Nothing here can see that a population is a subset of another
        without a model, so the axis simply reads as different and the pair comes
        back DIFFERENT_CONDITION.

        That is the conservative failure — a comparison withheld, not a
        contradiction invented — but it is a failure and this test records it.
        """
        broad = claim(population="all vocal variation")
        narrow = claim(population="shouting and disguise", polarity=Polarity.DENIES)
        j = compare(broad, narrow)
        assert j.relation is Relation.DIFFERENT_CONDITION
        assert j.relation is not Relation.QUALIFIES

    def test_axis_matching_is_string_equality_and_nothing_more(self):
        # "4 speakers" and "four speakers" are the same population to a reader
        # and different conditions to this function.
        j = compare(claim(population="4 speakers"),
                    claim(population="four speakers"))
        assert j.relation is Relation.DIFFERENT_CONDITION

    def test_a_hedge_is_not_treated_as_a_weaker_assertion(self):
        # Modality is recorded but only PREDICTED changes a verdict. A hedged
        # claim still compares as an assertion, which is a known simplification.
        j = compare(claim(modality=Modality.HEDGED),
                    claim(polarity=Polarity.DENIES))
        assert j.relation is Relation.CONTRADICTS

    def test_no_verdict_depends_on_a_model_or_the_network(self):
        # The whole layer is two dataclasses and a function. If this ever needs
        # a fixture, something has been imported that does not belong.
        j = compare(claim(), claim())
        assert j.reason and isinstance(j.reason, str)
