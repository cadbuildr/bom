"""BOM exports: CSV, Markdown, JSON, XLSX, HTML and PDF.

* CSV / Markdown / JSON: stdlib only. JSON follows the packaged schema
  (:func:`cadbuildr.bom.load_schema`).
* XLSX: sheets ``BOM``, ``Cut list``, ``Totals``, ``Procurement`` and
  ``Assemblies``. With ``openpyxl`` installed (``pip install openpyxl``)
  the workbook gets bold headers, frozen panes and column widths; without
  it a minimal Office Open XML writer (stdlib ``zipfile``) produces the same
  cells.
* HTML: one self-contained page (inline CSS, no script) with the BOM,
  totals, the per-assembly roll-up, the procurement view, cut / panel lists
  and, when given, nesting plans with SVG cutting diagrams and the check
  issues.
* PDF: the same report through ``fpdf2`` (``pip install fpdf2``); raises
  :class:`OptionalDependencyError` when it is missing.
"""

from __future__ import annotations

import csv
import io
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from xml.sax.saxutils import escape

from .contract import BomError

__all__ = [
    "DEFAULT_COLUMNS",
    "FORMATS",
    "OptionalDependencyError",
    "UnknownExportFormatError",
    "export",
    "to_html",
    "to_pdf",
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
    "sku",
    "url",
    "lead_time_days",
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
    "color": "Colour",
    "stock": "Stock",
    "cut_length": "Cut length (mm)",
    "mass_kg": "Mass (kg)",
    "total_mass_kg": "Total mass (kg)",
    "unit_cost": "Unit cost",
    "total_cost": "Total cost",
    "currency": "Currency",
    "cost_source": "Cost source",
    "material_cost": "Material cost",
    "process": "Process",
    "process_time_h": "Process time (h)",
    "setup_time_h": "Setup time (h)",
    "process_cost": "Process cost",
    "cut_width": "Cut width (mm)",
    "grain": "Grain",
    "lead_time_days": "Lead time (d)",
    "vendor": "Vendor",
    "sku": "SKU",
    "url": "Link",
    "refs": "Refs",
    "example_path": "Example path",
    "geometry_hash": "Geometry hash",
}


class UnknownExportFormatError(BomError, ValueError):
    """``export(bom, fmt)`` with a format that does not exist."""


class OptionalDependencyError(BomError, ImportError):
    """An export needs a package that is not installed (named in the message)."""


def _cell(row: Any, column: str) -> Any:
    if column in ("vendor", "sku", "url"):
        v = row.vendor
        if v is None:
            return None
        return {"vendor": v.vendor, "sku": v.sku, "url": v.url}[column]
    if column == "lead_time_days":
        return row.lead_time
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


def _xlsx_sheets(bom: Any) -> List[Tuple[str, List[List[Any]]]]:
    cols = _columns(bom, None)
    sheets: List[Tuple[str, List[List[Any]]]] = []
    sheets.append(
        (
            "BOM",
            [[_HEADERS.get(c, c) for c in cols]]
            + [[_cell(r, c) for c in cols] for r in bom.rows],
        )
    )
    cut = bom.cut_list()
    panels = bom.panel_list()
    cut_rows: List[List[Any]] = [
        ["Stock", "Length (mm)", "Width (mm)", "Qty", "Total (mm)", "Grain", "Rows"]
    ]
    cut_rows += [
        [c.stock, c.length, None, c.quantity, c.total_length, None, " ".join(c.row_ids)]
        for c in cut
    ]
    cut_rows += [
        [p.stock, p.length, p.width, p.quantity, None, p.grain, " ".join(p.row_ids)]
        for p in panels
    ]
    sheets.append(("Cut list", cut_rows))
    t = bom.totals()
    totals_rows: List[List[Any]] = [
        ["Metric", "Value"],
        ["Lines", t["lines"]],
        ["Pieces", t["pieces"]],
        ["Mass (kg)", t["mass_kg"]],
        ["Lines of unknown mass", len(t["unknown_mass"])],
        ["Unpriced lines", len(t["unknown_cost"])],
    ]
    for currency, amount in t["cost"].items():
        totals_rows.append([f"Cost ({currency})", amount])
    sheets.append(("Totals", totals_rows))
    proc = bom.procurement()
    proc_rows: List[List[Any]] = [
        [
            "Vendor",
            "SKU",
            "Item",
            "Need",
            "Unit",
            "Pack size",
            "Packs",
            "Order qty",
            "Pack cost",
            "Line cost",
            "Currency",
            "Lead time (d)",
            "Link",
        ]
    ]
    for v in proc.vendors:
        for l in v.lines:
            proc_rows.append(
                [
                    v.vendor,
                    l.sku,
                    l.label,
                    l.need,
                    l.unit,
                    l.pack_size,
                    l.packs,
                    l.order_quantity,
                    l.pack_cost,
                    l.line_cost,
                    l.currency,
                    l.lead_time_days,
                    l.url,
                ]
            )
    sheets.append(("Procurement", proc_rows))
    asm_rows: List[List[Any]] = [
        ["Assembly", "Level", "Lines", "Pieces", "Mass (kg)", "Cost"]
    ]

    def walk(node: Dict[str, Any], level: int) -> None:
        tt = node["totals"]
        cost = ", ".join(f"{v:.2f} {k}" for k, v in tt["cost"].items())
        asm_rows.append(
            [
                node["path"] or node["name"],
                level,
                tt["lines"],
                tt["pieces"],
                tt["mass_kg"],
                cost,
            ]
        )
        for child in node["children"]:
            walk(child, level + 1)

    walk(bom.rollup_tree(), 0)
    sheets.append(("Assemblies", asm_rows))
    return sheets


