---
name: cadbuildr-bom
description: Bills of materials for any CADbuildr Part/Assembly — build_bom() merges part numbers, standards, stock + cut length, mass, vendors and cost from library parts (stdlib fasteners/bearings included) into one typed BOM; cost it (price breaks, material and process estimates, roll-ups per sub-assembly), group purchases by vendor with pack rounding, nest bars (exact for small cases) and plywood sheets (grain), report gaps, export CSV/XLSX/Markdown/HTML/JSON/PDF.
---

# cadbuildr-bom

Turn any foundation `Part` / `Assembly` into a bill of materials. **Never
hand-write a parts list, cut list or price table — build it from the
model.**

```python
from cadbuildr.bom import build_bom, set_bom, add_bom_line, PriceBook, PurchasedPart

bom = build_bom(machine)          # Bom, schema "cadbuildr-bom@2"
print(bom.to_markdown())          # table + totals, paste into the chat
bom.export("csv", "bom.csv"); bom.export("xlsx", "bom.xlsx"); bom.export("json", "bom.json")
```

## What lands in a row

Stdlib parts describe themselves: a `DIN912Screw(size="M6", length=20)`
becomes `ISO4762-M6x20`, "Socket head cap screw ISO 4762 M6x20", steel,
estimated mass; screws with and without a modelled thread are ONE line
(rows with a part number group by it). Bearings get `608-2Z`, linear
bearings `LM8UU`, motors `NEMA17-40`. `SmoothRod`, `Shaft`,
`MetricThreadedRod`, `LeadScrewT8`, `RoundTube`, `AluExtrusion` are
**stock**: they carry `stock` + `cut_length` and feed the cut list.

Any other `@part` gets its library category, standard and configuration.
Plain parts get name + paint material + geometry hash (identical
dimensions group, wherever they sit).

## Annotate your own parts (no subclassing)

```python
leg = Beam(45, 45, 720)
set_bom(leg, stock="45x45 beech", cut_length=720, procurement="stock",
        material="beech", volume_mm3=45 * 45 * 720)   # mass from density
set_bom(psu_assembly, part_number="PSU-24V-150W", explode=False)  # one line, not its parts
set_bom(helper_plane, exclude=True)                                 # not in the BOM
add_bom_line(chair, "Wood glue (PVA)", quantity=30, unit="ml")    # consumables / labour
```

A bought item you do not want to model: `PurchasedPart(part_number=...,
designation=..., shape="box"|"cylinder", width, depth, height, vendor, sku,
unit_cost, mass_kg)`: an envelope with `bottom` / `top` / `center` anchors
(`PlaneFace`) to `connect` like any part.

A library part declares its BOM once, on the decorator:

```python
@part(category="Hardware/Hinges", bom={"part_number": "HINGE-{size}", "procurement": "buy"})
class Hinge(Part): ...
```

or with a `__bom__(self) -> BomInfo | dict` method. Unknown fields raise
`BomContractError` (a typo never vanishes silently).

## Roll up, cut, price

```python
bom.totals()                    # {"mass_kg", "unknown_mass": [ids], "cost": {"EUR": x}, "unknown_cost": [ids], "lines", "pieces"}
bom.rollup("top_category")      # or "category", "procurement", "material", "stock", "assembly"
bom.filter(procurement="buy")   # shopping list only
for c in bom.cut_list(): print(c.stock, c.length, c.quantity)
plan = bom.nest({"2020 aluminium extrusion": [1000, 2000]}, kerf=3, trim=5)
print(plan.to_text())           # bars to buy, cuts per bar, offcut, waste %
book = PriceBook({"ISO4762-M6x20": 0.12, "2020 aluminium extrusion": {"unit_cost": 8.0, "per": "m"}})
bom = bom.priced(book).with_links("misumi")   # search links, never invented SKUs
```

Price keys match row id, part number, designation or stock. `per="m"`
prices stock by cut length.

`nest(..., method="auto")` runs first-fit decreasing and, for up to 16
pieces per stock, an exact branch and bound; `plan.solver[stock]` gives
`ffd_mm`, `best_mm` and `proven`. `plan.waste_report()` lists waste %.

## Sheets (plywood, MDF)

```python
panel = SheetPanel(stock="Birch plywood 18 mm", length=720, width=560, grain="length")
# or set_bom(part, procurement="stock", stock="18 mm MDF", cut_length=720, cut_width=560, grain=None)
plan = bom.nest_sheets({"Birch plywood 18 mm": (2500, 1250)}, kerf=3, margin=10)
print(plan.to_text()); plan.waste_report(); plan.sheets[0].to_svg()
```

`grain="length"` keeps the panel unrotated on a grained sheet; `None`
lets the solver turn it. A panel no orientation fits raises
`PanelTooLargeError`.

## Cost, vendors, procurement

```python
set_bom(screw, part_number="ISO4762-M5x20", procurement="buy",
        vendors=[VendorRef("vendor", sku="...", url="...", unit_cost=9.0, currency="EUR",
                           pack_size=100, price_breaks=[(5, 7.5)], lead_time_days=3)])
set_bom(plate, procurement="make", material="steel", volume_mm3=v, process="laser", process_time_h=0.1)
bom = build_bom(machine).costed(rates={"laser": 90}, currency="EUR", fx={"USD": 0.92})
bom.rollup_tree()                    # per sub-assembly totals
proc = bom.procurement(builds=10)    # per vendor: packs, order qty, line cost, lead time
proc.vendor("vendor").to_csv()       # cart sheet
bom.issues()                         # unpriced / missing SKU / missing material ...
bom.to_html("bom.html"); bom.export("xlsx", "bom.xlsx"); bom.export("pdf", "bom.pdf")
```

Material prices: `material_prices={"steel": 2.0}` (in `currency`) wins,
then cadbuildr-stdlib `standards.material(...).cost_per_kg` (USD), then
the built-in USD table (`MATERIAL_PRICES_USD_KG`, estimates). A USD price
costed in EUR needs `fx={"USD": rate}` (`CurrencyError` otherwise). Ask the
user for rates and shop hourly rates; never guess them.

An assembly whose `check()` should report BOM gaps: `class Machine(BomChecks, Assembly)`.

## Rules

- Report mass and cost with their gaps: `unknown_mass` / `unknown_cost`
  list the rows nothing knows. Stdlib masses are `mass_source="estimate"`.
- A piece longer than every stock bar raises `CutTooLongError`; offer a
  longer stock length or a split member.
- `extract_bom(obj)` (schema `cadbuildr-bom@1`) is the cloud `bom@1` task
  output: ids are the per-part fan-out key. Use `build_bom` for anything
  richer; never post-edit either output by hand.
- Write promoted outputs as `bom.json` / `bom.csv` (+ `bom.xlsx`, `bom.html`).
- `export("pdf")` / `to_xlsx(engine="openpyxl")` raise
  `OptionalDependencyError` when fpdf2 / openpyxl are missing: fall back
  to HTML / the builtin XLSX writer and say so.
- Say which costs are estimates (`cost_source="estimate"`) and which rows
  are unpriced; a procurement order's surplus is pack rounding, not waste.
