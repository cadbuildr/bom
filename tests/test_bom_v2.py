"""cadbuildr-bom@2: the common BOM contract, exports, rollups, stock, pricing."""

import io
import json
import zipfile

import pytest
from cadbuildr.foundation.materials import MATERIAL_LIBRARY

from cadbuildr.bom import (
    BomContractError,
    BomInfo,
    CutTooLongError,
    Price,
    PriceBook,
    PurchasedPart,
    UnknownExportFormatError,
    UnknownVendorError,
    VendorRef,
    add_bom_line,
    bom_lines_of,
    build_bom,
    density_of,
    extract_bom,
    nest_cuts,
    register_producer,
    set_bom,
    unregister_producer,
)
from cadbuildr.bom.examples import Bookshelf
from cadbuildr.foundation import Assembly, Extrusion, Part, Point, Rectangle, Sketch
from cadbuildr.foundation.dag_utils import show_dag
from cadbuildr.foundation.library import Num, part


class Block(Part):
    def __init__(self, x: float = 10.0, y: float = 10.0, z: float = 10.0):
        sketch = Sketch(self.xy())
        self.add_operation(
            Extrusion([Rectangle.from_center_and_sides(Point(sketch, 0, 0), x, y)], z)
        )


@part(
    category="Test/Bars",
    name="Templated bar",
    bom={
        "part_number": "BAR-{size}x{length:g}",
        "material": "aluminium",
        "procurement": "buy",
    },
)
class TemplatedBar(Part):
    def __init__(self, size: str = "20", length: Num(min=1, max=1000) = 100):
        sketch = Sketch(self.xy())
        s = float(size)
        self.add_operation(
            Extrusion(
                [Rectangle.from_center_and_sides(Point(sketch, 0, 0), s, s)],
                float(length),
            )
        )


class SelfDescribing(Part):
    def __init__(self, broken: bool = False):
        self.broken = broken
        sketch = Sketch(self.xy())
        self.add_operation(
            Extrusion([Rectangle.from_center_and_sides(Point(sketch, 0, 0), 5, 5)], 5)
        )

    def __bom__(self):
        if self.broken:
            return {"partnumber": "typo"}
        return BomInfo(
            part_number="SELF-1", mass_kg=0.25, unit_cost=2.0, currency="EUR"
        )


def _rows(bom):
    return {r.id: r for r in bom.rows}


# --------------------------------------------------------------------------- #
# Contract sources and grouping
# --------------------------------------------------------------------------- #


def test_geometry_only_rows_keep_v1_ids_and_quantities():
    class Stack(Assembly):
        def __init__(self):
            for _ in range(3):
                self.add_component(Block())
            self.add_component(Block(z=20))

    v1 = extract_bom(Stack())
    v2 = build_bom(Stack())
    assert sorted(i["id"] for i in v1["items"]) == sorted(r.id for r in v2.rows)
    assert sorted(r.quantity for r in v2.rows) == [1, 3]
    assert v2.total_part_count == 4
    data = v2.to_dict()
    assert data["schema"] == "cadbuildr-bom@2"
    assert data["unique_part_count"] == 2
    assert all(item["sources"][0] == "geometry" for item in data["items"])


def test_part_number_groups_across_geometry():
    class Pair(Assembly):
        def __init__(self):
            self.add_component(set_bom(Block(z=10), part_number="PN-7"))
            self.add_component(set_bom(Block(z=12), part_number="PN-7"))

    bom = build_bom(Pair())
    assert [(r.id, r.quantity) for r in bom.rows] == [("pn-7", 2)]


def test_decorator_template_fills_from_inputs_and_library_metadata():
    class Rack(Assembly):
        def __init__(self):
            self.add_component(TemplatedBar(size="20", length=250))
            self.add_component(TemplatedBar(size="20", length=250))

    row = build_bom(Rack()).rows[0]
    assert row.part_number == "BAR-20x250"
    assert row.material == "aluminium"
    assert row.category == "Test/Bars"
    assert row.library["item"].endswith(":TemplatedBar")
    assert row.library["inputs"]["length"] == 250
    assert row.sources == ("geometry", "library", "decorator")
    assert row.quantity == 2


def test_method_and_explicit_sources_merge_in_order():
    p = SelfDescribing()
    set_bom(p, designation="Overridden name", unit_cost=3.0)
    row = build_bom(p).rows[0]
    assert row.part_number == "SELF-1"
    assert row.designation == "Overridden name"
    assert row.unit_cost == 3.0  # explicit beats __bom__
    assert row.mass_kg == 0.25 and row.mass_source == "declared"
    assert row.sources[-2:] == ("method", "explicit")