def _xlsx_openpyxl(sheets: List[Tuple[str, List[List[Any]]]]) -> bytes:
    import openpyxl
    from openpyxl.styles import Font

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append([None if v == "" else v for v in row])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        ws.freeze_panes = "A2"
        for idx in range(1, (max(len(r) for r in rows) if rows else 0) + 1):
            width = max(
                (len(_text(r[idx - 1])) for r in rows if len(r) >= idx), default=8
            )
            ws.column_dimensions[_col_name(idx - 1)].width = min(max(width + 2, 8), 60)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def to_xlsx(bom: Any, path: Optional[str] = None, *, engine: str = "auto") -> bytes:
    """The BOM as an .xlsx workbook (bytes; also written to ``path`` if given).

    ``engine``: ``"openpyxl"`` (styled; needs openpyxl), ``"builtin"``
    (stdlib zip writer) or ``"auto"`` (openpyxl when installed).
    """
    if engine not in ("auto", "openpyxl", "builtin"):
        raise UnknownExportFormatError(
            f"xlsx engine {engine!r}: use 'auto', 'openpyxl' or 'builtin'"
        )
    sheets = _xlsx_sheets(bom)
    if engine in ("auto", "openpyxl"):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            if engine == "openpyxl":
                raise OptionalDependencyError(
                    "xlsx engine 'openpyxl' needs openpyxl: pip install openpyxl"
                ) from None
        else:
            data = _xlsx_openpyxl(sheets)
            if path:
                with open(path, "wb") as fh:
                    fh.write(data)
            return data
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


# --------------------------------------------------------------------------- #
# HTML report
# --------------------------------------------------------------------------- #

_CSS = """
:root{--bg:#fff;--fg:#1d2026;--muted:#5b6270;--line:#d9dde3;--head:#f3f5f8;
--panel:#e8d3b0;--sheet:#fafafa;--info:#2f6fb2;--warn:#a86400;--err:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#15171b;--fg:#e6e8ec;--muted:#a0a6b1;
--line:#33373e;--head:#1f2228;--panel:#6b5634;--sheet:#202328}}
body{background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif;
margin:0 auto;max-width:1200px;padding:16px}
h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{background:var(--head);position:sticky;top:0}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.muted{color:var(--muted)}.sev-info{color:var(--info)}.sev-warning{color:var(--warn)}.sev-error{color:var(--err)}
svg{max-width:100%;height:auto;display:block;margin:8px 0}
svg .sheet{fill:var(--sheet);stroke:var(--muted)}svg .panel{fill:var(--panel);stroke:var(--fg);stroke-width:.5}
svg .label{font-size:9px;fill:var(--fg);text-anchor:middle;dominant-baseline:middle}
.kpi{display:flex;flex-wrap:wrap;gap:12px;margin:8px 0}.kpi div{border:1px solid var(--line);
border-radius:6px;padding:8px 12px}.kpi b{display:block;font-size:1.1rem}
"""

