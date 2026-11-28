# Changelog

## 0.2.0 — unreleased

Synced from the CADbuildr monorepo Nov-27 refactor (`1ee6d6204`).

- **Common BOM contract** `BomInfo` (part number, designation, standard,
  procurement, material, stock + cut length, unit/quantity, mass, vendors,
  cost, explode/exclude, refs) merged from geometry, the library stamp,
  `@part(bom=...)` templates, registered producers, `__bom__()` and
  `set_bom()`, with provenance on every row.
- `build_bom()` → `Bom` (`cadbuildr-bom@2`): rows grouped by part number,
  stock + cut length or geometry; `totals()`, `rollup()`, `filter()`,
  `cut_list()`, `nest()` (first-fit decreasing with kerf and trim),
  `priced(PriceBook)`, `with_links(vendor)`; exports CSV / Markdown / JSON /
  XLSX (no dependency).
- Producers for stdlib fasteners, bearings, rods, extrusions, motors and
  pulleys (keyed by item id; stdlib is not imported).
- Library items: `PurchasedPart` (envelope with anchors and `PlaneFace`),
  `add_bom_line` operation, `Bookshelf` example assembly.
- JSON schemas `cadbuildr-bom@1` / `@2` now ship in the package
  (`load_schema(1|2)`).
- `@1` geometry hash ignores the `LibraryRef` stamp (its source sha changed
  every commit), so library-part ids are stable from now on.
- Requires `cadbuildr-foundation>=0.3.0,<0.4.0`; optional extra `stdlib`
  (`cadbuildr-stdlib>=0.5.0,<0.6.0`).

Procurement and fabrication (new in the public repo):

- Costing: `VendorRef.price_breaks` / `lead_time_days`; `Bom.costed()`
  (material cost = mass x price/kg from custom prices, cadbuildr-stdlib or a
  cited local table; process time x hourly rates), `Bom.converted()`
  (caller exchange rates), `Bom.rollup_tree()` per sub-assembly.
- Identical items merge across the tree by vendor SKU; merged lines keep
  every vendor offer.
- `Bom.procurement(builds)`: orders per vendor rounded up to pack sizes,
  price breaks, lead times, cart CSV.
- Cut lists: exact 1-D solver (branch and bound, auto for <= 16 pieces),
  2-D sheet nesting (guillotine shelf heuristic, kerf, margin, grain),
  waste reports.
- `SheetPanel` @part (birch plywood 6.5 / 12 / 18 mm).
- Checks: `bom_issues`, `BomChecks` mixin (`__checks__` hook),
  `attach_bom_checks`.
- Exports: XLSX through openpyxl when installed (extra `xlsx`), HTML
  report, PDF through fpdf2 (extra `pdf`), `Bom.from_json` round-trip;
  schema `@2` gains the new optional fields.

## 0.1.0 — 2026-07-28

First public release.

- `extract_bom(root)` walks `Part` / `Assembly` trees into a typed
  `cadbuildr-bom@1` document (schema published as
  `cadbuildr-bom-1.schema.json`).
- Geometry-identity grouping: items group by (name, material,
  geometry_hash), where the hash is a placement-free content hash of the
  part DAG — so many parts derived from one generic parametric part still
  collapse into one line when they are truly identical, and colliding
  variants get stable `-<hash6>` id suffixes.
- Material resolved from an explicit name or the resolved paint color.
- `bom_to_csv(bom)` renders the CSV view.
