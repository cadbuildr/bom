"""cadbuildr-bom: bills of materials for cadbuildr foundation assemblies.

Two schemas:

* ``cadbuildr-bom@1`` — :func:`extract_bom` / :func:`bom_to_csv`: grouped
  parts with stable ids (the ``bom@1`` cloud task output; unchanged).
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
    CutListRow,
    CutTooLongError,
    NestingPlan,
    StockBar,
    format_cut_list,
    nest_cuts,
)
from cadbuildr.bom.export import FORMATS, UnknownExportFormatError, export
from cadbuildr.bom.materials import density_of, register_density
from cadbuildr.bom.pricing import Price, PriceBook, UnknownVendorError, register_vendor
from cadbuildr.bom.parts import PurchasedPart, add_bom_line, bom_lines_of
from cadbuildr.bom.schemas import load_schema
from cadbuildr.bom import producers  # noqa: F401  (registers built-in producers)
from cadbuildr.bom import examples  # noqa: F401  (registers the example assembly)

LIBRARY_ID = "bom"
LIBRARY_NAME = "CADbuildr BOM"
LIBRARY_TAB = "BOM"
TOOLBAR = {
    "tab": "BOM",
    "sections": [
        {"id": "purchased", "label": "Purchased parts", "items": ["PurchasedPart"]},
        {"id": "lines", "label": "BOM lines", "items": ["add_bom_line"]},
        {"id": "examples", "label": "Examples", "items": ["Bookshelf"]},
    ],
}

__all__ = [
    "FORMATS",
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
    "VendorRef",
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
    "register_density",
    "register_producer",
    "register_vendor",
    "set_bom",
    "to_component_root",
    "unregister_producer",
]
