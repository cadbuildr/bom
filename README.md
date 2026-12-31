# cadbuildr-bom

Bills of materials, cut lists and shopping carts for
[`cadbuildr-foundation`](https://pypi.org/project/cadbuildr-foundation/) assemblies.

```text
| Id                      | Qty | Unit | Part #          | Designation                   | Stock             | Cut length (mm) | Total mass (kg) |
| 18x250-pine-board-l1200 |   2 | pcs  |                 | 18x250 pine board, 1200 mm    | 18x250 pine board |            1200 |           5.4   |
| 18x250-pine-board-l764  |   4 | pcs  |                 | 18x250 pine board, 764 mm     | 18x250 pine board |             764 |           6.876 |
| bracket-l-40x40         |  12 | pcs  | BRACKET-L-40x40 | Steel shelf bracket 40 x 40   |                   |                 |           0.24  |
| wood-glue-pva           |  40 | ml   |                 | Wood glue (PVA)               |                   |                 |                 |
```

## Install

```bash
pip install cadbuildr-bom            # core
pip install "cadbuildr-bom[xlsx]"    # + Excel export
pip install "cadbuildr-bom[stdlib]"  # + part numbers for cadbuildr-stdlib fasteners, bearings, extrusions
```

Until a release reaches PyPI, install it from its tag:
`pip install "cadbuildr-bom @ git+https://github.com/cadbuildr/bom@v0.3.0"`.

## Example

The bookshelf that ships with the package: stock boards with cut lengths,
steel brackets and glue.

```python
from cadbuildr.bom import PriceBook, build_bom
from cadbuildr.bom.examples import Bookshelf

bom = build_bom(Bookshelf(shelves=4))
print(bom.to_markdown())        # also to_csv(), to_json(), to_xlsx("bom.xlsx")
print(bom.totals())             # lines, pieces, mass_kg, unknown_mass, cost

# Which 2400 mm boards to buy, and how to cut them (3 mm saw kerf)
print(bom.nest({"18x250 pine board": [2400]}, kerf=3).to_text())

# Prices by stock name, part number, designation or row id
prices = PriceBook({"18x250 pine board": {"unit_cost": 9.0, "per": "m"},
                    "BRACKET-L-40x40": 0.8})
print(bom.priced(prices).totals()["cost"])   # {'EUR': 58.704}
```

On your own assembly, describe what a part is where you define it:

```python
from cadbuildr.bom import add_bom_line, set_bom

set_bom(side_panel, stock="18x250 pine board", cut_length=1200)
set_bom(motor, part_number="17HS4401", designation="NEMA 17 stepper", mass_kg=0.28)
add_bom_line(frame, "Wood glue (PVA)", quantity=40, unit="ml")
```

## What's included

- **`build_bom(assembly)` → `Bom`** (schema `cadbuildr-bom@2`): one line per
  part number, or per (stock, cut length), with standard, material, mass,
  vendors and cost. Data comes, later winning, from the part geometry, the
  library item that made it, the `@part(bom=...)` decorator, registered
  producers, a component's `__bom__()` and `set_bom()` in your code.
- **Exports and views**: CSV, Markdown, JSON, XLSX; `rollup("top_category")`;
  `cut_list()`; `nest()` for bar stock and `nest_sheets()` for sheet stock.
- **Pricing**: `PriceBook` (from a dict or a CSV), `priced()`, and
  `with_links("misumi", ...)` for vendor search links.
- **Shopping carts** (`cadbuildr.bom.carts`): `purchase_plan(bom, builds=, have=)`
  groups lines by vendor, subtracts what you own and rounds up to pack sizes
  with price breaks; `write_carts(plan, out)` writes Digi-Key and Mouser
  upload CSVs, Digi-Key cart links, per-shop link lists and an `order.html`
  checklist. Nothing logs in or pays.
- **Bought sub-assemblies**: `set_bom(asm, part_number=..., explode=False)`
  makes one line; a component's `__bom_lines__()` lists the bought items
  inside it (a kit, a pre-assembled module).
- **`extract_bom(obj)`** (schema `cadbuildr-bom@1`): the simpler grouping by
  (name, material, geometry), with stable ids.
- **JSON schemas**: `load_schema(1)` / `load_schema(2)`, shipped in
  `cadbuildr/bom/schemas/`.
- **Library items**: `bom:PurchasedPart` (a box or cylinder envelope that
  carries part number, vendor and price), `bom:add_bom_line` and the
  `bom:Bookshelf` example. List them with
  `python -m cadbuildr.foundation.library manifest cadbuildr.bom`.

## On CADbuildr cloud

On CADbuildr cloud, run the `bom` task against any project version and
`bom.json` + `bom.csv` land in the project's artifact repository
(`create_task_run(task_type="bom")`). `bom@2` (the default) writes
`cadbuildr-bom@2` from `build_bom`; `bom@1` still writes the frozen
`cadbuildr-bom@1` from `extract_bom`.

### The BOM of a Hub project

`cadbuildr-bom@2` is the one BOM format of a Hub project: the Hub
shows the `bom` artifact, and a bought line is tied to its vendor catalog
row by `extra.catalog_package` + `part_number`. No column is added for
that: a vendor library part already returns both from `__bom__()`
(`cadbuildr.stdlib.catalogs.bom_for`).

| `cadbuildr-bom@2` row | `CATALOG.csv` v1 (vendor library) | `06_bom/bom.csv` (`cadbuildr.motion`) |
|---|---|---|
| `part_number` | `part_number` | `part_number` |
| `designation`, `name` | `component` | `description` |
| `category` | `category` | |
| `vendors[].url` | `source_url` | |
| `extra.family` | `family` | |
| `extra.catalog_package` | the library that holds the file | |
| `quantity` | | `qty` |
| `procurement` (`buy`, `make`, `stock`) | | `make` (`buy`, `fastener`, `print`, `sheet`) |
| `material` | | `material` |
| `color`, `settings` | | |
| `size`, `files` (written by `cadbuildr artifact bom`) | | |
| `mass_kg` | | `unit_mass_g` |
| `unit_cost`, `currency` | never in the catalog | `unit_usd` |
| `where_used` | | `subassembly`, `used_by` |

## Links

- Source and issues: <https://github.com/cadbuildr/bom>
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- Foundation (the CAD library this builds on): <https://github.com/cadbuildr/foundation>
- Agent guide: [SKILL.md](SKILL.md)
