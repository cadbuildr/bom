"""Library configurables of ``cadbuildr-bom`` (viewer toolbar tab "BOM").

* :class:`PurchasedPart` — a bought component you do not model in detail
  (power supply, sensor, control box): a box / cylinder envelope with
  mate anchors that carries its part number, vendor, price and mass into
  the BOM.
* :func:`add_bom_line` — an operation adding a non-geometric line to an
  assembly (glue, cable ties, paint, labour hours).
"""

from __future__ import annotations

from typing import Any, Literal

from cadbuildr.foundation import (
    Assembly,
    Circle,
    Extrusion,
    Part,
    Point,
    Rectangle,
    Sketch,
    make_anchor,
)
from cadbuildr.foundation.interfaces import PlaneFace
from cadbuildr.foundation.library import Num, operation, part

from .contract import BomContractError, BomInfo, VendorRef, as_bom_info

__all__ = ["PurchasedPart", "add_bom_line", "bom_lines_of"]

_LINES_ATTR = "_bom_lines"

Currency = Literal["EUR", "USD", "GBP", "CHF", "JPY", "CNY"]


@part(
    category="BOM/Purchased parts",
    name="Purchased part (envelope)",
    description=(
        "A bought component modelled as its envelope (box or cylinder) that "
        "carries part number, vendor, price and mass into the BOM."
    ),
    configurations={
        "Enclosed power supply 24 V": dict(
            part_number="PSU-24V-150W",
            designation="Enclosed power supply 24 V 150 W",
            shape="box",
            width=160,
            depth=98,
            height=38,
            mass_kg=0.6,
        ),
        "Inductive sensor M18": dict(
            part_number="SENSOR-IND-M18",
            designation="Inductive proximity sensor M18",
            shape="cylinder",
            width=18,
            depth=18,
            height=60,
            mass_kg=0.05,
        ),
        "Control box 200x120x75": dict(
            part_number="BOX-200x120x75",
            designation="ABS control box 200 x 120 x 75",
            shape="box",
            width=200,
            depth=120,
            height=75,
        ),
    },
    inputs={"unit_cost": {"description": "price of one piece; 0 = unknown"}},
)
class PurchasedPart(Part):
    """A purchased component as a placeholder envelope with BOM data.

    Anchors: ``bottom`` (z = 0, normal -Z), ``top`` (z = height, +Z),
    ``center``; ``bottom`` / ``top`` expose a ``PlaneFace`` interface.
    """

    def __init__(
        self,
        part_number: str = "PN-0001",
        designation: str = "Purchased part",
        shape: Literal["box", "cylinder"] = "box",
        width: Num(min=0.1, max=5000, step=1) = 60,
        depth: Num(min=0.1, max=5000, step=1) = 40,
        height: Num(min=0.1, max=5000, step=1) = 25,
        vendor: str = "",
        sku: str = "",
        unit_cost: Num(min=0, max=1e6, step=0.01, unit=None) = 0.0,
        currency: Currency = "EUR",
        mass_kg: Num(min=0, max=10000, step=0.001, unit="kg") = 0.0,
    ):
        """Args:
        part_number: manufacturer / catalog number; rows group by it.
        designation: human name shown in the BOM.
        shape: envelope shape; a cylinder uses ``width`` as its diameter.
        width: envelope size along X (diameter for a cylinder).
        depth: envelope size along Y (ignored for a cylinder).
        height: envelope size along Z.
        vendor: where to buy it (blank = unknown).
        sku: the vendor's order number.
        unit_cost: price of one piece in ``currency``; 0 means unknown.
        currency: ISO 4217 currency of ``unit_cost``.
        mass_kg: mass of one piece; 0 means unknown.
        """
        if not str(part_number).strip():
            raise ValueError("PurchasedPart: part_number must not be empty")
        if shape not in ("box", "cylinder"):
            raise ValueError(
                f"PurchasedPart: shape must be 'box' or 'cylinder', got {shape!r}"
            )
        for label, value in (("width", width), ("depth", depth), ("height", height)):
            if float(value) <= 0:
                raise ValueError(f"PurchasedPart: {label} must be > 0 mm, got {value}")
        sketch = Sketch(self.xy())
        if shape == "box":
            outline = Rectangle.from_center_and_sides(
                Point(sketch, 0, 0), float(width), float(depth)
            )
        else:
            outline = Circle(Point(sketch, 0, 0), float(width) / 2)
        self.add_operation(Extrusion([outline], float(height)))
        self.paint("#5a6372")

        self.part_number = str(part_number)
        self.designation = str(designation)
        self.shape = shape
        self.width, self.depth, self.height = float(width), float(depth), float(height)
        self.vendor, self.sku = str(vendor), str(sku)
        self.unit_cost, self.currency, self.mass_kg = (
            float(unit_cost),
            currency,
            float(mass_kg),
        )

        bottom = self.add_anchor(make_anchor("bottom", (0.0, 0.0, 0.0), z_down=True))
        top = self.add_anchor(make_anchor("top", (0.0, 0.0, float(height))))
        self.add_anchor(make_anchor("center", (0.0, 0.0, float(height) / 2)))
        self.add_interface(PlaneFace(name="bottom"), bottom)
        self.add_interface(PlaneFace(name="top"), top)

    def __bom__(self) -> BomInfo:
        vendors = ()
        if self.vendor:
            vendors = (
                VendorRef(
                    self.vendor,
                    sku=self.sku or None,
                    unit_cost=self.unit_cost or None,
                    currency=self.currency if self.unit_cost else None,
                ),
            )
        return BomInfo(
            part_number=self.part_number,
            designation=self.designation,
            procurement="buy",
            unit_cost=self.unit_cost or None,
            currency=self.currency if self.unit_cost else None,
            mass_kg=self.mass_kg or None,
            mass_source="declared" if self.mass_kg else None,
            vendors=vendors,
        )


