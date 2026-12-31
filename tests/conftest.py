"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from libraries.core import load_local_models
from libraries.schemas import Signal, SignalEligibilityOverride, SignalEligibilityReason
from libraries.time import FrozenClock
from services.eligibility_gate import EligibilityGateService, RecordEligibilityOverrideRequest

GrantSignalOverride = Callable[..., list[SignalEligibilityOverride]]


def grant_signal_overrides(
    artifact_root: Path,
    *,
    decided_at: datetime,
    signal_ids: list[str] | None = None,
    reviewer_id: str = "test_reviewer",
) -> list[SignalEligibilityOverride]:
    """Record audited eligibility overrides for persisted signals.

    Tests that exercise construction, sizing, risk, or paper-trade behavior downstream of the
    eligibility gate use this instead of weakening the policy. It mirrors the explicit
    reviewer override path the final proof uses. Dedicated gate tests do not use it.
    """

    signals = load_local_models(artifact_root / "signal_generation" / "signals", Signal)
    target_ids = signal_ids or sorted(signal.signal_id for signal in signals)
    service = EligibilityGateService(clock=FrozenClock(decided_at))
    return [
        service.record_override(
            RecordEligibilityOverrideRequest(
                signal_id=signal_id,
                reviewer_id=reviewer_id,
                rationale="Test override: exercise behavior downstream of the eligibility gate.",
                waived_reasons=[
                    SignalEligibilityReason.SIGNAL_NOT_REVIEW_APPROVED,
                    SignalEligibilityReason.SIGNAL_NOT_VALIDATED,
                ],
                eligibility_root=artifact_root / "eligibility",
                audit_root=artifact_root / "audit",
            )
        ).override
        for signal_id in target_ids
    ]


@pytest.fixture
def grant_signal_override() -> GrantSignalOverride:
    """Fixture form of ``grant_signal_overrides``."""

    return grant_signal_overrides
