"""Costing (material, process, breaks, currency), roll-ups per sub-assembly,
vendor merge, procurement view, checks hook and round-trip exports."""

import csv
import io
import json
from html.parser import HTMLParser

import pytest

from cadbuildr.bom import (
    Bom,
    BomChecks,
    BomContractError,
    CurrencyError,
    OptionalDependencyError,
    PurchasedPart,
    SheetPanel,
    VendorRef,
    add_bom_line,
    attach_bom_checks,
    bom_issues,
    build_bom,
    load_schema,
    material_price,
    set_bom,
)
from cadbuildr.bom import costing
from cadbuildr.bom.examples import Bookshelf
from cadbuildr.foundation import Assembly, Extrusion, Part, Point, Rectangle, Sketch

STEEL = 7850.0  # kg/m^3, cadbuildr.bom.materials


class Block(Part):
    def __init__(self, x=10.0, y=10.0, z=10.0):
        s = Sketch(self.xy())
        self.add_operation(
            Extrusion([Rectangle.from_center_and_sides(Point(s, 0, 0), x, y)], z)
        )
        self.dims = (x, y, z)


def _plate(name, **bom):
    p = Block(100, 50, 10)
    p.name = name
    set_bom(p, procurement="make", material="steel", volume_mm3=100 * 50 * 10, **bom)
    return p


class Frame(Assembly):
    def __init__(self):
        for i in range(2):
            self.add_component(
                _plate(f"plate_{i}", process="laser", process_time_h=0.1)
            )
        screw = Block(5, 5, 20)
        screw.name = "screw"
        set_bom(
            screw,
            part_number="ISO4762-M5x20",
            procurement="buy",
            mass_kg=0.005,
            vendors=[
                VendorRef(
                    "bolts.example",
                    sku="M5X20-A2",
                    unit_cost=9.0,
                    currency="EUR",
                    pack_size=100,
                    price_breaks=[(5, 7.5), (10, 6.0)],
                    lead_time_days=3,
                )
            ],
        )
        self.add_component(screw)


class Electronics(Assembly):
    def __init__(self):
        psu = PurchasedPart(
            part_number="PSU-24V",
            vendor="power.example",
            sku="P24",
            unit_cost=40.0,
            mass_kg=0.6,
        )
        self.add_component(psu)


class Machine(BomChecks, Assembly):
    def __init__(self):
        frame = Frame()
        frame.name = "frame"
        elec = Electronics()
        elec.name = "electronics"
        self.add_component(frame)
        self.add_component(elec)
        add_bom_line(self, "Cable ties", quantity=20, unit_cost=0.05)


# --------------------------------------------------------------------------- #
# Costing
# --------------------------------------------------------------------------- #


def test_material_and_process_cost_estimates():
    bom = build_bom(Machine()).costed(
        rates={"laser": 90.0}, material_prices={"steel": 2.0}, currency="EUR", batch=2
    )
    plate = next(r for r in bom.rows if r.name == "plate")
    mass = 100 * 50 * 10 * 1e-9 * STEEL  # 0.3925 kg
    assert plate.mass_kg == pytest.approx(mass)
    assert plate.material_cost == pytest.approx(mass * 2.0)
    assert plate.process_cost == pytest.approx(90.0 * 0.1)
    assert plate.unit_cost == pytest.approx(mass * 2.0 + 9.0)
    assert plate.cost_source == "estimate"
    # bought rows keep their declared price
    screw = bom.row("iso4762-m5x20")
    assert screw.cost_source == "declared" and screw.material_cost is None
    # setup time is shared by the batch
    p = Block()
    set_bom(
        p,
        procurement="make",
        material="steel",
        mass_kg=1.0,
        process="cnc",
        process_time_h=0.5,
        setup_time_h=1.0,
    )
    row = (
        build_bom(p)
        .costed(rates={"cnc": 60}, material_prices={"steel": 0}, batch=4)
        .rows[0]
    )
    assert row.process_cost == pytest.approx(60 * 0.5 + 60 * 1.0 / 4)


