"""Local filesystem storage for eligibility gate artifacts."""

from __future__ import annotations

from pathlib import Path

from libraries.core import persist_local_model
from libraries.schemas import ArtifactStorageLocation, StrictModel
from libraries.time import Clock

DECISIONS_CATEGORY = "signal_eligibility_decisions"
OVERRIDES_CATEGORY = "signal_eligibility_overrides"
POLICIES_CATEGORY = "policies"


class LocalEligibilityArtifactStore:
    """Persist eligibility decisions, overrides, and policy snapshots as JSON."""

    def __init__(self, *, root: Path, clock: Clock) -> None:
        self.root = root
        self.clock = clock

    def persist_model(
        self,
        *,
        artifact_id: str,
        category: str,
        model: StrictModel,
        source_reference_ids: list[str] | None = None,
    ) -> ArtifactStorageLocation:
        """Persist one eligibility artifact and return storage metadata."""

        return persist_local_model(
            root=self.root,
            category=category,
            artifact_id=artifact_id,
            model=model,
            source_reference_ids=source_reference_ids or [],
            clock=self.clock,
            transformation_name="local_eligibility_artifact_store",
        )
