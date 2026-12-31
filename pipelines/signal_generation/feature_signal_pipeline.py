from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import Field

from libraries.config import get_settings
from libraries.core import resolve_artifact_workspace, resolve_artifact_workspace_from_stage_root
from libraries.schemas import AblationView, ArtifactSelectionMode, SelectedArtifactSet, StrictModel
from libraries.time import Clock, SystemClock
from services.feature_store import (
    FeatureStoreService,
    RunFeatureMappingRequest,
    RunFeatureMappingResponse,
)
from services.signal_arbitration import (
    RunSignalArbitrationRequest,
    RunSignalArbitrationResponse,
    SignalArbitrationService,
)
from services.signal_generation import (
    RunSignalGenerationWorkflowRequest,
    RunSignalGenerationWorkflowResponse,
    SignalGenerationService,
)


class FeatureSignalPipelineResponse(StrictModel):
    """Typed response for the end-to-end Day 5 feature and signal pipeline."""

    feature_mapping: RunFeatureMappingResponse = Field(
        description="Feature-mapping workflow result."
    )
    signal_generation: RunSignalGenerationWorkflowResponse = Field(
        description="Signal-generation workflow result."
    )
    signal_arbitration: RunSignalArbitrationResponse = Field(
        description="Deterministic signal calibration and arbitration output."
    )
    selected_artifacts: SelectedArtifactSet = Field(
        description=(
            "Exact research brief, signal, and bundle IDs this run produced, for downstream "
            "stages to consume explicitly instead of re-resolving the latest artifacts."
        )
    )


def run_feature_signal_pipeline(
    *,
    research_root: Path | None = None,
    parsing_root: Path | None = None,
    output_root: Path | None = None,
    company_id: str | None = None,
    as_of_time: datetime | None = None,
    ablation_view: AblationView = AblationView.TEXT_ONLY,
    requested_by: str = "pipeline_feature_signal_generation",
    clock: Clock | None = None,
    research_brief_id: str | None = None,
) -> FeatureSignalPipelineResponse:
    """Run the Day 5 deterministic feature and signal workflow.

    Stages are chained by explicit IDs: signal generation consumes exactly the features this
    run's feature mapping produced, and the response carries a ``SelectedArtifactSet`` for
    portfolio construction.
    """

    workspace_anchor = output_root or research_root or parsing_root
    workspace = (
        resolve_artifact_workspace_from_stage_root(workspace_anchor)
        if workspace_anchor is not None
        else resolve_artifact_workspace(workspace_root=get_settings().resolved_artifact_root)
    )
    resolved_research_root = research_root or workspace.research_root
    resolved_parsing_root = parsing_root or workspace.parsing_root
    resolved_output_root = output_root or workspace.signal_root
    resolved_clock = clock or SystemClock()

    feature_service = FeatureStoreService(clock=resolved_clock)
    signal_service = SignalGenerationService(clock=resolved_clock)
    arbitration_service = SignalArbitrationService(clock=resolved_clock)
    feature_mapping = feature_service.run_feature_mapping_workflow(
        RunFeatureMappingRequest(
            research_root=resolved_research_root,
            parsing_root=resolved_parsing_root,
            output_root=resolved_output_root,
            company_id=company_id,
            as_of_time=as_of_time,
            ablation_view=ablation_view,
            research_brief_id=research_brief_id,
            requested_by=requested_by,
        )
    )
    signal_generation = signal_service.run_signal_generation_workflow(
        RunSignalGenerationWorkflowRequest(
            feature_root=resolved_output_root,
            research_root=resolved_research_root,
            output_root=resolved_output_root,
            company_id=feature_mapping.company_id,
            as_of_time=as_of_time,
            ablation_view=ablation_view,
            research_brief_id=research_brief_id,
            feature_ids=(
                [feature.feature_id for feature in feature_mapping.features]
                if feature_mapping.features
                else None
            ),
            requested_by=requested_by,
        )
    )
    signal_arbitration = arbitration_service.run_signal_arbitration(
        RunSignalArbitrationRequest(
            signal_root=resolved_output_root,
            research_root=resolved_research_root,
            output_root=workspace.signal_arbitration_root,
            company_id=feature_mapping.company_id,
            as_of_time=as_of_time,
            requested_by=requested_by,
        )
    )
    bundle = signal_arbitration.signal_bundle
    decision = signal_arbitration.arbitration_decision
    selected_artifacts = SelectedArtifactSet(
        selection_mode=ArtifactSelectionMode.EXPLICIT,
        research_brief_id=research_brief_id,
        signal_ids=sorted(signal.signal_id for signal in signal_generation.signals),
        signal_bundle_id=bundle.signal_bundle_id if bundle is not None else None,
        arbitration_decision_id=(
            decision.arbitration_decision_id if decision is not None else None
        ),
        notes=(
            []
            if research_brief_id is not None
            else ["research_brief_id not supplied; feature mapping used the newest in-cutoff brief."]
        ),
    )
    return FeatureSignalPipelineResponse(
        feature_mapping=feature_mapping,
        signal_generation=signal_generation,
        signal_arbitration=signal_arbitration,
        selected_artifacts=selected_artifacts,
    )