def test_material_price_sources(monkeypatch):
    assert material_price("steel", {"steel": 3.0}, "EUR") == (3.0, "EUR", "custom")
    monkeypatch.setattr(costing, "_stdlib_price", lambda m: None)
    assert material_price("aluminium 6061") == (4.5, "USD", "table")
    assert material_price("unobtainium") is None
    # table prices are USD: costing in EUR needs a rate
    p = Block()
    set_bom(p, procurement="make", material="steel", mass_kg=2.0)
    with pytest.raises(CurrencyError, match="USD"):
        build_bom(p).costed(currency="EUR")
    row = build_bom(p).costed(currency="EUR", fx={"USD": 0.5}).rows[0]
    assert row.unit_cost == pytest.approx(2.0 * 1.2 * 0.5)


def test_stdlib_materials_are_used_when_installed():
    pytest.importorskip("cadbuildr.stdlib.standards")
    price, cur, source = material_price("6061-T6")
    assert (cur, source) == ("USD", "stdlib") and price > 0


def test_currency_conversion():
    p = Block()
    set_bom(p, part_number="X", procurement="buy", unit_cost=10.0, currency="USD")
    bom = build_bom(p).converted("EUR", {"USD": 0.9})
    assert (bom.rows[0].unit_cost, bom.rows[0].currency) == (9.0, "EUR")
    with pytest.raises(CurrencyError):
        build_bom(p).converted("EUR", {"GBP": 1.1})


def test_rollup_per_sub_assembly_matches_hand_totals():
    bom = build_bom(Machine())
    tree = bom.rollup_tree()
    assert tree["name"] == "machine"
    children = {c["name"]: c for c in tree["children"]}
    assert set(children) == {"frame", "electronics"}
    plate_mass = 100 * 50 * 10 * 1e-9 * STEEL
    frame = children["frame"]["totals"]
    assert frame["pieces"] == 3
    assert frame["mass_kg"] == pytest.approx(2 * plate_mass + 0.005, abs=1e-6)
    assert frame["cost"] == {
        "EUR": pytest.approx(9.0 / 100)
    }  # one screw of a pack of 100
    assert sorted(frame["unknown_cost"]) == ["plate@steel"]
    elec = children["electronics"]["totals"]
    assert (elec["mass_kg"], elec["cost"]) == (0.6, {"EUR": 40.0})
    # the root counts everything, including the assembly-level line
    total = tree["totals"]
    assert total["cost"]["EUR"] == pytest.approx(0.09 + 40.0 + 20 * 0.05)
    assert total == bom.totals()


# --------------------------------------------------------------------------- #
# Vendors and procurement
# --------------------------------------------------------------------------- #


def test_identical_items_merge_by_vendor_sku_and_keep_every_offer():
    class Kit(Assembly):
        def __init__(self):
            a, b = Block(10, 10, 10), Block(12, 10, 10)  # different geometry
            a.name, b.name = "foot_a", "foot_b"
            for part in (a, b):
                set_bom(
                    part,
                    procurement="buy",
                    vendors=[VendorRef("feet.example", sku="RF-30", unit_cost=1.0)],
                )
                self.add_component(part)
            s1, s2 = Block(), Block()
            s1.name, s2.name = "nut_1", "nut_2"
            set_bom(
                s1,
                part_number="ISO4032-M6",
                procurement="buy",
                vendors=[VendorRef("a.example", sku="A1")],
            )
            set_bom(
                s2,
                part_number="ISO4032-M6",
                procurement="buy",
                vendors=[VendorRef("b.example", sku="B1")],
            )
            self.add_component(s1)
            self.add_component(s2)

    bom = build_bom(Kit())
    assert {r.id: r.quantity for r in bom.rows} == {
        "feet-example-rf-30": 2,
        "iso4032-m6": 2,
    }
    assert [v.vendor for v in bom.row("iso4032-m6").vendors] == [
        "a.example",
        "b.example",
    ]


