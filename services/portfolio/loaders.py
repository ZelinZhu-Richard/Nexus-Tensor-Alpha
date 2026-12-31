from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TypeVar

from pydantic import Field

from libraries.core import ensure_directory_exists, load_local_models
from libraries.schemas import (
    ArbitrationDecision,
    ArtifactSelectionMode,
    BacktestRun,
    Company,
    EvidenceAssessment,
    Hypothesis,
    ResearchBrief,
    SelectedArtifactSet,
    Signal,
    SignalBundle,
    SignalConflict,
    StrictModel,
)
from libraries.schemas.base import TimestampedModel
from services.signal_arbitration.loaders import (
    load_latest_signal_bundle,
    load_signal_bundle_by_id,
)
from services.signal_arbitration.storage import load_models as load_signal_arbitration_models

T = TypeVar("T", bound=TimestampedModel)


class LoadedPortfolioInputs(StrictModel):
    """Typed bundle of persisted artifacts used for Day 7 portfolio workflows."""

    company_id: str = Field(description="Covered company identifier.")
    company: Company | None = Field(
        default=None,
        description="Normalized company metadata used for symbol resolution when available.",
    )
    signals: list[Signal] = Field(
        default_factory=list,
        description="Signals selected for portfolio consumption after any arbitration-aware filtering.",
    )
    signal_bundle: SignalBundle | None = Field(
        default=None,
        description="Latest eligible same-company signal bundle when available.",
    )
    arbitration_decision: ArbitrationDecision | None = Field(
        default=None,
        description="Arbitration decision associated with the loaded signal bundle when available.",
    )
    signal_conflicts: list[SignalConflict] = Field(
        default_factory=list,
        description="Signal conflicts attached to the loaded arbitration bundle when available.",
    )
    hypotheses_by_id: dict[str, Hypothesis] = Field(
        default_factory=dict,
        description="Hypotheses keyed by identifier for position idea traceability.",
    )
    evidence_assessments_by_id: dict[str, EvidenceAssessment] = Field(
        default_factory=dict,
        description="Evidence assessments keyed by identifier for risk review.",
    )
    research_briefs_by_id: dict[str, ResearchBrief] = Field(
        default_factory=dict,
        description="Research briefs keyed by identifier for memo-ready position context.",
    )
    latest_backtest_run: BacktestRun | None = Field(
        default=None,
        description="Latest exploratory backtest run for the company when available.",
    )
    notes: list[str] = Field(
        default_factory=list,
        description="Loader notes describing arbitration fallback or withheld inputs.",
    )
    selected_artifacts: SelectedArtifactSet = Field(
        default_factory=lambda: SelectedArtifactSet(
            selection_mode=ArtifactSelectionMode.LATEST_FALLBACK
        ),
        description="Explicit record of which signal and bundle IDs were consumed and how.",
    )


