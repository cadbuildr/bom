# Agent Guide for `cadbuildr-bom`

Bills of materials for cadbuildr assemblies: one BOM contract (part numbers, stock + cut length, mass, vendors, cost), exports, rollups, cut lists and stock nesting

## Working in This Library

- Read [`SKILL.md`](SKILL.md) first for domain conventions, coordinate frames, mating interfaces, and usage recipes.
- **Package modules**: `cadbuildr/bom/`.
- **Shared interfaces & reuse**: Expose vendor-neutral base classes, anchor coordinate frames (`+Z` outward face normal), and typed `Interface` / `@mate_rule` contracts so `vendor-*` catalogs and downstream CAD projects can subclass or mate parts without duplicating geometry. Reuse fasteners, bearings, bolt circles, and catalog primitives from `cadbuildr-stdlib`.
- **Part registration**: Register public parts with `@part(...)` so the CADbuildr Hub catalog indexes categories, parameters, and examples.
- **Documentation & hygiene**: Describe what the library provides and how to use it in the present tense. Never write changelog, migration, or genealogy notes or internal platform tooling references into descriptions, READMEs, skills, or docstrings.
- **Verification**: Run `uv run pytest` (or `python -m unittest`) and verify example `show()` views build cleanly without geometric interference before pushing or tagging a release.

## Package rules

- `cadbuildr-bom@1` is a load-bearing contract (fan-out enumerator for
  per-part tasks): never change its fields or ids. New fields go in `@2`.
- Row ids must be stable across re-runs and commits: nothing that depends on
  the environment (library source sha, paint counters, placement) may reach
  an id or a geometry hash.
- Fail loudly: bad BOM data raises `BomContractError` naming the component
  and the field; impossible nesting raises `CutTooLongError` naming the piece.
- No third-party runtime dependency (the XLSX writer is stdlib `zipfile`).
- Producers for another library are keyed by library item id and never
  import that library. When the library carries the data itself (decorator
  `bom=` or `__bom__`), delete its producer here.
- Units: mm, kg, ISO 4217 currency codes.
