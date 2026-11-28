"""stdlib fasteners / bearings / stock as the first producers of the contract."""

import pytest

pytest.importorskip("cadbuildr.stdlib")

from cadbuildr.bom import build_bom  # noqa: E402
from cadbuildr.bom.producers.stdlib import STDLIB_PRODUCERS  # noqa: E402
from cadbuildr.foundation import Assembly  # noqa: E402
from cadbuildr.foundation.library import discover, find_item  # noqa: E402
from cadbuildr.stdlib.bearings.ball_bearings.deep_groove_part import (
    DeepGrooveBearing,
)  # noqa: E402
from cadbuildr.stdlib.fasteners.nuts.hex_din934_part import HexNut  # noqa: E402
from cadbuildr.stdlib.fasteners.screws_and_bolts.din912_part import (
    DIN912Screw,
)  # noqa: E402
from cadbuildr.stdlib.fasteners.washers.din125_part import DIN125Washer  # noqa: E402
from cadbuildr.stdlib.linear_motion.smooth_rods.smooth_rod_part import (
    SmoothRod,
)  # noqa: E402
from cadbuildr.stdlib.profiles.extrusions.alu_extrusion_part import (
    AluExtrusion,
)  # noqa: E402


class Kit(Assembly):
    def __init__(self):
        for thread in (True, False, False):
            self.add_component(DIN912Screw(size="M6", length=20, with_thread=thread))
        for _ in range(3):
            self.add_component(HexNut(size="M6", with_thread=False))
            self.add_component(DIN125Washer(size="M6"))
        self.add_component(DeepGrooveBearing(model="608"))
        self.add_component(SmoothRod(diameter="8", length=300))
        for length in (400, 400, 250):
            self.add_component(AluExtrusion(series="2020", length=length))


def test_every_producer_key_is_a_real_stdlib_item():
    discover("cadbuildr.stdlib")
    missing = [key for key in STDLIB_PRODUCERS if find_item(key) is None]
    assert missing == []


def test_fasteners_group_by_iso_part_number_whatever_the_thread():
    rows = {r.id: r for r in build_bom(Kit()).rows}
    screw = rows["iso4762-m6x20"]
    assert screw.quantity == 3
    assert screw.designation == "Socket head cap screw ISO 4762 M6x20"
    assert screw.standard == "DIN 912 / ISO 4762"
    assert screw.category == "Fasteners/Screws & Bolts"
    assert screw.material == "steel" and screw.procurement == "buy"
    assert 0.005 < screw.mass_kg < 0.012 and screw.mass_source == "estimate"
    assert rows["iso4032-m6"].quantity == 3
    assert rows["iso7089-m6"].quantity == 3
    assert rows["iso7089-m6"].mass_kg > 0


def test_bearings_and_stock():
    bom = build_bom(Kit())
    rows = {r.id: r for r in bom.rows}
    assert rows["608-2z"].designation.startswith(
        "Deep groove ball bearing 608-2Z (8x22x7)"
    )
    rod = rows["smooth-rod-8-h6-l300"]
    assert rod.procurement == "stock" and rod.cut_length == 300
    assert rod.mass_kg == pytest.approx(0.118, abs=0.002)
    cuts = {(c.stock, c.length, c.quantity) for c in bom.cut_list()}
    assert ("2020 aluminium extrusion", 400.0, 2) in cuts
    assert ("2020 aluminium extrusion", 250.0, 1) in cuts
    plan = bom.nest({"2020 aluminium extrusion": 1000, "Smooth rod Ø8 h6": 1000})
    assert plan.by_stock()["2020 aluminium extrusion"]["bars"] == {1000.0: 2}


def test_every_stdlib_item_builds_into_a_bom():
    discover("cadbuildr.stdlib")
    for key in STDLIB_PRODUCERS:
        item = find_item(key)
        component = item.obj(**(item.sample_inputs() or {}))
        rows = build_bom(component).rows
        assert rows, key
        assert rows[0].designation, key
        assert rows[0].procurement in ("buy", "make", "stock"), key
