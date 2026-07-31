# cadbuildr-bom — agent skill

Extract a bill of materials from any foundation `Part`/`Assembly`.

```python
from cadbuildr.bom import extract_bom, bom_to_csv

bom = extract_bom(assembly)          # dict, schema "cadbuildr-bom@1"
csv_text = bom_to_csv(bom)           # same items as CSV
```

Key facts:

- Accepts `Part`, `Assembly`, `PartRoot`, or `AssemblyRoot`. Anything else
  raises `TypeError`.
- Identical leaf parts group by (base name, material, geometry) into one
  item with `quantity`; foundation's dedup suffixes (`leg_1`, `leg_2`) are
  collapsed. Geometry identity is a placement-free hash of the part's DAG
  (`items[*].geometry_hash`), so a generic parametric part reused at many
  dimensions (a `beam` cut to leg/rail/stretcher lengths) yields one line
  per distinct dimension set, not one merged line.
- `items[*].id` is stable across re-runs of the same model — use it as the
  key when fanning out per-part work. When several geometry variants share
  one (name, material), each id carries a `-<hash6>` suffix.
- `material` is the foundation `Material.name`, `None` when unset/default.
  Paint parts (`part.paint("beech")`) to get materials into the BOM;
  named-color paints resolve to `#rrggbb` (auto material names are
  unstable and never used).
- Write outputs for promotion as `bom.json` (the dict, `json.dumps`) and
  `bom.csv` (the CSV text). JSON schema:
  `schemas/bom/cadbuildr-bom-1.schema.json`.
