import csv
import io
import json

import pytest

from cadbuildr.bom import VendorRef
from cadbuildr.bom.carts import (
    BuyItem,
    digikey_fastadd_urls,
    purchase_plan,
    read_have_csv,
    vendor_kind,
    write_carts,
)


def _items():
    return [
        BuyItem(
            "OD-0901",
            "LED 5 mm red",
            2,
            VendorRef(
                "Digi-Key",
                sku="754-1264-ND",
                pack_size=50,
                unit_cost=4.5,
                currency="USD",
            ),
            manufacturer="Kingbright",
            mpn="WP7113ID",
        ),
        BuyItem(
            "OD-0902",
            "Servo STS3215",
            14,
            VendorRef(
                "Feetech store",
                url="https://example.com/sts3215",
                unit_cost=13.9,
                currency="USD",
            ),
        ),
        BuyItem(
            "OD-0903",
            "Resistor 220R",
            3,
            VendorRef(
                "Mouser",
                sku="603-CFR-25JB-52-220R",
                pack_size=1,
                unit_cost=0.1,
                currency="USD",
                price_breaks=((10, 0.05),),
            ),
        ),
        BuyItem(
            "OD-0904",
            "M3x8 screw",
            40,
            VendorRef(
                "AliExpress",
                url="https://example.com/m3",
                pack_size=100,
                unit_cost=3.2,
                currency="USD",
            ),
        ),
    ]


def test_pack_rounding_and_vendor_grouping():
    plan = purchase_plan(_items())
    led = plan.procurement.vendor("Digi-Key").lines[0]
    assert (led.need, led.packs, led.order_quantity, led.surplus) == (2, 1, 50, 48)
    assert plan.procurement.vendor("Feetech store").cost == {
        "USD": pytest.approx(194.6)
    }
    assert sorted(v.vendor for v in plan.vendors) == [
        "AliExpress",
        "Digi-Key",
        "Feetech store",
        "Mouser",
    ]


def test_have_subtracts_and_covers():
    plan = purchase_plan(_items(), builds=2, have={"OD-0904": 100, "OD-0902": 10})
    assert [c["row_id"] for c in plan.covered] == ["OD-0904"]
    servo = plan.procurement.vendor("Feetech store").lines[0]
    assert servo.need == 18 and servo.order_quantity == 18
    with pytest.raises(KeyError):
        purchase_plan(_items(), have={"nope": 1})


def test_vendor_kind():
    assert [
        vendor_kind(v)
        for v in (
            "Digi-Key",
            "DigiKey US",
            "Mouser Electronics",
            "Amazon.com",
            "AliExpress",
            "Feetech",
        )
    ] == ["digikey", "digikey", "mouser", "amazon", "aliexpress", "other"]


def test_write_carts_files_and_formats(tmp_path):
    plan = purchase_plan(_items())
    files = write_carts(plan, tmp_path)
    assert {
        "bom_by_vendor.csv",
        "have.csv",
        "order.html",
        "digikey.csv",
        "digikey_cart_links.txt",
        "mouser.csv",
        "links_feetech_store.md",
        "links_feetech_store.csv",
        "links_aliexpress.md",
    } <= set(files)
    dk = list(csv.DictReader(io.StringIO((tmp_path / "digikey.csv").read_text())))
    assert dk[0]["Digi-Key Part Number"] == "754-1264-ND" and dk[0]["Quantity"] == "50"
    assert (
        dk[0]["Manufacturer Part Number"] == "WP7113ID"
        and dk[0]["Customer Reference"] == "OD-0901"
    )
    mo = list(csv.DictReader(io.StringIO((tmp_path / "mouser.csv").read_text())))
    assert (
        mo[0]["Mouser Part Number"] == "603-CFR-25JB-52-220R"
        and mo[0]["Quantity"] == "3"
    )
    md = (tmp_path / "links_aliexpress.md").read_text()
    assert (
        "- [ ] 1 × pack of 100 **M3x8 screw**" in md and "https://example.com/m3" in md
    )
    html = (tmp_path / "order.html").read_text()
    data = json.loads(html.split("const D=")[1].split(";\n")[0])
    assert {d["id"] for d in data} == {"OD-0901", "OD-0902", "OD-0903", "OD-0904"}


def test_have_csv_roundtrip(tmp_path):
    write_carts(purchase_plan(_items()), tmp_path)
    rows = list(csv.DictReader(open(tmp_path / "have.csv")))
    rows[0]["have"] = "5"
    with open(tmp_path / "have.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert read_have_csv(tmp_path / "have.csv") == {rows[0]["id"]: 5.0}


def test_digikey_fastadd_split():
    items = [
        BuyItem(
            f"X-{i:03d}", f"part {i}", 1, VendorRef("Digi-Key", sku=f"SKU-{i:05d}-ND")
        )
        for i in range(80)
    ]
    urls = digikey_fastadd_urls(
        purchase_plan(items).procurement.vendor("Digi-Key"), max_len=600
    )
    assert len(urls) > 1 and all(len(u) <= 600 for u in urls)
    assert urls[0].startswith(
        "https://www.digikey.com/classic/ordering/fastadd.aspx?newcart=true&part1=SKU-00000-ND&qty1=1"
    )
    assert sum(u.count("&part") for u in urls) == 80


def test_works_with_a_foundation_bom():
    from cadbuildr.bom.examples import Bookshelf
    from cadbuildr.bom import build_bom

    plan = purchase_plan(build_bom(Bookshelf()))
    assert plan.builds == 1
