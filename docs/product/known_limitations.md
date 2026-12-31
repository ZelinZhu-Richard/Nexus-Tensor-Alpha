# Known Limitations

## Purpose

This doc lists the major current limitations that should stay visible during review, demos, and external explanation.

These are not bugs to hide with wording. They are real boundaries in the current release candidate.

## Data Quality And Contract Enforcement

- A downstream signal eligibility gate now exists (`docs/risk/signal_eligibility_gate.md`), but no validation producer does yet, so no signal becomes eligible through the normal path without an audited reviewer override.
- Refusal and quarantine behavior are strongest at structural boundaries, not yet at every policy boundary.
- Some workflows still rely on local artifact-root conventions to find inputs.

## Temporal Selection And Replay Discipline

- Selected-artifact IDs now flow research brief -> features -> signals -> bundle -> portfolio in the demo, final proof, and daily workflow, but snapshot-native selection is not complete.
- Backtesting, reconciliation, and reporting loaders still fall back to the latest artifact when no ID is passed; portfolio callers that omit IDs are recorded as `latest_fallback`.
- The repo is better on timing correctness than on replay-complete selection discipline.

## Evaluation And Readiness

- Evaluation, reconciliation, reporting, and paper-ledger followups are mostly inspectable rather than policy-driving.
- Blocking evaluation failure cases and red-team violations now block signal eligibility; other evaluation outputs remain advisory.
- Backtests remain exploratory and should not be treated as proof of signal validity.

## Portfolio And Risk

- Portfolio construction is deterministic and inspectable, but still heuristic.
- There is no first-class instrument/security layer yet, so company and ticker identity still carry too much tradable meaning.
- The risk layer is a serious local control surface, not institutional risk infrastructure.

## Paper Trading And Ledger

- Paper trades remain paper-only and approval-gated.
- Paper-ledger marks, closes, and daily summaries still rely on manual or local-input-driven updates.
- Placeholder PnL is bookkeeping only, not broker-verified performance reporting.

## Reporting And Interface

- Reporting artifacts are grounded and useful, but they do not replace source truth.
- The API and CLI are local inspection surfaces, not a secure multi-user control plane.
- `attention_required` is still the workflow-level stop status. Typed `stop_kind` (`awaiting_review` or `blocked`) now exists on eligibility decisions, the portfolio workflow response, and daily-workflow manual-intervention requirements, but not yet on every workflow surface.
- The research console (`/console`) is read-only, local, and not access-controlled.

## Infrastructure And Operations

- The runtime is local-filesystem-backed.
- There is no durable job system, scheduler, or production incident tooling.
- The repo is strongest as a coherent local research OS, not as production deployment infrastructure.
