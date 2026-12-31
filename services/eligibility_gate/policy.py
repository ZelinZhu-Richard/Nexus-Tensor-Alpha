"""Code-owned, versioned signal eligibility policies.

Policies live in code, like the existing selection and arbitration rules, so that every
persisted decision can name the exact policy version that produced it. Changing a rule
means bumping ``policy_version``.
"""

from __future__ import annotations

from libraries.schemas import SignalEligibilityPolicy, SignalEligibilityReason

SIGNAL_ELIGIBILITY_POLICY_V1 = "signal_eligibility_v1"


def default_signal_eligibility_policy() -> SignalEligibilityPolicy:
    """Return the strict default policy for portfolio-facing signal consumption.

    A signal is eligible only when it is review-approved (status plus a persisted APPROVE
    review decision), validated, lineage-complete, and free of blocking evaluation or
    red-team findings. Only the two "not yet done" human-process reasons may be waived by an
    explicit, audited reviewer override; hard failures can never be overridden.
    """

    return SignalEligibilityPolicy(
        policy_id="policy_signal_eligibility",
        policy_version=SIGNAL_ELIGIBILITY_POLICY_V1,
        description=(
            "Signals must be review-approved with a persisted decision, validated, "
            "lineage-complete, and free of blocking evaluation or red-team findings before "
            "portfolio construction may consume them."
        ),
        require_review_approval=True,
        require_validated=True,
        require_complete_lineage=True,
        block_on_evaluation_failure=True,
        block_on_red_team_violation=True,
        overridable_reasons=[
            SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
            SignalEligibilityReason.SIGNAL_NOT_VALIDATED,
        ],
    )
