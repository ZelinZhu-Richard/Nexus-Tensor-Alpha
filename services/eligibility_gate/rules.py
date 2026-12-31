"""Pure eligibility rules: one signal plus its in-cutoff context in, one decision out."""

from __future__ import annotations

from datetime import datetime

from libraries.core import build_provenance
from libraries.schemas import (
    DerivedArtifactValidationStatus,
    DownstreamStopKind,
    EligibilityOutcome,
    EligibilityReasonDetail,
    FailureCase,
    GuardrailViolation,
    ReviewDecision,
    ReviewOutcome,
    Signal,
    SignalEligibilityDecision,
    SignalEligibilityOverride,
    SignalEligibilityPolicy,
    SignalEligibilityReason,
    SignalStatus,
    stop_kind_for_reasons,
)
from libraries.time import Clock
from libraries.utils import make_canonical_id


def signal_lineage_complete(*, signal: Signal) -> bool:
    """Return whether the minimum feature-and-evidence lineage contract is present."""

    return bool(
        signal.feature_ids
        and signal.lineage.feature_ids
        and signal.lineage.supporting_evidence_link_ids
        and signal.lineage.input_families
    )


def latest_review_decision(decisions: list[ReviewDecision]) -> ReviewDecision | None:
    """Return the most recent review decision, breaking ties by identifier for determinism."""

    if not decisions:
        return None
    return max(decisions, key=lambda decision: (decision.decided_at, decision.review_decision_id))


def signal_status_at_cutoff(
    *, signal: Signal, review_decisions: list[ReviewDecision], as_of_time: datetime
) -> SignalStatus:
    """Return the signal's status as it stood at the cutoff.

    Reviews overwrite ``Signal.status`` in place, so a signal changed after the cutoff carries
    a status from the future. Its status is then rebuilt from the in-cutoff review decisions.
    An escalation does not change the status, so it is skipped.
    """

    if signal.updated_at <= as_of_time:
        return signal.status
    deciding = latest_review_decision(
        [
            decision
            for decision in review_decisions
            if decision.decided_at <= as_of_time and decision.outcome is not ReviewOutcome.ESCALATE
        ]
    )
    if deciding is None or deciding.outcome is ReviewOutcome.NEEDS_REVISION:
        return SignalStatus.CANDIDATE
    if deciding.outcome is ReviewOutcome.REJECT:
        return SignalStatus.REJECTED
    return SignalStatus.APPROVED


def latest_override(
    overrides: list[SignalEligibilityOverride],
    *,
    policy_version: str,
) -> SignalEligibilityOverride | None:
    """Return the most recent override granted under the active policy version."""

    matching = [override for override in overrides if override.policy_version == policy_version]
    if not matching:
        return None
    return max(
        matching,
        key=lambda override: (override.decided_at, override.signal_eligibility_override_id),
    )


def make_signal_eligibility_decision_id(
    *,
    policy_version: str,
    signal_id: str,
    as_of_time: datetime,
    input_artifact_ids: list[str],
    selection_marker: str,
) -> str:
    """Build a deterministic decision ID that changes whenever the decision inputs change."""

    return make_canonical_id(
        "sigelig",
        policy_version,
        signal_id,
        as_of_time.isoformat(),
        selection_marker,
        *sorted(set(input_artifact_ids)),
    )


