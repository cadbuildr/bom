"""BOM exports: CSV, Markdown, JSON and XLSX (no third-party dependency).

The XLSX writer emits a minimal Office Open XML workbook (inline strings,
numbers as numbers) with three sheets: ``BOM``, ``Cut list`` and
``Totals`` — enough for Excel, LibreOffice and Google Sheets.
"""

from __future__ import annotations

import csv
import io
import zipfile
from typing import Any, List, Optional, Sequence, Union
from xml.sax.saxutils import escape

from .contract import BomError

__all__ = [
    "DEFAULT_COLUMNS",
    "FORMATS",
    "UnknownExportFormatError",
    "export",
    "to_csv",
    "to_markdown",
    "to_xlsx",
]

DEFAULT_COLUMNS = (
    "id",
    "quantity",
    "unit",
    "part_number",
    "designation",
    "category",
    "standard",
    "procurement",
    "material",
    "stock",
    "cut_length",
    "mass_kg",
    "total_mass_kg",
    "unit_cost",
    "total_cost",
    "currency",
    "vendor",
    "url",
    "example_path",
)

_HEADERS = {
    "id": "Id",
    "name": "Name",
    "quantity": "Qty",
    "unit": "Unit",
    "part_number": "Part #",
    "designation": "Designation",
    "description": "Description",
    "category": "Category",
    "standard": "Standard",
    "procurement": "Make/Buy",
    "material": "Material",
    "finish": "Finish",
    "stock": "Stock",
    "cut_length": "Cut length (mm)",
    "mass_kg": "Mass (kg)",
    "total_mass_kg": "Total mass (kg)",
    "unit_cost": "Unit cost",
    "total_cost": "Total cost",
    "currency": "Currency",
    "vendor": "Vendor",
    "sku": "SKU",
    "url": "Link",
    "refs": "Refs",
    "example_path": "Example path",
    "geometry_hash": "Geometry hash",
}


class UnknownExportFormatError(BomError, ValueError):
    """``export(bom, fmt)`` with a format that does not exist."""


def _cell(row: Any, column: str) -> Any:
    if column in ("vendor", "sku", "url"):
        if not row.vendors:
            return None
        v = row.vendors[0]
        return {"vendor": v.vendor, "sku": v.sku, "url": v.url}[column]
    if column == "refs":
        return " ".join(row.refs) or None
    if not hasattr(row, column):
        raise KeyError(f"unknown BOM column {column!r}; known: {sorted(_HEADERS)}")
    return getattr(row, column)


def _columns(bom: Any, columns: Optional[Sequence[str]]) -> List[str]:
    if columns:
        return list(columns)
    # Drop default columns no row fills (a pure-geometry BOM stays narrow).
    return [
        c
        for c in DEFAULT_COLUMNS
        if c in ("id", "quantity")
        or any(_cell(r, c) not in (None, "") for r in bom.rows)
    ]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def to_csv(bom: Any, columns: Optional[Sequence[str]] = None) -> str:
    cols = _columns(bom, columns)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(cols)
    for row in bom.rows:
        writer.writerow([_text(_cell(row, c)) for c in cols])
    return buffer.getvalue()


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(
    bom: Any, columns: Optional[Sequence[str]] = None, *, totals: bool = True
) -> str:
    cols = _columns(bom, columns)
    lines = [
        f"## Bill of materials: {bom.root}",
        "",
        "| " + " | ".join(_HEADERS.get(c, c) for c in cols) + " |",
        "|"
        + "|".join(
            (
                "---:"
                if c
                in (
                    "quantity",
                    "cut_length",
                    "mass_kg",
                    "total_mass_kg",
                    "unit_cost",
                    "total_cost",
                )
                else "---"
            )
            for c in cols
        )
        + "|",
    ]
    for row in bom.rows:
        cells = []
        for c in cols:
            value = _cell(row, c)
            if c == "url" and value:
                cells.append(f"[link]({value})")
            else:
                cells.append(_md_escape(_text(value)))
        lines.append("| " + " | ".join(cells) + " |")
    if totals:
        t = bom.totals()
        lines += ["", f"**{t['lines']} lines, {t['pieces']:g} pieces.**"]
        mass = f"Mass: {t['mass_kg']:.3f} kg"
        if t["unknown_mass"]:
            mass += f" (+ {len(t['unknown_mass'])} line(s) of unknown mass)"
        lines.append(mass)
        if t["cost"]:
            cost = ", ".join(f"{v:.2f} {k}" for k, v in t["cost"].items())
            if t["unknown_cost"]:
                cost += f" (+ {len(t['unknown_cost'])} unpriced line(s))"
            lines.append(f"Cost: {cost}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #


def _col_name(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        name = chr(65 + rem) + name
    return name


def _sheet_xml(rows: List[List[Any]]) -> str:
    out = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>',
    ]
    for r, values in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(values):
            ref = f"{_col_name(c)}{r}"
            if value is None or value == "":
                continue
            if isinstance(value, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
            elif isinstance(value, (int, float)):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(
                    f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'
                )
        out.append(f'<row r="{r}">{"".join(cells)}</row>')
    out.append("</sheetData></worksheet>")
    return "".join(out)


def to_xlsx(bom: Any, path: Optional[str] = None) -> bytes:
    """The BOM as an .xlsx workbook (bytes; also written to ``path`` if given)."""
    cols = _columns(bom, None)
    sheets = []
    sheets.append(
        (
            "BOM",
            [[_HEADERS.get(c, c) for c in cols]]
            + [[_cell(r, c) for c in cols] for r in bom.rows],
        )
    )
    cut = bom.cut_list()
    sheets.append(
        (
            "Cut list",
            [["Stock", "Length (mm)", "Qty", "Total (mm)", "Rows"]]
            + [
                [c.stock, c.length, c.quantity, c.total_length, " ".join(c.row_ids)]
                for c in cut
            ],
        )
    )
    t = bom.totals()
    totals_rows: List[List[Any]] = [
        ["Metric", "Value"],
        ["Lines", t["lines"]],
        ["Pieces", t["pieces"]],
        ["Mass (kg)", t["mass_kg"]],
        ["Lines of unknown mass", len(t["unknown_mass"])],
    ]
    for currency, amount in t["cost"].items():
        totals_rows.append([f"Cost ({currency})", amount])
    sheets.append(("Totals", totals_rows))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Types>",
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            + "".join(
                f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
                for i, (name, _) in enumerate(sheets, start=1)
            )
            + "</sheets></workbook>",
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Relationships>",
        )
        for i, (_, rows) in enumerate(sheets, start=1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(rows))
    data = buffer.getvalue()
    if path:
        with open(path, "wb") as fh:
            fh.write(data)
    return data


FORMATS = ("csv", "md", "json", "xlsx")


def export(bom: Any, fmt: str, path: Optional[str] = None) -> Union[str, bytes]:
    """``fmt`` in :data:`FORMATS`; returns text (bytes for xlsx) and writes
    ``path`` when given."""
    if fmt == "xlsx":
        return to_xlsx(bom, path)
    if fmt == "csv":
        text = to_csv(bom)
    elif fmt in ("md", "markdown"):
        text = to_markdown(bom)
    elif fmt == "json":
        text = bom.to_json()
    else:
        raise UnknownExportFormatError(
            f"unknown BOM export format {fmt!r}; use one of {FORMATS}"
        )
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    return text
