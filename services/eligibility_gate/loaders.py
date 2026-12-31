"""Point-in-time loaders for the evidence the eligibility gate considers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import Field

from libraries.core import load_local_models
from libraries.schemas import (
    FailureCase,
    GuardrailViolation,
    ReviewDecision,
    ReviewTargetType,
    SignalEligibilityOverride,
    StrictModel,
)

SIGNAL_TARGET_TYPE = ReviewTargetType.SIGNAL.value


class EligibilityContext(StrictModel):
    """In-cutoff review, evaluation, red-team, and override artifacts keyed by signal ID."""

    review_decisions_by_signal_id: dict[str, list[ReviewDecision]] = Field(default_factory=dict)
    failure_cases_by_signal_id: dict[str, list[FailureCase]] = Field(default_factory=dict)
    guardrail_violations_by_signal_id: dict[str, list[GuardrailViolation]] = Field(
        default_factory=dict
    )
    overrides_by_signal_id: dict[str, list[SignalEligibilityOverride]] = Field(default_factory=dict)


def load_review_decisions(
    *, review_root: Path, portfolio_root: Path | None
) -> list[ReviewDecision]:
    """Load review decisions from the review root and the legacy portfolio location."""

    primary = {
        decision.review_decision_id: decision
        for decision in load_local_models(review_root / "review_decisions", ReviewDecision)
    }
    if portfolio_root is not None:
        for decision in load_local_models(portfolio_root / "review_decisions", ReviewDecision):
            primary.setdefault(decision.review_decision_id, decision)
    return list(primary.values())


def load_eligibility_context(
    *,
    signal_ids: list[str],
    as_of_time: datetime,
    review_root: Path | None,
    portfolio_root: Path | None,
    evaluation_root: Path | None,
    red_team_root: Path | None,
    eligibility_root: Path | None,
) -> EligibilityContext:
    """Load every artifact the gate considers, ignoring anything after ``as_of_time``.

    The cutoff is inclusive: an artifact decided exactly at ``as_of_time`` counts. Artifacts
    targeting other signals are dropped so that one signal's findings never leak into
    another signal's decision. Violations found on a red-team scenario's corrupted clone are
    dropped too: they describe the clone, not the persisted signal.
    """

    wanted = set(signal_ids)
    context = EligibilityContext()

    if review_root is not None:
        for decision in load_review_decisions(
            review_root=review_root, portfolio_root=portfolio_root
        ):
            if (
                decision.target_type is ReviewTargetType.SIGNAL
                and decision.target_id in wanted
                and decision.decided_at <= as_of_time
            ):
                context.review_decisions_by_signal_id.setdefault(decision.target_id, []).append(
                    decision
                )

    if evaluation_root is not None:
        for failure_case in load_local_models(evaluation_root / "failure_cases", FailureCase):
            if (
                failure_case.target_type == SIGNAL_TARGET_TYPE
                and failure_case.target_id in wanted
                and failure_case.created_at <= as_of_time
            ):
                context.failure_cases_by_signal_id.setdefault(failure_case.target_id, []).append(
                    failure_case
                )

    if red_team_root is not None:
        for violation in load_local_models(
            red_team_root / "guardrail_violations", GuardrailViolation
        ):
            if (
                violation.target_type == SIGNAL_TARGET_TYPE
                and violation.target_id in wanted
                and violation.created_at <= as_of_time
                and not violation.from_adversarial_input
            ):
                context.guardrail_violations_by_signal_id.setdefault(
                    violation.target_id, []
                ).append(violation)

    if eligibility_root is not None:
        for override in load_local_models(
            eligibility_root / "signal_eligibility_overrides", SignalEligibilityOverride
        ):
            if override.signal_id in wanted and override.decided_at <= as_of_time:
                context.overrides_by_signal_id.setdefault(override.signal_id, []).append(override)

    return context
