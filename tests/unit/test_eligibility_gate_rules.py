"""Unit tests for the signal eligibility gate: schema invariants, rules, and service."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from libraries.schemas import (
    AblationView,
    DerivedArtifactValidationStatus,
    DownstreamStopKind,
    EligibilityOutcome,
    EligibilityReasonDetail,
    FailureCase,
    FailureCaseKind,
    FeatureFamily,
    GuardrailViolation,
    ResearchStance,
    ReviewDecision,
    ReviewOutcome,
    ReviewTargetType,
    Severity,
    Signal,
    SignalEligibilityDecision,
    SignalEligibilityOverride,
    SignalEligibilityReason,
    SignalLineage,
    SignalStatus,
    stop_kind_for_reasons,
)
from libraries.schemas.base import ProvenanceRecord
from libraries.time import FrozenClock
from services.eligibility_gate import (
    EligibilityGateService,
    EvaluateSignalEligibilityRequest,
    RecordEligibilityOverrideRequest,
    default_signal_eligibility_policy,
    evaluate_signal_eligibility,
)
from services.eligibility_gate.loaders import load_eligibility_context

CUTOFF = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
EARLIER = CUTOFF - timedelta(hours=2)
LATER = CUTOFF + timedelta(minutes=1)
PROVENANCE = ProvenanceRecord(processing_time=EARLIER)
POLICY = default_signal_eligibility_policy()
R = SignalEligibilityReason


# --- schema invariants -------------------------------------------------------------------


def test_stop_kind_for_reasons_separates_review_from_block() -> None:
    assert stop_kind_for_reasons([]) is DownstreamStopKind.CLEAR
    assert (
        stop_kind_for_reasons([R.SIGNAL_NOT_REVIEW_APPROVED]) is DownstreamStopKind.AWAITING_REVIEW
    )
    assert (
        stop_kind_for_reasons([R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_NOT_VALIDATED])
        is DownstreamStopKind.BLOCKED
    )
    assert stop_kind_for_reasons([R.BLOCKING_RED_TEAM_VIOLATION]) is DownstreamStopKind.BLOCKED


def test_ineligible_decision_requires_reasons_and_non_clear_stop() -> None:
    with pytest.raises(ValueError, match="at least one reason"):
        _decision(outcome=EligibilityOutcome.INELIGIBLE, stop_kind=DownstreamStopKind.BLOCKED)
    with pytest.raises(ValueError, match="clear stop kind"):
        _decision(
            outcome=EligibilityOutcome.INELIGIBLE,
            stop_kind=DownstreamStopKind.CLEAR,
            reasons=[_detail(R.SIGNAL_NOT_VALIDATED)],
        )


def test_eligible_decision_rejects_unwaived_reasons_and_needs_clear_stop() -> None:
    with pytest.raises(ValueError, match="unwaived reasons"):
        _decision(
            outcome=EligibilityOutcome.ELIGIBLE,
            stop_kind=DownstreamStopKind.CLEAR,
            reasons=[_detail(R.SIGNAL_NOT_VALIDATED)],
        )
    with pytest.raises(ValueError, match="clear stop kind"):
        _decision(outcome=EligibilityOutcome.ELIGIBLE, stop_kind=DownstreamStopKind.BLOCKED)


def test_override_outcome_requires_override_id_and_waived_reasons() -> None:
    with pytest.raises(ValueError, match="override identifier"):
        _decision(
            outcome=EligibilityOutcome.ELIGIBLE_BY_OVERRIDE,
            stop_kind=DownstreamStopKind.CLEAR,
            waived_reasons=[_detail(R.SIGNAL_NOT_VALIDATED)],
        )


def test_decision_rejects_naive_datetimes() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        _decision(
            outcome=EligibilityOutcome.ELIGIBLE,
            stop_kind=DownstreamStopKind.CLEAR,
            as_of_time=datetime(2026, 4, 1, 12, 0),
        )


# --- rules -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("signal_updates", "expected_reasons", "expected_stop"),
    [
        (
            {},
            {R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_NOT_VALIDATED},
            DownstreamStopKind.BLOCKED,
        ),
        (
            {"validation_status": DerivedArtifactValidationStatus.VALIDATED},
            {R.SIGNAL_NOT_REVIEW_APPROVED},
            DownstreamStopKind.AWAITING_REVIEW,
        ),
        (
            {"validation_status": DerivedArtifactValidationStatus.INVALIDATED},
            {R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_INVALIDATED},
            DownstreamStopKind.BLOCKED,
        ),
        (
            {"status": SignalStatus.REJECTED},
            {R.SIGNAL_REVIEW_REJECTED, R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_NOT_VALIDATED},
            DownstreamStopKind.BLOCKED,
        ),
        (
            {"expires_at": CUTOFF},
            {R.SIGNAL_EXPIRED, R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_NOT_VALIDATED},
            DownstreamStopKind.BLOCKED,
        ),
    ],
)
def test_signal_state_maps_to_typed_reasons(
    signal_updates: dict[str, object],
    expected_reasons: set[SignalEligibilityReason],
    expected_stop: DownstreamStopKind,
) -> None:
    signal = _signal().model_copy(update=signal_updates)

    decision = _evaluate(signal)

    assert decision.outcome is EligibilityOutcome.INELIGIBLE
    assert {detail.reason for detail in decision.reasons} == expected_reasons
    assert decision.stop_kind is expected_stop


def test_approved_validated_signal_with_persisted_approval_is_eligible() -> None:
    signal = _approved_validated_signal()

    decision = _evaluate(signal, review_decisions=[_review(signal, ReviewOutcome.APPROVE)])

    assert decision.outcome is EligibilityOutcome.ELIGIBLE
    assert decision.stop_kind is DownstreamStopKind.CLEAR
    assert decision.reasons == []
    assert decision.review_decision_id is not None


def test_approved_status_without_review_record_is_not_trusted() -> None:
    decision = _evaluate(_approved_validated_signal())

    assert {detail.reason for detail in decision.reasons} == {R.SIGNAL_NOT_REVIEW_APPROVED}
    assert "no persisted review decision" in decision.reasons[0].message


def test_latest_review_decision_wins_and_revision_is_awaiting_review() -> None:
    signal = _approved_validated_signal()
    approve = _review(signal, ReviewOutcome.APPROVE, decided_at=EARLIER)
    revise = _review(signal, ReviewOutcome.NEEDS_REVISION, decided_at=CUTOFF)

    decision = _evaluate(signal, review_decisions=[revise, approve])

    assert {detail.reason for detail in decision.reasons} == {R.SIGNAL_REVISION_REQUESTED}
    assert decision.stop_kind is DownstreamStopKind.AWAITING_REVIEW


def test_future_artifacts_never_leak_into_the_decision() -> None:
    signal = _approved_validated_signal()
    future_approval = _review(signal, ReviewOutcome.APPROVE, decided_at=LATER)
    future_failure = _failure_case(signal, created_at=LATER)
    future_violation = _violation(signal, created_at=LATER)
    future_override = _override(signal, decided_at=LATER)

    decision = _evaluate(
        signal,
        review_decisions=[future_approval],
        failure_cases=[future_failure],
        guardrail_violations=[future_violation],
        overrides=[future_override],
    )

    assert decision.outcome is EligibilityOutcome.INELIGIBLE
    assert {detail.reason for detail in decision.reasons} == {R.SIGNAL_NOT_REVIEW_APPROVED}
    assert decision.review_decision_id is None
    assert decision.failure_case_ids == []
    assert decision.guardrail_violation_ids == []


@pytest.mark.parametrize("later_status", [SignalStatus.REJECTED, SignalStatus.CANDIDATE])
def test_a_later_review_does_not_change_an_earlier_decision(later_status: SignalStatus) -> None:
    approved = _approved_validated_signal()
    approval = _review(approved, ReviewOutcome.APPROVE)
    reviewed_later = approved.model_copy(update={"status": later_status, "updated_at": LATER})

    before = _evaluate(approved, review_decisions=[approval])
    replayed = _evaluate(reviewed_later, review_decisions=[approval])

    assert replayed.outcome is EligibilityOutcome.ELIGIBLE
    assert replayed.signal_eligibility_decision_id == before.signal_eligibility_decision_id


def test_a_later_approval_does_not_hide_an_earlier_rejection() -> None:
    signal = _approved_validated_signal().model_copy(update={"updated_at": LATER})
    rejection = _review(signal, ReviewOutcome.REJECT)
    escalation = _review(signal, ReviewOutcome.ESCALATE, decided_at=CUTOFF)

    decision = _evaluate(signal, review_decisions=[rejection, escalation])

    assert R.SIGNAL_REVIEW_REJECTED in {detail.reason for detail in decision.reasons}
    assert decision.stop_kind is DownstreamStopKind.BLOCKED


def test_a_rejection_before_the_cutoff_still_blocks() -> None:
    signal = _approved_validated_signal().model_copy(update={"status": SignalStatus.REJECTED})

    decision = _evaluate(signal, review_decisions=[_review(signal, ReviewOutcome.APPROVE)])

    assert R.SIGNAL_REVIEW_REJECTED in {detail.reason for detail in decision.reasons}


def test_red_team_findings_on_a_corrupted_clone_do_not_block_the_real_signal(
    tmp_path: Path,
) -> None:
    signal = _approved_validated_signal()
    folder = tmp_path / "guardrail_violations"
    folder.mkdir()

    def blocking_ids(violation: GuardrailViolation) -> list[str]:
        (folder / "violation.json").write_text(violation.model_dump_json(), encoding="utf-8")
        context = load_eligibility_context(
            signal_ids=[signal.signal_id],
            as_of_time=CUTOFF,
            review_root=None,
            portfolio_root=None,
            evaluation_root=None,
            red_team_root=tmp_path,
            eligibility_root=None,
        )
        found = context.guardrail_violations_by_signal_id.get(signal.signal_id, [])
        return [v.guardrail_violation_id for v in found]

    real = _violation(signal)
    assert blocking_ids(real) == [real.guardrail_violation_id]
    assert blocking_ids(real.model_copy(update={"from_adversarial_input": True})) == []


def test_signal_not_yet_effective_is_a_hard_block() -> None:
    signal = _approved_validated_signal().model_copy(update={"effective_at": LATER})

    decision = _evaluate(
        signal,
        review_decisions=[_review(signal, ReviewOutcome.APPROVE)],
        overrides=[_override(signal)],
    )

    assert decision.outcome is EligibilityOutcome.INELIGIBLE
    assert {detail.reason for detail in decision.reasons} == {R.SIGNAL_NOT_YET_EFFECTIVE}
    assert decision.stop_kind is DownstreamStopKind.BLOCKED


def test_blocking_evaluation_and_red_team_findings_block_but_advisory_ones_do_not() -> None:
    signal = _approved_validated_signal()
    approval = _review(signal, ReviewOutcome.APPROVE)

    blocked = _evaluate(
        signal,
        review_decisions=[approval],
        failure_cases=[_failure_case(signal)],
        guardrail_violations=[_violation(signal)],
    )
    advisory = _evaluate(
        signal,
        review_decisions=[approval],
        failure_cases=[_failure_case(signal, blocking=False)],
        guardrail_violations=[_violation(signal, blocking=False)],
    )

    assert {detail.reason for detail in blocked.reasons} == {
        R.BLOCKING_EVALUATION_FAILURE,
        R.BLOCKING_RED_TEAM_VIOLATION,
    }
    assert blocked.failure_case_ids and blocked.guardrail_violation_ids
    assert advisory.outcome is EligibilityOutcome.ELIGIBLE


def test_override_waives_only_overridable_reasons() -> None:
    signal = _signal()
    override = _override(signal)

    waived = _evaluate(signal, overrides=[override])
    still_blocked = _evaluate(
        signal,
        overrides=[override],
        failure_cases=[_failure_case(signal)],
    )

    assert waived.outcome is EligibilityOutcome.ELIGIBLE_BY_OVERRIDE
    assert waived.signal_eligibility_override_id == override.signal_eligibility_override_id
    assert {detail.reason for detail in waived.waived_reasons} == {
        R.SIGNAL_NOT_REVIEW_APPROVED,
        R.SIGNAL_NOT_VALIDATED,
    }
    assert still_blocked.outcome is EligibilityOutcome.INELIGIBLE
    assert {detail.reason for detail in still_blocked.reasons} == {R.BLOCKING_EVALUATION_FAILURE}
    assert still_blocked.signal_eligibility_override_id is None


def test_override_from_another_policy_version_is_ignored() -> None:
    signal = _signal()
    stale_override = _override(signal).model_copy(
        update={"policy_version": "signal_eligibility_v0"}
    )

    decision = _evaluate(signal, overrides=[stale_override])

    assert decision.outcome is EligibilityOutcome.INELIGIBLE


def test_signal_outside_selected_set_and_withheld_arbitration_are_blocked() -> None:
    signal = _approved_validated_signal()
    approval = _review(signal, ReviewOutcome.APPROVE)

    not_selected = _evaluate(signal, review_decisions=[approval], selected_signal_ids=["sig_other"])
    withheld = _evaluate(signal, review_decisions=[approval], arbitration_withheld=True)

    assert {detail.reason for detail in not_selected.reasons} == {R.NOT_IN_SELECTED_SET}
    assert {detail.reason for detail in withheld.reasons} == {R.ARBITRATION_WITHHELD}


def test_decision_ids_are_deterministic_and_input_sensitive() -> None:
    signal = _signal()

    first = _evaluate(signal)
    second = _evaluate(signal)
    with_override = _evaluate(signal, overrides=[_override(signal)])

    assert first.signal_eligibility_decision_id == second.signal_eligibility_decision_id
    assert first.signal_eligibility_decision_id != with_override.signal_eligibility_decision_id


# --- service -----------------------------------------------------------------------------


def test_service_orders_decisions_by_signal_id_regardless_of_input_order(tmp_path: Path) -> None:
    signals = [_signal(signal_id=f"sig_{index}") for index in range(6)]
    shuffled = list(signals)
    random.Random(7).shuffle(shuffled)
    service = EligibilityGateService(clock=FrozenClock(CUTOFF))

    forward = service.evaluate_signals(_request(signals, tmp_path / "a"))
    reordered = service.evaluate_signals(_request(shuffled, tmp_path / "b"))

    assert [d.signal_id for d in forward.decisions] == sorted(s.signal_id for s in signals)
    assert [d.signal_eligibility_decision_id for d in forward.decisions] == [
        d.signal_eligibility_decision_id for d in reordered.decisions
    ]
    assert (tmp_path / "a" / "eligibility" / "policies" / "signal_eligibility_v1.json").exists()


def test_service_applies_persisted_overrides_and_refuses_non_overridable_ones(
    tmp_path: Path,
) -> None:
    signal = _signal()
    eligibility_root = tmp_path / "eligibility"
    service = EligibilityGateService(clock=FrozenClock(EARLIER))

    with pytest.raises(ValueError, match="does not allow overriding"):
        service.record_override(
            RecordEligibilityOverrideRequest(
                signal_id=signal.signal_id,
                reviewer_id="pm",
                rationale="Attempt to waive a hard failure.",
                waived_reasons=[R.BLOCKING_RED_TEAM_VIOLATION],
                eligibility_root=eligibility_root,
            )
        )
    recorded = service.record_override(
        RecordEligibilityOverrideRequest(
            signal_id=signal.signal_id,
            reviewer_id="pm",
            rationale="Waive process gaps for a supervised paper exercise.",
            waived_reasons=[R.SIGNAL_NOT_VALIDATED, R.SIGNAL_NOT_REVIEW_APPROVED],
            eligibility_root=eligibility_root,
            audit_root=tmp_path / "audit",
        )
    )
    response = EligibilityGateService(clock=FrozenClock(CUTOFF)).evaluate_signals(
        _request([signal], tmp_path)
    )

    assert recorded.audit_log is not None
    assert recorded.audit_log.actor_id == "pm"
    assert response.decisions[0].outcome is EligibilityOutcome.ELIGIBLE_BY_OVERRIDE


# --- helpers -----------------------------------------------------------------------------


def _signal(*, signal_id: str = "sig_test") -> Signal:
    return Signal(
        signal_id=signal_id,
        company_id="co_test",
        hypothesis_id=f"hyp_{signal_id}",
        signal_family="text_only_candidate_signal",
        stance=ResearchStance.POSITIVE,
        ablation_view=AblationView.TEXT_ONLY,
        thesis_summary="Test thesis.",
        feature_ids=[f"feature_{signal_id}"],
        component_scores=[],
        primary_score=0.4,
        effective_at=EARLIER,
        status=SignalStatus.CANDIDATE,
        validation_status=DerivedArtifactValidationStatus.UNVALIDATED,
        lineage=SignalLineage(
            signal_lineage_id=f"lineage_{signal_id}",
            feature_ids=[f"feature_{signal_id}"],
            research_artifact_ids=[f"hyp_{signal_id}"],
            supporting_evidence_link_ids=[f"sel_{signal_id}"],
            input_families=[FeatureFamily.TEXT_DERIVED],
            created_at=EARLIER,
            updated_at=EARLIER,
        ),
        uncertainties=["test uncertainty"],
        provenance=PROVENANCE,
        created_at=EARLIER,
        updated_at=EARLIER,
    )


def _approved_validated_signal() -> Signal:
    return _signal().model_copy(
        update={
            "status": SignalStatus.APPROVED,
            "validation_status": DerivedArtifactValidationStatus.VALIDATED,
        }
    )


def _review(
    signal: Signal, outcome: ReviewOutcome, *, decided_at: datetime = EARLIER
) -> ReviewDecision:
    return ReviewDecision(
        review_decision_id=f"review_{outcome.value}_{decided_at.isoformat()}",
        target_type=ReviewTargetType.SIGNAL,
        target_id=signal.signal_id,
        reviewer_id="reviewer",
        outcome=outcome,
        decided_at=decided_at,
        rationale="Test review.",
        provenance=PROVENANCE,
        created_at=decided_at,
        updated_at=decided_at,
    )


def _failure_case(
    signal: Signal, *, created_at: datetime = EARLIER, blocking: bool = True
) -> FailureCase:
    return FailureCase(
        failure_case_id=f"fcase_{created_at.isoformat()}_{blocking}",
        evaluation_report_id="evalrpt_test",
        target_type="signal",
        target_id=signal.signal_id,
        failure_kind=FailureCaseKind.BROKEN_LINEAGE,
        severity=Severity.HIGH,
        blocking=blocking,
        message="Test failure.",
        provenance=PROVENANCE,
        created_at=created_at,
        updated_at=created_at,
    )


def _violation(
    signal: Signal, *, created_at: datetime = EARLIER, blocking: bool = True
) -> GuardrailViolation:
    return GuardrailViolation(
        guardrail_violation_id=f"gviol_{created_at.isoformat()}_{blocking}",
        red_team_case_id="rtcase_test",
        guardrail_name="test_guardrail",
        target_type="signal",
        target_id=signal.signal_id,
        severity=Severity.HIGH,
        blocking=blocking,
        message="Test violation.",
        provenance=PROVENANCE,
        created_at=created_at,
        updated_at=created_at,
    )


def _override(signal: Signal, *, decided_at: datetime = EARLIER) -> SignalEligibilityOverride:
    return SignalEligibilityOverride(
        signal_eligibility_override_id=f"sigeligovr_{decided_at.isoformat()}",
        signal_id=signal.signal_id,
        reviewer_id="pm",
        decided_at=decided_at,
        rationale="Test override.",
        waived_reasons=[R.SIGNAL_NOT_REVIEW_APPROVED, R.SIGNAL_NOT_VALIDATED],
        policy_version=POLICY.policy_version,
        provenance=PROVENANCE,
        created_at=decided_at,
        updated_at=decided_at,
    )


def _evaluate(
    signal: Signal,
    *,
    review_decisions: list[ReviewDecision] | None = None,
    failure_cases: list[FailureCase] | None = None,
    guardrail_violations: list[GuardrailViolation] | None = None,
    overrides: list[SignalEligibilityOverride] | None = None,
    selected_signal_ids: list[str] | None = None,
    arbitration_withheld: bool = False,
) -> SignalEligibilityDecision:
    return evaluate_signal_eligibility(
        signal=signal,
        policy=POLICY,
        as_of_time=CUTOFF,
        review_decisions=review_decisions or [],
        failure_cases=failure_cases or [],
        guardrail_violations=guardrail_violations or [],
        overrides=overrides or [],
        selected_signal_ids=selected_signal_ids,
        arbitration_withheld=arbitration_withheld,
        clock=FrozenClock(CUTOFF),
        workflow_run_id="test_run",
    )


def _request(signals: list[Signal], root: Path) -> EvaluateSignalEligibilityRequest:
    return EvaluateSignalEligibilityRequest(
        signals=signals,
        as_of_time=CUTOFF,
        eligibility_root=root / "eligibility",
        requested_by="unit_test",
    )


def _detail(reason: SignalEligibilityReason) -> EligibilityReasonDetail:
    return EligibilityReasonDetail(reason=reason, message=reason.value)


def _decision(
    *,
    outcome: EligibilityOutcome,
    stop_kind: DownstreamStopKind,
    reasons: list[EligibilityReasonDetail] | None = None,
    waived_reasons: list[EligibilityReasonDetail] | None = None,
    as_of_time: datetime = CUTOFF,
) -> SignalEligibilityDecision:
    return SignalEligibilityDecision(
        signal_eligibility_decision_id="sigelig_test",
        signal_id="sig_test",
        company_id="co_test",
        as_of_time=as_of_time,
        policy_id=POLICY.policy_id,
        policy_version=POLICY.policy_version,
        outcome=outcome,
        stop_kind=stop_kind,
        reasons=reasons or [],
        waived_reasons=waived_reasons or [],
        provenance=PROVENANCE,
        created_at=CUTOFF,
        updated_at=CUTOFF,
    )
