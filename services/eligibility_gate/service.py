"""Eligibility gate service: the hard boundary between candidate signals and portfolios."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import Field

from libraries.core import build_provenance
from libraries.core.service_framework import BaseService, ServiceCapability
from libraries.schemas import (
    ArtifactStorageLocation,
    AuditLog,
    Signal,
    SignalEligibilityDecision,
    SignalEligibilityOverride,
    SignalEligibilityPolicy,
    SignalEligibilityReason,
    StrictModel,
)
from libraries.utils import make_canonical_id
from services.audit import AuditEventRequest, AuditLoggingService
from services.eligibility_gate.loaders import load_eligibility_context
from services.eligibility_gate.policy import default_signal_eligibility_policy
from services.eligibility_gate.rules import evaluate_signal_eligibility
from services.eligibility_gate.storage import (
    DECISIONS_CATEGORY,
    OVERRIDES_CATEGORY,
    POLICIES_CATEGORY,
    LocalEligibilityArtifactStore,
)


class EvaluateSignalEligibilityRequest(StrictModel):
    """Evaluate a set of signals against one policy at one point-in-time cutoff."""

    signals: list[Signal] = Field(description="Signals to evaluate.")
    as_of_time: datetime = Field(description="Decision cutoff; later artifacts are ignored.")
    policy: SignalEligibilityPolicy | None = Field(
        default=None, description="Policy to apply. Defaults to the strict v1 policy."
    )
    selected_signal_ids: list[str] | None = Field(
        default=None,
        description="Explicitly selected signal IDs. Signals outside this set are ineligible.",
    )
    arbitration_withheld: bool = Field(
        default=False,
        description="Whether arbitration withheld a primary selection for the company.",
    )
    review_root: Path | None = Field(default=None)
    portfolio_root: Path | None = Field(default=None)
    evaluation_root: Path | None = Field(default=None)
    red_team_root: Path | None = Field(default=None)
    eligibility_root: Path = Field(description="Root for eligibility artifacts.")
    workflow_run_id: str | None = Field(default=None)
    requested_by: str = Field(description="Requester identifier.")


class EvaluateSignalEligibilityResponse(StrictModel):
    """Decisions, sorted by signal ID, plus where they were stored."""

    policy: SignalEligibilityPolicy = Field(description="Policy applied.")
    decisions: list[SignalEligibilityDecision] = Field(default_factory=list)
    storage_locations: list[ArtifactStorageLocation] = Field(default_factory=list)


class RecordEligibilityOverrideRequest(StrictModel):
    """Record an explicit reviewer waiver for specific eligibility reasons on one signal."""

    signal_id: str = Field(description="Signal the override applies to.")
    reviewer_id: str = Field(description="Named human reviewer granting the override.")
    rationale: str = Field(description="Why the waived reasons are acceptable.")
    waived_reasons: list[SignalEligibilityReason] = Field(description="Reasons to waive.")
    policy: SignalEligibilityPolicy | None = Field(default=None)
    eligibility_root: Path = Field(description="Root for eligibility artifacts.")
    audit_root: Path | None = Field(default=None, description="Optional audit log root.")


class RecordEligibilityOverrideResponse(StrictModel):
    """Persisted override plus its audit record."""

    override: SignalEligibilityOverride
    audit_log: AuditLog | None = None
    storage_locations: list[ArtifactStorageLocation] = Field(default_factory=list)


class EligibilityGateService(BaseService):
    """Decide, persist, and audit whether signals may enter portfolio construction."""

    capability_name = "eligibility_gate"
    capability_description = (
        "Evaluates signals against a versioned eligibility policy and records typed, "
        "point-in-time eligibility decisions and audited reviewer overrides."
    )

    def capability(self) -> ServiceCapability:
        """Return capability metadata for service discovery."""

        return ServiceCapability(
            name=self.capability_name,
            description=self.capability_description,
            consumes=["Signal", "ReviewDecision", "FailureCase", "GuardrailViolation"],
            produces=["SignalEligibilityDecision", "SignalEligibilityOverride"],
            api_routes=["GET /portfolio/signal-eligibility"],
        )

    def evaluate_signals(
        self, request: EvaluateSignalEligibilityRequest
    ) -> EvaluateSignalEligibilityResponse:
        """Evaluate and persist one decision per signal, in signal-ID order."""

        policy = request.policy or default_signal_eligibility_policy()
        signals = sorted(request.signals, key=lambda signal: signal.signal_id)
        context = load_eligibility_context(
            signal_ids=[signal.signal_id for signal in signals],
            as_of_time=request.as_of_time,
            review_root=request.review_root,
            portfolio_root=request.portfolio_root,
            evaluation_root=request.evaluation_root,
            red_team_root=request.red_team_root,
            eligibility_root=request.eligibility_root,
        )
        decisions = [
            evaluate_signal_eligibility(
                signal=signal,
                policy=policy,
                as_of_time=request.as_of_time,
                review_decisions=context.review_decisions_by_signal_id.get(signal.signal_id, []),
                failure_cases=context.failure_cases_by_signal_id.get(signal.signal_id, []),
                guardrail_violations=context.guardrail_violations_by_signal_id.get(
                    signal.signal_id, []
                ),
                overrides=context.overrides_by_signal_id.get(signal.signal_id, []),
                selected_signal_ids=request.selected_signal_ids,
                arbitration_withheld=request.arbitration_withheld,
                clock=self.clock,
                workflow_run_id=request.workflow_run_id,
            )
            for signal in signals
        ]
        store = LocalEligibilityArtifactStore(root=request.eligibility_root, clock=self.clock)
        storage_locations = [
            store.persist_model(
                artifact_id=policy.policy_version,
                category=POLICIES_CATEGORY,
                model=policy,
            )
        ]
        for decision in decisions:
            storage_locations.append(
                store.persist_model(
                    artifact_id=decision.signal_eligibility_decision_id,
                    category=DECISIONS_CATEGORY,
                    model=decision,
                )
            )
        return EvaluateSignalEligibilityResponse(
            policy=policy, decisions=decisions, storage_locations=storage_locations
        )

    def record_override(
        self, request: RecordEligibilityOverrideRequest
    ) -> RecordEligibilityOverrideResponse:
        """Persist an audited override. Non-overridable reasons are rejected outright."""

        policy = request.policy or default_signal_eligibility_policy()
        not_overridable = sorted(
            reason.value
            for reason in request.waived_reasons
            if reason not in policy.overridable_reasons
        )
        if not_overridable:
            raise ValueError(
                f"Policy `{policy.policy_version}` does not allow overriding: "
                + ", ".join(not_overridable)
            )
        now = self.clock.now()
        waived = sorted(set(request.waived_reasons), key=lambda reason: reason.value)
        override = SignalEligibilityOverride(
            signal_eligibility_override_id=make_canonical_id(
                "sigeligovr",
                policy.policy_version,
                request.signal_id,
                request.reviewer_id,
                now.isoformat(),
                *(reason.value for reason in waived),
            ),
            signal_id=request.signal_id,
            reviewer_id=request.reviewer_id,
            decided_at=now,
            rationale=request.rationale,
            waived_reasons=waived,
            policy_version=policy.policy_version,
            provenance=build_provenance(
                clock=self.clock,
                transformation_name="signal_eligibility_override",
                upstream_artifact_ids=[request.signal_id],
                notes=[f"reviewer_id={request.reviewer_id}"],
            ),
            created_at=now,
            updated_at=now,
        )
        store = LocalEligibilityArtifactStore(root=request.eligibility_root, clock=self.clock)
        storage_locations = [
            store.persist_model(
                artifact_id=override.signal_eligibility_override_id,
                category=OVERRIDES_CATEGORY,
                model=override,
            )
        ]
        audit_log = None
        if request.audit_root is not None:
            audit_response = AuditLoggingService(clock=self.clock).record_event(
                AuditEventRequest(
                    event_type="signal_eligibility_override",
                    actor_type="human",
                    actor_id=request.reviewer_id,
                    target_type="signal",
                    target_id=request.signal_id,
                    action="waive_eligibility_reasons",
                    reason=request.rationale,
                    related_artifact_ids=[override.signal_eligibility_override_id],
                    notes=[f"waived={','.join(reason.value for reason in waived)}"],
                ),
                output_root=request.audit_root,
            )
            audit_log = audit_response.audit_log
            storage_locations.append(audit_response.storage_location)
        return RecordEligibilityOverrideResponse(
            override=override, audit_log=audit_log, storage_locations=storage_locations
        )
