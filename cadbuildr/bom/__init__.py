"""cadbuildr-bom: bills of materials for cadbuildr foundation assemblies.

Two schemas:

* ``cadbuildr-bom@1`` — :func:`extract_bom` / :func:`bom_to_csv`: grouped
  parts with stable ids.
* ``cadbuildr-bom@2`` — :func:`build_bom` -> :class:`Bom`: the common BOM
  contract (:class:`BomInfo`: part numbers, standards, stock + cut length,
  mass, vendors, cost) merged from library stamps, decorators, producers,
  ``__bom__()`` and :func:`set_bom`; exports (CSV / Markdown / JSON /
  XLSX), rollups, cut list, stock nesting, price books and purchasing links.
"""

from cadbuildr.bom.extract import (
    SCHEMA_ID,
    bom_to_csv,
    extract_bom,
    to_component_root,
)
from cadbuildr.bom.contract import (
    BomContractError,
    BomError,
    BomInfo,
    VendorRef,
    bom_info_of,
    register_producer,
    set_bom,
    unregister_producer,
)
from cadbuildr.bom.bom import SCHEMA_ID_V2, Bom, BomRow, build_bom
from cadbuildr.bom.cutlist import (
    EXACT_LIMIT,
    CutListRow,
    CutTooLongError,
    NestingError,
    NestingPlan,
    StockBar,
    format_cut_list,
    nest_cuts,
    nest_plan,
)
from cadbuildr.bom.sheets import (
    PanelListRow,
    PanelTooLargeError,
    Placement,
    Sheet,
    SheetLayout,
    SheetNestingError,
    SheetPlan,
    nest_panels,
)
from cadbuildr.bom.costing import (
    MATERIAL_PRICES_USD_KG,
    CurrencyError,
    material_price,
)
from cadbuildr.bom.procurement import OrderLine, Procurement, VendorOrder
from cadbuildr.bom.checks import BomChecks, attach_bom_checks, bom_issues
from cadbuildr.bom.export import (
    FORMATS,
    OptionalDependencyError,
    UnknownExportFormatError,
    export,
)
from cadbuildr.bom.materials import density_of, register_density
from cadbuildr.bom.pricing import Price, PriceBook, UnknownVendorError, register_vendor
from cadbuildr.bom.parts import PurchasedPart, SheetPanel, add_bom_line, bom_lines_of
from cadbuildr.bom.schemas import load_schema
from cadbuildr.bom.vendor import VendorCatalog, VendorRow, normalize_sku
from cadbuildr.bom.writer import write_bom_csv
from cadbuildr.bom.indented import IndentedLine, indented, indented_csv
from cadbuildr.bom import producers  # noqa: F401  (registers built-in producers)
from cadbuildr.bom import examples  # noqa: F401  (registers the example assembly)

LIBRARY_ID = "bom"
LIBRARY_NAME = "CADbuildr BOM"
LIBRARY_TAB = "BOM"
TOOLBAR = {
    "tab": "BOM",
    "sections": [
        {"id": "purchased", "label": "Purchased parts", "items": ["PurchasedPart"]},
        {"id": "stock", "label": "Stock parts", "items": ["SheetPanel"]},
        {"id": "lines", "label": "BOM lines", "items": ["add_bom_line"]},
        {"id": "examples", "label": "Examples", "items": ["Bookshelf"]},
    ],
}

__all__ = [
    "IndentedLine",
    "indented",
    "indented_csv",
    "EXACT_LIMIT",
    "FORMATS",
    "MATERIAL_PRICES_USD_KG",
    "BomChecks",
    "CurrencyError",
    "NestingError",
    "OptionalDependencyError",
    "OrderLine",
    "PanelListRow",
    "PanelTooLargeError",
    "Placement",
    "Procurement",
    "Sheet",
    "SheetLayout",
    "SheetNestingError",
    "SheetPanel",
    "SheetPlan",
    "VendorOrder",
    "attach_bom_checks",
    "bom_issues",
    "material_price",
    "nest_panels",
    "nest_plan",
    "SCHEMA_ID",
    "SCHEMA_ID_V2",
    "Bom",
    "BomContractError",
    "BomError",
    "BomInfo",
    "BomRow",
    "CutListRow",
    "CutTooLongError",
    "NestingPlan",
    "Price",
    "PriceBook",
    "PurchasedPart",
    "StockBar",
    "UnknownExportFormatError",
    "UnknownVendorError",
    "VendorCatalog",
    "VendorRef",
    "VendorRow",
    "add_bom_line",
    "bom_info_of",
    "bom_lines_of",
    "bom_to_csv",
    "build_bom",
    "density_of",
    "export",
    "extract_bom",
    "format_cut_list",
    "load_schema",
    "nest_cuts",
    "normalize_sku",
    "register_density",
    "register_producer",
    "register_vendor",
    "set_bom",
    "to_component_root",
    "unregister_producer",
    "write_bom_csv",
]
