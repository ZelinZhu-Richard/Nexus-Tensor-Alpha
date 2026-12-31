from __future__ import annotations

from fastapi import APIRouter

from apps.api.builders import build_response_envelope
from apps.api.contracts import (
    PaperTradeListPayload,
    PortfolioProposalListPayload,
    SignalEligibilityDecisionListPayload,
)
from apps.api.state import api_clock, artifact_root, load_persisted_models
from libraries.schemas import (
    APIResponseEnvelope,
    DownstreamStopKind,
    EligibilityOutcome,
    PaperTrade,
    PortfolioProposal,
    SignalEligibilityDecision,
)

router = APIRouter(tags=["portfolio"])


@router.get("/portfolio/proposals", response_model=APIResponseEnvelope[PortfolioProposalListPayload])
@router.get(
    "/portfolio-proposals",
    response_model=APIResponseEnvelope[PortfolioProposalListPayload],
    include_in_schema=False,
)
def list_portfolio_proposals() -> APIResponseEnvelope[PortfolioProposalListPayload]:
    """Return persisted portfolio proposals when they exist."""

    items = load_persisted_models(
        artifact_root() / "portfolio" / "portfolio_proposals",
        PortfolioProposal,
    )
    return build_response_envelope(
        data=PortfolioProposalListPayload(items=items, total=len(items)),
        generated_at=api_clock.now(),
    )


@router.get("/portfolio/paper-trades", response_model=APIResponseEnvelope[PaperTradeListPayload])
@router.get(
    "/paper-trades/proposals",
    response_model=APIResponseEnvelope[PaperTradeListPayload],
    include_in_schema=False,
)
def list_paper_trade_proposals() -> APIResponseEnvelope[PaperTradeListPayload]:
    """Return persisted paper-trade proposals when they exist."""

    items = load_persisted_models(
        artifact_root() / "portfolio" / "paper_trades",
        PaperTrade,
    )
    return build_response_envelope(
        data=PaperTradeListPayload(items=items, total=len(items)),
        generated_at=api_clock.now(),
    )


@router.get(
    "/portfolio/signal-eligibility",
    response_model=APIResponseEnvelope[SignalEligibilityDecisionListPayload],
)
def list_signal_eligibility_decisions(
    outcome: EligibilityOutcome | None = None,
    stop_kind: DownstreamStopKind | None = None,
    signal_id: str | None = None,
) -> APIResponseEnvelope[SignalEligibilityDecisionListPayload]:
    """Return persisted signal eligibility decisions, newest cutoff first.

    Read-only: overrides are recorded through the eligibility gate service by a named
    reviewer, never through this endpoint.
    """

    items = load_persisted_models(
        artifact_root() / "eligibility" / "signal_eligibility_decisions",
        SignalEligibilityDecision,
    )
    if outcome is not None:
        items = [item for item in items if item.outcome is outcome]
    if stop_kind is not None:
        items = [item for item in items if item.stop_kind is stop_kind]
    if signal_id is not None:
        items = [item for item in items if item.signal_id == signal_id]
    items = sorted(
        items,
        key=lambda item: (item.as_of_time, item.signal_eligibility_decision_id),
        reverse=True,
    )
    return build_response_envelope(
        data=SignalEligibilityDecisionListPayload(
            items=items,
            total=len(items),
            blocked_total=sum(item.stop_kind is DownstreamStopKind.BLOCKED for item in items),
            awaiting_review_total=sum(
                item.stop_kind is DownstreamStopKind.AWAITING_REVIEW for item in items
            ),
            eligible_total=sum(item.is_eligible for item in items),
        ),
        generated_at=api_clock.now(),
    )
