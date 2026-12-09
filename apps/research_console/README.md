# Research Console

A thin, read-only operator console served by the local API at `/console`.

## What it is

Three static files with no build step and no Node dependency: `static/index.html`, `static/console.css` and `static/console.js`. `apps/api/main.py` mounts them with FastAPI `StaticFiles`. The console calls only the `GET` routes listed in `CONSOLE_ENDPOINTS` in `console.js`. `tests/integration/test_research_console.py` checks each of them against the registered API routes and fails on any write call.

## Panels

| Panel | Source route |
|---|---|
| Masthead: artifact root, system health, open alerts | `/system/manifest`, `/system/health/details` |
| Pipeline: artifact counts from sources to paper trades | `/system/artifact-inventory` |
| Signal eligibility gate: blocked, awaiting-review and eligible counts, typed reasons, waived reasons | `/portfolio/signal-eligibility` |
| Review queue | `/reviews/queue` |
| Portfolio proposals, including gate decision counts | `/portfolio/proposals` |
| Paper trades (simulated only) | `/portfolio/paper-trades` |
| Recent runs and attention reasons | `/monitoring/run-summaries/recent`, `/monitoring/failures/recent` |

## Run it

```bash
make final-proof                      # or: make demo
ARTIFACT_ROOT=artifacts/demo_runs/final_30_day_proof make api
open http://127.0.0.1:8000/console
```

## What it does not do

- It never writes. Review actions, eligibility overrides and approvals go through the API or CLI, where they are audited.
- It has no authentication. It is a local, single-user surface, not a multi-user control plane.
- It shows no performance figures and makes no claims about edge.

## Design

Dark monochrome. Amber marks the eligibility gate and pending review, red marks a block, green marks eligible. Type is IBM Plex Serif, Sans and Mono, vendored under `static/fonts/` under SIL OFL 1.1 (see `static/fonts/OFL.txt`). Corners are sharp, depth comes from hairline borders rather than shadows, and numbers use tabular figures. Design tokens live at the top of `console.css`.
