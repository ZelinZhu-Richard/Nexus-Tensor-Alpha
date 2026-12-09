"""Typed contracts for downstream signal eligibility and selected-artifact discipline.

These contracts close the Phase 1 trust gap where candidate signals could reach portfolio
construction by convention. A signal may only become a position idea when an explicit,
persisted ``SignalEligibilityDecision`` says it is eligible under a versioned policy.

The module deliberately separates two stop states that the older ``attention_required``
workflow status conflated:

- ``AWAITING_REVIEW``: the artifact is waiting on a normal human review step.
- ``BLOCKED``: the artifact failed a policy, validation, evaluation, or lineage check and
  must not move downstream even if a reviewer would like it to.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from libraries.schemas.base import ProvenanceRecord, StrictModel, TimestampedModel


class DownstreamStopKind(StrEnum):
    """Typed downstream stop state for review-bound or blocked workflow steps."""

    CLEAR = "clear"
    AWAITING_REVIEW = "awaiting_review"
    BLOCKED = "blocked"


class SignalEligibilityReason(StrEnum):
    """Typed reasons a signal is not eligible for downstream portfolio consumption."""

    SIGNAL_NOT_REVIEW_APPROVED = "signal_not_review_approved"
    SIGNAL_REVISION_REQUESTED = "signal_revision_requested"
    SIGNAL_REVIEW_REJECTED = "signal_review_rejected"
    SIGNAL_NOT_VALIDATED = "signal_not_validated"
    SIGNAL_INVALIDATED = "signal_invalidated"
    SIGNAL_EXPIRED = "signal_expired"
    SIGNAL_NOT_YET_EFFECTIVE = "signal_not_yet_effective"
    INCOMPLETE_LINEAGE = "incomplete_lineage"
    BLOCKING_EVALUATION_FAILURE = "blocking_evaluation_failure"
    BLOCKING_RED_TEAM_VIOLATION = "blocking_red_team_violation"
    NOT_IN_SELECTED_SET = "not_in_selected_set"
    ARBITRATION_WITHHELD = "arbitration_withheld"


#: Reasons that represent a normal pending human step rather than a hard block.
AWAITING_REVIEW_REASONS: frozenset[SignalEligibilityReason] = frozenset(
    {
        SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
        SignalEligibilityReason.SIGNAL_REVISION_REQUESTED,
    }
)


def stop_kind_for_reasons(reasons: list[SignalEligibilityReason]) -> DownstreamStopKind:
    """Resolve the strongest stop kind implied by a set of eligibility reasons.

    Any reason outside ``AWAITING_REVIEW_REASONS`` is a hard block. An empty reason list
    means the signal is clear.
    """

    if not reasons:
        return DownstreamStopKind.CLEAR
    if all(reason in AWAITING_REVIEW_REASONS for reason in reasons):
        return DownstreamStopKind.AWAITING_REVIEW
    return DownstreamStopKind.BLOCKED


class EligibilityOutcome(StrEnum):
    """Outcome of one signal eligibility evaluation."""

    ELIGIBLE = "eligible"
    ELIGIBLE_BY_OVERRIDE = "eligible_by_override"
    INELIGIBLE = "ineligible"


class ArtifactSelectionMode(StrEnum):
    """How downstream inputs were chosen."""

    EXPLICIT = "explicit"
    LATEST_FALLBACK = "latest_fallback"


class SignalEligibilityPolicy(StrictModel):
    """Versioned policy describing when a signal may enter portfolio construction."""

    policy_id: str = Field(description="Canonical policy identifier.")
    policy_version: str = Field(description="Stable policy version string.")
    description: str = Field(description="Human-readable policy summary.")
    require_review_approval: bool = Field(
        description=(
            "Require both APPROVED signal status and a persisted APPROVE review decision. "
            "The status field alone is not trusted."
        )
    )
    require_validated: bool = Field(
        description="Require the signal validation status to be VALIDATED."
    )
    require_complete_lineage: bool = Field(
        description="Require feature and evidence lineage to be present."
    )
    block_on_evaluation_failure: bool = Field(
        description="Block signals targeted by a blocking evaluation failure case."
    )
    block_on_red_team_violation: bool = Field(
        description="Block signals targeted by a blocking red-team guardrail violation."
    )
    overridable_reasons: list[SignalEligibilityReason] = Field(
        default_factory=list,
        description="Reasons an explicit, audited reviewer override may waive.",
    )


class EligibilityReasonDetail(StrictModel):
    """One typed ineligibility reason with supporting context."""

    reason: SignalEligibilityReason = Field(description="Typed reason code.")
    message: str = Field(description="Human-readable explanation.")
    related_artifact_ids: list[str] = Field(
        default_factory=list,
        description="Artifacts that caused or support this reason.",
    )


class SignalEligibilityOverride(TimestampedModel):
    """Explicit, audited reviewer waiver of specific eligibility reasons for one signal."""

    signal_eligibility_override_id: str = Field(description="Canonical override identifier.")
    signal_id: str = Field(description="Signal the override applies to.")
    reviewer_id: str = Field(description="Human reviewer who granted the override.")
    decided_at: datetime = Field(description="UTC time the override was granted.")
    rationale: str = Field(description="Why the reviewer accepted the waived reasons.")
    waived_reasons: list[SignalEligibilityReason] = Field(
        description="Reasons this override waives. Non-overridable reasons are never waived."
    )
    policy_version: str = Field(description="Policy version the override was granted under.")
    provenance: ProvenanceRecord = Field(description="Traceability for the override.")

    @model_validator(mode="after")
    def validate_override(self) -> Self:
        """Require a named reviewer, a rationale, and at least one waived reason."""

        if not self.reviewer_id:
            raise ValueError("reviewer_id must be non-empty.")
        if not self.rationale:
            raise ValueError("rationale must be non-empty.")
        if not self.waived_reasons:
            raise ValueError("waived_reasons must contain at least one reason.")
        return self


class SignalEligibilityDecision(TimestampedModel):
    """Persisted, point-in-time eligibility decision for one signal under one policy."""

    signal_eligibility_decision_id: str = Field(
        description="Deterministic decision identifier derived from policy, signal, cutoff, and inputs."
    )
    signal_id: str = Field(description="Evaluated signal identifier.")
    company_id: str = Field(description="Covered company identifier.")
    as_of_time: datetime = Field(description="Decision cutoff. Later artifacts are ignored.")
    policy_id: str = Field(description="Policy identifier applied.")
    policy_version: str = Field(description="Policy version applied.")
    outcome: EligibilityOutcome = Field(description="Eligibility outcome.")
    stop_kind: DownstreamStopKind = Field(description="Typed stop kind for downstream steps.")
    reasons: list[EligibilityReasonDetail] = Field(
        default_factory=list,
        description="Unwaived reasons that make the signal ineligible.",
    )
    waived_reasons: list[EligibilityReasonDetail] = Field(
        default_factory=list,
        description="Reasons that were present but waived by an explicit override.",
    )
    review_decision_id: str | None = Field(
        default=None,
        description="Latest in-cutoff review decision considered for the signal.",
    )
    failure_case_ids: list[str] = Field(
        default_factory=list,
        description="Blocking evaluation failure cases considered.",
    )
    guardrail_violation_ids: list[str] = Field(
        default_factory=list,
        description="Blocking red-team guardrail violations considered.",
    )
    signal_eligibility_override_id: str | None = Field(
        default=None,
        description="Override applied, when the outcome is eligible by override.",
    )
    provenance: ProvenanceRecord = Field(description="Traceability for the decision.")

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        """Keep outcome, stop kind, reasons, and override linkage coherent."""

        if self.outcome is EligibilityOutcome.INELIGIBLE:
            if not self.reasons:
                raise ValueError("Ineligible decisions require at least one reason.")
            if self.stop_kind is DownstreamStopKind.CLEAR:
                raise ValueError("Ineligible decisions must not carry a clear stop kind.")
        else:
            if self.reasons:
                raise ValueError("Eligible decisions must not carry unwaived reasons.")
            if self.stop_kind is not DownstreamStopKind.CLEAR:
                raise ValueError("Eligible decisions must carry a clear stop kind.")
        if self.outcome is EligibilityOutcome.ELIGIBLE_BY_OVERRIDE:
            if self.signal_eligibility_override_id is None:
                raise ValueError("Eligible-by-override decisions require an override identifier.")
            if not self.waived_reasons:
                raise ValueError("Eligible-by-override decisions require waived reasons.")
        return self

    @property
    def is_eligible(self) -> bool:
        """Return whether downstream portfolio construction may consume the signal."""

        return self.outcome is not EligibilityOutcome.INELIGIBLE


class SelectedArtifactSet(StrictModel):
    """Explicit artifact IDs a downstream stage consumed, and how they were chosen."""

    selection_mode: ArtifactSelectionMode = Field(
        description="Whether IDs were passed explicitly or resolved by latest-artifact fallback."
    )
    research_brief_id: str | None = Field(default=None, description="Selected research brief.")
    signal_ids: list[str] = Field(default_factory=list, description="Selected signal IDs.")
    signal_bundle_id: str | None = Field(default=None, description="Selected signal bundle.")
    arbitration_decision_id: str | None = Field(
        default=None, description="Arbitration decision tied to the selected bundle."
    )
    notes: list[str] = Field(default_factory=list, description="Selection notes.")
