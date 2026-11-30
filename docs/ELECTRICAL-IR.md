# Electrical IR 0.1

`qet_semantic` separates electrical meaning from QElectroTech drawing XML.
QET is an adapter, not the semantic source of truth.

## Graphs

- Document graph: project, folios and placement.
- Product graph: typed devices, their designations, roles and ports.
- Connectivity graph: wires and electrical nets (connected components).
- Automation graph: PLC channels with address, direction, function and port.

Every object has a stable string ID. A QET port ID is
`<element-instance-uuid>:<definition-terminal-uuid>`. A wire ID is scoped to
its folio (`f1:c0003`). Net IDs are deterministic for the same input.

## MCP tools

- `qet_semantic_extract(folio=-1)` returns the IR without changing the file.
- `qet_semantic_review(folio=-1)` runs conservative semantic/ERC checks.
- `qet_semantic_export(output_path, folio=-1)` writes deterministic JSON.
- `qet_import_io_list(path, folio=-1)` reads legacy XLS/CSV addresses,
  detects duplicates and reports exact/unmatched/ambiguous QET port bindings.

The semantic review is independent of `qet_review_folio`: geometry review
answers whether the page is drawn correctly; semantic review answers whether
the represented electrical structure is internally coherent.

## Initial rules

| Rule | Meaning |
|---|---|
| S001 | A wire references a missing element terminal |
| S002 | Both ends of a wire reference the same terminal |
| S010 | A functional device has no designation |
| S011 | All ports of a functional device are isolated |
| S020 | A net combines incompatible typed ports |

Rules are deliberately conservative. Terminal and folio-reference symbols are
excluded from S010 because QET commonly stores their visible identifiers in
dynamic text rather than the instance `label`.