def test_broken_bom_method_fails_loudly_with_the_component_name():
    with pytest.raises(
        BomContractError, match=r"SelfDescribing.__bom__\(\).*partnumber"
    ):
        build_bom(SelfDescribing(broken=True))


def test_bom_info_validates_fields():
    with pytest.raises(BomContractError, match="procurement"):
        BomInfo(procurement="steal")
    with pytest.raises(BomContractError, match="unit"):
        BomInfo(unit="parsecs")
    with pytest.raises(BomContractError, match="cut_length"):
        BomInfo(cut_length=-1)
    with pytest.raises(BomContractError, match="unknown BOM field"):
        set_bom(Block(), partnumber="x")


def test_registered_producer_by_class():
    class Widget(Block):
        pass

    register_producer(
        Widget, lambda c, lib: {"part_number": "W-1", "procurement": "buy"}
    )
    try:
        row = build_bom(Widget()).rows[0]
        assert row.part_number == "W-1" and row.sources[-1] == "producer"
    finally:
        unregister_producer(Widget)


def test_exclude_and_purchased_assembly_as_one_line():
    class MotorUnit(Assembly):
        def __init__(self):
            self.add_component(Block())
            self.add_component(Block(z=30))

    class Machine(Assembly):
        def __init__(self):
            self.add_component(
                set_bom(MotorUnit(), part_number="MOTOR-UNIT", explode=False)
            )
            self.add_component(set_bom(Block(x=99), exclude=True))
            self.add_component(Block(x=50))

    bom = build_bom(Machine())
    ids = [r.id for r in bom.rows]
    assert "motor-unit" in ids and len(ids) == 2
    exploded = build_bom(Machine(), explode_purchased=True)
    assert len(exploded.rows) == 3


def test_bom_lines_count_once_per_assembly_instance():
    class Drawer(Assembly):
        def __init__(self):
            self.add_component(Block())
            add_bom_line(self, "Drawer pull", part_number="PULL-96", quantity=1)
            add_bom_line(self, "Wood glue", quantity=5, unit="ml", unit_cost=0.02)

    class Dresser(Assembly):
        def __init__(self):
            for _ in range(3):
                self.add_component(Drawer())

    bom = build_bom(Dresser())
    rows = _rows(bom)
    assert rows["pull-96"].quantity == 3
    assert rows["wood-glue"].quantity == 15 and rows["wood-glue"].unit == "ml"
    assert rows["wood-glue"].total_cost == pytest.approx(0.3)
    assert len(rows["pull-96"].where_used) == 3
    assert len(bom_lines_of(Drawer())) == 2
    with pytest.raises(BomContractError, match="expected an Assembly"):
        add_bom_line(Block(), "glue")


def test_reference_designators_accumulate():
    class Board(Assembly):
        def __init__(self):
            for i in range(3):
                self.add_component(
                    set_bom(Block(), part_number="R-10K", ref=f"R{i + 1}")
                )

    row = build_bom(Board()).rows[0]
    assert row.refs == ("R1", "R2", "R3")


def test_geometry_hash_ignores_library_source(monkeypatch):
    first = build_bom(TemplatedBar(size="20", length=10)).rows[0].geometry_hash
    from cadbuildr.foundation.library import sources

    monkeypatch.setattr(sources, "source_string", lambda root: "local /elsewhere dirty")
    second = build_bom(TemplatedBar(size="20", length=10)).rows[0].geometry_hash
    assert first and first == second


# --------------------------------------------------------------------------- #
# Mass, rollups
# --------------------------------------------------------------------------- #


def test_mass_from_volume_and_density():
    assert density_of("Stainless steel A2") == 8000.0
    assert density_of("steel 8.8") == 7850.0
    assert density_of("unobtainium") is None
    # The density is the materials-library record, not a table of this package.
    assert density_of("S235") == MATERIAL_LIBRARY["s235"].density
    p = set_bom(Block(), volume_mm3=1e6, material="aluminium")
    row = build_bom(p).rows[0]
    assert row.mass_kg == pytest.approx(2.7)
    assert row.mass_source == "computed"


def test_rollups_by_category_and_assembly():
    bom = build_bom(Bookshelf(width=600, height=900, shelves=3))
    totals = bom.totals()
    assert totals["unknown_mass"] == ["wood-glue-pva"]
    assert totals["mass_kg"] > 5
    by_cat = bom.rollup("procurement")
    assert set(by_cat) == {"buy", "stock"}
    assert by_cat["stock"]["pieces"] == 5
    assert set(bom.rollup("top_category")) == {
        "Consumables",
        "Hardware",
        "Uncategorized",
    }
    assert bom.filter(procurement="stock").totals()["lines"] == 2


