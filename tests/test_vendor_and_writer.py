"""Unit tests for cadbuildr.bom.vendor and cadbuildr.bom.writer."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from cadbuildr.bom import VendorCatalog, VendorRow, normalize_sku, write_bom_csv
from cadbuildr.bom.writer import ASME_Y14_34_COLUMNS


SAMPLE_CATALOG_CSV = (
    "\ufeffpart_number,component,family,category,source_url,status,level,notes,extra_col\n"
    "SS-400-6,Swagelok 1/4 in. tube union,tube_union,Fluids/Tube Fittings,"
    "https://example.com/ss-400-6,modeled,V1,6.35 mm OD 316 SS,foo\n"
    "SS-600-9,Swagelok 3/8 in. 90-deg elbow,tube_elbow_tee,Fluids/Tube Fittings,"
    "https://example.com/ss-600-9,modeled,V1,9.525 mm OD 316 SS,bar\n"
    "SS-810-3,Swagelok 1/2 in. union tee,tube_elbow_tee,Fluids/Tube Fittings,"
    "https://example.com/ss-810-3,planned,V2,12.70 mm OD 316 SS,baz\n"
    ",,,,,,,,\n"
    "SS-42GS4,Swagelok 1/4 in. ball valve,ball_valve_40g,Fluids/Valves,"
    "https://example.com/ss-42gs4,modeled,V1,Cv 0.60,qux\n"
)


class TestNormalizeSku:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("SS-400-6", "SS4006"),
            ("ss_400_6", "SS4006"),
            ("  ss 400.6 / ", "SS4006"),
            ("20-2020", "202020"),
            ("M3x12", "M3X12"),
            ("", ""),
            ("---", ""),
        ],
    )
    def test_variants(self, raw: str, expected: str) -> None:
        assert normalize_sku(raw) == expected


class TestVendorCatalog:
    @pytest.fixture()
    def catalog(self, tmp_path: Path) -> VendorCatalog:
        csv_file = tmp_path / "CATALOG.csv"
        csv_file.write_text(SAMPLE_CATALOG_CSV, encoding="utf-8")
        return VendorCatalog.from_csv(csv_file, vendor="Swagelok")

    def test_loads_rows_and_keys(self, catalog: VendorCatalog) -> None:
        assert len(catalog) == 4
        assert catalog.keys() == ["SS-400-6", "SS-600-9", "SS-810-3", "SS-42GS4"]
        assert [r.part_number for r in catalog] == catalog.keys()

    def test_get_is_case_and_separator_insensitive(self, catalog: VendorCatalog) -> None:
        row = catalog.get("SS-400-6")
        assert isinstance(row, VendorRow)
        assert row.part_number == "SS-400-6"
        assert row.component == "Swagelok 1/4 in. tube union"
        assert row.family == "tube_union"
        assert row.category == "Fluids/Tube Fittings"
        assert row.source_url == "https://example.com/ss-400-6"
        assert row.status == "modeled"
        assert row.level == "V1"
        assert row.notes == "6.35 mm OD 316 SS"
        assert row.raw["extra_col"] == "foo"
        assert row.normalized_sku == "SS4006"
        assert row.is_modeled is True

        assert catalog.get("ss-400-6") == row
        assert catalog.get("ss_400_6") == row
        assert catalog.get("SS 400 6") == row
        assert catalog.get("ss4006") == row
        assert "ss_400_6" in catalog
        assert "UNKNOWN" not in catalog
        assert 123 not in catalog  # type: ignore[operator]
        assert catalog.get("UNKNOWN") is None
        assert catalog["ss_400_6"] == row
        with pytest.raises(KeyError):
            _ = catalog["UNKNOWN"]

    def test_by_family(self, catalog: VendorCatalog) -> None:
        elbows = catalog.by_family("TUBE_ELBOW_TEE")
        assert [r.part_number for r in elbows] == ["SS-600-9", "SS-810-3"]
        assert catalog.by_family("nonexistent") == []

    def test_modeled(self, catalog: VendorCatalog) -> None:
        modeled = catalog.modeled()
        assert [r.part_number for r in modeled] == ["SS-400-6", "SS-600-9", "SS-42GS4"]
        assert all(r.is_modeled for r in modeled)

    def test_bom_row(self, catalog: VendorCatalog) -> None:
        bom = catalog.bom_row("ss_400_6", qty=4, material="316 SS")
        assert bom == {
            "part_number": "SS-400-6",
            "description": "Swagelok 1/4 in. tube union",
            "quantity": 4,
            "unit": "ea",
            "make": "buy",
            "category": "Fluids/Tube Fittings",
            "family": "tube_union",
            "vendor": "Swagelok",
            "vendor_part_number": "SS-400-6",
            "source_url": "https://example.com/ss-400-6",
            "notes": "6.35 mm OD 316 SS",
            "material": "316 SS",
        }

        override = catalog.bom_row("SS-42GS4", qty=2, vendor="Distributor", notes="Panel mounted")
        assert override["vendor"] == "Distributor"
        assert override["notes"] == "Panel mounted"

        with pytest.raises(KeyError):
            catalog.bom_row("NO-SUCH-PART")


class TestWriteBomCsv:
    def test_standard_asme_columns_deterministic_sort_and_utf8_lf(self, tmp_path: Path) -> None:
        rows = [
            {
                "part_number": "PN-200",
                "description": "Bracket, 90° bend, ø6 mm",
                "quantity": 2,
                "unit": "ea",
                "make": "make",
                "material": "5052 Al",
                "notes": None,
            },
            {
                "part_number": "PN-100",
                "description": "Socket head cap screw M3x10",
                "quantity": 8,
                "unit": "ea",
                "make": "buy",
                "standard": "ISO 4762",
                "vendor": "McMaster-Carr",
                "vendor_part_number": "91292A113",
            },
            {
                "part_number": "",
                "description": "Hook-and-loop strap",
                "quantity": 2,
                "unit": "ea",
                "make": "buy",
            },
        ]
        out_path = tmp_path / "nested" / "bom.csv"
        text = write_bom_csv(rows, out_path)

        # Input dicts must not be mutated.
        assert "find_number" not in rows[0]

        raw_bytes = out_path.read_bytes()
        assert b"\r\n" not in raw_bytes
        assert raw_bytes.decode("utf-8") == text
        assert "90° bend, ø6 mm" in text

        parsed = list(csv.DictReader(text.splitlines()))
        assert list(parsed[0].keys()) == list(ASME_Y14_34_COLUMNS)
        # buy (with PN first, then blank PN), then make
        assert [(r["find_number"], r["part_number"], r["make"]) for r in parsed] == [
            ("1", "PN-100", "buy"),
            ("2", "", "buy"),
            ("3", "PN-200", "make"),
        ]
        assert parsed[2]["notes"] == ""

    def test_preserves_explicit_find_numbers(self, tmp_path: Path) -> None:
        rows = [
            {"find_number": 20, "part_number": "A-1", "description": "Second", "quantity": 1},
            {"find_number": 5, "part_number": "Z-9", "description": "First", "quantity": 3},
        ]
        out_path = tmp_path / "bom.csv"
        text = write_bom_csv(rows, out_path)
        parsed = list(csv.DictReader(text.splitlines()))
        assert [(r["find_number"], r["part_number"]) for r in parsed] == [
            ("5", "Z-9"),
            ("20", "A-1"),
        ]

    def test_custom_columns_and_vendor_catalog_roundtrip(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "CATALOG.csv"
        csv_file.write_text(SAMPLE_CATALOG_CSV, encoding="utf-8")
        cat = VendorCatalog.from_csv(csv_file, vendor="Swagelok")

        bom_rows = [
            cat.bom_row("SS-600-9", qty=2),
            cat.bom_row("SS-400-6", qty=4),
        ]
        cols = ["find_number", "part_number", "description", "quantity", "vendor", "source_url"]
        out_path = tmp_path / "project_bom.csv"
        text = write_bom_csv(bom_rows, out_path, columns=cols)

        parsed = list(csv.DictReader(text.splitlines()))
        assert list(parsed[0].keys()) == cols
        assert [(r["find_number"], r["part_number"], r["quantity"], r["vendor"]) for r in parsed] == [
            ("1", "SS-400-6", "4", "Swagelok"),
            ("2", "SS-600-9", "2", "Swagelok"),
        ]
