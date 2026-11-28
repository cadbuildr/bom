"""Worked example: a timber bookshelf whose BOM carries stock, cut lengths,
purchased hardware and consumables — the whole contract in one model.

    from cadbuildr.bom import build_bom
    from cadbuildr.bom.examples import Bookshelf

    bom = build_bom(Bookshelf(shelves=4))
    print(bom.to_markdown())
    print(bom.nest({"18x250 pine board": [2000, 2400]}).to_text())

Parts are placed with anchors + ``connect`` (face to face), no transforms.
"""

from __future__ import annotations

from typing import Literal

from cadbuildr.foundation import (
    Assembly,
    Extrusion,
    Part,
    Point,
    Rectangle,
    Sketch,
    make_anchor,
)
from cadbuildr.foundation.interfaces import PlaneFace
from cadbuildr.foundation.library import Num, assembly

from .checks import BomChecks
from .contract import set_bom
from .parts import add_bom_line

__all__ = ["BOARDS", "Bookshelf", "ShelfBoard", "SideBoard"]

# Board stock: thickness x width (mm) and the material it is sold in.
BOARDS = {
    "18x250 pine": {"thickness": 18.0, "width": 250.0, "material": "pine"},
    "18x300 pine": {"thickness": 18.0, "width": 300.0, "material": "pine"},
    "19x250 oak": {"thickness": 19.0, "width": 250.0, "material": "oak"},
}


def _stock_name(board: str) -> str:
    return f"{board} board"


class SideBoard(Part):
    """An upright side: thickness along X, depth along Y, height along Z.

    Anchors ``shelf_<i>`` sit on the inner (+X) face at each shelf height,
    +Z pointing out of the face; ``outer_<i>`` mirror them on the -X face.
    """

    def __init__(
        self, board: str, height: float, levels: list, inner_sign: float = 1.0
    ):
        spec = BOARDS[board]
        t, d = spec["thickness"], spec["width"]
        s = Sketch(self.xy())
        self.add_operation(
            Extrusion(
                [Rectangle.from_center_and_sides(Point(s, 0, 0), t, d)], float(height)
            )
        )
        self.paint("#d9b98c")
        for i, z in enumerate(levels):
            anchor = self.add_anchor(
                make_anchor(
                    f"shelf_{i}",
                    (inner_sign * t / 2, 0.0, float(z)),
                    z_axis=(inner_sign, 0.0, 0.0),
                    x_axis=(0.0, inner_sign, 0.0),
                )
            )
            self.add_interface(PlaneFace(name=f"shelf_{i}"), anchor)
        set_bom(
            self,
            procurement="stock",
            stock=_stock_name(board),
            cut_length=float(height),
            material=spec["material"],
            volume_mm3=t * d * float(height),
        )


class ShelfBoard(Part):
    """A shelf: length along X, depth along Y, thickness along Z (z = 0 bottom).

    Anchors ``end_a`` (-X end face) and ``end_b`` (+X end face), +Z outward.
    """

    def __init__(self, board: str, length: float):
        spec = BOARDS[board]
        t, d = spec["thickness"], spec["width"]
        s = Sketch(self.xy())
        self.add_operation(
            Extrusion(
                [Rectangle.from_center_and_sides(Point(s, 0, 0), float(length), d)], t
            )
        )
        self.paint("#e3c79c")
        for name, sign in (("end_a", -1.0), ("end_b", 1.0)):
            anchor = self.add_anchor(
                make_anchor(
                    name,
                    (sign * float(length) / 2, 0.0, 0.0),
                    z_axis=(sign, 0.0, 0.0),
                    x_axis=(0.0, -sign, 0.0),
                )
            )
            self.add_interface(PlaneFace(name=name), anchor)
        set_bom(
            self,
            procurement="stock",
            stock=_stock_name(board),
            cut_length=float(length),
            material=spec["material"],
            volume_mm3=t * d * float(length),
        )


@assembly(
    category="BOM/Examples",
    name="Bookshelf (BOM example)",
    configurations={
        "Small": dict(width=600, height=900, shelves=3),
        "Tall oak": dict(width=800, height=1800, shelves=5, board="19x250 oak"),
    },
)
class Bookshelf(BomChecks, Assembly):
    """Two sides and evenly spaced shelves, with shelf brackets and glue —
    a BOM with stock cut pieces, a hardware line and a consumable line.

    ``check()`` includes the BOM data checks (:class:`BomChecks`
    ``__checks__`` hook): unpriced lines, bought lines without SKU...

    Args:
        width: overall width (outside of the sides).
        height: height of the sides.
        shelves: number of shelves (bottom and top included).
        board: board stock for every panel.
    """

    def __init__(
        self,
        width: Num(min=300, max=2000, step=10) = 800,
        height: Num(min=300, max=2400, step=10) = 1200,
        shelves: Num(min=2, max=8, step=1, unit=None) = 4,
        board: Literal["18x250 pine", "18x300 pine", "19x250 oak"] = "18x250 pine",
    ):
        shelves = int(shelves)
        spec = BOARDS[board]
        t = spec["thickness"]
        inner = float(width) - 2 * t
        if inner <= 0:
            raise ValueError(
                f"Bookshelf: width {width} mm leaves no room between two {t:g} mm sides"
            )
        if shelves < 2:
            raise ValueError(f"Bookshelf: shelves must be >= 2, got {shelves}")
        pitch = (float(height) - t) / (shelves - 1)
        levels = [i * pitch for i in range(shelves)]

        left = SideBoard(board, height, levels, inner_sign=1.0)
        left.name = "side_left"
        right = SideBoard(board, height, levels, inner_sign=-1.0)
        right.name = "side_right"
        self.ground(left)
        for i in range(shelves):
            shelf = ShelfBoard(board, inner)
            shelf.name = f"shelf_{i + 1}"
            self.connect(shelf.interface("end_a"), left.interface(f"shelf_{i}"))
            if i == 0:
                # The right side hangs off the bottom shelf (a tree, no loop).
                self.connect(right.interface("shelf_0"), shelf.interface("end_b"))
        # Hardware that is not worth modelling: BOM lines on the assembly.
        add_bom_line(
            self,
            "Steel shelf bracket 40 x 40 mm, zinc plated",
            part_number="BRACKET-L-40x40",
            category="Hardware/Brackets",
            quantity=4 * (shelves - 1),
            mass_kg=0.02,
            material="steel",
        )
        add_bom_line(self, "Wood glue (PVA)", quantity=10 * shelves, unit="ml")
        self.width, self.height, self.shelves, self.board = (
            float(width),
            float(height),
            shelves,
            board,
        )
