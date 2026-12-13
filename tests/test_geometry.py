"""Geometry of the library items against hand-computed values (estimated
part extents from foundation: oriented boxes in the part frame)."""

import math

import pytest

from cadbuildr.bom import PurchasedPart, SheetPanel, build_bom
from cadbuildr.bom.examples import BOARDS, Bookshelf, ShelfBoard, SideBoard
from cadbuildr.bom.parts import SHEET_STOCK
from cadbuildr.foundation.dag_utils import show_dag
from cadbuildr.foundation.interference import estimate_part_extents


def _box(part):
    ext = estimate_part_extents(part)
    assert ext.known and len(ext.boxes) == 1
    box = ext.boxes[0]
    return box.center.tolist(), sorted((2 * box.half).tolist()), box.volume


@pytest.mark.parametrize(
    "stock, length, width",
    [
        ("Birch plywood 18 mm", 720, 560),
        ("Birch plywood 12 mm", 400, 300),
        ("Birch plywood 6.5 mm", 800, 720),
    ],
)
def test_sheet_panel_slab_matches_stock_thickness(stock, length, width):
    p = SheetPanel(stock=stock, length=length, width=width)
    show_dag(p)
    t = SHEET_STOCK[stock]["thickness"]
    center, dims, volume = _box(p)
    assert center == pytest.approx([0, 0, t / 2])
    assert dims == sorted([length, width, t])
    assert volume == pytest.approx(length * width * t)
    row = build_bom(p).rows[0]
    # WISA birch plywood: 680 kg/m^3
    assert row.mass_kg == pytest.approx(length * width * t * 680e-9)
    assert (row.stock, row.cut_length, row.cut_width) == (stock, length, width)
    anchors = {a.name.value for a in p.anchors}
    assert anchors == {"bottom", "top", "center", "edge_a", "edge_b"}


def test_sheet_panel_mass_matches_published_area_weight():
    # NBS / WISA: 12 mm birch = 8.2 kg/m^2, 6.5 mm = 4.4 kg/m^2 (+/- density spread)
    for stock, kg_m2 in (("Birch plywood 12 mm", 8.2), ("Birch plywood 6.5 mm", 4.4)):
        row = build_bom(
            SheetPanel(stock=stock, length=1000, width=1000, grain="free")
        ).rows[0]
        assert row.mass_kg == pytest.approx(kg_m2, rel=0.01)


def test_sheet_panel_rejects_bad_inputs():
    with pytest.raises(ValueError, match="does not fit"):
        SheetPanel(length=2600, width=100)
    with pytest.raises(ValueError, match="does not fit"):
        SheetPanel(length=100, width=1300, grain="length")
    # a free-grain panel may be turned to fit
    SheetPanel(length=1240, width=2400, grain="free")
    with pytest.raises(ValueError, match="stock"):
        SheetPanel(stock="Oak 20 mm")
    with pytest.raises(ValueError, match="grain"):
        SheetPanel(grain="diagonal")


def test_purchased_part_envelopes():
    box = PurchasedPart(width=160, depth=98, height=38)
    center, dims, volume = _box(box)
    assert center == pytest.approx([0, 0, 19])
    assert dims == [38, 98, 160]
    assert volume == pytest.approx(160 * 98 * 38)
    cyl = PurchasedPart(shape="cylinder", width=18, height=60)
    center, dims, _ = _box(cyl)
    assert dims == pytest.approx([18, 18, 60])  # bounding box of an M18 x 60 body


def test_bookshelf_boards_match_their_bom_rows():
    shelf = Bookshelf(width=800, height=1200, shelves=4)
    spec = BOARDS["18x250 pine"]
    inner = 800 - 2 * spec["thickness"]
    side = SideBoard("18x250 pine", 1200, [0, 394, 788, 1182])
    _, dims, vol = _box(side)
    assert dims == [18, 250, 1200] and vol == pytest.approx(18 * 250 * 1200)
    board = ShelfBoard("18x250 pine", inner)
    _, dims, vol = _box(board)
    assert dims == [18, 250, inner]
    bom = build_bom(shelf)
    rows = {r.cut_length: r for r in bom.rows if r.stock}
    assert rows[1200.0].quantity == 2 and rows[inner].quantity == 4
    # pine 500 kg/m^3 (cadbuildr.bom.materials)
    assert rows[inner].mass_kg == pytest.approx(18 * 250 * inner * 500e-9)
    assert math.isclose(
        bom.totals()["mass_kg"],
        2 * 18 * 250 * 1200 * 500e-9 + 4 * 18 * 250 * inner * 500e-9 + 12 * 0.02,
        rel_tol=1e-6,
    )