def load_portfolio_inputs(
    *,
    signal_root: Path,
    research_root: Path,
    ingestion_root: Path | None,
    backtesting_root: Path | None,
    signal_arbitration_root: Path | None = None,
    company_id: str | None = None,
    as_of_time: datetime | None = None,
    selected_signal_ids: list[str] | None = None,
    signal_bundle_id: str | None = None,
) -> LoadedPortfolioInputs:
    """Load persisted Day 5 and Day 6 artifacts needed for Day 7 workflows.

    When ``selected_signal_ids`` or ``signal_bundle_id`` are passed, those exact artifacts are
    consumed and the selection is recorded as explicit. Otherwise the loader falls back to the
    latest in-cutoff bundle and records ``LATEST_FALLBACK`` so the convenience is visible.
    """

    ensure_directory_exists(signal_root, label="signal root")
    signals = _apply_signal_cutoff(
        load_local_models(
            signal_root / "signals",
            Signal,
            required=True,
            label="Portfolio signal category",
        ),
        as_of_time=as_of_time,
    )
    resolved_company_id = _resolve_company_id(company_id=company_id, signals=signals)
    company_signals = [signal for signal in signals if signal.company_id == resolved_company_id]
    if not company_signals:
        raise ValueError(f"No signals were found for `{resolved_company_id}`.")
    notes: list[str] = []

    hypotheses = [
        hypothesis
        for hypothesis in _apply_created_at_cutoff(
            _load_models(research_root / "hypotheses", Hypothesis),
            as_of_time=as_of_time,
        )
        if hypothesis.company_id == resolved_company_id
    ]
    evidence_assessments = [
        assessment
        for assessment in _apply_created_at_cutoff(
            _load_models(research_root / "evidence_assessments", EvidenceAssessment),
            as_of_time=as_of_time,
        )
        if assessment.company_id == resolved_company_id
    ]
    research_briefs = [
        brief
        for brief in _apply_created_at_cutoff(
            _load_models(research_root / "research_briefs", ResearchBrief),
            as_of_time=as_of_time,
        )
        if brief.company_id == resolved_company_id
    ]

    company = None
    if ingestion_root is not None:
        company_path = ingestion_root / "normalized" / "companies" / f"{resolved_company_id}.json"
        if company_path.exists():
            loaded_company = Company.model_validate_json(company_path.read_text(encoding="utf-8"))
            if as_of_time is None or loaded_company.created_at <= as_of_time:
                company = loaded_company

    latest_backtest_run = None
    if backtesting_root is not None and (backtesting_root / "runs").exists():
        company_runs = [
            run
            for run in _apply_created_at_cutoff(
                _load_models(backtesting_root / "runs", BacktestRun),
                as_of_time=as_of_time,
            )
            if run.company_id == resolved_company_id
        ]
        if company_runs:
            latest_backtest_run = max(company_runs, key=lambda run: run.created_at)

    signal_bundle = None
    arbitration_decision = None
    signal_conflicts: list[SignalConflict] = []
    selected_signals = list(company_signals)
    if signal_bundle_id is not None and (
        signal_arbitration_root is None or not signal_arbitration_root.exists()
    ):
        raise ValueError(
            f"Selected signal bundle `{signal_bundle_id}` requires a signal arbitration root."
        )
    if selected_signal_ids is not None:
        missing_signal_ids = sorted(
            set(selected_signal_ids) - {signal.signal_id for signal in company_signals}
        )
        if missing_signal_ids:
            raise ValueError(
                "Selected signals were not found for the company under the cutoff: "
                + ", ".join(missing_signal_ids)
            )
    if signal_arbitration_root is not None and signal_arbitration_root.exists():
        if signal_bundle_id is not None:
            signal_bundle, arbitration_decision = load_signal_bundle_by_id(
                signal_arbitration_root=signal_arbitration_root,
                signal_bundle_id=signal_bundle_id,
                as_of_time=as_of_time,
            )
            if signal_bundle.company_id != resolved_company_id:
                raise ValueError(
                    f"Selected signal bundle `{signal_bundle_id}` belongs to another company."
                )
        else:
            signal_bundle, arbitration_decision = load_latest_signal_bundle(
                signal_arbitration_root=signal_arbitration_root,
                company_id=resolved_company_id,
                as_of_time=as_of_time,
            )
        if signal_bundle is None or arbitration_decision is None:
            notes.append(
                "Signal arbitration bundle was unavailable; portfolio construction fell back to raw signals. This temporary raw-signal fallback remains review-bound."
            )
        else:
            signal_conflicts = [
                conflict
                for conflict in load_signal_arbitration_models(
                    root=signal_arbitration_root,
                    category="signal_conflicts",
                    model_cls=SignalConflict,
                )
                if conflict.signal_conflict_id in signal_bundle.signal_conflict_ids
            ]
            if arbitration_decision.selected_primary_signal_id is None:
                selected_signals = []
                notes.append(
                    "Signal arbitration intentionally withheld a primary signal selection, so portfolio construction received no actionable signal input."
                )
            else:
                selected_primary_signal = next(
                    (
                        signal
                        for signal in company_signals
                        if signal.signal_id == arbitration_decision.selected_primary_signal_id
                    ),
                    None,
                )
                if selected_primary_signal is None:
                    selected_signals = []
                    notes.append(
                        "Signal arbitration selected a signal that was not available under the current cutoff, so no actionable signal input remained."
                    )
                else:
                    selected_signals = list(company_signals)
                    notes.append(
                        f"Portfolio construction retained same-company candidates but treated arbitrated primary signal `{arbitration_decision.selected_primary_signal_id}` as the highest-priority review-facing input."
                    )
    else:
        notes.append(
            "No signal arbitration root was supplied; portfolio construction used raw signals directly. This temporary raw-signal fallback remains review-bound."
        )

    if selected_signal_ids is not None:
        selected_signals = [
            signal for signal in selected_signals if signal.signal_id in set(selected_signal_ids)
        ]
    explicit = selected_signal_ids is not None or signal_bundle_id is not None
    if not explicit:
        notes.append(
            "No selected signal or bundle IDs were supplied; latest-artifact fallback was used and recorded as latest_fallback."
        )
    selected_artifacts = SelectedArtifactSet(
        selection_mode=(
            ArtifactSelectionMode.EXPLICIT if explicit else ArtifactSelectionMode.LATEST_FALLBACK
        ),
        signal_ids=sorted(signal.signal_id for signal in selected_signals),
        signal_bundle_id=signal_bundle.signal_bundle_id if signal_bundle is not None else None,
        arbitration_decision_id=(
            arbitration_decision.arbitration_decision_id
            if arbitration_decision is not None
            else None
        ),
    )

    return LoadedPortfolioInputs(
        company_id=resolved_company_id,
        company=company,
        signals=sorted(
            selected_signals,
            key=lambda signal: (
                signal.effective_at,
                abs(signal.primary_score),
                signal.signal_id,
            ),
            reverse=True,
        ),
        signal_bundle=signal_bundle,
        arbitration_decision=arbitration_decision,
        signal_conflicts=signal_conflicts,
        hypotheses_by_id={hypothesis.hypothesis_id: hypothesis for hypothesis in hypotheses},
        evidence_assessments_by_id={
            assessment.evidence_assessment_id: assessment for assessment in evidence_assessments
        },
        research_briefs_by_id={brief.research_brief_id: brief for brief in research_briefs},
        latest_backtest_run=latest_backtest_run,
        notes=notes,
        selected_artifacts=selected_artifacts,
    )