def test_procurement_rounds_to_packs_and_applies_price_breaks():
    bom = build_bom(Machine())
    proc = bom.procurement(builds=450)  # 450 screws: 5 packs of 100
    order = proc.vendor("bolts.example")
    line = order.lines[0]
    assert (line.need, line.packs, line.order_quantity, line.surplus) == (
        450,
        5,
        500,
        50,
    )
    assert (line.pack_cost, line.line_cost, line.price_break) == (7.5, 37.5, 5)
    assert order.lead_time_days == 3
    assert bom.procurement(builds=1).vendor("bolts.example").lines[0].pack_cost == 9.0
    assert (
        bom.procurement(builds=1000).vendor("bolts.example").lines[0].line_cost == 60.0
    )
    psu = proc.vendor("power.example").lines[0]
    assert (psu.order_quantity, psu.line_cost) == (450, 18000.0)
    assert proc.vendors[-1].vendor == "(unsourced)"  # cable ties
    assert [m["row_id"] for m in proc.made] == ["plate@steel"]
    cart = list(csv.DictReader(io.StringIO(order.to_csv())))
    assert cart[0]["sku"] == "M5X20-A2" and cart[0]["order_quantity"] == "500"
    assert "bolts.example" in proc.to_markdown()
    with pytest.raises(Exception, match="builds"):
        bom.procurement(builds=0)


def test_vendor_ref_validation():
    with pytest.raises(BomContractError):
        VendorRef("")
    with pytest.raises(BomContractError):
        VendorRef("v", pack_size=0)
    with pytest.raises(BomContractError):
        VendorRef("v", price_breaks=[(0, 1.0)])
    with pytest.raises(BomContractError, match="lead_time"):
        set_bom(Block(), vendors=[{"vendor": "v", "lead_time": 3}])


# --------------------------------------------------------------------------- #
# Checks hook
# --------------------------------------------------------------------------- #


def test_checks_hook_reports_unpriced_and_missing_data():
    m = Machine()
    issues = {i["code"]: i for i in m.check()}
    assert "plate" in issues["bom.unpriced"]["message"]
    assert "cable-ties" in issues["bom.missing_sku"]["message"]
    assert "bom.missing_material" not in issues
    # a make row without material is a warning
    p = Block()
    set_bom(p, procurement="make")
    codes = {i["code"]: i["severity"] for i in bom_issues(p)}
    assert codes["bom.missing_material"] == "warning"
    assert [i["code"] for i in bom_issues(p, codes=["bom.unpriced"])] == [
        "bom.unpriced"
    ]
    with pytest.raises(ValueError):
        bom_issues(p, codes=["bom.nope"])
    # attached report (no subclassing)
    plain = Frame()
    attach_bom_checks(plain)
    assert any(i["code"] == "bom.unpriced" for i in plain.check())


def test_mixed_currency_is_flagged():
    a, b = Block(), Block()
    a.name, b.name = "a", "b"
    set_bom(a, part_number="A", unit_cost=1.0, currency="EUR")
    set_bom(b, part_number="B", unit_cost=1.0, currency="USD")
    asm = Assembly()
    asm.add_component(a)
    asm.add_component(b)
    assert "bom.mixed_currency" in {i["code"] for i in bom_issues(asm)}


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #


def _full_bom():
    return build_bom(Machine()).costed(
        rates={"laser": 90}, material_prices={"steel": 2.0}
    )


def test_json_round_trip_and_schema():
    bom = _full_bom()
    again = Bom.from_json(bom.to_json())
    assert again.to_dict() == bom.to_dict()
    assert again.row("iso4762-m5x20").vendors[0].price_breaks == (
        (5.0, 7.5),
        (10.0, 6.0),
    )
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(bom.to_dict(), load_schema(2))
    with pytest.raises(BomContractError):
        Bom.from_dict({"schema": "cadbuildr-bom@1"})