# --------------------------------------------------------------------------- #
# Cut list and nesting
# --------------------------------------------------------------------------- #


def test_bookshelf_builds_a_dag_and_a_cut_list():
    shelf = Bookshelf(width=800, height=1200, shelves=4)
    show_dag(shelf)
    issues = shelf.check()
    # Interfaces mate cleanly; what remains are the BOM data checks.
    assert all(i["code"].startswith("bom.") for i in issues), issues
    assert not [i for i in issues if i["severity"] == "error"]
    bom = build_bom(shelf)
    cuts = {(c.length, c.quantity) for c in bom.cut_list()}
    assert cuts == {(1200.0, 2), (764.0, 4)}
    plan = bom.nest({"18x250 pine board": [2000, 2400]}, kerf=3)
    summary = plan.by_stock()["18x250 pine board"]
    assert sum(summary["bars"].values()) == 3
    assert all(bar.used <= bar.length + 3 for bar in plan.bars)


def test_nest_cuts_first_fit_decreasing_and_shrink():
    bars = nest_cuts(
        [(600, "a"), (600, "b"), (300, "c"), (250, "d")], [1000, 2000], kerf=5
    )
    assert len(bars) == 1
    assert bars[0].length == 2000  # 1750 + 4 kerfs does not fit 1000
    bars = nest_cuts([(400, "a"), (400, "b")], [500, 1000], kerf=5)
    assert [b.length for b in bars] == [1000]
    bars = nest_cuts([(450, "a")], [500, 1000], kerf=5, trim=10)
    assert [b.length for b in bars] == [500]


def test_nest_cuts_too_long_names_the_piece():
    with pytest.raises(CutTooLongError, match="leg.*1200 mm"):
        nest_cuts([(1500, "leg")], [1000, 1200], stock="pine")
    with pytest.raises(KeyError, match="no stock length"):
        build_bom(Bookshelf()).nest({"oak": 2000})


# --------------------------------------------------------------------------- #
# Pricing and links
# --------------------------------------------------------------------------- #


def test_price_book_each_per_metre_and_csv():
    book = PriceBook.from_csv(
        "key,unit_cost,per,vendor,sku\n"
        "18x250 pine board,6.5,m,Timber yard,PINE-18-250\n"
        "BRACKET-L-40x40,0.8,each,,\n"
    )
    bom = build_bom(Bookshelf(width=800, height=1200, shelves=4)).priced(book)
    rows = _rows(bom)
    assert rows["18x250-pine-board-l1200"].unit_cost == pytest.approx(6.5 * 1.2)
    assert rows["bracket-l-40x40"].total_cost == pytest.approx(0.8 * 12)
    assert rows["18x250-pine-board-l764"].vendors[0].sku == "PINE-18-250"
    cost = bom.totals()["cost"]["EUR"]
    assert cost == pytest.approx(6.5 * (2 * 1.2 + 4 * 0.764) + 9.6)


def test_vendor_unit_cost_and_pack_size_give_piece_cost():
    p = set_bom(
        Block(),
        part_number="SCREW-BOX",
        vendors=[
            VendorRef("shop", "S1", unit_cost=10.0, currency="EUR", pack_size=100)
        ],
    )
    row = build_bom(p).rows[0]
    assert row.unit_cost == pytest.approx(0.1)


def test_search_links_never_touch_made_parts():
    p = set_bom(Block(), part_number="PN 1/2", procurement="buy")
    row = build_bom(p).with_links("misumi").rows[0]
    assert row.vendors[0].url.endswith("Keyword=PN+1%2F2")
    made = build_bom(set_bom(Block(), procurement="make")).with_links("misumi").rows[0]
    assert made.vendors == ()
    with pytest.raises(UnknownVendorError):
        build_bom(Block()).with_links("nowhere")
    with pytest.raises(ValueError):
        Price(1.0, per="parsec")


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #


