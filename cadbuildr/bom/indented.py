"""The indented (multi-level) BOM: the assembly tree with an item number on
every line (``1``, ``1.2``, ``1.2.3``), the quantity per parent and each
line's parent, as engineering BOMs are kept in PLM tools.

It reads the ``where_used`` paths :func:`cadbuildr.bom.build_bom` records,
so it needs nothing beyond the built :class:`Bom`:

.. code-block:: python

    bom = build_bom(boat)
    lines = indented(bom)               # List[IndentedLine]
    open("bom.csv", "w").write(indented_csv(lines))

Every assembly in the model is a line (``kind="assembly"``). An assembly
with no BOM data of its own is a **phantom**: it groups its children for
building and viewing, and is not stocked or bought. A purchased module with
``explode=False`` stays one ``kind="part"`` line.

``max_depth`` cuts the tree: deeper lines merge into their ancestor at that
depth (a summary BOM per top-level sub-assembly).
"""

from __future__ import annotations

import csv
import io
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

__all__ = ["IndentedLine", "indented", "indented_csv", "INDENTED_COLUMNS"]


@dataclass
class IndentedLine:
    item: str  # "1.2.3"
    level: int  # 0 = the root
    kind: str  # "assembly" or "part"
    name: str  # assembly name or row id
    path: str  # full instance path, "/"-joined
    parent: str  # parent's item number ("" for the root)
    quantity: float  # per parent
    unit: str = "pcs"
    row: Any = None  # the BomRow of a part line
    phantom: bool = False
    mass_kg: Optional[float] = None  # each (parts) or rolled up (assemblies)
    children: List["IndentedLine"] = field(default_factory=list, repr=False)

    @property
    def total_mass_kg(self) -> Optional[float]:
        if self.kind == "assembly":
            return self.mass_kg
        return None if self.mass_kg is None else self.mass_kg * self.quantity


class _Node:
    def __init__(self, name: str, path: str):
        self.name, self.path = name, path
        self.subs: "OrderedDict[str, _Node]" = OrderedDict()
        self.rows: List[tuple] = []  # (row, qty)


def indented(bom: Any, max_depth: Optional[int] = None) -> List[IndentedLine]:
    """The indented lines, depth first, the root first."""
    root: Optional[_Node] = None
    for r in bom.rows:
        for parent, qty in r.where_used.items():
            parts = parent.split("/")
            if max_depth is not None and len(parts) > max_depth + 1:
                parts = parts[: max_depth + 1]
            if root is None:
                root = _Node(parts[0], parts[0])
            node = root
            for k, nm in enumerate(parts[1:], start=1):
                node = node.subs.setdefault(nm, _Node(nm, "/".join(parts[: k + 1])))
            node.rows.append((r, qty))
    if root is None:
        return []
    rank = {p: k for k, p in enumerate(getattr(bom, "assembly_order", []) or [])}

    def ordered(node: _Node):
        return sorted(node.subs.values(), key=lambda n: rank.get(n.path, len(rank)))

    out: List[IndentedLine] = []

    def walk(node: _Node, item: str, level: int, parent: str, qty: float) -> IndentedLine:
        line = IndentedLine(item, level, "assembly", node.name, node.path, parent, qty, phantom=True)
        out.append(line)
        k = 0
        mass, known = 0.0, True
        # merge duplicate rows at this node (rows cut off by max_depth)
        merged: "OrderedDict[str, list]" = OrderedDict()
        for r, q in node.rows:
            if r.id in merged:
                merged[r.id][1] += q
            else:
                merged[r.id] = [r, q]
        for sub in ordered(node):
            k += 1
            child = walk(sub, f"{item}.{k}" if item else str(k), level + 1, item, 1.0)
            line.children.append(child)
            if child.mass_kg is None:
                known = False
            else:
                mass += child.mass_kg
        for r, q in merged.values():
            k += 1
            child = IndentedLine(f"{item}.{k}" if item else str(k), level + 1, "part", r.id,
                                 f"{node.path}/{r.id}", item, q, r.unit, r, mass_kg=r.mass_kg)
            out.append(child)
            line.children.append(child)
            if r.mass_kg is None:
                known = False
            else:
                mass += r.mass_kg * q
        line.mass_kg = mass if known or mass else None
        return line

    walk(root, "", 0, "", 1.0)
    out[0].item = "0"
    for ln in out:
        if ln.parent == "" and ln is not out[0]:
            ln.parent = "0"
    return out


INDENTED_COLUMNS = ("item", "level", "parent", "kind", "part_number", "description", "quantity", "unit", "procurement",
                    "material", "stock", "cut_size", "mass_kg", "total_mass_kg", "vendor", "source_url", "path")


def _row_fields(ln: IndentedLine) -> Dict[str, Any]:
    r = ln.row
    if r is None:
        return {"part_number": ln.name, "description": f"{ln.name} (phantom)" if ln.phantom else ln.name,
                "procurement": "phantom" if ln.phantom else ""}
    v = r.vendor
    cut = ""
    if r.cut_length is not None:
        cut = f"{r.cut_length:g}" + (f" x {r.cut_width:g}" if r.cut_width is not None else "")
    return {"part_number": r.part_number or r.id, "description": r.description or r.designation or r.label,
            "procurement": r.procurement or "", "material": r.material or "", "stock": r.stock or "", "cut_size": cut,
            "vendor": (v.vendor if v else "") or "", "source_url": (v.url if v else "") or ""}


def indented_csv(lines: Sequence[IndentedLine], columns: Sequence[str] = INDENTED_COLUMNS, indent: str = "") -> str:
    """CSV of the indented lines; ``indent`` (e.g. ``"  "``) prefixes the
    description once per level for readers without a tree view."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(columns), extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for ln in lines:
        d = {"item": ln.item, "level": ln.level, "parent": ln.parent, "kind": ln.kind, "quantity": f"{ln.quantity:g}",
             "unit": ln.unit, "path": ln.path,
             "mass_kg": "" if ln.mass_kg is None else round(ln.mass_kg, 3),
             "total_mass_kg": "" if ln.total_mass_kg is None else round(ln.total_mass_kg, 2)}
        d.update(_row_fields(ln))
        if indent:
            d["description"] = indent * ln.level + str(d.get("description", ""))
        w.writerow(d)
    return buf.getvalue()
