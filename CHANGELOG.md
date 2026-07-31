# Changelog

## 0.1.0 — 2026-07-28

First public release.

- `extract_bom(root)` walks `Part` / `Assembly` trees into a typed
  `cadbuildr-bom@1` document (schema published at
  `schemas/bom/cadbuildr-bom-1.schema.json` in the CADbuildr monorepo).
- Geometry-identity grouping: items group by (name, material,
  geometry_hash), where the hash is a placement-free content hash of the
  part DAG — so many parts derived from one generic parametric part still
  collapse into one line when they are truly identical, and colliding
  variants get stable `-<hash6>` id suffixes.
- Material resolved from an explicit name or the resolved paint color.
- `bom_to_csv(bom)` renders the CSV view.
