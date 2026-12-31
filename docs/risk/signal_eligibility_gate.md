# Signal Eligibility Gate

## Purpose

Phase 1 ended with one named top trust gap: candidate signals could reach portfolio construction by convention. `services/portfolio/construction.py` admitted any `candidate` or `approved` signal, and stages found their inputs by "newest artifact by `created_at`".

The eligibility gate closes that boundary (Phase 2 roadmap item 1). Portfolio construction now consumes a signal only when a persisted, point-in-time `SignalEligibilityDecision` says it is eligible under a versioned policy. A missing decision counts as ineligible: the gate fails closed.

## What It Does

- Evaluates every candidate signal before construction, at the workflow cutoff.
- Persists one decision per signal under `eligibility/signal_eligibility_decisions/`, plus a policy snapshot under `eligibility/policies/`.
- Rejects ineligible signals with one blocking `eligibility_<reason>` construction reason per typed reason.
- Adds the proposal blocking issue `no_eligible_signals` when no candidate passes.
- Returns a typed `stop_kind` on the portfolio workflow response and on daily-workflow `ManualInterventionRequirement`.

## What It Does Not Do

- It does not validate signals. The repo still has no validation producer. No signal reaches `validated` through the normal path until roadmap item 4 lands.
- It does not prove edge, live readiness, or institutional robustness.
- It does not gate backtesting. `services/backtesting` still reads the latest signal bundle.

## Policy (`signal_eligibility_v1`)

The policy is owned by code, in `services/eligibility_gate/policy.py`, and its version is recorded on every decision. A signal is eligible only when **all** of these hold:

| Check | Typed reason when it fails | Stop kind | Overridable |
|---|---|---|---|
| Latest in-cutoff review decision is APPROVE and status is `approved` | `signal_not_review_approved` | awaiting_review | yes |
| Latest review decision is not NEEDS_REVISION | `signal_revision_requested` | awaiting_review | no |
| Not rejected (status or review) | `signal_review_rejected` | blocked | no |
| `validation_status == validated` | `signal_not_validated` | blocked | yes |
| Not `invalidated` | `signal_invalidated` | blocked | no |
| Not expired at cutoff | `signal_expired` | blocked | no |
| `effective_at <= cutoff` | `signal_not_yet_effective` | blocked | no |
| Feature and evidence lineage present | `incomplete_lineage` | blocked | no |
| No blocking evaluation `FailureCase` targets it | `blocking_evaluation_failure` | blocked | no |
| No blocking red-team `GuardrailViolation` on the real signal targets it | `blocking_red_team_violation` | blocked | no |
| In the explicitly selected signal set, when one was passed | `not_in_selected_set` | blocked | no |
| Arbitration did not withhold a primary selection | `arbitration_withheld` | blocked | no |

`approved` status alone is not trusted. A hand-edited status with no persisted review decision stays ineligible.

Red-team scenarios corrupt an in-memory clone and record what the guardrails caught. Those violations carry `from_adversarial_input=true` and never count against the real signal. Violations saved before this field existed still block; rerun the suite in a clean workspace to clear them.

## Stop Kinds

`DownstreamStopKind` replaces reading free-text notes to tell two states apart that `attention_required` mixes together:

- `awaiting_review`: every remaining reason is a normal pending human step.
- `blocked`: at least one reason is a policy, validation, timing, or lineage failure.
- `clear`: eligible.

The paper-execution step now treats a blocked proposal as blocked even when it is also unapproved. It no longer labels it `review_bound`.

## Overrides

`EligibilityGateService.record_override` records a `SignalEligibilityOverride` that:

- names a reviewer and gives a rationale
- applies to one signal
- waives only reasons the policy lists as overridable
- writes an audit event when an audit root is given

Asking to waive a non-overridable reason raises an error. An override decided after the cutoff, or granted under another policy version, is ignored. A partial override leaves the signal ineligible.

The final 30-day proof appendix uses one override (reviewer `final_proof_pm`) for the arbitrated primary signal. This keeps the supervised paper-trade path runnable while being explicit that it is not a validation claim.

## Point-In-Time Rules

- Review decisions, failure cases, violations, and overrides count only if they are dated at or before the cutoff. The comparison is inclusive.
- Reviews overwrite a signal's status in place. When a signal was changed after the cutoff, the gate rebuilds its status from the review decisions dated at or before the cutoff, so a later rejection cannot block a historical replay.
- The cutoff is the workflow `as_of_time`. Without one, the decision is made at the injected clock's `now()`, because latest-artifact mode is already flagged as not replay-safe.
- Decision IDs are deterministic: `sigelig_` plus a hash of policy version, signal, cutoff, selection, and the IDs of every input artifact. The same inputs always produce the same ID. A new override produces a new decision instead of overwriting the old one.

## Selected-Artifact Discipline

- `run_feature_signal_pipeline(research_brief_id=...)` pins the brief for feature mapping and signal generation. Signal generation consumes exactly the features this run's mapping produced. The response carries a `SelectedArtifactSet`.
- `run_portfolio_review_pipeline(selected_signal_ids=..., signal_bundle_id=...)` and `RunPortfolioWorkflowRequest` consume those IDs. An unknown or out-of-cutoff explicit ID raises an error and is never silently replaced.
- The demo, final proof, and daily workflow pass explicit IDs.
- Callers that omit IDs still work, but the loaders record `selection_mode=latest_fallback` on `LoadedPortfolioInputs.selected_artifacts` and in the workflow notes.

## Interfaces

- `GET /portfolio/signal-eligibility`: read-only, filterable by `outcome`, `stop_kind`, `signal_id`. Returns blocked, awaiting-review, and eligible counts.
- `PortfolioProposal.signal_eligibility_decision_ids` links each proposal to the decisions behind it.

## Remaining Gaps

- `validation_status` has no dated history, so a replay uses its current value.
- No validation producer exists, so real-path eligibility needs either one or an override.
- Backtesting and reconciliation fall back to the latest artifact when no ID is passed.
- Overrides are recorded through the service, not yet through an operator API action.