@operation(category="BOM/Lines", name="Add BOM line")
def add_bom_line(
    assembly: Any,
    designation: str = "Wood glue",
    quantity: Num(min=0, max=1e6, step=1, unit=None) = 1,
    unit: Literal["pcs", "mm", "m", "g", "kg", "ml", "l", "h", "set"] = "pcs",
    part_number: str = "",
    category: str = "Consumables",
    procurement: Literal["buy", "make", "stock"] = "buy",
    unit_cost: Num(min=0, max=1e6, step=0.01, unit=None) = 0.0,
    currency: Currency = "EUR",
    notes: str = "",
    **fields: Any,
) -> BomInfo:
    """Add a non-geometric line (consumable, labour, kit) to an assembly's BOM.

    The line is counted once per instance of ``assembly`` in the tree.

    Args:
        assembly: the assembly the line belongs to.
        designation: what it is ("Wood glue", "Assembly labour").
        quantity: amount per assembly instance, in ``unit``.
        unit: unit of ``quantity``.
        part_number: catalog number; blank = none (lines group by designation).
        category: BOM category path.
        procurement: buy / make / stock.
        unit_cost: price per ``unit``; 0 = unknown.
        currency: ISO 4217 currency of ``unit_cost``.
        notes: free text.
    """
    if not isinstance(assembly, Assembly):
        raise BomContractError(
            f"add_bom_line: expected an Assembly, got {type(assembly).__name__} "
            "(annotate a Part with set_bom instead)"
        )
    if not str(designation).strip() and not str(part_number).strip():
        raise BomContractError("add_bom_line: give a designation or a part_number")
    info = BomInfo(
        designation=str(designation) or None,
        part_number=str(part_number) or None,
        quantity=float(quantity),
        unit=unit,
        category=category or None,
        procurement=procurement,
        unit_cost=float(unit_cost) or None,
        currency=currency if unit_cost else None,
        notes=notes or None,
    )
    if fields:
        info = info.merged(as_bom_info(fields, where="add_bom_line"))
    assembly.__dict__.setdefault(_LINES_ATTR, []).append(info)
    return info


def bom_lines_of(assembly: Any) -> list:
    """The non-geometric lines added to ``assembly`` (a copy)."""
    return list(getattr(assembly, "__dict__", {}).get(_LINES_ATTR, []))