def test_csv_round_trip():
    bom = _full_bom()
    rows = list(csv.DictReader(io.StringIO(bom.to_csv())))
    assert [r["id"] for r in rows] == [r.id for r in bom.rows]
    for parsed, row in zip(rows, bom.rows):
        assert float(parsed["quantity"]) == row.quantity
        if row.unit_cost is not None:
            assert float(parsed["unit_cost"]) == pytest.approx(row.unit_cost, rel=1e-5)
    screw = next(r for r in rows if r["id"] == "iso4762-m5x20")
    assert (screw["vendor"], screw["sku"], screw["lead_time_days"]) == (
        "bolts.example",
        "M5X20-A2",
        "3",
    )


@pytest.mark.parametrize("engine", ["builtin", "openpyxl"])
def test_xlsx_round_trip(engine, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    bom = _full_bom()
    path = tmp_path / f"bom-{engine}.xlsx"
    bom.to_xlsx(str(path), engine=engine)
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["BOM", "Cut list", "Totals", "Procurement", "Assemblies"]
    sheet = list(wb["BOM"].iter_rows(values_only=True))
    header = sheet[0]
    ids = [r[header.index("Id")] for r in sheet[1:]]
    assert ids == [r.id for r in bom.rows]
    qty = {r[header.index("Id")]: r[header.index("Qty")] for r in sheet[1:]}
    assert qty == {r.id: r.quantity for r in bom.rows}
    totals = {r[0]: r[1] for r in wb["Totals"].iter_rows(values_only=True)}
    assert totals["Cost (EUR)"] == pytest.approx(bom.totals()["cost"]["EUR"])
    asm = [r[0] for r in wb["Assemblies"].iter_rows(values_only=True)][1:]
    assert asm == ["machine", "machine/electronics", "machine/frame"]


def test_xlsx_openpyxl_engine_missing(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "openpyxl":
            raise ImportError("no openpyxl")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    data = _full_bom().to_xlsx()  # auto falls back to the builtin writer
    assert data[:2] == b"PK"
    with pytest.raises(OptionalDependencyError, match="openpyxl"):
        _full_bom().to_xlsx(engine="openpyxl")


class _Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)

    def handle_data(self, data):
        self.text.append(data)


def test_html_report_has_every_section():
    class Cabinet(Assembly):
        def __init__(self):
            for i in range(3):
                p = SheetPanel(length=720, width=560)
                p.name = f"side_{i}"
                self.add_component(p)

    bom = build_bom(Cabinet())
    sheets = bom.nest_sheets({"Birch plywood 18 mm": (2500, 1250)})
    html = bom.to_html(sheets=sheets)
    parser = _Collect()
    parser.feed(html)
    text = " ".join(parser.text)
    for heading in (
        "Bill of materials",
        "Roll-up per assembly",
        "Procurement",
        "Panel list",
        "Sheet nesting",
        "Checks",
    ):
        assert heading in text
    assert parser.tags.count("svg") == len(sheets.sheets) == 1
    shelf = build_bom(Bookshelf())
    html = shelf.to_html(nesting=shelf.nest({"18x250 pine board": [2000, 2400]}))
    assert "Bar nesting" in html and "bom.missing_sku" in html


def test_markdown_and_export_dispatch(tmp_path):
    bom = _full_bom()
    md = bom.export("md")
    assert "| iso4762-m5x20 |" in md and "Cost:" in md
    assert bom.export("html", str(tmp_path / "bom.html")).startswith("<!doctype html>")
    assert (tmp_path / "bom.html").exists()


def test_pdf_export(tmp_path):
    pytest.importorskip("fpdf")
    data = _full_bom().to_pdf(str(tmp_path / "bom.pdf"))
    assert data[:5] == b"%PDF-" and (tmp_path / "bom.pdf").stat().st_size == len(data)


def test_pdf_export_without_fpdf(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "fpdf":
            raise ImportError("no fpdf")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(OptionalDependencyError, match="fpdf2"):
        _full_bom().export("pdf")