_NUMERIC = {
    "quantity",
    "cut_length",
    "cut_width",
    "mass_kg",
    "total_mass_kg",
    "unit_cost",
    "total_cost",
    "material_cost",
    "process_cost",
    "lead_time_days",
    "process_time_h",
    "setup_time_h",
}


def _h(value: Any) -> str:
    return escape(_text(value))


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]], numeric=()) -> str:
    head = "".join(
        f'<th class="n">{escape(h)}</th>' if i in numeric else f"<th>{escape(h)}</th>"
        for i, h in enumerate(headers)
    )
    body = []
    for row in rows:
        cells = []
        for i, v in enumerate(row):
            cls = ' class="n"' if i in numeric else ""
            cells.append(f"<td{cls}>{v if isinstance(v, _Raw) else _h(v)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f'<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


class _Raw(str):
    """Already-escaped HTML."""


def _cost_text(cost: Dict[str, float]) -> str:
    return ", ".join(f"{v:.2f} {k}" for k, v in cost.items()) or "—"


def to_html(
    bom: Any,
    path: Optional[str] = None,
    *,
    nesting: Any = None,
    sheets: Any = None,
    issues: Optional[Sequence[Dict[str, Any]]] = None,
    builds: int = 1,
    title: Optional[str] = None,
) -> str:
    """A self-contained HTML report of ``bom`` (string; also written to
    ``path``). ``nesting`` / ``sheets``: a 1-D :class:`NestingPlan` / 2-D
    :class:`SheetPlan` to include; ``issues``: check issues (default:
    :meth:`Bom.issues`)."""
    title = title or f"Bill of materials: {bom.root}"
    t = bom.totals()
    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escape(title)}</title><style>{_CSS}</style></head><body>",
        f"<h1>{escape(title)}</h1>",
        '<div class="kpi">',
        f"<div><span class=\"muted\">Lines</span><b>{t['lines']}</b></div>",
        f"<div><span class=\"muted\">Pieces</span><b>{t['pieces']:g}</b></div>",
        f"<div><span class=\"muted\">Mass</span><b>{t['mass_kg']:.3f} kg</b></div>",
        f"<div><span class=\"muted\">Cost</span><b>{escape(_cost_text(t['cost']))}</b></div>",
        f"<div><span class=\"muted\">Unpriced lines</span><b>{len(t['unknown_cost'])}</b></div>",
        "</div>",
        "<h2>Bill of materials</h2>",
    ]
    cols = _columns(bom, None)
    rows = []
    for r in bom.rows:
        cells = []
        for c in cols:
            v = _cell(r, c)
            if c == "url" and v:
                cells.append(
                    _Raw(f'<a href="{escape(str(v))}" rel="noopener">link</a>')
                )
            else:
                cells.append(v)
        rows.append(cells)
    out.append(
        _table(
            [_HEADERS.get(c, c) for c in cols],
            rows,
            numeric={i for i, c in enumerate(cols) if c in _NUMERIC},
        )
    )

    out.append("<h2>Roll-up per assembly</h2>")
    tree_rows: List[List[Any]] = []

    def walk(node: Dict[str, Any], level: int) -> None:
        tt = node["totals"]
        tree_rows.append(
            [
                _Raw("&nbsp;" * 4 * level + escape(node["name"])),
                tt["lines"],
                f"{tt['pieces']:g}",
                f"{tt['mass_kg']:.3f}",
                _cost_text(tt["cost"]),
                len(tt["unknown_cost"]),
            ]
        )
        for child in node["children"]:
            walk(child, level + 1)

    walk(bom.rollup_tree(), 0)
    out.append(
        _table(
            ["Assembly", "Lines", "Pieces", "Mass (kg)", "Cost", "Unpriced"],
            tree_rows,
            numeric={1, 2, 3, 5},
        )
    )

    proc = bom.procurement(builds=builds)
    out.append(f"<h2>Procurement ({builds} build{'s' if builds != 1 else ''})</h2>")
    prows = []
    for v in proc.vendors:
        for l in v.lines:
            prows.append(
                [
                    v.vendor,
                    l.sku,
                    (
                        _Raw(
                            f'<a href="{escape(l.url)}" rel="noopener">{escape(l.label)}</a>'
                        )
                        if l.url
                        else l.label
                    ),
                    f"{l.need:g} {l.unit}",
                    f"{l.packs} x {l.pack_size}",
                    f"{l.order_quantity:g}",
                    (
                        ""
                        if l.line_cost is None
                        else f"{l.line_cost:.2f} {l.currency or ''}"
                    ),
                    l.lead_time_days,
                ]
            )
    out.append(
        _table(
            [
                "Vendor",
                "SKU",
                "Item",
                "Need",
                "Packs",
                "Order",
                "Line cost",
                "Lead time (d)",
            ],
            prows,
            numeric={3, 4, 5, 6, 7},
        )
    )

    cut = bom.cut_list()
    if cut:
        out.append("<h2>Cut list</h2>")
        out.append(
            _table(
                ["Stock", "Length (mm)", "Qty", "Total (mm)"],
                [
                    [c.stock, f"{c.length:g}", c.quantity, f"{c.total_length:g}"]
                    for c in cut
                ],
                numeric={1, 2, 3},
            )
        )
    panels = bom.panel_list()
    if panels:
        out.append("<h2>Panel list</h2>")
        out.append(
            _table(
                ["Stock", "Length (mm)", "Width (mm)", "Qty", "Grain"],
                [
                    [
                        p.stock,
                        f"{p.length:g}",
                        f"{p.width:g}",
                        p.quantity,
                        p.grain or "free",
                    ]
                    for p in panels
                ],
                numeric={1, 2, 3},
            )
        )
    if nesting is not None:
        out.append("<h2>Bar nesting</h2>")
        out.append(
            _table(
                [
                    "Stock",
                    "Bars",
                    "Bought (mm)",
                    "Cut (mm)",
                    "Waste %",
                    "Solver",
                    "FFD (mm)",
                    "Best (mm)",
                ],
                [
                    [
                        w["stock"],
                        w["bars"],
                        f"{w['bought_mm']:g}",
                        f"{w['cut_mm']:g}",
                        f"{w['waste_pct']:.1f}",
                        w.get("method", ""),
                        w.get("ffd_mm", ""),
                        w.get("best_mm", ""),
                    ]
                    for w in nesting.waste_report()
                ],
                numeric={1, 2, 3, 4, 6, 7},
            )
        )
        out.append(f"<pre>{escape(nesting.to_text())}</pre>")
    if sheets is not None:
        out.append("<h2>Sheet nesting</h2>")
        out.append(
            _table(
                ["Stock", "Sheets", "Bought (m²)", "Panels (m²)", "Waste %"],
                [
                    [
                        w["stock"],
                        ", ".join(f"{n} x {k}" for k, n in w["sheets"].items()),
                        f"{w['bought_m2']:.3f}",
                        f"{w['used_m2']:.3f}",
                        f"{w['waste_pct']:.1f}",
                    ]
                    for w in sheets.waste_report()
                ],
                numeric={2, 3, 4},
            )
        )
        for i, layout in enumerate(sheets.sheets, start=1):
            out.append(
                f'<p class="muted">Sheet {i}: {escape(layout.stock)}, '
                f"{layout.sheet.length:g} x {layout.sheet.width:g} mm, waste {layout.waste_pct:.1f} %</p>"
            )
            out.append(layout.to_svg())
    found = bom.issues() if issues is None else list(issues)
    out.append("<h2>Checks</h2>")
    if found:
        out.append(
            _table(
                ["Severity", "Code", "Message", "Fix"],
                [
                    [
                        _Raw(
                            f'<span class="sev-{escape(i["severity"])}">{escape(i["severity"])}</span>'
                        ),
                        i["code"],
                        i["message"],
                        i.get("fix") or "",
                    ]
                    for i in found
                ],
            )
        )
    else:
        out.append("<p>No issues.</p>")
    out.append("</body></html>")
    html = "\n".join(out)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
    return html


