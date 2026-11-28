# CADbuildr BOM

## Summary

Bills of materials for [`cadbuildr-foundation`](https://pypi.org/project/cadbuildr-foundation/)
assemblies. One **common BOM contract** every CADbuildr library feeds
(part number, standard, material, stock + cut length, mass, vendors, cost),
one builder, and the operations on the result: exports (CSV, Markdown,
JSON, XLSX), rollups, cut list, stock nesting, price books and purchasing
links.

```bash
pip install cadbuildr-bom
```

```python
from cadbuildr.bom import build_bom, PriceBook

bom = build_bom(MyMachine())               # cadbuildr-bom@2
print(bom.to_markdown())                   # also to_csv(), to_json(), to_xlsx("bom.xlsx")
bom.totals()                               # {"mass_kg", "cost": {"EUR": ...}, "unknown_mass": [...], ...}
bom.rollup("top_category")                 # per-group lines / pieces / mass / cost
bom.cut_list()                             # stock pieces grouped by (stock, length)
print(bom.nest({"2020 aluminium extrusion": [1000, 2000]}, kerf=3).to_text())
bom.priced(PriceBook.from_csv(open("prices.csv").read())).with_links("misumi")
```

### Two schemas

| Function | Schema | What it is |
|---|---|---|
| `extract_bom(obj)` / `bom_to_csv` | `cadbuildr-bom@1` | grouped parts by (name, material, geometry hash) with stable ids. Output of the `bom@1` cloud task; unchanged. |
| `build_bom(obj)` → `Bom` | `cadbuildr-bom@2` | the @1 grouping plus the contract fields; purchased parts group by **part number**, stock pieces by (stock, cut length). |

JSON schemas ship in the package: `cadbuildr.bom.load_schema(1)` / `load_schema(2)`
(`cadbuildr/bom/schemas/cadbuildr-bom-{1,2}.schema.json`).

### The contract: where BOM data comes from

`BomInfo` is the one record. `build_bom` merges, in order (later wins, `None`
never erases):

1. **geometry**: part name, paint material, placement-free geometry hash;
2. **library**: the `LibraryRef` stamp of `@part` / `@assembly` instances
   (item id, category, standard, configuration, inputs);
3. **decorator**: `@part(..., bom={"part_number": "ISO4762-{size}x{length:g}"})`,
   templates over the inputs;
4. **producer**: `register_producer("stdlib:HexNut", fn)` adapters. The
   stdlib fasteners, bearings, rods, extrusions, motors and pulleys ship
   here (`cadbuildr.bom.producers.stdlib`);
5. **method**: the component's own `__bom__()`;
6. **explicit**: `set_bom(part, stock="45x45 beech", cut_length=720)` in project code.

Structure: `set_bom(asm, part_number=..., explode=False)` makes a bought
sub-assembly one line; `exclude=True` drops reference geometry;
`add_bom_line(asm, "Wood glue", quantity=30, unit="ml")` adds non-geometric
lines; `ref="R1"` collects reference designators.

### Library items (viewer tab "BOM")

| Item | Kind | What |
|---|---|---|
| `bom:PurchasedPart` | part | box / cylinder envelope of a bought component carrying part number, vendor, SKU, price, mass. Anchors `bottom`, `top`, `center` (`PlaneFace`). |
| `bom:add_bom_line` | operation | non-geometric line on an assembly (consumables, labour, kits). |
| `bom:Bookshelf` | assembly | worked example: stock boards with cut lengths, a hardware line, glue; anchors + `connect`, no transforms. |

```bash
python -m cadbuildr.foundation.library manifest cadbuildr.bom
```

### Cloud task

On CADbuildr cloud, `extract_bom` powers the `bom@1` task: run it against
any project version and `bom.json` + `bom.csv` land in the project's
artifact repository (`create_task_run(task_type="bom")`).

## Tags

cad, python, library, bom, bill-of-materials, cut-list, nesting, purchasing, open-source

## Status

yellow

## Guidelines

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

## Dependencies

### Upstream

- `cadbuildr-foundation` (component tree, library registry and stamps, interfaces)

### Downstream

- CADbuildr cloud: the `bom@1` task and the curated library registry
- Libraries adopting the contract: `cadbuildr-stdlib` (via producers today),
  `cadbuildr-frames`, `cadbuildr-tslot`, `cadbuildr-electronics`,
  `cadbuildr-woodworking`
