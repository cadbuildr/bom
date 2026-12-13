"""``__bom_lines__()``: a part lists the bought items inside it."""

import pytest

from cadbuildr.bom import BomContractError, build_bom
from cadbuildr.foundation import Assembly, Extrusion, Part, Point, Rectangle, Sketch


class SealedJoint(Part):
    def __init__(self):
        s = Sketch(self.xy())
        self.add_operation(
            Extrusion([Rectangle.from_center_and_sides(Point(s, 0, 0), 10, 10)], 10)
        )

    def __bom__(self):
        return dict(designation="Joint housing", procurement="make", mass_kg=0.5)

    def __bom_lines__(self):
        return [
            dict(
                designation="Motor",
                part_number="RMD-X4",
                unit_cost=620.0,
                currency="USD",
                mass_kg=0.36,
            ),
            dict(part_number="AS568-226", quantity=2),
        ]


class Arm(Assembly):
    def __init__(self):
        super().__init__()
        for _ in range(3):
            self.add_component(SealedJoint())


def test_part_lines_counted_per_instance():
    bom = build_bom(Arm())
    by = {r.part_number or r.designation: r for r in bom.rows}
    assert by["RMD-X4"].quantity == 3
    assert by["AS568-226"].quantity == 6
    assert by["Joint housing"].quantity == 3


def test_bad_lines_fail_loudly():
    class Bad(SealedJoint):
        def __bom_lines__(self):
            return [dict(quantity=2)]

    class A(Assembly):
        def __init__(self):
            super().__init__()
            self.add_component(Bad())

    with pytest.raises(BomContractError):
        build_bom(A())