# --------------------------------------------------------------------------- #
# PDF (optional dependency: fpdf2)
# --------------------------------------------------------------------------- #


def _latin1(text: Any) -> str:
    return _text(text).encode("latin-1", "replace").decode("latin-1")


def to_pdf(bom: Any, path: Optional[str] = None, *, builds: int = 1) -> bytes:
    """A printable BOM report (A4 landscape: table, totals, procurement,
    cut list) as PDF bytes; also written to ``path``. Needs ``fpdf2``."""
    try:
        from fpdf import FPDF
    except ImportError:
        raise OptionalDependencyError(
            "PDF export needs fpdf2: pip install fpdf2 (or use to_html / to_xlsx)"
        ) from None

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(
        0, 8, _latin1(f"Bill of materials: {bom.root}"), new_x="LMARGIN", new_y="NEXT"
    )

    def table(
        headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float]
    ) -> None:
        pdf.set_font("Helvetica", "B", 8)
        for h, w in zip(headers, widths):
            pdf.cell(w, 6, _latin1(h), border=1)
        pdf.ln()
        pdf.set_font("Helvetica", "", 8)
        for row in rows:
            for v, w in zip(row, widths):
                text = _latin1(v)
                while text and pdf.get_string_width(text) > w - 1:
                    text = text[:-1]
                pdf.cell(w, 5, text, border=1)
            pdf.ln()

    cols = [
        c
        for c in (
            "id",
            "quantity",
            "unit",
            "part_number",
            "designation",
            "material",
            "cut_length",
            "total_mass_kg",
            "unit_cost",
            "total_cost",
            "currency",
            "vendor",
            "sku",
        )
        if c in ("id", "quantity")
        or any(_cell(r, c) not in (None, "") for r in bom.rows)
    ]
    usable = 297 - 20
    weights = {"id": 3, "designation": 4, "part_number": 2.5}
    total_w = sum(weights.get(c, 1.2) for c in cols)
    widths = [usable * weights.get(c, 1.2) / total_w for c in cols]
    table(
        [_HEADERS.get(c, c) for c in cols],
        [[_cell(r, c) for c in cols] for r in bom.rows],
        widths,
    )

    t = bom.totals()
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 10)
    summary = (
        f"{t['lines']} lines, {t['pieces']:g} pieces. Mass {t['mass_kg']:.3f} kg"
        f" ({len(t['unknown_mass'])} unknown). Cost {_cost_text(t['cost'])}"
        f" ({len(t['unknown_cost'])} unpriced)."
    )
    pdf.multi_cell(0, 5, _latin1(summary), new_x="LMARGIN", new_y="NEXT")

    proc = bom.procurement(builds=builds)
    if proc.vendors:
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, "Procurement", new_x="LMARGIN", new_y="NEXT")
        rows = [
            [
                v.vendor,
                l.sku,
                l.label,
                f"{l.need:g} {l.unit}",
                f"{l.packs} x {l.pack_size}",
                "" if l.line_cost is None else f"{l.line_cost:.2f} {l.currency or ''}",
                l.lead_time_days,
            ]
            for v in proc.vendors
            for l in v.lines
        ]
        table(
            ["Vendor", "SKU", "Item", "Need", "Packs", "Line cost", "Lead (d)"],
            rows,
            [35, 35, 90, 30, 30, 32, 25],
        )
    cut = bom.cut_list()
    if cut:
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, "Cut list", new_x="LMARGIN", new_y="NEXT")
        table(
            ["Stock", "Length (mm)", "Qty", "Total (mm)"],
            [
                [c.stock, f"{c.length:g}", c.quantity, f"{c.total_length:g}"]
                for c in cut
            ],
            [110, 40, 25, 40],
        )
    data = bytes(pdf.output())
    if path:
        with open(path, "wb") as fh:
            fh.write(data)
    return data


FORMATS = ("csv", "md", "json", "xlsx", "html", "pdf")


def export(bom: Any, fmt: str, path: Optional[str] = None) -> Union[str, bytes]:
    """``fmt`` in :data:`FORMATS`; returns text (bytes for xlsx) and writes
    ``path`` when given."""
    if fmt == "xlsx":
        return to_xlsx(bom, path)
    if fmt == "pdf":
        return to_pdf(bom, path)
    if fmt == "csv":
        text = to_csv(bom)
    elif fmt in ("md", "markdown"):
        text = to_markdown(bom)
    elif fmt == "json":
        text = bom.to_json()
    elif fmt == "html":
        text = to_html(bom)
    else:
        raise UnknownExportFormatError(
            f"unknown BOM export format {fmt!r}; use one of {FORMATS}"
        )
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    return text