def _resolve_company_id(*, company_id: str | None, signals: list[Signal]) -> str:
    """Resolve a single company identifier from persisted signals."""

    available_company_ids = sorted({signal.company_id for signal in signals})
    if company_id is not None:
        if company_id not in available_company_ids:
            raise ValueError(f"Company `{company_id}` was not found under the signal root.")
        return company_id
    if len(available_company_ids) != 1:
        raise ValueError(
            "Portfolio workflows require an explicit company_id when signals contain zero or "
            "multiple companies."
        )
    return available_company_ids[0]


def _load_models(directory: Path, model_cls: type[T]) -> list[T]:
    """Load JSON models from one category directory."""

    return load_local_models(directory, model_cls)


def _apply_created_at_cutoff(
    artifacts: list[T],
    *,
    as_of_time: datetime | None,
) -> list[T]:
    """Apply an optional creation-time cutoff to persisted artifacts."""

    if as_of_time is None:
        return artifacts
    return [artifact for artifact in artifacts if artifact.created_at <= as_of_time]


def _apply_signal_cutoff(
    signals: list[Signal],
    *,
    as_of_time: datetime | None,
) -> list[Signal]:
    """Apply an optional point-in-time cutoff to persisted signals."""

    if as_of_time is None:
        return signals
    return [
        signal
        for signal in signals
        if signal.created_at <= as_of_time and signal.effective_at <= as_of_time
    ]
