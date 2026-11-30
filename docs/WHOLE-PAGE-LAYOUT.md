# Whole-page layout planner 0.1

The planner consumes `qet-electrical-ir/0.1` and produces a non-mutating
`qet-layout-plan/0.1`. It does not inspect or modify QET XML directly.

## Page archetypes

- `power`: incoming supply, protection, distribution and auxiliary zones.
- `plc_io`: field references, vertical channel fanout and module bank.
- `terminal`: incoming references, ordered terminal rows and outgoing refs.
- `generic_layered`: connectivity-ranked left-to-right fallback.
- `auto`: deterministic selection from folio title and device kinds.

A plan contains zones, proposed device centers and estimated rectangles,
routing corridors, ordered PLC port lanes and explicit constraints. Estimated
rectangles are macro-planning envelopes; final QET symbol bounds still come
from `scene.snapshot`.

## MCP workflow

1. `qet_semantic_review` checks electrical structure.
2. `qet_plan_layout` returns the complete machine-readable proposal.
3. `qet_review_layout` checks coverage, bounds, overlaps and unique lanes.
4. `qet_preview_layout` renders an SVG for agent/user inspection.
5. `qet_apply_layout(..., apply=false)` is another preview gate.
6. `qet_apply_layout(..., apply=true)` requires an active transaction,
   synchronized GUI scene and matching document revision.

The later apply operation must run inside the existing QET transaction gate:

1. begin exact-byte transaction;
2. verify synchronized GUI scene and document revision;
3. apply placements;
4. reload GUI;
5. run geometry, semantic and layout reviews;
6. commit only if no new blocking findings were introduced.

The apply tool resets explicit segment paths attached to moved elements so QET
can autoroute from the new terminal positions. It never commits a transaction.
The caller must reload, review and explicitly commit or rollback.
