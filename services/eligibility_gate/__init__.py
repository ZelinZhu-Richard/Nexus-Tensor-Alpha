"""Downstream signal eligibility gate."""

from services.eligibility_gate.policy import (
    SIGNAL_ELIGIBILITY_POLICY_V1,
    default_signal_eligibility_policy,
)
from services.eligibility_gate.rules import evaluate_signal_eligibility, signal_lineage_complete
from services.eligibility_gate.service import (
    EligibilityGateService,
    EvaluateSignalEligibilityRequest,
    EvaluateSignalEligibilityResponse,
    RecordEligibilityOverrideRequest,
    RecordEligibilityOverrideResponse,
)

__all__ = [
    "SIGNAL_ELIGIBILITY_POLICY_V1",
    "EligibilityGateService",
    "EvaluateSignalEligibilityRequest",
    "EvaluateSignalEligibilityResponse",
    "RecordEligibilityOverrideRequest",
    "RecordEligibilityOverrideResponse",
    "default_signal_eligibility_policy",
    "evaluate_signal_eligibility",
    "signal_lineage_complete",
]
