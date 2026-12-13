---
name: cadbuildr-bom
description: Bills of materials for any CADbuildr Part/Assembly — build_bom() merges part numbers, standards, stock + cut length, mass, vendors and cost from library parts (stdlib fasteners/bearings included) into one typed BOM; export CSV/Markdown/JSON/XLSX, roll up mass and cost, plan stock cuts, add purchasing links.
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

## Rules

- Report mass and cost with their gaps: `unknown_mass` / `unknown_cost`
  list the rows nothing knows. Stdlib masses are `mass_source="estimate"`.
- A piece longer than every stock bar raises `CutTooLongError`; offer a
  longer stock length or a split member.
- `extract_bom(obj)` (schema `cadbuildr-bom@1`) groups parts with stable
  ids: they are the per-part fan-out key. Use `build_bom` for anything
  richer; never post-edit either output by hand.
- Write promoted outputs as `bom.json` / `bom.csv` (+ `bom.xlsx`).

## Shopping carts (`cadbuildr.bom.carts`)

To turn purchased lines into something you can order from, use
`purchase_plan` + `write_carts`. Do not paste a price table by hand.

```python
from cadbuildr.bom import VendorRef
from cadbuildr.bom.carts import BuyItem, purchase_plan, write_carts

items = [BuyItem("OD-0903", "Screw M3x8 ISO 4762", 16,
                 VendorRef("AliExpress", url="https://...", pack_size=100, unit_cost=3.2, currency="USD")),
         BuyItem("OD-0904", "LED 5 mm red", 2, VendorRef("Digi-Key", sku="754-1264-ND", unit_cost=0.33,
                 currency="USD", price_breaks=((10, 0.22),)), manufacturer="Kingbright", mpn="WP7113ID")]
plan = purchase_plan(items, builds=2, have={"OD-0903": 20})   # or purchase_plan(build_bom(asm).filter(procurement="buy"))
write_carts(plan, "order/buy")
```

It writes `bom_by_vendor.csv` (rounded up to pack size, unit and extended
price, lead time), `have.csv` (fill in what you own, read it back with
`read_have_csv`), `order.html` (have toggles that recompute totals, CSV
download), `digikey.csv` + `digikey_cart_links.txt` (FastAdd links),
`mouser.csv` (BOM tool upload), `links_<vendor>.md|csv` for Amazon,
AliExpress and any other shop. Prices are what `VendorRef` says; nothing
is fetched or ordered. `have` ids that are not in the plan raise `KeyError`.