def test_exports_csv_markdown_json_xlsx(tmp_path):
    bom = build_bom(Bookshelf(width=600, height=900, shelves=3))
    csv_text = bom.export("csv")
    assert csv_text.splitlines()[0].startswith("id,quantity,unit")
    md = bom.export("md")
    assert md.startswith("## Bill of materials: bookshelf")
    assert "| 18x250-pine-board-l900 | 2 |" in md
    data = json.loads(bom.export("json"))
    assert data["schema"] == "cadbuildr-bom@2"
    path = tmp_path / "bom.xlsx"
    blob = bom.export("xlsx", str(path))
    assert path.read_bytes() == blob
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = set(z.namelist())
        assert {
            "xl/workbook.xml",
            "xl/worksheets/sheet1.xml",
            "xl/worksheets/sheet2.xml",
        } <= names
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
        assert "bracket-l-40x40" in sheet
        assert "18x250 pine board" in z.read("xl/worksheets/sheet2.xml").decode()
    with pytest.raises(UnknownExportFormatError):
        bom.export("docx")


def test_bom_v2_validates_against_published_schema():
    jsonschema = pytest.importorskip("jsonschema")
    from cadbuildr.bom import load_schema

    schema = load_schema(2)
    jsonschema.validate(build_bom(Bookshelf()).to_dict(), schema)
    jsonschema.validate(
        build_bom(PurchasedPart(vendor="shop", sku="S", unit_cost=3)).to_dict(), schema
    )


# --------------------------------------------------------------------------- #
# Library items
# --------------------------------------------------------------------------- #


def test_purchased_part_envelope_and_bom():
    p = PurchasedPart(
        part_number="PSU-24",
        shape="cylinder",
        width=18,
        height=60,
        vendor="shop",
        sku="X1",
        unit_cost=12.5,
        mass_kg=0.05,
    )
    show_dag(p)
    assert {a.name.value for a in p.anchors} == {"bottom", "top", "center"}
    row = build_bom(p).rows[0]
    assert (row.part_number, row.unit_cost, row.mass_kg, row.material) == (
        "PSU-24",
        12.5,
        0.05,
        None,
    )
    assert row.vendors[0].sku == "X1"
    with pytest.raises(ValueError, match="part_number"):
        PurchasedPart(part_number=" ")
    with pytest.raises(ValueError, match="height"):
        PurchasedPart(height=0)


def test_manifest_lists_bom_items():
    from cadbuildr.foundation.library import get_manifest

    errors = []
    manifest = get_manifest("cadbuildr.bom", errors=errors)
    assert errors == []
    ids = {i["id"]: i for i in manifest["items"]}
    assert {"bom:PurchasedPart", "bom:add_bom_line", "bom:Bookshelf"} <= set(ids)
    assert ids["bom:add_bom_line"]["kind"] == "operation"
    assert manifest["toolbar"]["tab"] == "BOM"
    listed = {i for s in manifest["toolbar"]["sections"] for i in s["items"]}
    assert listed == set(ids)
    configs = [c["name"] for c in ids["bom:PurchasedPart"]["configurations"]]
    assert "Inductive sensor M18" in configs


def test_color_settings_size_and_files_round_trip():
    import jsonschema

    from cadbuildr.bom import BomContractError, BomInfo, load_schema
    from cadbuildr.bom.bom import Bom, BomRow

    info = BomInfo(color="white", settings={"infill": "15 %", "walls": 3})
    merged = info.merged(BomInfo(settings={"walls": 4}))
    assert merged.color == "white" and merged.settings == {"infill": "15 %", "walls": 4}
    with pytest.raises(BomContractError):
        BomInfo(settings={"walls": [1, 2]})
    row = BomRow(
        id="a",
        name="a",
        quantity=1,
        color="white",
        settings={"walls": 3},
        size=(1.0, 2.0, 3.0),
        files=("a.stl",),
    )
    doc = Bom("root", [row], total_part_count=1).to_dict()
    jsonschema.validate(doc, load_schema(2))
    again = Bom.from_dict(doc).rows[0]
    assert (again.color, again.settings, again.size, again.files) == (
        "white",
        {"walls": 3},
        (1.0, 2.0, 3.0),
        ("a.stl",),
    )


def test_one_shop_page_is_one_vendor():
    part = BomInfo(
        vendors=(
            VendorRef("Shop (old list)", url="https://a.test/1", sku="S1", pack_size=8),
        )
    )
    line = part.merged(
        BomInfo(vendors=(VendorRef("Shop", url="https://a.test/1", unit_cost=2.0),))
    )
    assert [(v.vendor, v.sku, v.pack_size, v.unit_cost) for v in line.vendors] == [
        ("Shop", "S1", 8, 2.0)
    ]
    other = line.merged(BomInfo(vendors=(VendorRef("Else", url="https://b.test"),)))
    assert [v.vendor for v in other.vendors] == ["Shop", "Else"]