def evaluate_signal_eligibility(
    *,
    signal: Signal,
    policy: SignalEligibilityPolicy,
    as_of_time: datetime,
    review_decisions: list[ReviewDecision],
    failure_cases: list[FailureCase],
    guardrail_violations: list[GuardrailViolation],
    overrides: list[SignalEligibilityOverride],
    selected_signal_ids: list[str] | None,
    arbitration_withheld: bool,
    clock: Clock,
    workflow_run_id: str | None,
) -> SignalEligibilityDecision:
    """Evaluate one signal against one policy at one cutoff.

    Callers are responsible for passing only in-cutoff artifacts for this signal; this
    function re-applies the cutoff defensively so that a loader mistake cannot leak future
    review or evaluation state into the decision.
    """

    review_decisions = [d for d in review_decisions if d.decided_at <= as_of_time]
    failure_cases = [f for f in failure_cases if f.created_at <= as_of_time and f.blocking]
    guardrail_violations = [
        v for v in guardrail_violations if v.created_at <= as_of_time and v.blocking
    ]
    overrides = [o for o in overrides if o.decided_at <= as_of_time]
    status = signal_status_at_cutoff(
        signal=signal, review_decisions=review_decisions, as_of_time=as_of_time
    )

    reasons: list[EligibilityReasonDetail] = []

    def add(reason: SignalEligibilityReason, message: str, related: list[str]) -> None:
        if any(existing.reason is reason for existing in reasons):
            return
        reasons.append(
            EligibilityReasonDetail(reason=reason, message=message, related_artifact_ids=related)
        )

    signal_ids = [signal.signal_id]

    if selected_signal_ids is not None and signal.signal_id not in selected_signal_ids:
        add(
            SignalEligibilityReason.NOT_IN_SELECTED_SET,
            "Signal was not part of the explicitly selected signal set for this run.",
            signal_ids,
        )
    if arbitration_withheld:
        add(
            SignalEligibilityReason.ARBITRATION_WITHHELD,
            "Signal arbitration withheld a primary selection for this company.",
            signal_ids,
        )

    if status is SignalStatus.REJECTED:
        add(
            SignalEligibilityReason.SIGNAL_REVIEW_REJECTED,
            "Signal status is rejected.",
            signal_ids,
        )
    if status is SignalStatus.EXPIRED or (
        signal.expires_at is not None and signal.expires_at <= as_of_time
    ):
        add(
            SignalEligibilityReason.SIGNAL_EXPIRED,
            "Signal is expired at the decision cutoff.",
            signal_ids,
        )
    if signal.effective_at > as_of_time:
        add(
            SignalEligibilityReason.SIGNAL_NOT_YET_EFFECTIVE,
            "Signal is not yet effective at the decision cutoff.",
            signal_ids,
        )

    if signal.validation_status is DerivedArtifactValidationStatus.INVALIDATED:
        add(
            SignalEligibilityReason.SIGNAL_INVALIDATED,
            "Signal validation status is invalidated.",
            signal_ids,
        )
    elif policy.require_validated and (
        signal.validation_status is not DerivedArtifactValidationStatus.VALIDATED
    ):
        add(
            SignalEligibilityReason.SIGNAL_NOT_VALIDATED,
            f"Signal validation status is `{signal.validation_status.value}`, not `validated`.",
            signal_ids,
        )

    review_decision = latest_review_decision(review_decisions)
    if policy.require_review_approval:
        if review_decision is None:
            add(
                SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
                (
                    "No persisted review decision exists for this signal at the cutoff."
                    if status is not SignalStatus.APPROVED
                    else "Signal status says approved but no persisted review decision backs it."
                ),
                signal_ids,
            )
        elif review_decision.outcome is ReviewOutcome.REJECT:
            add(
                SignalEligibilityReason.SIGNAL_REVIEW_REJECTED,
                "Latest review decision rejected the signal.",
                [signal.signal_id, review_decision.review_decision_id],
            )
        elif review_decision.outcome is ReviewOutcome.NEEDS_REVISION:
            add(
                SignalEligibilityReason.SIGNAL_REVISION_REQUESTED,
                "Latest review decision requested revisions.",
                [signal.signal_id, review_decision.review_decision_id],
            )
        elif review_decision.outcome is ReviewOutcome.ESCALATE:
            add(
                SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
                "Latest review decision escalated the signal without approval.",
                [signal.signal_id, review_decision.review_decision_id],
            )
        elif status is not SignalStatus.APPROVED:
            add(
                SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
                "An approve decision exists but the signal status was not moved to approved.",
                [signal.signal_id, review_decision.review_decision_id],
            )

    if policy.require_complete_lineage and not signal_lineage_complete(signal=signal):
        add(
            SignalEligibilityReason.INCOMPLETE_LINEAGE,
            "Signal feature or evidence lineage is incomplete.",
            signal_ids,
        )
    if policy.block_on_evaluation_failure and failure_cases:
        add(
            SignalEligibilityReason.BLOCKING_EVALUATION_FAILURE,
            f"{len(failure_cases)} blocking evaluation failure case(s) target this signal.",
            sorted(f.failure_case_id for f in failure_cases),
        )
    if policy.block_on_red_team_violation and guardrail_violations:
        add(
            SignalEligibilityReason.BLOCKING_RED_TEAM_VIOLATION,
            f"{len(guardrail_violations)} blocking red-team violation(s) target this signal.",
            sorted(v.guardrail_violation_id for v in guardrail_violations),
        )

    override = latest_override(overrides, policy_version=policy.policy_version)
    waived: list[EligibilityReasonDetail] = []
    remaining = list(reasons)
    if override is not None:
        waivable = set(override.waived_reasons) & set(policy.overridable_reasons)
        waived = [detail for detail in reasons if detail.reason in waivable]
        remaining = [detail for detail in reasons if detail.reason not in waivable]

    if not reasons:
        outcome = EligibilityOutcome.ELIGIBLE
    elif not remaining:
        outcome = EligibilityOutcome.ELIGIBLE_BY_OVERRIDE
    else:
        # A partial override is kept on the record for audit but does not make the signal
        # eligible: every remaining reason still blocks.
        outcome = EligibilityOutcome.INELIGIBLE

    stop_kind = (
        DownstreamStopKind.CLEAR
        if outcome is not EligibilityOutcome.INELIGIBLE
        else stop_kind_for_reasons([detail.reason for detail in remaining])
    )
    applied_override_id = (
        override.signal_eligibility_override_id
        if override is not None and outcome is EligibilityOutcome.ELIGIBLE_BY_OVERRIDE
        else None
    )

    input_artifact_ids = [
        *([review_decision.review_decision_id] if review_decision is not None else []),
        *(f.failure_case_id for f in failure_cases),
        *(v.guardrail_violation_id for v in guardrail_violations),
        *([override.signal_eligibility_override_id] if override is not None else []),
    ]
    selection_marker = (
        "selection:latest"
        if selected_signal_ids is None
        else "selection:" + ",".join(sorted(selected_signal_ids))
    )
    if arbitration_withheld:
        selection_marker += ":withheld"
    now = clock.now()
    return SignalEligibilityDecision(
        signal_eligibility_decision_id=make_signal_eligibility_decision_id(
            policy_version=policy.policy_version,
            signal_id=signal.signal_id,
            as_of_time=as_of_time,
            input_artifact_ids=input_artifact_ids,
            selection_marker=selection_marker,
        ),
        signal_id=signal.signal_id,
        company_id=signal.company_id,
        as_of_time=as_of_time,
        policy_id=policy.policy_id,
        policy_version=policy.policy_version,
        outcome=outcome,
        stop_kind=stop_kind,
        reasons=remaining,
        waived_reasons=waived,
        review_decision_id=(
            review_decision.review_decision_id if review_decision is not None else None
        ),
        failure_case_ids=sorted(f.failure_case_id for f in failure_cases),
        guardrail_violation_ids=sorted(v.guardrail_violation_id for v in guardrail_violations),
        signal_eligibility_override_id=applied_override_id,
        provenance=build_provenance(
            clock=clock,
            transformation_name="signal_eligibility_gate",
            upstream_artifact_ids=sorted({signal.signal_id, *input_artifact_ids}),
            workflow_run_id=workflow_run_id,
            notes=[
                f"policy_version={policy.policy_version}",
                f"outcome={outcome.value}",
                f"stop_kind={stop_kind.value}",
            ],
        ),
        created_at=now,
        updated_at=now,
    )
